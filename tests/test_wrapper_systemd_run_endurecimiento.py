"""BUZON-SYSTEMD-RUN-ENDURECIMIENTO-1 -- `deploy/host/duna-deploy-buzon`'s own
six `systemd-run` call sites (the real `estado`/`alertas`/`carpetas`/
`carpetas-graph`/`fijar-carpetas`/`rebobinar-cursor` invocations, plus
`_desc_estado_health`'s matching --dry-run descriptor) now carry the same
sandbox `duna-buzon.service` carries in its own [Service] section
(BUZON-SYSTEMD-ENDURECIMIENTO-1), via one shared array,
`PROPIEDADES_SANDBOX_COMUNES`, defined once. This suite checks the wrapper as
TEXT, the same way `tests/test_host_deploy_entry_script.py` and
`tests/test_systemd_endurecimiento.py` already do: no real systemd, no root,
no live unit -- and proves the one property this slice's own spec demanded:
the shared array's values are EXACTLY the unit file's own values for the
same directive names, so the two can never drift apart, and every one of
the six call sites actually uses that shared array (never a hand-copied
--property= list of its own).
"""

from __future__ import annotations

import re

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRY_SCRIPT = REPO_ROOT / "deploy" / "host" / "duna-deploy-buzon"
UNIT = REPO_ROOT / "deploy" / "systemd" / "duna-buzon.service"

# The directives this slice's own spec named for the shared array (never
# ReadWritePaths/ReadOnlyPaths, which legitimately differs per call site, and
# never RestrictAddressFamilies/UMask, which the spec did not name).
_DIRECTIVAS_COMPARTIDAS = (
    "NoNewPrivileges",
    "PrivateTmp",
    "ProtectSystem",
    "ProtectHome",
    "ProtectKernelTunables",
    "ProtectKernelModules",
    "ProtectControlGroups",
    "RestrictSUIDSGID",
    "LockPersonality",
)


def _contenido_wrapper() -> str:
    return ENTRY_SCRIPT.read_text(encoding="utf-8")


def _contenido_unidad() -> str:
    return UNIT.read_text(encoding="utf-8")


def _seccion_service_unidad(contenido: str) -> str:
    inicio = contenido.index("[Service]")
    resto = contenido[inicio:]
    fin_coincidencia = re.search(r"\n\[", resto[1:])
    return resto if fin_coincidencia is None else resto[: fin_coincidencia.start() + 1]


def _valor_directiva_unica_unidad(seccion: str, directiva: str) -> str:
    patron = re.compile(rf"^{re.escape(directiva)}=(.*)$", re.MULTILINE)
    coincidencias = patron.findall(seccion)
    assert len(coincidencias) == 1, f"{directiva}= must appear exactly once in the unit, found {coincidencias!r}"
    return coincidencias[0]


def _bloque_array_compartido(contenido: str) -> str:
    inicio = contenido.index("PROPIEDADES_SANDBOX_COMUNES=(")
    fin = contenido.index(")", inicio)
    return contenido[inicio : fin + 1]


def _valores_del_array_compartido(contenido: str) -> list[str]:
    """Every `--property=CLAVE=VALOR` string literal inside the shared
    array, as (clave, valor) pairs -- order does not matter to systemd-run,
    so this returns a dict-like list of tuples rather than asserting order."""
    bloque = _bloque_array_compartido(contenido)
    return re.findall(r'"--property=([^="]+)=([^"]+)"', bloque)


def test_el_array_compartido_existe_una_sola_vez() -> None:
    contenido = _contenido_wrapper()
    assert contenido.count("PROPIEDADES_SANDBOX_COMUNES=(") == 1


def test_el_array_compartido_cubre_exactamente_las_directivas_nombradas_por_el_spec() -> None:
    pares = _valores_del_array_compartido(_contenido_wrapper())
    claves = [clave for clave, _ in pares]
    assert sorted(claves) == sorted(_DIRECTIVAS_COMPARTIDAS)
    # Never ReadWritePaths/ReadOnlyPaths inside the SHARED array -- that
    # directive is added at each call site instead, since it legitimately
    # differs per command.
    assert "ReadWritePaths" not in claves
    assert "ReadOnlyPaths" not in claves


def test_el_array_compartido_nunca_se_desvia_del_archivo_de_unidad() -> None:
    """The one property this slice's own spec demanded: the shared array's
    values are EXACTLY the unit file's own values for the same directive
    names -- so a future edit to one, alone, cannot drift from the other
    without this test catching it."""
    seccion_unidad = _seccion_service_unidad(_contenido_unidad())
    pares_wrapper = dict(_valores_del_array_compartido(_contenido_wrapper()))

    assert sorted(pares_wrapper.keys()) == sorted(_DIRECTIVAS_COMPARTIDAS)

    for directiva in _DIRECTIVAS_COMPARTIDAS:
        valor_unidad = _valor_directiva_unica_unidad(seccion_unidad, directiva)
        assert pares_wrapper[directiva] == valor_unidad, (
            f"{directiva}= is {pares_wrapper[directiva]!r} in the wrapper's shared array but "
            f"{valor_unidad!r} in {UNIT} -- the two have drifted apart"
        )


# Every real systemd-run call site (function, whether it writes under
# $DATOS_DIR, and the delimiter marking the end of its own body to slice
# against) -- the six BUZON-SYSTEMD-RUN-ENDURECIMIENTO-1 named in its own
# spec: estado (via _chequear_salud), alertas, carpetas/carpetas-graph (one
# shared call site), fijar-carpetas and rebobinar-cursor are the five REAL
# invocations; _desc_estado_health is the matching --dry-run descriptor
# `status`/`deploy --dry-run` print for the same estado health check.
_SITIOS_DE_LLAMADA_REALES = (
    ("_chequear_salud() {", "cmd_status() {", False),
    ("cmd_alertas() {", "cmd_carpetas() {", False),
    ("cmd_carpetas() {", "cmd_fijar_carpetas() {", False),
    ("cmd_fijar_carpetas() {", "cmd_registros() {", True),
    ("cmd_rebobinar_cursor() {", "cmd_entrar", True),
)


def _bloque_funcion(contenido: str, inicio_marca: str, fin_marca: str) -> str:
    inicio = contenido.index(inicio_marca)
    fin = contenido.index(fin_marca, inicio)
    return contenido[inicio:fin]


def test_cada_sitio_real_de_systemd_run_usa_el_array_compartido() -> None:
    contenido = _contenido_wrapper()
    for inicio_marca, fin_marca, _escribe in _SITIOS_DE_LLAMADA_REALES:
        bloque = _bloque_funcion(contenido, inicio_marca, fin_marca)
        assert "systemd-run" in bloque, f"{inicio_marca} has no systemd-run call"
        assert '"${PROPIEDADES_SANDBOX_COMUNES[@]}"' in bloque, (
            f"{inicio_marca}'s real systemd-run call does not carry the shared sandbox array"
        )


def test_cada_sitio_real_concede_exactamente_read_write_o_read_only_segun_corresponda() -> None:
    contenido = _contenido_wrapper()
    for inicio_marca, _fin_marca, escribe in _SITIOS_DE_LLAMADA_REALES:
        bloque = _bloque_funcion(contenido, inicio_marca, _fin_marca)
        if escribe:
            assert '--property="ReadWritePaths=$DATOS_DIR"' in bloque, (
                f"{inicio_marca} writes under $DATOS_DIR and must carry ReadWritePaths=$DATOS_DIR"
            )
            assert '--property="ReadOnlyPaths=$DATOS_DIR"' not in bloque
        else:
            assert '--property="ReadOnlyPaths=$DATOS_DIR"' in bloque, (
                f"{inicio_marca} is read-only and must carry ReadOnlyPaths=$DATOS_DIR"
            )
            assert '--property="ReadWritePaths=$DATOS_DIR"' not in bloque


def test_la_propiedad_de_rutas_nunca_concede_algo_distinto_de_datos_dir() -> None:
    contenido = _contenido_wrapper()
    for inicio_marca, fin_marca, _escribe in _SITIOS_DE_LLAMADA_REALES:
        bloque = _bloque_funcion(contenido, inicio_marca, fin_marca)
        for coincidencia in re.finditer(r'--property="Read(?:Write|Only)Paths=([^"]+)"', bloque):
            assert coincidencia.group(1) == "$DATOS_DIR"


def test_desc_estado_health_describe_el_mismo_sandbox_que_chequear_salud() -> None:
    """The --dry-run descriptor `status`/`deploy --dry-run` print for the
    estado health check must describe the SAME sandbox the real
    `_chequear_salud` call now carries -- never a stale preview of what
    used to run."""
    contenido = _contenido_wrapper()
    bloque_desc = _bloque_funcion(contenido, "_desc_estado_health() {", "_desc_revertir_despliegue() {")
    assert "${PROPIEDADES_SANDBOX_COMUNES[*]}" in bloque_desc
    assert "--property=ReadOnlyPaths=%s" in bloque_desc
    assert '"$DATOS_DIR"' in bloque_desc


def test_el_eco_de_dry_run_de_fijar_carpetas_describe_el_mismo_sandbox_que_el_real() -> None:
    """`fijar-carpetas --dry-run`'s own echo of the command it would run
    must also show the shared sandbox and ReadWritePaths=$DATOS_DIR -- never
    a preview that quietly omits what the real call now carries."""
    contenido = _contenido_wrapper()
    bloque = _bloque_funcion(contenido, "cmd_fijar_carpetas() {", "cmd_registros() {")
    indice_dry_run = bloque.index('if [[ "$dry_run" == "1" ]]')
    indice_return = bloque.index("return 0", indice_dry_run)
    bloque_eco = bloque[indice_dry_run : indice_return]
    assert "${PROPIEDADES_SANDBOX_COMUNES[*]}" in bloque_eco
    assert "--property=ReadWritePaths=$DATOS_DIR" in bloque_eco


def test_ninguna_linea_de_systemd_run_real_usa_pty() -> None:
    # Regression guard: adding --property= flags must never introduce --pty
    # on any of the real systemd-run invocations (BUZON-WRAPPER-AYUDA-
    # SEGURA-1 / test_status_y_deploy_nunca_usan_pty's own invariant),
    # checked line-by-line so an explanatory comment mentioning "--pty"
    # elsewhere in the file (e.g. cmd_entrar's own docstring) is never
    # mistaken for an actual flag.
    for linea in _contenido_wrapper().splitlines():
        if linea.strip().startswith("#"):
            continue
        if "systemd-run" in linea or "--property=" in linea:
            assert "--pty" not in linea, f"found --pty on a systemd-run line: {linea!r}"
