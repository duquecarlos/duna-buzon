"""TEMP-MISMO-DISCO-BUZON-1: the shared contract dev-protocol
contracts/temp-mismo-disco-v1.md -- every test temp root must resolve to the
same drive as the repository itself, so a tool invoked on a pytest temp path
(a relative path between drives, a package lookup) never fails the way Duna
Finanzas measured on main for that reason.
"""

from __future__ import annotations

from pathlib import Path


def test_tmp_path_vive_en_el_mismo_disco_que_el_repositorio(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    assert tmp_path.resolve().drive == repo_root.drive
