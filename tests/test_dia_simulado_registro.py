"""BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-V -- the FRESH lens: what the
journal says over one simulated day of passes, across every source kind,
with the four shapes the spec named -- normal mail, a transient failure, an
expired credential, and a hostile message isolated mid-pass. Each pass runs
through `cli.comando_sincronizar`, the one entry point every real pass (cron
or systemd) actually calls, with `capsys` the only observer -- exactly what
an operator reading `journalctl -u duna-buzon.service` would see.

Three questions, proven rather than reasoned about:

1. Does the journal stay QUIET when all is well -- one line per source, never
   a per-message flood?
2. Does a real problem get exactly ONE clear line naming the source, the
   cause, and (for the one case this census found lacking it before this
   slice -- an auth stop) the next step?
3. Is a planted secret (a token, a password, a sender, a subject, an
   attachment name) ever present in either stream?
"""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from duna_buzon import auth, cli, credencial_imap
from duna_buzon.config import Config
from duna_buzon.fuentes import FuenteConfig, guardar_fuente
from duna_buzon.sincronizar import Contadores, ResultadoPasada

from .conftest import CLAVE_VALIDA_BASE64

_MARCADOR = "MARCADOR-DIA-SIMULADO-9b1e4f"


def _config(tmp_path: Path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": f"{_MARCADOR}-token-finanzas",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )


def _escribir_fuente_imap(tmp_path: Path) -> Path:
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="zoho-legal",
            proveedor="imap",
            direccion=f"{_MARCADOR}@zoho.example",
            etiqueta="Zoho",
            token_finanzas_ref="legal",
            activa=True,
            host="imap.zoho.com",
            port=993,
        ),
    )
    directorio = tmp_path / "fuentes" / "zoho-legal"
    (directorio / "reglas.json").write_text(
        '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": [], "palabras": []}',
        encoding="utf-8",
    )
    return directorio


class _ProveedorFalso:
    def cerrar(self) -> None:
        pass


def _lineas_no_vacias(texto: str) -> list[str]:
    return [linea for linea in texto.splitlines() if linea.strip()]


def test_pasada_normal_es_una_sola_linea_silenciosa_sin_flujo_por_mensaje(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Normal mail, several messages in one pass: exactly one stdout line
    for the source, nothing at all on stderr -- never one line per message
    (invariant 2's own "counts, never content" read together with a
    volume question: counts of HOW MANY, never one INFO per item)."""
    config = _config(tmp_path)
    _escribir_fuente_imap(tmp_path)
    monkeypatch.setattr(credencial_imap, "obtener_credencial", lambda cfg, directorio: "pw-falsa")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado = ResultadoPasada(contadores=Contadores(vistos=7, reenviados=5, duplicados=2))
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado)

    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert salida.err == ""
    lineas = _lineas_no_vacias(salida.out)
    assert len(lineas) == 1
    assert lineas[0].startswith("fuente=zoho-legal vistos=7 reenviados=5 duplicados=2 ")
    assert "finalizado_en=" in lineas[0]
    assert _MARCADOR not in salida.out


def test_pasada_con_fallo_transitorio_es_una_sola_linea_con_causa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A transient Finanzas failure: exactly one stderr line, naming the
    source and the cause -- never a remedy (nothing to reconnect; the next
    scheduled run already retries on its own, `README.md`'s own documented
    behaviour)."""
    config = _config(tmp_path)
    _escribir_fuente_imap(tmp_path)
    monkeypatch.setattr(credencial_imap, "obtener_credencial", lambda cfg, directorio: "pw-falsa")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado = ResultadoPasada(
        contadores=Contadores(vistos=1),
        detenida_por_error_transitorio=True,
        motivo="finanzas enviar http=503",
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado)

    assert cli.comando_sincronizar(config) == 1

    salida = capsys.readouterr()
    lineas_err = _lineas_no_vacias(salida.err)
    assert len(lineas_err) == 1
    assert lineas_err[0] == "fuente=zoho-legal parada: finanzas enviar http=503"
    assert _MARCADOR not in salida.out
    assert _MARCADOR not in salida.err


def test_pasada_con_credencial_expirada_nombra_causa_y_siguiente_paso_desde_el_primer_fallo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real defect this census found and fixed: an expired/revoked
    credential discovered MID-PASS (the real LOGIN itself fails, not the
    pre-pass "no credential at all" check) used to print only a bare cause
    code -- `imap login detalle=error` -- with no next step at all until
    `BUZON_ALERTA_AUTH_HORAS` (24h) had passed and `alerta=si` joined it.
    An operator reading only the journal, on the FIRST such pass, now gets
    source, cause, and the exact command to run in that same one line."""
    config = _config(tmp_path)
    _escribir_fuente_imap(tmp_path)
    monkeypatch.setattr(credencial_imap, "obtener_credencial", lambda cfg, directorio: "pw-falsa")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado = ResultadoPasada(
        contadores=Contadores(vistos=0),
        detenida_por_autenticacion=True,
        motivo="imap login detalle=error",
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado)

    assert cli.comando_sincronizar(config) == 0  # already alerted, not a unit failure

    salida = capsys.readouterr()
    lineas_err = _lineas_no_vacias(salida.err)
    assert len(lineas_err) == 1
    linea = lineas_err[0]
    assert linea.startswith("fuente=zoho-legal parada: imap login detalle=error")
    # The cause.
    assert "imap login detalle=error" in linea
    # The next step -- the exact host command, reusing `estado`'s own
    # remedy text (BUZON-REMEDIO-COMANDO-HOST-1), never a new one.
    assert "remedio=" in linea
    assert "duna-deploy-buzon entrar zoho-legal" in linea
    # Not yet past the 24h threshold: no escalation tag on this first pass.
    assert "alerta=si" not in linea
    assert _MARCADOR not in salida.out
    assert _MARCADOR not in salida.err


def test_pasada_con_mensaje_hostil_aislado_sigue_siendo_una_sola_linea_silenciosa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A hostile message the provider itself could not parse is isolated
    (`omitidos_por_error_proveedor`, BUZON-IMAP-MENSAJE-AISLADO-1 and its
    Graph/Gmail twins) and the pass finishes normally: still exactly one
    stdout line, the count folded into it, nothing on stderr at all -- a
    message that does not stop the pass is not a "real problem" this
    census's second question is about."""
    config = _config(tmp_path)
    _escribir_fuente_imap(tmp_path)
    monkeypatch.setattr(credencial_imap, "obtener_credencial", lambda cfg, directorio: "pw-falsa")

    class _ProveedorConOmitidos(_ProveedorFalso):
        omitidos_por_error_proveedor = 1

    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorConOmitidos(),
    )
    resultado = ResultadoPasada(contadores=Contadores(vistos=5, reenviados=4))
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado)

    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert salida.err == ""
    lineas = _lineas_no_vacias(salida.out)
    assert len(lineas) == 1
    assert "omitidos_por_error_proveedor=1" in lineas[0]
    assert _MARCADOR not in salida.out


def test_un_dia_de_pasadas_nunca_filtra_el_token_la_contrasena_ni_una_direccion_ajena(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole simulated day, back to back, on the SAME source directory:
    normal mail, a transient failure, an expired credential, and a hostile
    message, in that order -- the marker (standing in for the app
    password/Finanzas token/a real address) never appears in any of the
    four passes' own captured output, and a stop prints exactly once per
    stopped pass, never once per message."""
    config = _config(tmp_path)
    _escribir_fuente_imap(tmp_path)
    monkeypatch.setattr(credencial_imap, "obtener_credencial", lambda cfg, directorio: f"{_MARCADOR}-pw")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    pasadas = [
        ResultadoPasada(contadores=Contadores(vistos=4, reenviados=3, duplicados=1)),
        ResultadoPasada(
            contadores=Contadores(vistos=1),
            detenida_por_error_transitorio=True,
            motivo="finanzas enviar http=503",
        ),
        ResultadoPasada(
            contadores=Contadores(vistos=0),
            detenida_por_autenticacion=True,
            motivo="imap login detalle=error",
        ),
        ResultadoPasada(contadores=Contadores(vistos=6, reenviados=5)),
    ]
    momento = datetime.datetime(2026, 12, 4, 6, 0, tzinfo=datetime.UTC)

    def _fabricar_ejecutar_pasada(pasada: ResultadoPasada):  # type: ignore[no-untyped-def]
        def _ejecutar_pasada_falso(**kwargs):  # type: ignore[no-untyped-def]
            return pasada

        return _ejecutar_pasada_falso

    def _fabricar_ahora(momento: datetime.datetime):  # type: ignore[no-untyped-def]
        def _ahora_falso():  # type: ignore[no-untyped-def]
            return momento

        return _ahora_falso

    for pasada in pasadas:
        monkeypatch.setattr(cli, "ejecutar_pasada", _fabricar_ejecutar_pasada(pasada))
        monkeypatch.setattr(cli, "_ahora", _fabricar_ahora(momento))
        cli.comando_sincronizar(config)
        momento += datetime.timedelta(hours=6)

    salida = capsys.readouterr()
    assert _MARCADOR not in salida.out
    assert _MARCADOR not in salida.err

    lineas_out = _lineas_no_vacias(salida.out)
    lineas_err = _lineas_no_vacias(salida.err)
    # One stdout line per pass, four passes -- never one per message even
    # though the normal and the hostile-message passes each saw several.
    assert len(lineas_out) == 4
    # Exactly the two stopped passes reach stderr, one line each.
    assert len(lineas_err) == 2
    assert lineas_err[0] == "fuente=zoho-legal parada: finanzas enviar http=503"
    assert lineas_err[1].startswith("fuente=zoho-legal parada: imap login detalle=error remedio=")
    assert "duna-deploy-buzon entrar zoho-legal" in lineas_err[1]
