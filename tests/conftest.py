from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path

import pytest

CLAVE_VALIDA_BASE64 = base64.b64encode(b"\x01" * 32).decode("ascii")

# dev-protocol contracts/temp-mismo-disco-v1.md: a test temp root must resolve
# to the repository's own drive, not TEMP's. Respect PYTEST_DEBUG_TEMPROOT if
# it is already set; otherwise point tempfile.tempdir at a shared folder
# outside every working tree, on the drive this file (and so the repository)
# actually resolves to -- this follows the C:\Duna junction to D:.
if "PYTEST_DEBUG_TEMPROOT" not in os.environ:
    _repo_root = Path(__file__).resolve().parents[1]
    _temp_root = _repo_root.parent / ".tmp" / _repo_root.name
    _temp_root.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_temp_root)


@pytest.fixture
def entorno_valido(tmp_path: Path) -> dict[str, str]:
    return {
        "BUZON_GRAPH_CLIENT_ID": "11111111-1111-1111-1111-111111111111",
        "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
        "FINANZAS_BUZON_TOKEN": "token-de-prueba",
        "BUZON_DATOS": str(tmp_path / "datos"),
        "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
    }


@pytest.fixture
def no_es_windows() -> None:
    if os.name != "posix":
        pytest.skip("file-mode assertions are meaningless on Windows (no POSIX mode bits)")
