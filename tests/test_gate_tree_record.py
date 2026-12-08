"""Unit tests for scripts/gate.py's tree-record logic (GATE-CHANGED-ONLY-BUZON-1)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from gate import is_recorded_green  # noqa: E402

ARBOL = "a" * 40
OTRO_ARBOL = "b" * 40


def test_arbol_identico_y_limpio_coincide() -> None:
    registro = {"tree": ARBOL, "date": "2026-12-08T00:00:00+00:00", "counts": {}}
    assert is_recorded_green(registro, ARBOL, tree_clean=True) is True


def test_arbol_distinto_no_coincide() -> None:
    registro = {"tree": ARBOL, "date": "2026-12-08T00:00:00+00:00", "counts": {}}
    assert is_recorded_green(registro, OTRO_ARBOL, tree_clean=True) is False


def test_arbol_sucio_nunca_coincide_aunque_el_sha_sea_igual() -> None:
    registro = {"tree": ARBOL, "date": "2026-12-08T00:00:00+00:00", "counts": {}}
    assert is_recorded_green(registro, ARBOL, tree_clean=False) is False


def test_sin_registro_no_coincide() -> None:
    assert is_recorded_green(None, ARBOL, tree_clean=True) is False
