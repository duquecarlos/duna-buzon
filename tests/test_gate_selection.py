"""Unit tests for scripts/gate.py's selection logic (GATE-CHANGED-ONLY-BUZON-1)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from gate import (  # noqa: E402
    Selection,
    extract_imported_duna_modules,
    glob_match_tests,
    module_name_for_src_path,
    select_related_tests,
)


def test_module_name_for_src_path_extrae_el_nombre() -> None:
    assert module_name_for_src_path("src/duna_buzon/auth.py") == "auth"


def test_module_name_for_src_path_ignora_rutas_ajenas() -> None:
    assert module_name_for_src_path("README.md") is None
    assert module_name_for_src_path("tests/test_auth.py") is None
    assert module_name_for_src_path("src/duna_buzon/sub/otro.py") is None


def test_module_name_for_src_path_ignora_dunder_init_y_main() -> None:
    assert module_name_for_src_path("src/duna_buzon/__init__.py") is None
    assert module_name_for_src_path("src/duna_buzon/__main__.py") is None


def test_glob_match_tests_encuentra_por_nombre() -> None:
    candidatos = ["tests/test_auth.py", "tests/test_cursor.py", "tests/conftest.py"]
    assert glob_match_tests("auth", candidatos) == ["tests/test_auth.py"]


def test_glob_match_tests_encuentra_variantes_con_sufijo() -> None:
    candidatos = ["tests/test_reglas.py", "tests/test_reglas_extra.py", "tests/test_otro.py"]
    assert set(glob_match_tests("reglas", candidatos)) == {
        "tests/test_reglas.py",
        "tests/test_reglas_extra.py",
    }


def test_extract_imported_duna_modules_import_directo() -> None:
    fuente = "import duna_buzon.auth\n"
    assert extract_imported_duna_modules(fuente) == {"auth"}


def test_extract_imported_duna_modules_from_paquete() -> None:
    fuente = "from duna_buzon import auth, config\n"
    assert extract_imported_duna_modules(fuente) == {"auth", "config"}


def test_extract_imported_duna_modules_from_submodulo() -> None:
    fuente = "from duna_buzon.finanzas import enviar_entrada\n"
    assert extract_imported_duna_modules(fuente) == {"finanzas"}


def test_extract_imported_duna_modules_ignora_lo_no_relacionado() -> None:
    fuente = "import os\nfrom pathlib import Path\n"
    assert extract_imported_duna_modules(fuente) == set()


def test_extract_imported_duna_modules_fuente_invalida_no_revienta() -> None:
    assert extract_imported_duna_modules("def (((") == set()


def test_select_related_tests_un_modulo_cambiado_selecciona_su_test() -> None:
    cambiados = ["src/duna_buzon/auth.py"]
    fuentes = {
        "tests/test_auth.py": "import duna_buzon.auth\n",
        "tests/test_cursor.py": "import duna_buzon.cursor\n",
    }
    seleccion = select_related_tests(cambiados, fuentes)
    assert seleccion.selected == {"tests/test_auth.py"}
    assert seleccion.unrelated == []


def test_select_related_tests_modulo_no_relacionado_no_selecciona_test_ajeno() -> None:
    cambiados = ["src/duna_buzon/auth.py"]
    fuentes = {
        "tests/test_cursor.py": "import duna_buzon.cursor\n",
    }
    seleccion = select_related_tests(cambiados, fuentes)
    assert "tests/test_cursor.py" not in seleccion.selected


def test_select_related_tests_nombra_el_archivo_sin_test_relacionado() -> None:
    cambiados = ["src/duna_buzon/historial.py"]
    fuentes = {"tests/test_cursor.py": "import duna_buzon.cursor\n"}
    seleccion = select_related_tests(cambiados, fuentes)
    assert seleccion.selected == set()
    assert seleccion.unrelated == ["src/duna_buzon/historial.py"]


def test_select_related_tests_selecciona_via_import_aunque_el_nombre_no_coincida() -> None:
    cambiados = ["src/duna_buzon/texto.py"]
    fuentes = {
        "tests/test_gmail.py": "from duna_buzon import texto\n",
        "tests/test_cursor.py": "import duna_buzon.cursor\n",
    }
    seleccion = select_related_tests(cambiados, fuentes)
    assert seleccion.selected == {"tests/test_gmail.py"}
    assert seleccion.unrelated == []


def test_select_related_tests_incluye_el_propio_test_cambiado() -> None:
    cambiados = ["tests/test_nuevo.py"]
    fuentes = {"tests/test_nuevo.py": "import os\n"}
    seleccion = select_related_tests(cambiados, fuentes)
    assert seleccion.selected == {"tests/test_nuevo.py"}


def test_select_related_tests_combina_varios_cambios() -> None:
    cambiados = ["src/duna_buzon/auth.py", "src/duna_buzon/cursor.py", "README.md"]
    fuentes = {
        "tests/test_auth.py": "import duna_buzon.auth\n",
        "tests/test_cursor.py": "import duna_buzon.cursor\n",
        "tests/test_otro.py": "import os\n",
    }
    seleccion = select_related_tests(cambiados, fuentes)
    assert seleccion.selected == {"tests/test_auth.py", "tests/test_cursor.py"}
    assert seleccion.unrelated == []


def test_selection_es_un_dataclass_con_defaults_vacios() -> None:
    vacio = Selection()
    assert vacio.selected == set()
    assert vacio.unrelated == []
