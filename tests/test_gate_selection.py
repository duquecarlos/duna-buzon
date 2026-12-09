"""Unit tests for scripts/gate.py's selection logic (GATE-CHANGED-ONLY-BUZON-1,
widened to a transitive import graph by GATE-RELATED-TRANSITIVO-BUZON-1).

GATE-CHANGED-ONLY-BUZON-1-F1 recorded the gap this file now covers: the old
scan only looked at a test file's OWN import statements (one hop), so a test
that reached a changed module only through a local helper, a conftest
fixture, or a src module that itself imports the changed module was not
selected. `build_import_graph` resolves imports transitively, statically
(`ast`, never importing the code), over the repository's own packages
(src/ and tests/); `dependents_of` walks it, cycle-safe, to answer "every
node that depends on this one"."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from gate import (  # noqa: E402
    REPO_ROOT,
    Selection,
    build_import_graph,
    dependents_of,
    glob_match_tests,
    module_name_for_src_path,
    select_related_tests,
)


def _write_tree(tmp_path: Path, files: dict[str, str]) -> Path:
    """A minimal fixture repo: writes `files` (repo-relative path -> source)
    under tmp_path, creating parent directories as needed."""
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return tmp_path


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


# --- build_import_graph: direct edges --------------------------------------


def test_build_import_graph_detecta_import_directo(tmp_path: Path) -> None:
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/auth.py": "",
            "tests/__init__.py": "",
            "tests/test_auth.py": "from duna_buzon import auth\n",
        },
    )
    graph = build_import_graph(repo)
    assert graph.edges["tests/test_auth.py"] == frozenset({"src/duna_buzon/auth.py"})
    assert dependents_of(graph, "src/duna_buzon/auth.py") == {"tests/test_auth.py"}


def test_build_import_graph_import_submodulo_con_punto(tmp_path: Path) -> None:
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/config.py": "",
            "tests/__init__.py": "",
            "tests/test_config.py": "import duna_buzon.config\n",
        },
    )
    graph = build_import_graph(repo)
    assert "src/duna_buzon/config.py" in graph.edges["tests/test_config.py"]


# --- RED FIRST scenarios from GATE-RELATED-TRANSITIVO-BUZON-1 ---------------


def test_cadena_via_helper_local_selecciona_el_test(tmp_path: Path) -> None:
    """test_a imports a local helper, the helper imports module_c; changing
    module_c must select test_a even though test_a never names module_c."""
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/module_c.py": "",
            "tests/__init__.py": "",
            "tests/_helpers.py": "from duna_buzon import module_c\n",
            "tests/test_a.py": "from . import _helpers\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(["src/duna_buzon/module_c.py"], graph)
    assert seleccion.selected == {"tests/test_a.py"}
    assert seleccion.unrelated == []


def test_cadena_via_modulo_src_que_importa_otro_selecciona_el_test(tmp_path: Path) -> None:
    """test_t imports module_a (src); module_a imports module_b (src); a
    change to module_b must select test_t -- the "src module that imports
    it" case from GATE-CHANGED-ONLY-BUZON-1-F1."""
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/module_a.py": "from duna_buzon import module_b\n",
            "src/duna_buzon/module_b.py": "",
            "tests/__init__.py": "",
            "tests/test_t.py": "from duna_buzon import module_a\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(["src/duna_buzon/module_b.py"], graph)
    assert seleccion.selected == {"tests/test_t.py"}


def test_conftest_que_importa_el_modulo_selecciona_todo_su_directorio(tmp_path: Path) -> None:
    """A conftest.py importing the changed module selects every test under
    its own directory, even one that imports neither the module nor
    conftest by name -- pytest applies every ancestor conftest implicitly."""
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/module_c.py": "",
            "tests/__init__.py": "",
            "tests/conftest.py": "from duna_buzon import module_c\n",
            "tests/test_x.py": "import os\n",
            "tests/test_y.py": "import os\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(["src/duna_buzon/module_c.py"], graph)
    assert seleccion.selected == {"tests/test_x.py", "tests/test_y.py"}


def test_un_ciclo_de_imports_termina(tmp_path: Path) -> None:
    """module_a -> module_b -> module_c -> module_a: the walk must not loop
    forever, and must still find the test that depends on the cycle."""
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/module_a.py": "from duna_buzon import module_b\n",
            "src/duna_buzon/module_b.py": "from duna_buzon import module_c\n",
            "src/duna_buzon/module_c.py": "from duna_buzon import module_a\n",
            "tests/__init__.py": "",
            "tests/test_a.py": "from duna_buzon import module_a\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(["src/duna_buzon/module_c.py"], graph)
    assert seleccion.selected == {"tests/test_a.py"}


def test_un_test_cambiado_siempre_se_selecciona(tmp_path: Path) -> None:
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "tests/__init__.py": "",
            "tests/test_nuevo.py": "import os\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(["tests/test_nuevo.py"], graph)
    assert seleccion.selected == {"tests/test_nuevo.py"}


def test_un_test_cambiado_arrastra_a_quien_lo_importa(tmp_path: Path) -> None:
    """A changed test file that other tests import for shared helpers (as
    test_dedupe_cuenta_y_local.py does with test_cliente_imap.py in this
    repository) selects those dependent tests too."""
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "tests/__init__.py": "",
            "tests/test_b.py": "def ayudante():\n    return 1\n",
            "tests/test_c.py": "from .test_b import ayudante\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(["tests/test_b.py"], graph)
    assert seleccion.selected == {"tests/test_b.py", "tests/test_c.py"}


def test_un_cambio_que_no_llega_a_ningun_test_se_nombra(tmp_path: Path) -> None:
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/huerfano.py": "",
            "tests/__init__.py": "",
            "tests/test_otro.py": "import os\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(["src/duna_buzon/huerfano.py"], graph)
    assert seleccion.selected == set()
    assert seleccion.unrelated == ["src/duna_buzon/huerfano.py"]


def test_select_related_tests_selecciona_via_import_aunque_el_nombre_no_coincida(
    tmp_path: Path,
) -> None:
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/texto.py": "",
            "src/duna_buzon/cursor.py": "",
            "tests/__init__.py": "",
            "tests/test_gmail.py": "from duna_buzon import texto\n",
            "tests/test_cursor.py": "import duna_buzon.cursor\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(["src/duna_buzon/texto.py"], graph)
    assert seleccion.selected == {"tests/test_gmail.py"}
    assert seleccion.unrelated == []


def test_select_related_tests_combina_varios_cambios(tmp_path: Path) -> None:
    repo = _write_tree(
        tmp_path,
        {
            "src/duna_buzon/__init__.py": "",
            "src/duna_buzon/auth.py": "",
            "src/duna_buzon/cursor.py": "",
            "README.md": "# not python\n",
            "tests/__init__.py": "",
            "tests/test_auth.py": "from duna_buzon import auth\n",
            "tests/test_cursor.py": "from duna_buzon import cursor\n",
            "tests/test_otro.py": "import os\n",
        },
    )
    graph = build_import_graph(repo)
    seleccion = select_related_tests(
        ["src/duna_buzon/auth.py", "src/duna_buzon/cursor.py", "README.md"], graph
    )
    assert seleccion.selected == {"tests/test_auth.py", "tests/test_cursor.py"}
    assert seleccion.unrelated == []


def test_selection_es_un_dataclass_con_defaults_vacios() -> None:
    vacio = Selection()
    assert vacio.selected == set()
    assert vacio.unrelated == []


# --- the real, live gap this slice closes -----------------------------------


def test_grafo_real_detecta_dependiente_transitivo_via_helper_de_otro_test() -> None:
    """Measured before this slice (scripts/gate.py:56-77, the old one-hop
    `extract_imported_duna_modules`): `tests/test_dedupe_cuenta_y_local.py`
    reaches `cliente_imap.py` ONLY through `tests/test_cliente_imap.py`'s
    helper classes (`from .test_cliente_imap import _MensajeFalso, ...`,
    never `duna_buzon.cliente_imap` itself), so a change to `cliente_imap.py`
    selected `tests/test_cliente_imap.py` but not its dependent. On the real
    repository's own graph, it now does."""
    graph = build_import_graph(REPO_ROOT)
    seleccion = select_related_tests(["src/duna_buzon/cliente_imap.py"], graph)
    assert "tests/test_cliente_imap.py" in seleccion.selected
    assert "tests/test_dedupe_cuenta_y_local.py" in seleccion.selected


def test_grafo_real_detecta_dependiente_transitivo_via_modulos_src_encadenados() -> None:
    """Measured on the real repository: `tests/test_finanzas.py` imports
    only `duna_buzon.cuenta`, `.config`, `.finanzas`, `.temporizadores`
    directly, never `cliente_imap`, `proveedor`, `sincronizar` or
    `registro` -- yet `cuenta.py` imports `registro.py`, which imports
    `sincronizar.py`, which imports `proveedor.py`, which imports
    `cliente_imap.py`. A four-hop src-to-src chain the old one-hop scan
    could never see."""
    graph = build_import_graph(REPO_ROOT)
    dependientes = dependents_of(graph, "src/duna_buzon/cliente_imap.py")
    assert "src/duna_buzon/cuenta.py" in dependientes

    seleccion = select_related_tests(["src/duna_buzon/cliente_imap.py"], graph)
    assert "tests/test_finanzas.py" in seleccion.selected
