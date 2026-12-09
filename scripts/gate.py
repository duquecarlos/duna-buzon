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
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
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


def _is_test_file(path: str) -> bool:
    """"tests/test_*.py" -- what pytest collects, never conftest.py or __init__.py."""
    if not path.startswith("tests/") or not path.endswith(".py"):
        return False
    return Path(path).name.startswith("test_")


# --- the import graph -------------------------------------------------------
#
# Resolved transitively, statically (ast, never importing the code), over the
# repository's own packages (src/ and tests/). A node is a repo-relative,
# forward-slashed path to one of this repository's own .py files. An edge
# A -> B means "A's source contains an import statement that reaches B" --
# stdlib and third-party imports are leaves and never become nodes. pytest's
# own implicit conftest loading (every test under a conftest's directory gets
# it, with no import statement anywhere) is added as a second, structural
# source of edges, not an import at all.


@dataclass(frozen=True)
class ImportGraph:
    nodes: frozenset[str]
    edges: dict[str, frozenset[str]]  # node -> what it imports, directly
    reverse: dict[str, frozenset[str]]  # node -> what imports it, directly


def _dotted_name_for_path(rel_path: str) -> str | None:
    """"src/duna_buzon/auth.py" -> "duna_buzon.auth"; "tests/test_auth.py" ->
    "tests.test_auth"; an "__init__.py" names its own package. None for a
    path outside src/ or tests/, or a non-.py file."""
    if not rel_path.endswith(".py"):
        return None
    parts = rel_path.split("/")
    if parts[0] == "src":
        pkg_parts = list(parts[1:])
    elif parts[0] == "tests":
        pkg_parts = list(parts)
    else:
        return None
    if not pkg_parts:
        return None
    pkg_parts[-1] = pkg_parts[-1][: -len(".py")]
    if pkg_parts[-1] == "__init__":
        pkg_parts = pkg_parts[:-1]
        if not pkg_parts:
            return None
    return ".".join(pkg_parts)


def _package_parts(rel_path: str, dotted: str) -> list[str]:
    """The dotted package a file's own relative imports resolve against --
    itself, for an __init__.py; its parent package, for anything else."""
    is_init = Path(rel_path).name == "__init__.py"
    if is_init:
        package_dotted = dotted
    elif "." in dotted:
        package_dotted = dotted.rsplit(".", 1)[0]
    else:
        package_dotted = dotted
    return package_dotted.split(".")


def _match_dotted_prefix(dotted_name: str, path_by_dotted: dict[str, str]) -> set[str]:
    """"duna_buzon.auth" -> that node if known; else try shorter prefixes
    ("duna_buzon"); a name outside our own packages (os, httpx, ...) matches
    nothing and is correctly treated as a leaf."""
    parts = dotted_name.split(".")
    for i in range(len(parts), 0, -1):
        candidate = ".".join(parts[:i])
        if candidate in path_by_dotted:
            return {path_by_dotted[candidate]}
    return set()


def _resolve_import_targets(
    tree: ast.AST, package_parts: list[str], path_by_dotted: dict[str, str]
) -> set[str]:
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets |= _match_dotted_prefix(alias.name, path_by_dotted)
        elif isinstance(node, ast.ImportFrom):
            level = node.level
            if level > 0:
                trim = level - 1
                keep = max(0, len(package_parts) - trim)
                base_parts = list(package_parts[:keep])
            else:
                base_parts = []
            if node.module:
                base_parts = base_parts + node.module.split(".")
            base_dotted = ".".join(base_parts)
            for alias in node.names:
                name = alias.name
                if name == "*":
                    if base_dotted in path_by_dotted:
                        targets.add(path_by_dotted[base_dotted])
                    continue
                specific = f"{base_dotted}.{name}" if base_dotted else name
                if specific in path_by_dotted:
                    targets.add(path_by_dotted[specific])
                elif base_dotted in path_by_dotted:
                    targets.add(path_by_dotted[base_dotted])
    return targets


def _is_ancestor_dir(a: PurePosixPath, b: PurePosixPath) -> bool:
    return len(a.parts) < len(b.parts) and b.parts[: len(a.parts)] == a.parts


def _discover_py_files(repo_root: Path) -> dict[str, Path]:
    """Every .py file under src/ and tests/ (repo-relative, forward-slashed
    path -> absolute Path), excluding __pycache__."""
    found: dict[str, Path] = {}
    for base in (repo_root / "src", repo_root / "tests"):
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            rel = p.relative_to(repo_root).as_posix()
            found[rel] = p
    return found


def build_import_graph(repo_root: Path) -> ImportGraph:
    """Build the whole graph once: every node, every direct import edge
    (resolved transitively via repeated BFS at query time, not here), plus
    the structural conftest edges pytest's own fixture loading implies."""
    files = _discover_py_files(repo_root)

    dotted_by_path: dict[str, str] = {}
    path_by_dotted: dict[str, str] = {}
    for rel in files:
        dotted = _dotted_name_for_path(rel)
        if dotted is None:
            continue
        dotted_by_path[rel] = dotted
        path_by_dotted[dotted] = rel

    edges: dict[str, set[str]] = {rel: set() for rel in files}

    for rel, abspath in files.items():
        dotted = dotted_by_path.get(rel)
        if dotted is None:
            continue
        try:
            source = abspath.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (OSError, SyntaxError):
            continue
        package_parts = _package_parts(rel, dotted)
        for target in _resolve_import_targets(tree, package_parts, path_by_dotted):
            if target != rel:
                edges[rel].add(target)

    # Structural: every test file depends on every conftest.py at or above
    # its own directory, with no import statement anywhere -- pytest applies
    # every ancestor conftest to every test under it.
    conftests = [rel for rel in files if Path(rel).name == "conftest.py"]
    test_files = [rel for rel in files if _is_test_file(rel)]
    for test_rel in test_files:
        test_dir = PurePosixPath(test_rel).parent
        for conftest_rel in conftests:
            conftest_dir = PurePosixPath(conftest_rel).parent
            if conftest_dir == test_dir or _is_ancestor_dir(conftest_dir, test_dir):
                edges[test_rel].add(conftest_rel)

    frozen_edges = {k: frozenset(v) for k, v in edges.items()}
    reverse: dict[str, set[str]] = {rel: set() for rel in files}
    for src, targets in frozen_edges.items():
        for t in targets:
            reverse[t].add(src)
    frozen_reverse = {k: frozenset(v) for k, v in reverse.items()}

    return ImportGraph(nodes=frozenset(files), edges=frozen_edges, reverse=frozen_reverse)


def dependents_of(graph: ImportGraph, node: str) -> set[str]:
    """Every node that transitively depends on `node` -- reverse-reachable,
    cycle-safe (a `seen` set means a cycle is visited once and then stops)."""
    if node not in graph.nodes:
        return set()
    seen: set[str] = set()
    stack = list(graph.reverse.get(node, ()))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(graph.reverse.get(current, ()))
    return seen


@dataclass
class Selection:
    selected: set[str] = field(default_factory=set)
    unrelated: list[str] = field(default_factory=list)


def select_related_tests(changed_files: list[str], graph: ImportGraph) -> Selection:
    """changed_files: repo-relative paths changed since base, plus uncommitted.
    graph: this repository's own import graph (src/ and tests/), built once.
    """
    selected: set[str] = set()
    unrelated: list[str] = []
    test_paths = sorted(p for p in graph.nodes if _is_test_file(p))

    for changed in changed_files:
        if changed not in graph.nodes:
            continue
        is_test = _is_test_file(changed)
        module = None if is_test else module_name_for_src_path(changed)
        if not is_test and module is None:
            continue

        matched = {d for d in dependents_of(graph, changed) if _is_test_file(d)}
        if is_test:
            matched.add(changed)
        if module is not None:
            matched |= set(glob_match_tests(module, test_paths))

        if matched:
            selected |= matched
        elif not is_test:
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

    graph = build_import_graph(REPO_ROOT)
    selection = select_related_tests(changed, graph)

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
