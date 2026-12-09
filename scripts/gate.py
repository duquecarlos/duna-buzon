"""The gate runner: a related-only mode for mid-slice iteration, a full mode
for pre-merge, and a tree record so a full gate already green on a clean tree
is not re-run on that same tree.

See the repository's own CLAUDE.md, "## Gate", for the commands and the rule
this implements (dev-protocol's gate-changed-only-v1 contract).
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = REPO_ROOT / "tests"
SRC_PKG_PREFIX = "src/duna_buzon/"
GATE_OUT_DIR = REPO_ROOT / ".gate-out"
GREEN_RECORD_PATH = GATE_OUT_DIR / "last_green.json"
JUNIT_REPORT_PATH = GATE_OUT_DIR / "full_report.xml"

# A ledger-only commit (an entry appended to DECISIONS.md, or a README.md
# touch-up) moves HEAD^{tree} without changing anything the gate exercises --
# see is_recorded_green.
LEDGER_ONLY_PATHS = frozenset({"DECISIONS.md", "README.md"})


# --- pure selection logic -------------------------------------------------


def module_name_for_src_path(path: str) -> str | None:
    """"src/duna_buzon/auth.py" -> "auth"; anything else -> None."""
    if not path.startswith(SRC_PKG_PREFIX) or not path.endswith(".py"):
        return None
    rest = path[len(SRC_PKG_PREFIX):]
    if "/" in rest:
        return None
    name = rest[: -len(".py")]
    if name in ("__init__", "__main__"):
        return None
    return name


def glob_match_tests(basename: str, test_paths: list[str]) -> list[str]:
    """"test_<basename>*.py" among given "tests/..." paths."""
    pattern = f"test_{basename}*.py"
    return [t for t in test_paths if fnmatch.fnmatch(Path(t).name, pattern)]


def extract_imported_duna_modules(source: str) -> set[str]:
    """Static import scan: every duna_buzon submodule a test file's imports reach."""
    modules: set[str] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return modules
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name.startswith("duna_buzon."):
                    modules.add(name.split(".")[1])
        elif isinstance(node, ast.ImportFrom):
            if node.module is None:
                continue
            if node.module == "duna_buzon":
                for alias in node.names:
                    modules.add(alias.name)
            elif node.module.startswith("duna_buzon."):
                modules.add(node.module.split(".")[1])
    return modules


@dataclass
class Selection:
    selected: set[str] = field(default_factory=set)
    unrelated: list[str] = field(default_factory=list)


def select_related_tests(changed_files: list[str], test_sources: dict[str, str]) -> Selection:
    """changed_files: repo-relative paths changed since base, plus uncommitted.
    test_sources: every "tests/test_*.py" path mapped to its current source text.
    """
    selected: set[str] = set()
    unrelated: list[str] = []
    test_paths = list(test_sources.keys())
    imports_map = {t: extract_imported_duna_modules(src) for t, src in test_sources.items()}

    for changed in changed_files:
        if changed.startswith("tests/") and changed.endswith(".py"):
            if changed in test_sources:
                selected.add(changed)
            continue
        module = module_name_for_src_path(changed)
        if module is None:
            continue
        matched = set(glob_match_tests(module, test_paths))
        for test_path, modules in imports_map.items():
            if module in modules:
                matched.add(test_path)
        if matched:
            selected |= matched
        else:
            unrelated.append(changed)

    return Selection(selected=selected, unrelated=unrelated)


# --- pure tree-record logic ------------------------------------------------


def is_recorded_green(
    record: dict | None,
    current_tree: str,
    tree_clean: bool,
    changed_paths: list[str] | None = None,
) -> bool:
    """A record answers for a CLEAN tree matching its own sha, or a clean tree
    that differs from it ONLY by paths in LEDGER_ONLY_PATHS -- the exact paths
    changed between the recorded tree and the current one, never their content,
    and a rename shows up as a path outside that set.

    `changed_paths` is required to credit a non-matching tree; left out (or
    empty, which cannot happen for two genuinely different trees), a mismatch
    is just a mismatch.
    """
    if not tree_clean or record is None:
        return False
    recorded_tree = record.get("tree")
    if recorded_tree == current_tree:
        return True
    if not changed_paths:
        return False
    return set(changed_paths) <= LEDGER_ONLY_PATHS


# --- git plumbing -----------------------------------------------------------


def _run_git(args: list[str]) -> str:
    result = subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    return result.stdout


def current_tree_sha() -> str:
    return _run_git(["rev-parse", "HEAD^{tree}"]).strip()


def is_tree_clean() -> bool:
    return _run_git(["status", "--porcelain"]).strip() == ""


def changed_files_since(base: str) -> list[str]:
    committed = _run_git(["diff", "--name-only", f"{base}...HEAD", "-z"])
    uncommitted = _run_git(["status", "--porcelain", "--untracked-files=all", "-z"])

    paths: set[str] = set()
    for p in committed.split("\0"):
        if p:
            paths.add(p)

    for entry in uncommitted.split("\0"):
        if not entry:
            continue
        # porcelain -z: "XY path" (no arrow; renames use two consecutive
        # NUL-separated entries, old then new -- the new path is what we want
        # and it is the entry itself here since old-path has no "XY " prefix).
        if len(entry) > 3 and entry[2] == " ":
            paths.add(entry[3:])
        else:
            paths.add(entry)

    return sorted(paths)


def changed_paths_between_trees(tree_a: str, tree_b: str) -> list[str]:
    """Every path that differs between two tree objects (never their content)."""
    output = _run_git(["diff", "--name-only", "-z", tree_a, tree_b])
    return [p for p in output.split("\0") if p]


def all_test_sources() -> dict[str, str]:
    sources: dict[str, str] = {}
    for p in sorted(TESTS_DIR.glob("test_*.py")):
        rel = f"tests/{p.name}"
        sources[rel] = p.read_text(encoding="utf-8")
    return sources


def load_green_record() -> dict | None:
    if not GREEN_RECORD_PATH.exists():
        return None
    try:
        return json.loads(GREEN_RECORD_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def write_green_record(tree: str, counts: dict, command: str) -> None:
    GATE_OUT_DIR.mkdir(exist_ok=True)
    record = {
        "tree": tree,
        "date": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "command": command,
    }
    GREEN_RECORD_PATH.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def parse_junit_counts(report_path: Path) -> dict:
    import xml.etree.ElementTree as ET

    root = ET.parse(report_path).getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    attrs = suite.attrib if suite is not None else {}
    return {
        "tests": int(attrs.get("tests", 0)),
        "failures": int(attrs.get("failures", 0)),
        "errors": int(attrs.get("errors", 0)),
        "skipped": int(attrs.get("skipped", 0)),
    }


# --- CLI ---------------------------------------------------------------


def cmd_related(args: argparse.Namespace) -> int:
    changed = changed_files_since(args.base)
    print(f"changed files since {args.base}: {len(changed)}")
    for c in changed:
        print(f"  {c}")

    test_sources = all_test_sources()
    selection = select_related_tests(changed, test_sources)

    for u in selection.unrelated:
        print(f"NO RELATED TEST FOUND: {u}")

    changed_py = [
        c for c in changed if module_name_for_src_path(c) is not None or (c.startswith("tests/") and c.endswith(".py"))
    ]

    if not selection.selected:
        if changed_py:
            print("related gate selected NOTHING for a changed python file -- not a pass.")
            return 1
        print("no related python changes; nothing to run.")
        return 0

    print(f"selected {len(selection.selected)} test file(s):")
    for t in sorted(selection.selected):
        print(f"  {t}")

    cmd = [sys.executable, "-m", "pytest", "-q", *sorted(selection.selected)]
    print(f"running: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=REPO_ROOT)
    return result.returncode


def cmd_full(args: argparse.Namespace) -> int:
    tree = current_tree_sha()
    clean = is_tree_clean()

    if args.if_not_green_on_this_tree:
        record = load_green_record()
        changed_paths: list[str] | None = None
        recorded_tree = record.get("tree") if record else None
        if record is not None and clean and recorded_tree != tree:
            try:
                changed_paths = changed_paths_between_trees(recorded_tree, tree)
            except subprocess.CalledProcessError:
                changed_paths = None
        if is_recorded_green(record, tree, clean, changed_paths):
            if recorded_tree == tree:
                print(f"full gate already green on this tree ({tree}); skipping run.")
            else:
                print(
                    f"full gate already green on tree {recorded_tree}; this tree "
                    f"({tree}) only differs by {sorted(changed_paths)} -- skipping run."
                )
            print(json.dumps(record, indent=2))
            return 0
        if not clean:
            print("tree is dirty: a green record is never trusted for a dirty tree.")

    GATE_OUT_DIR.mkdir(exist_ok=True)
    cmd = [sys.executable, "-m", "pytest", "-q", f"--junitxml={JUNIT_REPORT_PATH}"]
    print(f"running: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=REPO_ROOT)

    if result.returncode == 0 and clean and JUNIT_REPORT_PATH.exists():
        counts = parse_junit_counts(JUNIT_REPORT_PATH)
        write_green_record(tree, counts, " ".join(cmd))
        print(f"recorded green: tree={tree} counts={counts}")

    return result.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)

    related = sub.add_parser("related", help="run only tests related to what changed since base")
    related.add_argument("--base", default="main")
    related.set_defaults(func=cmd_related)

    full = sub.add_parser("full", help="run the full suite, once, before merge")
    full.add_argument(
        "--if-not-green-on-this-tree",
        action="store_true",
        help="skip the run if a recorded green gate matches this exact, clean tree",
    )
    full.set_defaults(func=cmd_full)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
