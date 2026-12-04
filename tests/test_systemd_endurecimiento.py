"""BUZON-SYSTEMD-ENDURECIMIENTO-1 -- `deploy/systemd/duna-buzon.service` is
checked as TEXT, the same way `tests/test_host_deploy_entry_script.py` checks
the wrapper script: no real systemd, no root, no live unit. What this file
proves is the one property the slice's own spec demanded: `ReadWritePaths=`
names EXACTLY the one directory every write this connector makes actually
lands under ($BUZON_DATOS, `/srv/duna/data/buzon` by default) -- every path
this codebase's own writers use (censused by file:line in this slice's own
DECISIONS.md entry) falls under it, and nothing wider (the code directory,
the env-file directory, or the whole host) is granted write access too.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
UNIT = REPO_ROOT / "deploy" / "systemd" / "duna-buzon.service"
WRAPPER = REPO_ROOT / "deploy" / "host" / "duna-deploy-buzon"

# Every path this codebase's own code ever writes to or creates, relative to
# $BUZON_DATOS -- censused by file:line in this slice's own ledger entry
# (DECISIONS.md). "" is the data root itself (cripto.asegurar_directorio_
# datos chmods it; cli.py writes cuenta_estado.json directly under it).
_RUTAS_ESCRITAS_RELATIVAS = (
    "",
    "cursor.json",
    "cursor_proveedor.json",
    "cuenta_estado.json",
    "reglas.json",  # legacy top-level file, moved (not rewritten) by the one-time migration
    "fuentes/hotmail-carlos/fuente.json",
    "fuentes/hotmail-carlos/credencial.bin",
    "fuentes/hotmail-carlos/estado.json",
    "fuentes/hotmail-carlos/historial.jsonl",
    "fuentes/hotmail-carlos/ultimo_exito.json",
    "fuentes/hotmail-carlos/total_diario.json",
    "fuentes/hotmail-carlos/alerta.json",
    "fuentes/hotmail-carlos/visto.json",
    "fuentes/hotmail-carlos/primera_pasada.json",
    "fuentes/hotmail-carlos/carpetas_actual.json",
    "fuentes/hotmail-carlos/carpetas_base.json",
)

# Paths this connector must NEVER need write access to, so a hardening
# mistake that widens `ReadWritePaths=` to cover them is caught here rather
# than on the host. The code directory is read, never written (`uv sync`
# runs as the repo's owner, before systemd ever starts this unit); the env
# directory holds secrets this process only ever receives already expanded
# into its own environment, via `EnvironmentFile=`, never reopens by path.
_RUTAS_QUE_NUNCA_DEBEN_SER_ESCRIBIBLES = (
    "/srv/duna/repos/duna-buzon",
    "/srv/duna/env",
    "/srv",
    "/",
)


def _contenido_unidad() -> str:
    return UNIT.read_text(encoding="utf-8")


def _seccion_service(contenido: str) -> str:
    inicio = contenido.index("[Service]")
    resto = contenido[inicio:]
    fin_coincidencia = re.search(r"\n\[", resto[1:])
    return resto if fin_coincidencia is None else resto[: fin_coincidencia.start() + 1]


def _valores_de_directiva(seccion: str, directiva: str) -> list[str]:
    """Every value ever assigned to `directiva` in this section, in order --
    systemd directives below are never repeated in this unit, but
    `ReadWritePaths=`/`RestrictAddressFamilies=` themselves may legally list
    several space-separated values on one line, so this splits on whitespace
    within a line too."""
    valores: list[str] = []
    patron = re.compile(rf"^{re.escape(directiva)}=(.*)$", re.MULTILINE)
    for coincidencia in patron.finditer(seccion):
        valores.extend(coincidencia.group(1).split())
    return valores


def _linea_unica(seccion: str, directiva: str) -> str:
    """The one line's own value for `directiva`, whitespace and all --
    unlike `_valores_de_directiva`, never split: `ExecStart=`'s own argv
    legitimately contains spaces."""
    patron = re.compile(rf"^{re.escape(directiva)}=(.*)$", re.MULTILINE)
    coincidencias = patron.findall(seccion)
    assert len(coincidencias) == 1, f"{directiva}= must appear exactly once, found {coincidencias!r}"
    return coincidencias[0]


def _directiva_unica(seccion: str, directiva: str) -> str:
    valores = _valores_de_directiva(seccion, directiva)
    assert len(valores) == 1, f"{directiva}= must appear exactly once, found {valores!r}"
    return valores[0]


def _datos_dir_del_wrapper() -> str:
    contenido = WRAPPER.read_text(encoding="utf-8")
    coincidencia = re.search(r'^DATOS_DIR="([^"]+)"', contenido, re.MULTILINE)
    assert coincidencia is not None, "duna-deploy-buzon must define DATOS_DIR"
    return coincidencia.group(1)


def test_el_archivo_de_unidad_existe() -> None:
    assert UNIT.is_file()


def test_read_write_paths_coincide_con_el_datos_dir_del_wrapper() -> None:
    """The unit's own `$BUZON_DATOS` and the wrapper's own `$DATOS_DIR`
    (`duna-deploy-buzon`'s own health check, and every operator verb that
    reports on or repairs this directory) must be the exact same path --
    never two independently-maintained literals that could drift apart."""
    seccion = _seccion_service(_contenido_unidad())
    valores = _valores_de_directiva(seccion, "ReadWritePaths")
    assert valores == [_datos_dir_del_wrapper()]


def test_read_write_paths_cubre_exactamente_el_conjunto_de_escritura() -> None:
    seccion = _seccion_service(_contenido_unidad())
    concedidos = _valores_de_directiva(seccion, "ReadWritePaths")
    assert concedidos, "ReadWritePaths= must be set"

    raiz_datos = _datos_dir_del_wrapper()

    for relativa in _RUTAS_ESCRITAS_RELATIVAS:
        ruta = f"{raiz_datos}/{relativa}".rstrip("/") if relativa else raiz_datos
        cubierta = any(
            ruta == concedido or ruta.startswith(concedido.rstrip("/") + "/")
            for concedido in concedidos
        )
        assert cubierta, f"{ruta!r} (a path this connector writes) is not under ReadWritePaths={concedidos!r}"


def test_read_write_paths_no_concede_nada_fuera_del_conjunto_de_escritura() -> None:
    seccion = _seccion_service(_contenido_unidad())
    concedidos = _valores_de_directiva(seccion, "ReadWritePaths")
    raiz_datos = _datos_dir_del_wrapper()

    assert concedidos == [raiz_datos], (
        f"ReadWritePaths={concedidos!r} grants something other than exactly the data "
        f"directory {raiz_datos!r}"
    )
    for prohibida in _RUTAS_QUE_NUNCA_DEBEN_SER_ESCRIBIBLES:
        assert prohibida not in concedidos, f"{prohibida!r} must never be writable by this unit"


def test_protect_system_es_strict() -> None:
    seccion = _seccion_service(_contenido_unidad())
    assert _directiva_unica(seccion, "ProtectSystem") == "strict"


def test_no_new_privileges_esta_activo() -> None:
    seccion = _seccion_service(_contenido_unidad())
    assert _directiva_unica(seccion, "NoNewPrivileges") == "yes"


def test_private_tmp_esta_activo() -> None:
    seccion = _seccion_service(_contenido_unidad())
    assert _directiva_unica(seccion, "PrivateTmp") == "yes"


def test_protect_home_es_el_deny_total() -> None:
    """The app and its venv live under `/srv/duna/repos`, never `/home` or
    `/root` -- the stronger, full-deny form is safe here, never
    `ProtectHome=read-only` (which would still need to EXPOSE a path this
    connector never reads from in the first place)."""
    seccion = _seccion_service(_contenido_unidad())
    assert _directiva_unica(seccion, "ProtectHome") == "yes"


def test_directivas_de_kernel_y_cgroups_estan_activas() -> None:
    seccion = _seccion_service(_contenido_unidad())
    assert _directiva_unica(seccion, "ProtectKernelTunables") == "yes"
    assert _directiva_unica(seccion, "ProtectKernelModules") == "yes"
    assert _directiva_unica(seccion, "ProtectControlGroups") == "yes"


def test_restrict_suidsgid_y_lock_personality_estan_activos() -> None:
    seccion = _seccion_service(_contenido_unidad())
    assert _directiva_unica(seccion, "RestrictSUIDSGID") == "yes"
    assert _directiva_unica(seccion, "LockPersonality") == "yes"


def test_restrict_address_families_cubre_inet_y_unix_solamente() -> None:
    seccion = _seccion_service(_contenido_unidad())
    valores = _valores_de_directiva(seccion, "RestrictAddressFamilies")
    assert valores == ["AF_INET", "AF_INET6", "AF_UNIX"]


def test_umask_es_0077() -> None:
    seccion = _seccion_service(_contenido_unidad())
    assert _directiva_unica(seccion, "UMask") == "0077"


def test_user_sigue_siendo_duna_nunca_root() -> None:
    seccion = _seccion_service(_contenido_unidad())
    assert _directiva_unica(seccion, "User") == "duna"


def test_timeout_start_sec_permite_una_pasada_de_recuperacion() -> None:
    """BUZON-TIMER-TIMEOUTSTARTSEC-1 -- closed by BUZON-PASE-LARGO-
    RECUPERACION-1: the unit must name an EXPLICIT `TimeoutStartSec=`
    (never rely on systemd's own unrelated default), generously wider than
    the 10-minute timer interval (`deploy/systemd/duna-buzon.timer`'s own
    `OnCalendar=*:0/10`), so a backlog pass is not killed mid-recovery."""
    seccion = _seccion_service(_contenido_unidad())
    valor = int(_directiva_unica(seccion, "TimeoutStartSec"))
    assert valor >= 3600, f"TimeoutStartSec={valor} is too short to recover a genuine backlog"


def test_no_restart_sigue_ausente_junto_al_nuevo_timeout() -> None:
    """The unit's own non-overlap guarantee (README.md's "Two passes
    overlapping" census) depends on there being no `Restart=` directive --
    `TimeoutStartSec=` must never be paired with one."""
    seccion = _seccion_service(_contenido_unidad())
    assert not any(linea.strip().startswith("Restart=") for linea in seccion.splitlines())


def test_exec_start_y_environment_file_no_cambiaron() -> None:
    """This slice hardens the sandbox; it must not touch what the unit
    actually runs or which env files it loads."""
    seccion = _seccion_service(_contenido_unidad())
    assert _linea_unica(seccion, "ExecStart") == (
        "/srv/duna/repos/duna-buzon/.venv/bin/python -m duna_buzon sincronizar"
    )
    assert _valores_de_directiva(seccion, "EnvironmentFile") == [
        "/srv/duna/env/buzon.env",
        "/srv/duna/env/buzon-conector.env",
    ]
