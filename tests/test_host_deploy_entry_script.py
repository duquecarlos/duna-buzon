"""BUZON-CONECTOR-1: `deploy/host/duna-deploy-buzon` is the root-owned entry
script Carlos installs once at `/usr/local/sbin/duna-deploy-buzon`, called
through a matching no-password sudoers fragment. This suite never runs it
with root privileges, installs it anywhere, or touches a real service --
it checks its TEXT and its DECISION logic directly, the same way
duna-cuenta-api's own `tests/test_host_deploy_entry_script.py` does.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess

import pytest

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRY_SCRIPT = REPO_ROOT / "deploy" / "host" / "duna-deploy-buzon"
SUDOERS_FRAGMENT = REPO_ROOT / "deploy" / "host" / "duna-deploy-buzon.sudoers"
HOST_README = REPO_ROOT / "deploy" / "host" / "README.md"

_BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(_BASH is None, reason="bash is not on PATH on this machine")


def _contenido() -> str:
    return ENTRY_SCRIPT.read_text(encoding="utf-8")


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_BASH, str(ENTRY_SCRIPT), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def _source_and_call(funcion: str, *args: str) -> subprocess.CompletedProcess[str]:
    # Sources the script (defines every function, including autoactualizar's
    # own helpers; __main never runs, since BASH_SOURCE[0] != $0 under -c)
    # and calls one PURE, read-only helper directly, with no root required --
    # the same technique duna-cuenta-api's own test file uses for the parts
    # of its entry script that need no privilege to exercise for real.
    comando = "source {script}; if {funcion} {args}; then echo __TRUE__; else echo __FALSE__; fi".format(
        script=shlex.quote(str(ENTRY_SCRIPT)),
        funcion=funcion,
        args=" ".join(shlex.quote(a) for a in args),
    )
    return subprocess.run([_BASH, "-c", comando], check=False, capture_output=True, text=True)


def test_el_script_existe_y_usa_solo_lf() -> None:
    assert ENTRY_SCRIPT.is_file()
    assert b"\r" not in ENTRY_SCRIPT.read_bytes()


def test_bash_analiza_el_script_sin_error() -> None:
    resultado = subprocess.run(
        [_BASH, "-n", str(ENTRY_SCRIPT)], check=False, capture_output=True, text=True
    )
    assert resultado.returncode == 0, resultado.stderr


def test_set_eeuo_pipefail_esta_activo() -> None:
    assert "set -Eeuo pipefail" in _contenido()


def test_solo_los_subcomandos_fijos_son_aceptados() -> None:
    contenido = _contenido()
    assert "status)" in contenido
    assert "deploy)" in contenido
    assert "entrar)" in contenido
    assert "--dry-run" in contenido
    assert re.search(r"\*\)\s*\n\s*usage\s*\n", contenido)


def test_subcomando_desconocido_se_rechaza_con_uso() -> None:
    resultado = _run("frobnicate")
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_sin_argumentos_se_rechaza_con_uso() -> None:
    resultado = _run()
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_argumento_extra_tipo_ruta_se_rechaza() -> None:
    resultado = _run("status", "/etc/passwd")
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()

    resultado = _run("entrar", "algo-mas", "otro-extra")
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()

    resultado = _run("deploy", "--owner-env-file", "/tmp/evil.env")
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_la_forma_de_los_argumentos_se_verifica_antes_del_rechazo_por_euid() -> None:
    contenido = _contenido()
    assert contenido.index("parse_args() {") < contenido.index("require_root() {")

    bloque_main = contenido[contenido.index("__main() {") :]
    assert bloque_main.index('parse_args "$@"') < bloque_main.index("require_root\n")


def test_rechazo_por_euid() -> None:
    # This test process is not root.
    resultado = _run("status")
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "euid" in resultado.stderr.lower() or "0" in resultado.stderr


@pytest.mark.parametrize("subcomando", ["status", "deploy", "entrar", "rollback-script"])
def test_rechazo_por_euid_cubre_cada_subcomando(subcomando: str) -> None:
    resultado = _run(subcomando)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()


def test_las_rutas_fijas_nunca_vienen_de_argv() -> None:
    contenido = _contenido()
    assert 'REPO="/srv/duna/repos/duna-buzon"' in contenido
    assert 'DATOS_DIR="/srv/duna/data/buzon"' in contenido
    assert 'ENV_CLIENTE="/srv/duna/env/buzon.env"' in contenido
    assert 'ENV_TOKEN="/srv/duna/env/buzon-conector.env"' in contenido
    assert not re.search(r'REPO="?\$[12@]', contenido)
    assert not re.search(r'DATOS_DIR="?\$[12@]', contenido)


def test_deploy_dry_run_no_ejecuta_nada_real() -> None:
    resultado = _run("deploy", "--dry-run")
    # Still refused: this test runs as non-root, and --dry-run does not
    # bypass the EUID check -- it only changes what `deploy` itself does
    # once past it, proven by text inspection below.
    assert resultado.returncode == 1

    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    indice_dry_run = bloque_cmd_deploy.index('if [[ "$dry_run" == "1" ]]')
    indice_fin_dry_run = bloque_cmd_deploy.index("return 0", indice_dry_run)
    bloque_dry_run = bloque_cmd_deploy[indice_dry_run : indice_fin_dry_run + len("return 0")]

    # Every line inside the --dry-run branch only PRINTS a description --
    # the real commands below appear only as text inside an echo, never as
    # a bare statement that would actually run.
    for numero, linea in enumerate(bloque_dry_run.splitlines()[1:-1], start=1):
        despojada = linea.strip()
        if not despojada:
            continue
        assert despojada.startswith("echo "), (
            f"line {numero} of the --dry-run branch is not an echo: {despojada!r}"
        )

    # And, past the dry-run branch, the real commands DO appear in this
    # function as bare statements -- confirming the block above was the
    # right slice and that --dry-run is not simply skipping real work that
    # was never there.
    bloque_real = bloque_cmd_deploy[indice_fin_dry_run:]
    for comando_real in ("install -d", "install -o root", "systemctl daemon-reload", "systemctl enable", "git -C"):
        assert comando_real in bloque_real


def test_ninguna_llamada_a_git_es_sin_runuser() -> None:
    for numero, linea in enumerate(_contenido().splitlines(), start=1):
        despojada = linea.strip()
        if despojada.startswith("#"):
            continue
        if re.search(r"\bgit\b", linea):
            assert "runuser -u" in linea, f"line {numero} runs git without runuser -u: {linea!r}"


def test_antes_de_deploy_se_captura_el_sha_antes_de_pullear() -> None:
    contenido = _contenido()
    indice_before = contenido.index('before="$(runuser -u "$owner" -- git -C "$REPO" rev-parse HEAD)"')
    indice_pull = contenido.index('runuser -u "$owner" -- git -C "$REPO" pull --ff-only')
    assert indice_before < indice_pull


def _lineas_de_codigo(contenido: str) -> list[str]:
    return [linea for linea in contenido.splitlines() if not linea.strip().startswith("#")]


def test_entrar_nunca_usa_systemd_run_ni_pty() -> None:
    contenido = _contenido()
    bloque_entrar = contenido[contenido.index("cmd_entrar() {"): contenido.index("dispatch() {")]
    assert "systemd-run" not in bloque_entrar
    assert not any("--pty" in linea for linea in _lineas_de_codigo(bloque_entrar))


def test_entrar_abre_los_env_como_root_por_fd_nunca_por_ruta_bajo_duna() -> None:
    # Regression guard (BUZON-ENTRAR-ENV-ROOT-1): `duna` cannot traverse
    # /srv/duna/env/ on the real host, so the duna-owned child must never
    # source either env file BY PATH itself -- root opens both files (via
    # redirection attached to the `runuser` line, so root does the open)
    # and hands them to the child as already-open fds 3 and 4, which the
    # child sources from /dev/fd/N.
    contenido = _contenido()
    bloque_entrar = contenido[contenido.index("cmd_entrar() {"): contenido.index("dispatch() {")]

    assert '. "$ENV_CLIENTE"' not in bloque_entrar
    assert '. "$ENV_TOKEN"' not in bloque_entrar
    assert ". /dev/fd/3" in bloque_entrar
    assert ". /dev/fd/4" in bloque_entrar

    # The redirections that open the files are on the `runuser` command
    # itself, i.e. still executed by root, outside the single-quoted script
    # the duna-owned child runs.
    indice_runuser = bloque_entrar.index("exec runuser -u duna")
    indice_cierre_comilla = bloque_entrar.rindex("'")
    linea_redirecciones = bloque_entrar[indice_cierre_comilla:]
    assert '3<"$ENV_CLIENTE"' in linea_redirecciones
    assert '4<"$ENV_TOKEN"' in linea_redirecciones
    assert indice_runuser < indice_cierre_comilla

    # The fds are closed again before the real python process replaces the
    # shell.
    indice_cierre_fds = bloque_entrar.index("3<&- 4<&-")
    indice_exec_python = bloque_entrar.index("duna_buzon entrar")
    assert indice_cierre_fds < indice_exec_python


def test_entrar_rechaza_si_falta_el_venv_antes_de_runuser() -> None:
    # Carlos hit `entrar` before `deploy` had ever created the venv on the
    # real host -- refuse with a clear one-line message, before runuser.
    contenido = _contenido()
    bloque_entrar = contenido[contenido.index("cmd_entrar() {"): contenido.index("dispatch() {")]

    indice_check = bloque_entrar.index("if [[ ! -x")
    indice_exec_runuser = bloque_entrar.index("exec runuser")
    assert indice_check < indice_exec_runuser
    assert "deploy" in bloque_entrar[indice_check:indice_exec_runuser]
    assert "$REPO/.venv/bin/python" in bloque_entrar[indice_check:indice_exec_runuser]


# ---------------------------------------------------------------------------
# `entrar [<id>]` (BUZON-ENTRAR-FUENTE-1) -- an optional source id, so Carlos
# can target one source when more than one is configured.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argumentos",
    [
        ("entrar", "Mayusculas-No-Validas"),
        ("entrar", "con espacio"),
        ("entrar", "con;punto-y-coma"),
        ("entrar", "../etc/passwd"),
    ],
)
def test_entrar_id_invalido_se_rechaza_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


@pytest.mark.parametrize("argumentos", [("entrar",), ("entrar", "hotmail-carlos")])
def test_entrar_sin_id_o_con_id_valido_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


def test_entrar_fuente_se_traduce_a_la_bandera_python_solo_cuando_hay_id() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_entrar() {") : contenido.index("dispatch() {")]
    assert '--fuente "$1"' in bloque
    indice_if = bloque.index('if [[ -n "$1" ]]')
    indice_fuente = bloque.index('--fuente "$1"')
    indice_else = bloque.index("else", indice_if)
    assert indice_if < indice_fuente < indice_else
    # The no-id branch keeps calling python with no --fuente at all.
    bloque_else = bloque[indice_else : bloque.index("fi", indice_else)]
    assert "duna_buzon entrar" in bloque_else
    assert "--fuente" not in bloque_else


def test_entrar_id_nunca_se_interpola_directamente_en_el_script() -> None:
    # The id reaches the inner bash as its own positional argument ($1,
    # passed as an argv element AFTER the closing quote below) -- never
    # spliced into the single-quoted script string itself the way $REPO
    # is (safe only because REPO is a fixed constant, never from argv).
    contenido = _contenido()
    bloque_entrar = contenido[contenido.index("cmd_entrar() {") : contenido.index("dispatch() {")]
    indice_cierre_comilla = bloque_entrar.rindex("'")
    linea_final = bloque_entrar[indice_cierre_comilla:]
    assert '"$id"' in linea_final
    assert "eval" not in bloque_entrar


def test_status_y_deploy_nunca_usan_pty() -> None:
    contenido = _contenido()
    # "--pty" appears only in the explanatory header comment, never as an
    # actual flag on a real command line.
    assert not any("--pty" in linea for linea in _lineas_de_codigo(contenido))
    assert "systemd-run --pipe --quiet --wait" in contenido


# `-o cat` is journalctl's own output-format flag (BUZON-ENTRADA-UNIDADES-
# REGISTROS-1's `registros`/`status` auto-print), not a shell `cat`
# invocation -- excluded here so it does not trip these two guards, which
# exist to catch an actual `cat` of the two secret env files.
_CAT_REAL = re.compile(r"(?<!-o )\bcat\b")


def test_ningun_valor_de_entorno_se_imprime() -> None:
    contenido = _contenido()
    lineas_con_salida = [
        linea for linea in contenido.splitlines() if re.match(r"\s*(echo|printf)\b", linea)
    ]
    assert lineas_con_salida
    for linea in lineas_con_salida:
        assert not _CAT_REAL.search(linea)
        assert "$FINANZAS_BUZON_TOKEN" not in linea
        assert "$BUZON_CLAVE_CIFRADO" not in linea


def test_los_archivos_de_entorno_nunca_se_leen_con_cat() -> None:
    assert not _CAT_REAL.search(_contenido())


def test_fragmento_sudoers_es_exactamente_una_linea() -> None:
    assert SUDOERS_FRAGMENT.is_file()
    assert b"\r" not in SUDOERS_FRAGMENT.read_bytes()
    lineas = SUDOERS_FRAGMENT.read_text(encoding="utf-8").splitlines()
    assert len(lineas) == 1
    assert lineas[0] == "carlos ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-buzon"


def test_readme_instala_los_archivos_correctos() -> None:
    assert HOST_README.is_file()
    contenido = HOST_README.read_text(encoding="utf-8")
    assert (
        "sudo install -o root -g root -m 755 deploy/host/duna-deploy-buzon "
        "/usr/local/sbin/duna-deploy-buzon" in contenido
    )
    assert (
        "sudo install -o root -g root -m 440 deploy/host/duna-deploy-buzon.sudoers "
        "/etc/sudoers.d/duna-deploy-buzon" in contenido
    )
    assert "sudo visudo -c" in contenido
    assert "remove" in contenido.lower() or "## remove" in contenido.lower()
    assert "trust boundary" in contenido.lower()
    assert "no backup" in contenido.lower()


def test_unidades_systemd_existen_con_la_forma_correcta() -> None:
    servicio = (REPO_ROOT / "deploy" / "systemd" / "duna-buzon.service").read_text(encoding="utf-8")
    temporizador = (REPO_ROOT / "deploy" / "systemd" / "duna-buzon.timer").read_text(encoding="utf-8")

    assert "Type=oneshot" in servicio
    assert "User=duna" in servicio
    assert "EnvironmentFile=/srv/duna/env/buzon.env" in servicio
    assert "EnvironmentFile=/srv/duna/env/buzon-conector.env" in servicio
    assert "ExecStart=/srv/duna/repos/duna-buzon/.venv/bin/python -m duna_buzon sincronizar" in servicio
    assert not any(
        linea.strip().startswith("Restart=") for linea in servicio.splitlines()
    )

    assert "Persistent=true" in temporizador
    assert "Unit=duna-buzon.service" in temporizador
    assert "WantedBy=timers.target" in temporizador


# HOST-AUTOACTUALIZAR-BUZON-1: `deploy` installs its own newer entry script
# and sudoers rule, right after the pull, so Carlos never has to SSH in by
# hand just to pick up a changed deploy script.


def test_constantes_de_autoactualizar_son_fijas_y_nunca_vienen_de_argv() -> None:
    contenido = _contenido()
    assert 'ENTRY_INSTALADO="/usr/local/sbin/duna-deploy-buzon"' in contenido
    assert 'SUDOERS_INSTALADO="/etc/sudoers.d/duna-deploy-buzon"' in contenido
    assert 'ENTRY_PREV="/usr/local/sbin/duna-deploy-buzon.prev"' in contenido
    assert 'SUDOERS_PREV="/etc/sudoers.d/.duna-deploy-buzon.prev"' in contenido
    assert not re.search(r'ENTRY_INSTALADO="?\$[12@]', contenido)
    assert not re.search(r'SUDOERS_PREV="?\$[12@]', contenido)


def test_sudoers_prev_queda_fuera_del_patron_includedir() -> None:
    # /etc/sudoers.d's own #includedir skips any file beginning with "." --
    # the backup must never itself be read as a live rule.
    contenido = _contenido()
    indice = contenido.index('SUDOERS_PREV="')
    valor = contenido[indice:].split('"')[1]
    assert valor.rsplit("/", 1)[1].startswith(".")


def test_autoactualizar_corre_justo_despues_del_pull_y_antes_de_uv_sync() -> None:
    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    indice_pull = bloque_cmd_deploy.index('runuser -u "$owner" -- git -C "$REPO" pull --ff-only')
    indice_autoactualizar = bloque_cmd_deploy.index("autoactualizar", indice_pull)
    indice_uv_sync = bloque_cmd_deploy.index("uv sync --frozen", indice_autoactualizar)
    assert indice_pull < indice_autoactualizar < indice_uv_sync


def test_autoactualizar_se_omite_cuando_reexec_esta_activo() -> None:
    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    assert 'if [[ "$reexec" != "1" ]]; then\n        autoactualizar' in bloque_cmd_deploy


def test_bandera_interna_reexec_no_es_publica() -> None:
    contenido = _contenido()
    assert "--internal-reexec" in contenido
    indice_usage_fn = contenido.index("usage() {")
    indice_usage_fin = contenido.index("}", indice_usage_fn)
    bloque_usage = contenido[indice_usage_fn:indice_usage_fin]
    assert "--internal-reexec" not in bloque_usage


def test_autoactualizar_reexec_pasa_la_bandera_interna_una_sola_vez() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("autoactualizar() {") : contenido.index("_desc_estado_health() {")]
    assert bloque.count("--internal-reexec") == 1
    assert 'exec "$ENTRY_INSTALADO" deploy --internal-reexec' in bloque


def test_autoactualizar_informa_up_to_date_antes_de_tocar_nada() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("autoactualizar() {") : contenido.index("_desc_estado_health() {")]
    assert "entry script: up to date" in bloque
    indice_up_to_date = bloque.index("entry script: up to date")
    indice_primer_install = bloque.index("install -o root -g root")
    assert indice_up_to_date < indice_primer_install


def test_validacion_de_sudoers_ocurre_antes_de_instalar_cualquier_cosa() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("autoactualizar() {") : contenido.index("_desc_estado_health() {")]
    indice_forma = bloque.index("_forma_sudoers_es_estricta")
    indice_visudo = bloque.index("visudo -cf")
    indice_primer_diff = bloque.index("diff -u")
    indice_primer_install = bloque.index("install -o root -g root")
    assert indice_forma < indice_visudo < indice_primer_diff < indice_primer_install


def test_autoactualizar_guarda_los_prev_antes_de_instalar_la_version_nueva() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("autoactualizar() {") : contenido.index("_desc_estado_health() {")]
    indice_backup_entry = bloque.index('"$ENTRY_INSTALADO" "$ENTRY_PREV"')
    indice_backup_sudoers = bloque.index('"$SUDOERS_INSTALADO" "$SUDOERS_PREV"')
    indice_install_entry_final = bloque.index('"$entry_pulled" "$ENTRY_INSTALADO"')
    indice_install_sudoers_final = bloque.index('"$sudoers_pulled" "$SUDOERS_INSTALADO"')
    assert indice_backup_entry < indice_install_entry_final
    assert indice_backup_sudoers < indice_install_sudoers_final


def test_dry_run_incluye_el_plan_de_autoactualizar_y_sigue_sin_ejecutar_nada() -> None:
    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    indice_dry_run = bloque_cmd_deploy.index('if [[ "$dry_run" == "1" ]]')
    indice_fin_dry_run = bloque_cmd_deploy.index("return 0", indice_dry_run)
    bloque_dry_run = bloque_cmd_deploy[indice_dry_run : indice_fin_dry_run + len("return 0")]

    assert "autoactualizar" in bloque_dry_run
    assert "visudo -cf" in bloque_dry_run
    assert "ENTRY_PREV" in bloque_dry_run
    assert "SUDOERS_PREV" in bloque_dry_run
    assert "--internal-reexec" in bloque_dry_run

    # Same invariant test_deploy_dry_run_no_ejecuta_nada_real checks for the
    # whole block -- re-checked here so a future edit to JUST the new
    # autoactualizar lines cannot slip in a bare (non-echo) statement.
    for numero, linea in enumerate(bloque_dry_run.splitlines()[1:-1], start=1):
        despojada = linea.strip()
        if not despojada:
            continue
        assert despojada.startswith("echo "), (
            f"line {numero} of the --dry-run branch is not an echo: {despojada!r}"
        )


def test_rollback_script_es_subcomando_reconocido_y_rechaza_argumentos() -> None:
    contenido = _contenido()
    assert "rollback-script)" in contenido
    assert "cmd_rollback_script" in contenido

    resultado = _run("rollback-script", "algo-mas")
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_rollback_script_restaura_desde_los_prev_y_falla_sin_ellos() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_rollback_script() {") : contenido.index("dispatch() {")]

    assert '-f "$ENTRY_PREV"' in bloque
    assert '-f "$SUDOERS_PREV"' in bloque
    assert 'install -o root -g root -m 0755 "$ENTRY_PREV" "$ENTRY_INSTALADO"' in bloque
    assert 'install -o root -g root -m 0440 "$SUDOERS_PREV" "$SUDOERS_INSTALADO"' in bloque

    indice_restaurado_cero = bloque.index("restaurado=0")
    indice_check_final = bloque.index('if [[ "$restaurado" -eq 0 ]]')
    assert indice_restaurado_cero < indice_check_final
    assert "exit 1" in bloque[indice_check_final:]


def test_archivo_cambio_detecta_identico_diferente_y_faltante(tmp_path: Path) -> None:
    instalado = tmp_path / "instalado"
    candidato = tmp_path / "candidato"
    instalado.write_text("hola\n", encoding="utf-8")
    candidato.write_text("hola\n", encoding="utf-8")

    resultado = _source_and_call("_archivo_cambio", str(instalado), str(candidato))
    assert "__FALSE__" in resultado.stdout, resultado.stderr  # identical -> not changed

    candidato.write_text("adios\n", encoding="utf-8")
    resultado = _source_and_call("_archivo_cambio", str(instalado), str(candidato))
    assert "__TRUE__" in resultado.stdout, resultado.stderr  # different -> changed

    instalado.unlink()
    resultado = _source_and_call("_archivo_cambio", str(instalado), str(candidato))
    assert "__TRUE__" in resultado.stdout, resultado.stderr  # missing installed copy -> changed


@pytest.mark.parametrize(
    "contenido,esperado_ok",
    [
        ("carlos ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-buzon\n", True),
        ("# comentario\ncarlos ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-buzon\n", True),
        ("carlos ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-*\n", False),
        ("carlos ALL=(root) NOPASSWD: ALL\n", False),
        ("carlos ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-buzon, /bin/rm\n", False),
        (
            "carlos ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-buzon\n"
            "carlos ALL=(root) NOPASSWD: /bin/ls\n",
            False,
        ),
        ("", False),
        ("carlos ALL=(root) NOPASSWD: /usr/local/sbin/other-script\n", False),
        ("carlos ALL=(root) PASSWD: /usr/local/sbin/duna-deploy-buzon\n", False),
    ],
)
def test_forma_sudoers_estricta_acepta_solo_la_regla_exacta(
    tmp_path: Path, contenido: str, esperado_ok: bool
) -> None:
    candidato = tmp_path / "sudoers"
    candidato.write_bytes(contenido.encode("utf-8"))

    resultado = _source_and_call("_forma_sudoers_es_estricta", str(candidato))
    if esperado_ok:
        assert "__TRUE__" in resultado.stdout, resultado.stderr
    else:
        assert "__FALSE__" in resultado.stdout, resultado.stderr
        assert "refusing" in resultado.stderr.lower()


def test_readme_documenta_autoactualizar_y_el_bootstrap_manual() -> None:
    contenido = HOST_README.read_text(encoding="utf-8")
    assert "autoactualizar" in contenido.lower()
    assert "rollback-script" in contenido
    assert "bootstrap" in contenido.lower() or "manual" in contenido.lower()


def test_readme_documenta_la_linea_final_deployed() -> None:
    # BUZON-DEPLOY-IMPRIME-SHA-1
    contenido = HOST_README.read_text(encoding="utf-8")
    assert "deployed <full sha>" in contenido
    assert "BUZON-DEPLOY-IMPRIME-SHA-1" in contenido


# ---------------------------------------------------------------------------
# `carpetas <id>` / `fijar-carpetas <id> ...` (BUZON-CARPETAS-MICROSOFT-CLI-1)
# ---------------------------------------------------------------------------


def _source_and_echo(funcion: str, *args: str) -> subprocess.CompletedProcess[str]:
    # Like `_source_and_call`, but for a helper that ECHOES a value on
    # success instead of signalling true/false -- `_proveedor_desde_archivo`.
    comando = "source {script}; {funcion} {args}".format(
        script=shlex.quote(str(ENTRY_SCRIPT)),
        funcion=funcion,
        args=" ".join(shlex.quote(a) for a in args),
    )
    return subprocess.run([_BASH, "-c", comando], check=False, capture_output=True, text=True)


def test_carpetas_y_fijar_carpetas_son_subcomandos_reconocidos() -> None:
    contenido = _contenido()
    assert "carpetas)" in contenido
    assert "fijar-carpetas)" in contenido
    assert "cmd_carpetas" in contenido
    assert "cmd_fijar_carpetas" in contenido


@pytest.mark.parametrize(
    "argumentos",
    [
        ("carpetas",),
        ("carpetas", "legal-duna", "algo-mas"),
        ("carpetas", "Mayusculas-No-Validas"),
        ("carpetas", "con espacio"),
        ("carpetas", "con;punto-y-coma"),
    ],
)
def test_carpetas_formas_invalidas_se_rechazan_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_carpetas_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid() -> None:
    # Not root: refused at require_root, which only runs AFTER parse_args
    # accepted the shape -- proves the id regex itself did not reject it.
    resultado = _run("carpetas", "legal-duna")
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("fijar-carpetas",),
        ("fijar-carpetas", "legal-duna"),
        ("fijar-carpetas", "Mayusculas-No-Validas", "--todas"),
        ("fijar-carpetas", "legal-duna", "--todas", "Inbox"),
        ("fijar-carpetas", "legal-duna", "Inbox", "--todas"),
        ("fijar-carpetas", "legal-duna", "carpeta;rm -rf /"),
        ("fijar-carpetas", "legal-duna", "carpeta$(whoami)"),
    ],
)
def test_fijar_carpetas_formas_invalidas_se_rechazan_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("fijar-carpetas", "legal-duna", "--todas"),
        ("fijar-carpetas", "legal-duna", "Inbox"),
        ("fijar-carpetas", "legal-duna", "Inbox", "Archive Folder"),
    ],
)
def test_fijar_carpetas_formas_validas_pasan_el_chequeo_de_forma_y_solo_fallan_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


def test_fijar_carpetas_nunca_interpola_las_carpetas_en_una_cadena_de_shell() -> None:
    # Every folder name is pushed onto the array and handed to systemd-run
    # as its own argv element (`"${comando[@]}"`), never built into a
    # single quoted/unquoted shell string the way a naive `eval` would.
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_fijar_carpetas() {") : contenido.index("dispatch() {")]
    assert 'comando+=("--carpeta" "$carpeta")' in bloque
    assert "-- \"${comando[@]}\"" in bloque
    assert "eval" not in bloque


def test_proveedor_desde_archivo_lee_el_campo_proveedor(tmp_path: Path) -> None:
    archivo = tmp_path / "fuente.json"
    archivo.write_text(
        '{"id": "legal-duna", "proveedor": "imap", "direccion": "legal@duna.solutions"}',
        encoding="utf-8",
    )
    resultado = _source_and_echo("_proveedor_desde_archivo", str(archivo))
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.strip() == "imap"

    archivo.write_text('{"id": "hotmail-carlos", "proveedor": "microsoft"}', encoding="utf-8")
    resultado = _source_and_echo("_proveedor_desde_archivo", str(archivo))
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.strip() == "microsoft"


def test_proveedor_desde_archivo_falla_si_falta_el_archivo_o_el_campo(tmp_path: Path) -> None:
    archivo = tmp_path / "no-existe.json"
    resultado = _source_and_echo("_proveedor_desde_archivo", str(archivo))
    assert resultado.returncode != 0
    assert "no such source file" in resultado.stderr.lower()

    archivo.write_text('{"id": "x"}', encoding="utf-8")
    resultado = _source_and_echo("_proveedor_desde_archivo", str(archivo))
    assert resultado.returncode != 0
    assert "could not read the provider" in resultado.stderr.lower()


def test_cmd_carpetas_rechaza_proveedor_google() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_carpetas() {") : contenido.index("cmd_fijar_carpetas() {")]
    assert "microsoft) subcomando_py=\"carpetas-graph\"" in bloque
    assert 'imap) subcomando_py="carpetas"' in bloque
    assert "has no carpetas listing" in bloque


# ---------------------------------------------------------------------------
# BUZON-ENTRADA-UNIDADES-REGISTROS-1 -- unit install diffing, status drift
# report, and the read-only `registros <unidad> [n]` verb.
# ---------------------------------------------------------------------------


def _source_and_pipe(funcion: str, entrada: str, *args: str) -> subprocess.CompletedProcess[str]:
    # Like `_source_and_echo`, but for a helper that reads STDIN (`_redactar`).
    comando = "source {script}; {funcion} {args}".format(
        script=shlex.quote(str(ENTRY_SCRIPT)),
        funcion=funcion,
        args=" ".join(shlex.quote(a) for a in args),
    )
    return subprocess.run(
        [_BASH, "-c", comando], input=entrada, check=False, capture_output=True, text=True
    )


def test_estado_unidad_detecta_coincide_distinta_y_falta(tmp_path: Path) -> None:
    instalado = tmp_path / "instalado.service"
    candidato = tmp_path / "candidato.service"
    instalado.write_text("uno\n", encoding="utf-8")
    candidato.write_text("uno\n", encoding="utf-8")

    resultado = _source_and_echo("_estado_unidad", str(instalado), str(candidato))
    assert resultado.stdout.strip() == "coincide", resultado.stderr

    candidato.write_text("dos\n", encoding="utf-8")
    resultado = _source_and_echo("_estado_unidad", str(instalado), str(candidato))
    assert resultado.stdout.strip() == "distinta", resultado.stderr

    instalado.unlink()
    resultado = _source_and_echo("_estado_unidad", str(instalado), str(candidato))
    assert resultado.stdout.strip() == "falta", resultado.stderr


def test_user_de_unidad_lee_la_linea_user(tmp_path: Path) -> None:
    archivo = tmp_path / "duna-buzon.service"
    archivo.write_text("[Service]\nType=oneshot\nUser=duna\n", encoding="utf-8")
    resultado = _source_and_echo("_user_de_unidad", str(archivo))
    assert resultado.stdout.strip() == "duna", resultado.stderr

    sin_user = tmp_path / "duna-buzon.timer"
    sin_user.write_text("[Timer]\nUnit=duna-buzon.service\n", encoding="utf-8")
    resultado = _source_and_echo("_user_de_unidad", str(sin_user))
    assert resultado.stdout.strip() == "", resultado.stderr

    faltante = tmp_path / "no-existe.service"
    resultado = _source_and_echo("_user_de_unidad", str(faltante))
    assert resultado.stdout.strip() == "", resultado.stderr


def test_unidad_permitida_acepta_solo_las_unidades_del_repo() -> None:
    resultado = _source_and_call("_unidad_permitida", "duna-buzon.service")
    assert "__TRUE__" in resultado.stdout, resultado.stderr

    resultado = _source_and_call("_unidad_permitida", "duna-buzon.timer")
    assert "__TRUE__" in resultado.stdout, resultado.stderr

    for ajena in ("otraunidad.service", "duna-buzon.service.bak", "../etc/passwd"):
        resultado = _source_and_call("_unidad_permitida", ajena)
        assert "__FALSE__" in resultado.stdout, resultado.stderr


def test_normaliza_unidad_acepta_el_nombre_desnudo_del_repo() -> None:
    # BUZON-ESTADO-UNIDAD-HONESTA-1 -- "duna-buzon" is the one bare alias
    # this accepts, resolved to the main job unit; every other string,
    # including the timer's own name, passes through unchanged.
    resultado = _source_and_echo("_normaliza_unidad", "duna-buzon")
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.strip() == "duna-buzon.service"

    for intacto in ("duna-buzon.service", "duna-buzon.timer", "otraunidad.service", ""):
        resultado = _source_and_echo("_normaliza_unidad", intacto)
        assert resultado.returncode == 0, resultado.stderr
        assert resultado.stdout.strip() == intacto


@pytest.mark.parametrize(
    "valor,esperado",
    [("", "40"), ("1", "1"), ("40", "40"), ("200", "200"), ("201", "200"), ("500", "200")],
)
def test_normaliza_n_aplica_el_default_y_el_tope(valor: str, esperado: str) -> None:
    resultado = _source_and_echo("_normaliza_n", valor)
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.strip() == esperado


@pytest.mark.parametrize("valor", ["0", "-1", "abc", "3.5", "1 2"])
def test_normaliza_n_rechaza_lo_que_no_es_un_entero_positivo(valor: str) -> None:
    resultado = _source_and_echo("_normaliza_n", valor)
    assert resultado.returncode != 0, resultado.stdout


def test_redactar_oculta_credenciales_postgres_y_variables_secretas() -> None:
    entrada = (
        "conectando a postgres://carlos:unaclave@db.internal:5432/duna\n"
        "FINANZAS_BUZON_TOKEN=abc123xyz en el entorno\n"
        "BUZON_API_SECRET=otrovalor\n"
        "linea normal sin nada sensible\n"
        "DB_PASSWORD=hunter2 y mas texto\n"
    )
    resultado = _source_and_pipe("_redactar", entrada)
    assert resultado.returncode == 0, resultado.stderr
    salida = resultado.stdout

    assert "unaclave" not in salida
    assert "postgres://***@db.internal:5432/duna" in salida
    assert "abc123xyz" not in salida
    assert "FINANZAS_BUZON_TOKEN=***" in salida
    assert "otrovalor" not in salida
    assert "BUZON_API_SECRET=***" in salida
    assert "hunter2" not in salida
    assert "DB_PASSWORD=***" in salida
    assert "linea normal sin nada sensible" in salida


def test_registros_es_subcomando_reconocido() -> None:
    contenido = _contenido()
    assert "registros)" in contenido
    assert "cmd_registros" in contenido
    assert "_unidad_permitida" in contenido
    assert "_normaliza_n" in contenido
    assert "_normaliza_unidad" in contenido


@pytest.mark.parametrize(
    "argumentos",
    [
        ("registros",),
        ("registros", "duna-buzon.service", "40", "extra"),
        ("registros", "unidad-que-no-existe"),
        ("registros", "duna-buzon.service", "0"),
        ("registros", "duna-buzon.service", "-5"),
        ("registros", "duna-buzon.service", "abc"),
        ("registros", "duna-buzon.service;rm -rf /"),
    ],
)
def test_registros_formas_invalidas_se_rechazan_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("registros", "duna-buzon.service"),
        ("registros", "duna-buzon.timer"),
        ("registros", "duna-buzon.service", "40"),
        ("registros", "duna-buzon.service", "200"),
        ("registros", "duna-buzon.service", "500"),
        # BUZON-ESTADO-UNIDAD-HONESTA-1 -- the bare repo name is accepted
        # too, normalized to the main job unit before the allowlist check.
        ("registros", "duna-buzon"),
        ("registros", "duna-buzon", "40"),
    ],
)
def test_registros_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


def test_registros_nunca_interpola_la_unidad_en_una_cadena_de_shell() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("_mostrar_registros() {") : contenido.index("_forma_sudoers_es_estricta() {")]
    assert 'journalctl -u "$unidad" -n "$n" --no-pager -o cat | _redactar' in bloque
    assert "eval" not in bloque


def test_cmd_deploy_instala_solo_las_unidades_que_difieren() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_deploy() {") : contenido.index("_proveedor_desde_archivo() {")]
    bloque_real = bloque[bloque.index('owner="$(_owner_of "$REPO")"') :]

    indice_for = bloque_real.index('for unidad in "${UNIDADES[@]}"')
    indice_fin_for = bloque_real.index("done", indice_for)
    bloque_for = bloque_real[indice_for : indice_fin_for + len("done")]

    assert 'if _archivo_cambio "$instalada" "$pulled"; then' in bloque_for
    indice_if = bloque_for.index('if _archivo_cambio')
    indice_install = bloque_for.index("install -o root -g root -m 644")
    indice_else = bloque_for.index("else", indice_install)
    indice_sin_cambios = bloque_for.index("sin cambios")
    assert indice_if < indice_install < indice_else < indice_sin_cambios

    # Exactly one daemon-reload, after the per-unit loop, regardless of how
    # many units changed.
    assert bloque_real.count("systemctl daemon-reload") == 1
    indice_daemon_reload = bloque_real.index("systemctl daemon-reload")
    assert indice_fin_for < indice_daemon_reload


# ---------------------------------------------------------------------------
# `rebobinar-cursor <id> <fecha> [--aplicar]` (BUZON-CURSOR-REBOBINAR-CLI-1)
# ---------------------------------------------------------------------------


def test_rebobinar_cursor_es_subcomando_reconocido() -> None:
    contenido = _contenido()
    assert "rebobinar-cursor)" in contenido
    assert "cmd_rebobinar_cursor" in contenido
    assert "FECHA_ISO_RE" in contenido


@pytest.mark.parametrize(
    "argumentos",
    [
        ("rebobinar-cursor",),
        ("rebobinar-cursor", "legal-duna"),
        ("rebobinar-cursor", "legal-duna", "2026-11-01", "--aplicar", "algo-mas"),
        ("rebobinar-cursor", "Mayusculas-No-Validas", "2026-11-01"),
        ("rebobinar-cursor", "legal-duna", "no-es-una-fecha"),
        ("rebobinar-cursor", "legal-duna", "2026-11-01", "--algo"),
        ("rebobinar-cursor", "legal-duna;rm -rf /", "2026-11-01"),
        ("rebobinar-cursor", "legal-duna", "2026-11-01;rm -rf /"),
    ],
)
def test_rebobinar_cursor_formas_invalidas_se_rechazan_con_uso(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("rebobinar-cursor", "legal-duna", "2026-11-01"),
        ("rebobinar-cursor", "legal-duna", "2026-11-01T08:00:00"),
        ("rebobinar-cursor", "legal-duna", "2026-11-01T08:00:00Z"),
        ("rebobinar-cursor", "legal-duna", "2026-11-01T08:00:00+00:00"),
        ("rebobinar-cursor", "legal-duna", "2026-11-01", "--aplicar"),
    ],
)
def test_rebobinar_cursor_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


def test_rebobinar_cursor_nunca_interpola_en_una_cadena_de_shell() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_rebobinar_cursor() {") : contenido.index("dispatch() {")]
    assert 'comando=("$REPO/.venv/bin/python" "-m" "duna_buzon" "rebobinar-cursor" "$id" "$fecha")' in bloque
    assert "eval" not in bloque


def test_rebobinar_cursor_aplicar_se_traduce_a_la_bandera_python() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_rebobinar_cursor() {") : contenido.index("dispatch() {")]
    indice_if = bloque.index('if [[ "$aplicar" == "1" ]]')
    indice_append = bloque.index('comando+=("--aplicar")')
    assert indice_if < indice_append


# ---------------------------------------------------------------------------
# `pasada [--aplicar]` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AK) -- runs
# ONE sincronizar pass by hand, through the same unit and lock the timer
# itself uses, so an operator can check a fix without waiting for the next
# *:0/10 slot.
# ---------------------------------------------------------------------------


def test_pasada_es_subcommando_reconocido() -> None:
    contenido = _contenido()
    assert "pasada)" in contenido
    assert "cmd_pasada" in contenido


@pytest.mark.parametrize(
    "argumentos",
    [
        ("pasada", "--aplicar", "algo-mas"),
        ("pasada", "--algo"),
        ("pasada", "--aplicar", "--aplicar"),
    ],
)
def test_pasada_formas_invalidas_se_rechazan_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


@pytest.mark.parametrize("argumentos", [("pasada",), ("pasada", "--aplicar")])
def test_pasada_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


def test_pasada_sin_aplicar_es_preview_por_defecto() -> None:
    # Same "no flag means preview" convention `rebobinar-cursor`/`reglas`/
    # `env-set` already use -- never acts just because no flag was given.
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_pasada() {") : contenido.index("cmd_entrar() {")]
    indice_check = bloque.index('if [[ "$aplicar" != "1" ]]')
    indice_return = bloque.index("return 0", indice_check)
    bloque_preview = bloque[indice_check : indice_return + len("return 0")]
    for numero, linea in enumerate(bloque_preview.splitlines()[1:-1], start=1):
        despojada = linea.strip()
        if not despojada:
            continue
        assert despojada.startswith("echo "), (
            f"line {numero} of the preview branch is not an echo: {despojada!r}"
        )
    indice_real = bloque.index('systemctl start --wait "$SERVICIO"', indice_return)
    assert indice_return < indice_real


def test_pasada_aplicar_corre_a_traves_de_la_misma_unidad_que_el_timer() -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AK -- `pasada --aplicar` must
    # go through the installed UNIT (`$SERVICIO`, the exact same one
    # duna-buzon.timer's own `Unit=` starts), never a separate systemd-run
    # invocation with its own copy of --property= flags: that is what keeps
    # it from ever drifting from what the timer actually runs, and what
    # gives it systemd's own single-instance-at-a-time guarantee on top of
    # `bloqueo.py`'s own pass lock inside `comando_sincronizar` (the unit's
    # own ExecStart).
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_pasada() {") : contenido.index("# For Carlos, at his own terminal")]
    assert 'systemctl start --wait "$SERVICIO"' in bloque
    assert "systemd-run" not in bloque
    assert "--property" not in bloque


def test_pasada_aplicar_propaga_el_codigo_de_salida_de_systemctl() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_pasada() {") : contenido.index("cmd_entrar() {")]
    indice_llamada = bloque.index('systemctl start --wait "$SERVICIO" || salida=$?')
    indice_check = bloque.index('if [[ "$salida" -ne 0 ]]', indice_llamada)
    indice_exit = bloque.index('exit "$salida"', indice_check)
    assert indice_llamada < indice_check < indice_exit


# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AM -- `pasada --aplicar` never
# streams the pass's own per-source lines back to this terminal
# (`systemctl start --wait` logs to the journal, not here), so a bare
# "pass finished" used to read as "everything is fine" even when a source
# is still alerted. These prove the fix: `_contar_alertas` (the pure
# counting helper) directly, and `cmd_pasada`'s own branching with
# `systemctl`/`cmd_alertas` stubbed out, since the real ones need a live
# systemd unit this suite never touches.


@pytest.mark.parametrize(
    "json_alertas,esperado",
    [
        ("[]", "0"),
        ("", "0"),
        ('[{"fuente": "hotmail", "tipo": "auth", "horas": 30}]', "1"),
        (
            '[{"fuente": "hotmail", "tipo": "auth", "horas": 30}, '
            '{"fuente": "zoho-legal", "tipo": "rechazo_permanente"}]',
            "2",
        ),
    ],
)
def test_contar_alertas_cuenta_las_claves_fuente(json_alertas: str, esperado: str) -> None:
    resultado = _source_and_echo("_contar_alertas", json_alertas)
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.strip() == esperado


def _run_cmd_pasada_con_dobles(
    aplicar: str, *, systemctl_rc: int = 0, alertas_json: str = "[]", alertas_rc: int = 0
) -> subprocess.CompletedProcess[str]:
    # Sources the real script (so `cmd_pasada` and `_contar_alertas` are the
    # real, unmodified functions) and only replaces `systemctl` and
    # `cmd_alertas` -- the two calls that need a live systemd unit -- with
    # stubs defined AFTER the source, which bash resolves at call time.
    comando = """
source {script}
systemctl() {{ return {systemctl_rc}; }}
cmd_alertas() {{ printf '%s' {alertas_json}; return {alertas_rc}; }}
cmd_pasada {aplicar}
""".format(
        script=shlex.quote(str(ENTRY_SCRIPT)),
        systemctl_rc=systemctl_rc,
        alertas_json=shlex.quote(alertas_json),
        alertas_rc=alertas_rc,
        aplicar=shlex.quote(aplicar),
    )
    return subprocess.run([_BASH, "-c", comando], check=False, capture_output=True, text=True)


def test_pasada_aplicar_informa_sin_alertas_activas() -> None:
    resultado = _run_cmd_pasada_con_dobles("1", alertas_json="[]")
    assert resultado.returncode == 0, resultado.stderr
    assert "pass finished, no active alerts" in resultado.stdout


def test_pasada_aplicar_informa_cuantas_fuentes_siguen_en_alerta() -> None:
    resultado = _run_cmd_pasada_con_dobles(
        "1",
        alertas_json='[{"fuente": "hotmail", "tipo": "auth", "horas": 30}]',
    )
    assert resultado.returncode == 0, resultado.stderr
    assert "pass finished, but 1 source(s) still show an active alert" in resultado.stdout
    assert "alertas" in resultado.stdout


def test_pasada_aplicar_informa_si_la_propia_revision_de_alertas_falla() -> None:
    resultado = _run_cmd_pasada_con_dobles("1", alertas_rc=1)
    assert resultado.returncode == 0, resultado.stderr
    assert "could not check alertas: exited 1" in resultado.stdout
    assert "no active alerts" not in resultado.stdout


def test_pasada_aplicar_sigue_fallando_igual_si_el_pase_en_si_falla() -> None:
    # Regression: the new alertas check must never run, and the original
    # failure behaviour must be unchanged, when the pass itself fails.
    resultado = _run_cmd_pasada_con_dobles("1", systemctl_rc=3)
    assert resultado.returncode == 3
    assert "pass failed" in resultado.stderr
    assert "pass finished" not in resultado.stdout
    assert "alertas" not in resultado.stdout


def test_pasada_dry_run_menciona_la_revision_de_alertas() -> None:
    # `require_root` runs before any dry-run echo (same as every other
    # subcommand -- see test_pasada_forma_valida_pasa_el_chequeo_de_forma_y_
    # solo_falla_por_euid), so this reads the preview block's own text
    # directly rather than running the script without root.
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_pasada() {") : contenido.index("cmd_entrar() {")]
    indice_check = bloque.index('if [[ "$aplicar" != "1" ]]')
    indice_return = bloque.index("return 0", indice_check)
    bloque_preview = bloque[indice_check : indice_return + len("return 0")]
    assert "alertas" in bloque_preview


# ---------------------------------------------------------------------------
# BUZON-DEPLOY-REVIERTE-SOLO-1 -- automatic rollback on a failed health check
# at the end of `deploy`. Buzón is a timer job, not a server: "health" is
# the one pass `python -m duna_buzon estado` runs, shared by `status` and
# `deploy` through `_chequear_salud`.
# ---------------------------------------------------------------------------


def test_revertir_despliegue_es_funcion_reconocida() -> None:
    contenido = _contenido()
    assert "revertir_despliegue() {" in contenido
    assert "_chequear_salud() {" in contenido


def test_cmd_deploy_llama_a_revertir_solo_cuando_el_chequeo_de_salud_falla() -> None:
    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    bloque_real = bloque_cmd_deploy[bloque_cmd_deploy.index('owner="$(_owner_of "$REPO")"') :]

    indice_chequeo = bloque_real.index("_chequear_salud")
    indice_if = bloque_real.index('if [[ "$estado_salida" -ne 0 ]]', indice_chequeo)
    indice_revertir = bloque_real.index('revertir_despliegue "$owner" "$before"', indice_if)
    assert indice_chequeo < indice_if < indice_revertir

    # revertir_despliegue is called ONLY inside that failure branch -- never
    # unconditionally alongside the health check.
    assert bloque_real.count("revertir_despliegue") == 1


# ---------------------------------------------------------------------------
# BUZON-DEPLOY-IMPRIME-SHA-1 -- a successful `deploy` ends with one line
# naming the sha now live, the same wording duna-pagos's own
# PAGOS-DEPLOY-IMPRIME-SHA-1 uses, so the desk never has to run `deploy`
# twice just to learn what is live.
# ---------------------------------------------------------------------------


def test_cmd_deploy_imprime_el_sha_desplegado_solo_tras_un_chequeo_de_salud_exitoso() -> None:
    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    bloque_real = bloque_cmd_deploy[bloque_cmd_deploy.index('owner="$(_owner_of "$REPO")"') :]

    indice_if = bloque_real.index('if [[ "$estado_salida" -ne 0 ]]')
    indice_fin_if = bloque_real.index("fi", indice_if)
    indice_echo_deployed = bloque_real.index('echo "deployed $despues"')

    # The new line comes AFTER the health-check branch (which exits via
    # revertir_despliegue on failure), so it can only ever print once the
    # health check has already succeeded -- never unconditionally alongside
    # it, and never before revertir_despliegue would have exited.
    assert indice_fin_if < indice_echo_deployed
    assert bloque_real.count('echo "deployed $despues"') == 1

    indice_despues = bloque_real.index(
        'despues="$(runuser -u "$owner" -- git -C "$REPO" rev-parse HEAD)"'
    )
    assert indice_despues < indice_echo_deployed


def test_cmd_deploy_mide_el_sha_desplegado_como_propietario_via_runuser() -> None:
    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    bloque_real = bloque_cmd_deploy[bloque_cmd_deploy.index('owner="$(_owner_of "$REPO")"') :]
    indice_linea = bloque_real.index("despues=")
    linea = bloque_real[indice_linea : bloque_real.index("\n", indice_linea)]
    assert "runuser -u " in linea
    assert 'git -C "$REPO" rev-parse HEAD' in linea


def test_dry_run_de_deploy_menciona_la_linea_final_deployed() -> None:
    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    indice_dry_run = bloque_cmd_deploy.index('if [[ "$dry_run" == "1" ]]')
    indice_fin_dry_run = bloque_cmd_deploy.index("return 0", indice_dry_run)
    bloque_dry_run = bloque_cmd_deploy[indice_dry_run : indice_fin_dry_run + len("return 0")]
    assert "deployed <sha>" in bloque_dry_run


def test_revertir_despliegue_revierte_resincroniza_y_reejecuta_el_chequeo() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("\nrevertir_despliegue() {") : contenido.index("cmd_status() {")]

    assert 'runuser -u "$owner" -- git -C "$REPO" reset --hard "$antes"' in bloque
    assert 'runuser -u "$owner" -- env --chdir="$REPO" uv sync --frozen' in bloque
    indice_reset = bloque.index("reset --hard")
    indice_sync = bloque.index("uv sync --frozen")
    indice_chequeo = bloque.index("_chequear_salud")
    assert indice_reset < indice_sync < indice_chequeo

    assert "rolled back to $antes: healthy" in bloque
    assert "rolled back to $antes: STILL UNHEALTHY" in bloque
    assert bloque.count("exit 1") == 1


def test_revertir_despliegue_nunca_toca_datos_dir() -> None:
    # Cursors, the token cache and estado.json under $DATOS_DIR are left
    # exactly as the failed run left them -- a bad PASS is rebobinar-cursor's
    # job, not this rollback's.
    contenido = _contenido()
    bloque = contenido[contenido.index("\nrevertir_despliegue() {") : contenido.index("cmd_status() {")]
    for linea in bloque.splitlines():
        despojada = linea.strip()
        if despojada.startswith("#"):
            continue
        assert "$DATOS_DIR" not in linea or "echo" in despojada


def test_revertir_despliegue_nunca_llama_a_git_sin_runuser() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("\nrevertir_despliegue() {") : contenido.index("cmd_status() {")]
    for numero, linea in enumerate(bloque.splitlines(), start=1):
        despojada = linea.strip()
        if despojada.startswith("#"):
            continue
        if re.search(r"\bgit\b", linea):
            assert "runuser -u" in linea, f"line {numero} runs git without runuser -u: {linea!r}"


def test_before_sha_se_lleva_a_traves_del_reexec_de_autoactualizar() -> None:
    contenido = _contenido()

    bloque_autoactualizar = contenido[
        contenido.index("autoactualizar() {") : contenido.index("_desc_estado_health() {")
    ]
    indice_export = bloque_autoactualizar.index('export DUNA_AUTOACTUALIZAR_BEFORE_SHA="$antes"')
    indice_exec = bloque_autoactualizar.index('exec "$ENTRY_INSTALADO" deploy --internal-reexec')
    assert indice_export < indice_exec

    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    assert 'if [[ -n "${DUNA_AUTOACTUALIZAR_BEFORE_SHA:-}" ]]; then' in bloque_cmd_deploy
    indice_carried = bloque_cmd_deploy.index("DUNA_AUTOACTUALIZAR_BEFORE_SHA")
    indice_pull = bloque_cmd_deploy.index('runuser -u "$owner" -- git -C "$REPO" pull --ff-only')
    assert indice_carried < indice_pull
    assert 'autoactualizar "$before"' in bloque_cmd_deploy


def test_dry_run_de_deploy_incluye_el_plan_de_reversion_y_sigue_sin_ejecutar_nada() -> None:
    contenido = _contenido()
    bloque_cmd_deploy = contenido[contenido.index("cmd_deploy() {") : contenido.index("cmd_entrar() {")]
    indice_dry_run = bloque_cmd_deploy.index('if [[ "$dry_run" == "1" ]]')
    indice_fin_dry_run = bloque_cmd_deploy.index("return 0", indice_dry_run)
    bloque_dry_run = bloque_cmd_deploy[indice_dry_run : indice_fin_dry_run + len("return 0")]

    assert "_desc_revertir_despliegue" in bloque_dry_run
    for numero, linea in enumerate(bloque_dry_run.splitlines()[1:-1], start=1):
        despojada = linea.strip()
        if not despojada:
            continue
        assert despojada.startswith("echo "), (
            f"line {numero} of the --dry-run branch is not an echo: {despojada!r}"
        )


def test_desc_revertir_despliegue_menciona_reset_sync_y_nunca_datos_dir_como_borrado() -> None:
    resultado = _source_and_echo("_desc_revertir_despliegue")
    assert resultado.returncode == 0, resultado.stderr
    salida = resultado.stdout
    assert "reset --hard" in salida
    assert "uv sync --frozen" in salida
    assert "healthy" in salida
    assert "STILL UNHEALTHY" in salida
    assert "never touches" in salida


def test_status_reporta_drift_user_y_datos_dir() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_status() {") : contenido.index("cmd_deploy() {")]
    bloque_real = bloque[bloque.index('owner="$(_owner_of "$REPO")"') :]

    assert '_estado_unidad "$UNIDADES_DIR/$unidad" "$REPO/deploy/systemd/$unidad"' in bloque_real
    assert "User=:" in bloque_real
    assert "_user_de_unidad" in bloque_real
    assert "$DATOS_DIR: owner=" in bloque_real
    assert '"$valor" == "failed"' in bloque_real
    assert "_mostrar_registros" in bloque_real


# ---------------------------------------------------------------------------
# `reglas-ver <fuente>` / `reglas <fuente> [--aplicar]` (BUZON-REGLAS-ENTRADA-1)
# ---------------------------------------------------------------------------


def test_reglas_subcomandos_reconocidos() -> None:
    contenido = _contenido()
    assert "reglas-ver)" in contenido
    assert "reglas)" in contenido
    assert "cmd_reglas_ver" in contenido
    assert "cmd_reglas" in contenido
    assert "LIMITE_REGLAS_BYTES" in contenido


@pytest.mark.parametrize(
    "argumentos",
    [
        ("reglas-ver",),
        ("reglas-ver", "legal-duna", "algo-mas"),
        ("reglas-ver", "Mayusculas-No-Validas"),
        ("reglas-ver", "con espacio"),
        ("reglas-ver", "../etc/passwd"),
        ("reglas-ver", "con;punto-y-coma"),
    ],
)
def test_reglas_ver_formas_invalidas_se_rechazan_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_reglas_ver_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid() -> None:
    resultado = _run("reglas-ver", "legal-duna")
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("reglas",),
        ("reglas", "legal-duna", "--aplicar", "algo-mas"),
        ("reglas", "Mayusculas-No-Validas"),
        ("reglas", "legal-duna", "--algo"),
        ("reglas", "legal-duna;rm -rf /"),
    ],
)
def test_reglas_formas_invalidas_se_rechazan_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("reglas", "legal-duna"),
        ("reglas", "legal-duna", "--aplicar"),
    ],
)
def test_reglas_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


def test_cmd_reglas_nunca_usa_eval_ni_cat() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_reglas() {") : contenido.index("_clave_es_secreta() {")]
    assert "eval" not in bloque
    assert not _CAT_REAL.search(bloque)


def test_requiere_reglas_existentes_rechaza_fuente_desconocida(tmp_path: Path) -> None:
    resultado = _source_and_echo("_requiere_reglas_existentes", "no-existe")
    # Runs with $DATOS_DIR pointed at the real fixed constant (no source
    # directory of that name exists in this test environment either), so
    # this only proves the refusal path -- not a real filesystem check.
    assert resultado.returncode != 0
    assert "no such source" in resultado.stderr.lower()


def test_excede_limite_bytes_mide_bytes_no_caracteres() -> None:
    resultado = _source_and_call("_excede_limite_bytes", "0123456789", "10")
    assert "__FALSE__" in resultado.stdout, resultado.stderr  # exactly at the limit

    resultado = _source_and_call("_excede_limite_bytes", "01234567890", "10")
    assert "__TRUE__" in resultado.stdout, resultado.stderr  # one byte over

    # A multi-byte UTF-8 character ("ó", 2 bytes in UTF-8) must count as 2
    # bytes, never 1 -- "nómina" is 6 code points but 7 bytes.
    resultado = _source_and_call("_excede_limite_bytes", "nómina", "6")
    assert "__TRUE__" in resultado.stdout, resultado.stderr


# ---------------------------------------------------------------------------
# `env-tiene <clave>` / `env-set <clave> <valor> [--aplicar]` (same slice)
# ---------------------------------------------------------------------------


def test_env_subcomandos_reconocidos() -> None:
    contenido = _contenido()
    assert "env-tiene)" in contenido
    assert "env-set)" in contenido
    assert "cmd_env_tiene" in contenido
    assert "cmd_env_set" in contenido
    assert "DENYLIST_SECRETO_RE" in contenido
    assert "ENV_PERMITIDAS_INSTALADO" in contenido


@pytest.mark.parametrize(
    "argumentos",
    [
        ("env-tiene",),
        ("env-tiene", "BUZON_ENVIAR_ORIGEN", "algo-mas"),
        ("env-tiene", "clave-minuscula"),
        ("env-tiene", "CLAVE CON ESPACIO"),
        ("env-tiene", "CLAVE;rm -rf /"),
        ("env-tiene", "1_EMPIEZA_CON_NUMERO"),
    ],
)
def test_env_tiene_formas_invalidas_se_rechazan_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


@pytest.mark.parametrize("clave", ["BUZON_ENVIAR_ORIGEN", "FINANZAS_BUZON_TOKEN", "X"])
def test_env_tiene_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(clave: str) -> None:
    # Shape-valid for ANY key, including a secret's own name -- env-tiene
    # itself never prints the value, so this is safe; proven here only by
    # the fact that it passes the argument-shape check and fails on EUID,
    # never on usage.
    resultado = _run("env-tiene", clave)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("env-set",),
        ("env-set", "BUZON_ENVIAR_ORIGEN"),
        ("env-set", "clave-minuscula", "1"),
        ("env-set", "BUZON_ENVIAR_ORIGEN", "1", "--algo"),
        ("env-set", "BUZON_ENVIAR_ORIGEN", "1", "--aplicar", "algo-mas"),
    ],
)
def test_env_set_formas_invalidas_se_rechazan_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("env-set", "BUZON_ENVIAR_ORIGEN", "1"),
        ("env-set", "BUZON_ENVIAR_ORIGEN", "1", "--aplicar"),
        # Shape-valid even for a denylisted key -- the denylist is cmd_env_set's
        # own refusal, checked after this purely-syntactic shape check, same
        # convention as every other subcommand (argument shape before EUID,
        # EUID before any business-logic refusal).
        ("env-set", "FINANZAS_BUZON_TOKEN", "x"),
    ],
)
def test_env_set_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


def test_env_set_valor_con_salto_de_linea_se_rechaza_con_uso() -> None:
    # A literal newline in the value would let it inject a second,
    # unrelated line into the env file -- refused at the shape check,
    # before anything else runs.
    resultado = _run("env-set", "BUZON_ENVIAR_ORIGEN", "1\n0")
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_cmd_env_set_nunca_usa_eval_ni_cat() -> None:
    contenido = _contenido()
    bloque = contenido[
        contenido.index("cmd_env_set() {") : contenido.index("dispatch() {")
    ]
    assert "eval" not in bloque
    assert not _CAT_REAL.search(bloque)


def test_cmd_env_set_revisa_la_lista_negra_antes_que_la_lista_blanca() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_env_set() {") : contenido.index("dispatch() {")]
    indice_denylist = bloque.index("_clave_es_secreta")
    indice_allowlist = bloque.index("_patron_permitido")
    assert indice_denylist < indice_allowlist


@pytest.mark.parametrize(
    "clave,esperado",
    [
        ("FINANZAS_BUZON_TOKEN", True),
        ("BUZON_CLAVE_CIFRADO", True),
        ("BUZON_GRAPH_CLIENT_ID", True),
        ("ALGO_CON_PASSWORD", True),
        ("ALGUNA_API_KEY", True),
        ("DATABASE_DSN", True),
        ("APP_PRIVATE", True),
        ("BUZON_ENVIAR_ORIGEN", False),
        ("BUZON_DATOS", False),
    ],
)
def test_clave_es_secreta_detecta_el_patron_fijo(clave: str, esperado: bool) -> None:
    resultado = _source_and_call("_clave_es_secreta", clave)
    if esperado:
        assert "__TRUE__" in resultado.stdout, resultado.stderr
    else:
        assert "__FALSE__" in resultado.stdout, resultado.stderr


def test_patron_permitido_lee_el_patron_de_una_clave_permitida(tmp_path: Path) -> None:
    archivo = tmp_path / "env-permitidas.json"
    archivo.write_text('{"BUZON_ENVIAR_ORIGEN": "^(0|1)$"}\n', encoding="utf-8")

    resultado = _source_and_echo("_patron_permitido", str(archivo), "BUZON_ENVIAR_ORIGEN")
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.strip() == "^(0|1)$"


def test_patron_permitido_rechaza_clave_no_listada_o_archivo_ausente(tmp_path: Path) -> None:
    archivo = tmp_path / "env-permitidas.json"
    archivo.write_text('{"BUZON_ENVIAR_ORIGEN": "^(0|1)$"}\n', encoding="utf-8")

    resultado = _source_and_echo("_patron_permitido", str(archivo), "OTRA_CLAVE")
    assert resultado.returncode != 0
    assert "not in the allowlist" in resultado.stderr.lower()

    faltante = tmp_path / "no-existe.json"
    resultado = _source_and_echo("_patron_permitido", str(faltante), "BUZON_ENVIAR_ORIGEN")
    assert resultado.returncode != 0
    assert "no such allowlist file" in resultado.stderr.lower()


def test_valor_env_actual_y_env_tiene_clave(tmp_path: Path) -> None:
    archivo = tmp_path / "buzon.env"
    archivo.write_text(
        "# comentario BUZON_ENVIAR_ORIGEN=0\nBUZON_ENVIAR_ORIGEN=1\nOTRA=valor\n", encoding="utf-8"
    )

    resultado = _source_and_echo("_valor_env_actual", str(archivo), "BUZON_ENVIAR_ORIGEN")
    assert resultado.stdout.strip() == "1", resultado.stderr

    resultado = _source_and_call("_env_tiene_clave", str(archivo), "BUZON_ENVIAR_ORIGEN")
    assert "__TRUE__" in resultado.stdout, resultado.stderr

    resultado = _source_and_call("_env_tiene_clave", str(archivo), "NO_DEFINIDA")
    assert "__FALSE__" in resultado.stdout, resultado.stderr

    faltante = tmp_path / "no-existe.env"
    resultado = _source_and_call("_env_tiene_clave", str(faltante), "BUZON_ENVIAR_ORIGEN")
    assert "__FALSE__" in resultado.stdout, resultado.stderr


def test_escribir_env_con_clave_reemplaza_una_sola_linea(tmp_path: Path) -> None:
    archivo = tmp_path / "buzon.env"
    archivo.write_text(
        "BUZON_GRAPH_CLIENT_ID=abc\nBUZON_ENVIAR_ORIGEN=0\n# BUZON_ENVIAR_ORIGEN=viejo-comentario\n",
        encoding="utf-8",
    )

    resultado = _source_and_echo("_escribir_env_con_clave", str(archivo), "BUZON_ENVIAR_ORIGEN", "1")
    assert resultado.returncode == 0, resultado.stderr
    lineas = resultado.stdout.splitlines()
    assert lineas == [
        "BUZON_GRAPH_CLIENT_ID=abc",
        "BUZON_ENVIAR_ORIGEN=1",
        "# BUZON_ENVIAR_ORIGEN=viejo-comentario",
    ]


def test_escribir_env_con_clave_agrega_la_linea_si_falta(tmp_path: Path) -> None:
    archivo = tmp_path / "buzon.env"
    archivo.write_text("BUZON_GRAPH_CLIENT_ID=abc\n", encoding="utf-8")

    resultado = _source_and_echo("_escribir_env_con_clave", str(archivo), "BUZON_ENVIAR_ORIGEN", "1")
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.splitlines() == ["BUZON_GRAPH_CLIENT_ID=abc", "BUZON_ENVIAR_ORIGEN=1"]


# ---------------------------------------------------------------------------
# autoactualizar also installs `env-permitidas.json` (same slice)
# ---------------------------------------------------------------------------


def test_autoactualizar_tambien_compara_env_permitidas() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("autoactualizar() {") : contenido.index("_desc_estado_health() {")]
    assert "cambio_permitidas" in bloque
    assert 'install -o root -g root -m 0644' in bloque
    assert "env-permitidas.json" in bloque


def test_env_permitidas_instalado_es_fijo_y_nunca_viene_de_argv() -> None:
    contenido = _contenido()
    assert (
        'ENV_PERMITIDAS_INSTALADO="/usr/local/sbin/duna-deploy-buzon-env-permitidas.json"' in contenido
    )
    assert not re.search(r'ENV_PERMITIDAS_INSTALADO="?\$[12@]', contenido)


def test_archivo_env_permitidas_existe_y_es_json_valido() -> None:
    archivo = REPO_ROOT / "deploy" / "host" / "env-permitidas.json"
    assert archivo.is_file()
    datos = json.loads(archivo.read_text(encoding="utf-8"))
    assert datos["BUZON_ENVIAR_ORIGEN"] == "^(0|1)$"
    assert datos["BUZON_ENVIAR_ESTADO_CUENTA"] == "^(0|1)$"


# ---------------------------------------------------------------------------
# `BUZON_ENVIAR_ESTADO_CUENTA` allowlisted for `env-set` (BUZON-ESTADO-
# INTERRUPTOR-PERMITIDO-1) -- same pattern as `BUZON_ENVIAR_ORIGEN`, matching
# exactly what `Config` accepts as "on" at the shell-allowlist layer: `0`/`1`
# only, never the wider `"1"`/`"true"` `Config.enviar_estado_cuenta` itself
# tolerates.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("valor", "coincide"),
    [
        ("0", True),
        ("1", True),
        ("2", False),
        ("true", False),
        ("01", False),
        ("", False),
        ("1 ", False),
    ],
)
def test_env_set_estado_cuenta_acepta_0_y_1_y_rechaza_el_resto(valor: str, coincide: bool) -> None:
    archivo = REPO_ROOT / "deploy" / "host" / "env-permitidas.json"
    comando = "source {script}; patron=$({funcion} {archivo} {clave}); [[ {valor} =~ $patron ]]".format(
        script=shlex.quote(str(ENTRY_SCRIPT)),
        funcion="_patron_permitido",
        archivo=shlex.quote(str(archivo)),
        clave=shlex.quote("BUZON_ENVIAR_ESTADO_CUENTA"),
        valor=shlex.quote(valor),
    )
    resultado = subprocess.run([_BASH, "-c", comando], check=False, capture_output=True, text=True)
    assert resultado.returncode == (0 if coincide else 1), resultado.stderr


def test_readme_documenta_reglas_y_env_set() -> None:
    contenido = HOST_README.read_text(encoding="utf-8")
    assert "reglas-ver" in contenido
    assert "env-set" in contenido
    assert "env-permitidas.json" in contenido
    assert (
        "sudo -n /usr/local/sbin/duna-deploy-buzon reglas duna-zoho --aplicar < reglas.json" in contenido
    )


# ---------------------------------------------------------------------------
# `alertas` (BUZON-ALERTA-AUTH-1) -- read-only, no sudoers change: the
# installed rule is a bare script path, so a new subcommand needs none.
# ---------------------------------------------------------------------------


def test_alertas_es_subcomando_reconocido() -> None:
    contenido = _contenido()
    assert "alertas)" in contenido
    assert "cmd_alertas" in contenido
    assert "alertas" in contenido[contenido.index("usage() {") : contenido.index("parse_args() {")]


def test_alertas_rechaza_argumentos() -> None:
    resultado = _run("alertas", "algo-mas")
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_alertas_forma_valida_pasa_el_chequeo_de_forma_y_solo_falla_por_euid() -> None:
    resultado = _run("alertas")
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


def test_cmd_alertas_es_de_solo_lectura_via_systemd_run() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_alertas() {") : contenido.index("cmd_carpetas() {")]
    assert "systemd-run --pipe --quiet --wait --uid=duna --gid=duna" in bloque
    assert "duna_buzon alertas --json" in bloque
    # Read-only: no write, no mv, no install, no logger call inside this
    # function's own body.
    for linea in bloque.splitlines():
        despojada = linea.strip()
        if despojada.startswith("#"):
            continue
        assert "logger -t" not in despojada
        assert not despojada.startswith("mv ")
        assert not despojada.startswith("install ")


def test_fragmento_sudoers_no_necesita_cambio_para_alertas() -> None:
    # The installed sudoers rule is a bare script path with no argument
    # restriction, so adding `alertas` needs no sudoers change at all --
    # the fragment still holds exactly its one rule.
    contenido = SUDOERS_FRAGMENT.read_text(encoding="utf-8")
    lineas = contenido.splitlines()
    assert len(lineas) == 1
    assert lineas[0] == "carlos ALL=(root) NOPASSWD: /usr/local/sbin/duna-deploy-buzon"


# ---------------------------------------------------------------------------
# BUZON-WRAPPER-AYUDA-SEGURA-1 -- `help`/`--help`/`-h` never act, a
# `--dry-run` on every verb that changes anything, `rollback-script` names
# what it restores before acting even with no flag, and an unknown flag
# refuses instead of being silently read as data.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bandera", ["help", "--help", "-h"])
def test_ayuda_de_nivel_superior_no_actua(bandera: str) -> None:
    # Works even though this test process is not root -- help is checked
    # before require_root, root or not.
    resultado = _run(bandera)
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stderr == ""
    assert "usage" in resultado.stdout.lower()


@pytest.mark.parametrize(
    "verbo",
    [
        "status",
        "deploy",
        "entrar",
        "rollback-script",
        "carpetas",
        "fijar-carpetas",
        "registros",
        "rebobinar-cursor",
        "pasada",
        "reglas-ver",
        "reglas",
        "env-tiene",
        "env-set",
        "alertas",
    ],
)
@pytest.mark.parametrize("bandera", ["--help", "-h"])
def test_ayuda_por_verbo_no_actua_ni_requiere_otros_argumentos(verbo: str, bandera: str) -> None:
    # No other argument this verb would otherwise require is given here --
    # proving --help/-h is checked before any shape or business-logic
    # check, for EVERY verb, root or not.
    resultado = _run(verbo, bandera)
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stderr == ""
    assert "usage" in resultado.stdout.lower()


def test_ayuda_de_nivel_superior_se_verifica_antes_de_leer_subcommand() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("parse_args() {") : contenido.index('SUBCOMMAND="$1"')]
    assert "mostrar_ayuda" in bloque


def test_ayuda_por_verbo_se_verifica_antes_del_case_de_subcomandos() -> None:
    contenido = _contenido()
    bloque_parse = contenido[contenido.index("parse_args() {") : contenido.index('case "$SUBCOMMAND" in')]
    # The top-level intercept and the per-verb scan each call mostrar_ayuda
    # once, both before the big subcommand case statement.
    assert bloque_parse.count("mostrar_ayuda") >= 2


def test_texto_uso_es_compartido_por_usage_y_mostrar_ayuda() -> None:
    contenido = _contenido()
    assert "_texto_uso() {" in contenido
    assert "usage() {" in contenido
    assert "mostrar_ayuda() {" in contenido

    indice_usage = contenido.index("usage() {")
    bloque_usage = contenido[indice_usage : contenido.index("}", indice_usage) + 1]
    assert "_texto_uso" in bloque_usage
    assert "exit 2" in bloque_usage

    indice_ayuda = contenido.index("mostrar_ayuda() {")
    bloque_ayuda = contenido[indice_ayuda : contenido.index("}", indice_ayuda) + 1]
    assert "_texto_uso" in bloque_ayuda
    assert "exit 0" in bloque_ayuda


def test_texto_de_ayuda_marca_solo_lectura_y_cambia_algo() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("_texto_uso() {") : contenido.index("mostrar_ayuda() {")]
    assert "READ-ONLY" in bloque
    assert "CHANGES THINGS" in bloque
    for verbo_ro in (
        "status",
        "registros <unidad>",
        "carpetas <id>",
        "reglas-ver <fuente>",
        "env-tiene <clave>",
        "alertas",
    ):
        assert verbo_ro in bloque
    for verbo_cambia in (
        "deploy [--dry-run]",
        "entrar [<id>] [--dry-run]",
        "rollback-script [--dry-run]",
        "fijar-carpetas <id> <carpeta>",
        "fijar-carpetas <id> --todas",
        "rebobinar-cursor <id>",
        "pasada [--aplicar]",
        "reglas <fuente>",
        "env-set <clave>",
    ):
        assert verbo_cambia in bloque


# -- `rollback-script [--dry-run]` --


@pytest.mark.parametrize("argumentos", [("rollback-script", "--dry-run")])
def test_rollback_script_dry_run_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("rollback-script", "--bogus"),
        ("rollback-script", "--dry-run", "extra"),
        ("rollback-script", "--dryrun"),
    ],
)
def test_rollback_script_forma_desconocida_se_rechaza_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_cmd_rollback_script_nombra_lo_que_restaura_antes_de_actuar_y_dry_run_no_instala_nada() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_rollback_script() {") : contenido.index("dispatch() {")]

    indice_preview = bloque.index("would restore")
    indice_dry_run_check = bloque.index('if [[ "$dry_run" == "1" ]]')
    indice_return = bloque.index("return 0", indice_dry_run_check)
    indice_primer_install = bloque.index("install -o root -g root", indice_dry_run_check)

    # The preview lines run unconditionally (no flag or --dry-run alike),
    # strictly before the dry-run check, which itself returns strictly
    # before the real installs.
    assert indice_preview < indice_dry_run_check < indice_return < indice_primer_install


# -- `fijar-carpetas <id> ... [--dry-run]` --


@pytest.mark.parametrize(
    "argumentos",
    [
        ("fijar-carpetas", "legal-duna", "--todas", "--dry-run"),
        ("fijar-carpetas", "legal-duna", "Inbox", "--dry-run"),
        ("fijar-carpetas", "legal-duna", "Inbox", "Archive Folder", "--dry-run"),
    ],
)
def test_fijar_carpetas_dry_run_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("fijar-carpetas", "legal-duna", "--bogus"),
        ("fijar-carpetas", "legal-duna", "Inbox", "--bogus"),
        ("fijar-carpetas", "legal-duna", "--todas", "Inbox", "--dry-run"),
        ("fijar-carpetas", "legal-duna", "--dry-run"),
    ],
)
def test_fijar_carpetas_forma_desconocida_se_rechaza_con_uso(argumentos: tuple[str, ...]) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_cmd_fijar_carpetas_dry_run_no_ejecuta_systemd_run_real() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_fijar_carpetas() {") : contenido.index("cmd_registros() {")]

    indice_dry_run_check = bloque.index('if [[ "$dry_run" == "1" ]]')
    indice_return = bloque.index("return 0", indice_dry_run_check)
    # The real call quotes its --property values; the dry-run preview
    # (built with "${comando[*]}" inside a plain echo string) does not --
    # so this anchor can only match the real, bare systemd-run call.
    indice_real = bloque.index('--property="EnvironmentFile=$ENV_CLIENTE"', indice_return)
    assert indice_dry_run_check < indice_return < indice_real


# -- `entrar [<id>] [--dry-run]` --


@pytest.mark.parametrize(
    "argumentos",
    [
        ("entrar", "--dry-run"),
        ("entrar", "hotmail-carlos", "--dry-run"),
        ("entrar", "--dry-run", "hotmail-carlos"),
    ],
)
def test_entrar_dry_run_pasa_el_chequeo_de_forma_y_solo_falla_por_euid(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 1
    assert "root" in resultado.stderr.lower()
    assert "usage" not in resultado.stderr.lower()


@pytest.mark.parametrize(
    "argumentos",
    [
        ("entrar", "--bogus"),
        ("entrar", "hotmail-carlos", "--bogus"),
        ("entrar", "--dry-run", "--dry-run"),
        # One letter short of --dry-run -- still starts with "--", so it
        # must never be silently accepted as a source id just because it
        # also happens to fit $ID_FUENTE_RE.
        ("entrar", "--dry-ru"),
    ],
)
def test_entrar_bandera_desconocida_se_rechaza_con_uso_nunca_como_id(
    argumentos: tuple[str, ...],
) -> None:
    resultado = _run(*argumentos)
    assert resultado.returncode == 2
    assert "usage" in resultado.stderr.lower()


def test_cmd_entrar_dry_run_no_ejecuta_runuser_real() -> None:
    contenido = _contenido()
    bloque = contenido[contenido.index("cmd_entrar() {") : contenido.index("dispatch() {")]

    indice_dry_run_check = bloque.index('if [[ "$dry_run" == "1" ]]')
    indice_return = bloque.index("return 0", indice_dry_run_check)
    indice_exec_real = bloque.index("exec runuser -u duna", indice_return)
    assert indice_dry_run_check < indice_return < indice_exec_real


# -- `rebobinar-cursor`/`reglas`/`env-set`: unchanged, already preview by
# default (no flag means preview, `--aplicar` writes) -- BUZON-WRAPPER-
# AYUDA-SEGURA-1 adds no new flag to these, only confirms --help works.


def test_rebobinar_cursor_reglas_env_set_siguen_con_vista_previa_por_defecto() -> None:
    contenido = _contenido()
    assert '[[ "$3" == "--aplicar" ]] || usage' in contenido[
        contenido.index("rebobinar-cursor)") : contenido.index("reglas-ver)")
    ]
    assert '[[ "$2" == "--aplicar" ]] || usage' in contenido[
        contenido.index("reglas)\n") : contenido.index("env-tiene)")
    ]
    assert '[[ "$3" == "--aplicar" ]] || usage' in contenido[
        contenido.index("env-set)") : contenido.index("*)\n            usage")
    ]
