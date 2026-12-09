from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

import pytest

import httpx

from duna_buzon import alerta as modulo_alerta
from duna_buzon import auth, cli, credencial_imap, cripto
from duna_buzon.config import Config
from duna_buzon.cuenta import CuentaPullError, FuenteCuenta
from duna_buzon.fuentes import FuenteConfig, cargar_fuente, guardar_fuente

from .conftest import CLAVE_VALIDA_BASE64


def _config(tmp_path: Path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )


def _config_con_origen(tmp_path: Path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
            "BUZON_ENVIAR_ORIGEN": "1",
        }
    )


def _escribir_fuente(
    tmp_path: Path,
    *,
    id: str = "hotmail-carlos",
    proveedor: str = "microsoft",
    direccion: str = "carlos@hotmail.com",
    etiqueta: str = "Hotmail",
    token_finanzas_ref: str = "carlos",
    activa: bool = True,
    host: str | None = None,
    port: int | None = None,
    carpetas: tuple[str, ...] | None = None,
) -> Path:
    if proveedor == "imap":
        host = host or "imap.zoho.com"
        port = port or 993
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id=id,
            proveedor=proveedor,  # type: ignore[arg-type]
            direccion=direccion,
            etiqueta=etiqueta,
            token_finanzas_ref=token_finanzas_ref,
            activa=activa,
            host=host,
            port=port,
            carpetas=carpetas,
        ),
    )
    return tmp_path / "fuentes" / id


def _escribir_reglas_vacias(directorio: Path) -> None:
    (directorio / "reglas.json").write_text(
        '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": [], "palabras": []}',
        encoding="utf-8",
    )


def test_estado_sin_nada_todavia_es_saludable(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr()
    assert "cursor=none" in salida.out


def test_estado_reporta_cursor_y_la_ultima_pasada(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    import datetime

    from duna_buzon import cursor as modulo_cursor

    directorio = _escribir_fuente(tmp_path)
    modulo_cursor.guardar_cursor(str(directorio), datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC))
    cripto.escribir_archivo_sensible(directorio / cli.NOMBRE_ARCHIVO_ESTADO, b"vistos=1 reenviados=1")

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr()
    assert "fuente=hotmail-carlos cursor=2026-03-01" in salida.out
    assert "fuente=hotmail-carlos vistos=1 reenviados=1" in salida.out


def test_estado_fuente_nunca_entrada_sugiere_entrar(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # BUZON-ESTADO-FUENTE-NUEVA-NUDGE-1 -- a source with no cursor AND no
    # credencial.bin never even ran `entrar`; the next step is that, not
    # `sincronizar`.
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos")

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos cursor=none" in salida
    assert "fuente=hotmail-carlos siguiente: ejecute 'entrar --fuente hotmail-carlos' para firmar" in salida
    assert "sincronizar" not in salida


def test_estado_fuente_entrada_pero_sin_sincronizar_sugiere_sincronizar(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path, id="hotmail-carlos")
    cripto.escribir_archivo_sensible(
        directorio / "credencial.bin", cripto.cifrar(b"{}", config.clave_cifrado)
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos cursor=none" in salida
    assert "fuente=hotmail-carlos siguiente: ejecute 'sincronizar' para la primera pasada" in salida
    assert "entrar" not in salida


def test_estado_fuente_de_cuenta_sin_sincronizar_sugiere_sincronizar(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A `origen="cuenta"` source never has a `credencial.bin` at all --
    # `entrar` is never its next step.
    config = _config(tmp_path)
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-abc123",
            proveedor="microsoft",
            direccion="carlos@outlook.com",
            etiqueta="carlos@outlook.com",
            token_finanzas_ref="carlos",
            activa=True,
            origen="cuenta",
        ),
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=cuenta-abc123 siguiente: ejecute 'sincronizar' para la primera pasada" in salida
    assert "entrar" not in salida


def test_estado_con_clave_equivocada_falla(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    otra_clave = bytes((b + 1) % 256 for b in config.clave_cifrado)
    directorio = _escribir_fuente(tmp_path)
    cripto.escribir_archivo_sensible(directorio / "credencial.bin", cripto.cifrar(b"{}", otra_clave))

    assert cli.comando_estado(config) == 1
    salida = capsys.readouterr()
    assert "fuente=hotmail-carlos" in salida.err
    assert "key" in salida.err.lower()


def _agregar_pasada_historial(
    directorio: Path,
    *,
    finalizado_en: str,
    vistos: int = 0,
    errors: str | None = None,
    leyo_buzon: bool | None = None,
    rechazo_permanente: bool = False,
) -> None:
    from duna_buzon import historial

    historial.agregar_pasada(
        str(directorio),
        historial.RegistroPasada(
            finalizado_en=finalizado_en,
            vistos=vistos,
            reenviados=vistos,
            duplicados=0,
            omitidos=0,
            errors=errors,
            leyo_buzon=leyo_buzon,
            rechazo_permanente=rechazo_permanente,
        ),
    )


def test_estado_sin_historial_no_muestra_tabla(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # BUZON-ESTADO-HISTORIAL-PASADAS-1 -- a source that never ran a second
    # pass has no PREVIOUS pass to show; "no history yet" is silence, not
    # an empty table.
    config = _config(tmp_path)
    _escribir_fuente(tmp_path)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "historial" not in salida


def test_estado_una_sola_pasada_es_la_de_hoy_sin_tabla(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Exactly one recorded pass is "today"'s own -- already shown via
    # estado.json -- so the table has nothing to add.
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-19T10:00:00Z", vistos=3)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "historial" not in salida


def test_estado_muestra_las_pasadas_previas_mas_recientes_primero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    for n in range(1, 4):
        _agregar_pasada_historial(directorio, finalizado_en=f"2026-11-{n:02d}T10:00:00Z", vistos=n)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    lineas = [l for l in salida.splitlines() if "fuente=hotmail-carlos historial " in l]
    # Pass 3 is "today" (the latest) and is never in the table; passes 1
    # and 2 are PREVIOUS, most recent (2) printed first.
    assert len(lineas) == 2
    assert "2026-11-02T10:00:00Z" in lineas[0]
    assert "vistos=2" in lineas[0]
    assert "2026-11-01T10:00:00Z" in lineas[1]
    assert "vistos=1" in lineas[1]
    assert "2026-11-03T10:00:00Z" not in salida


def test_estado_tabla_lleva_el_motivo_de_una_pasada_fallida(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _agregar_pasada_historial(
        directorio, finalizado_en="2026-11-01T10:00:00Z", vistos=0, errors="finanzas enviar http=500"
    )
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-02T10:00:00Z", vistos=5)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "errors=finanzas enviar http=500" in salida


def test_estado_pasada_sin_error_muestra_un_guion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-01T10:00:00Z", vistos=1)
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-02T10:00:00Z", vistos=2)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "errors=-" in salida


def test_estado_respeta_el_numero_predeterminado_de_pasadas(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    # PASADAS_PREDETERMINADAS previous passes, plus one more that is "today".
    for n in range(1, cli.PASADAS_PREDETERMINADAS + 2):
        _agregar_pasada_historial(directorio, finalizado_en=f"2026-11-{n:02d}T10:00:00Z", vistos=n)

    assert cli.comando_estado(config) == 0
    lineas = [
        l for l in capsys.readouterr().out.splitlines() if "fuente=hotmail-carlos historial " in l
    ]
    assert len(lineas) == cli.PASADAS_PREDETERMINADAS


def test_estado_pasadas_amplia_mas_alla_del_predeterminado(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon import historial

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    for n in range(1, historial.CAPACIDAD + 1):
        _agregar_pasada_historial(directorio, finalizado_en=f"2026-11-{n:02d}T10:00:00Z", vistos=n)

    assert cli.comando_estado(config, pasadas=historial.CAPACIDAD) == 0
    lineas = [
        l for l in capsys.readouterr().out.splitlines() if "fuente=hotmail-carlos historial " in l
    ]
    # One entry (the latest) is "today", never in the table -- the cap
    # bounds storage, not how many of the remaining previous passes show.
    assert len(lineas) == historial.CAPACIDAD - 1


def test_estado_pasadas_mas_alla_del_tope_se_limita_a_lo_disponible(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon import historial

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    for n in range(1, 4):
        _agregar_pasada_historial(directorio, finalizado_en=f"2026-11-{n:02d}T10:00:00Z", vistos=n)

    assert cli.comando_estado(config, pasadas=historial.CAPACIDAD * 5) == 0
    lineas = [
        l for l in capsys.readouterr().out.splitlines() if "fuente=hotmail-carlos historial " in l
    ]
    assert len(lineas) == 2


def test_estado_pasadas_cero_no_muestra_tabla(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    for n in range(1, 4):
        _agregar_pasada_historial(directorio, finalizado_en=f"2026-11-{n:02d}T10:00:00Z", vistos=n)

    assert cli.comando_estado(config, pasadas=0) == 0
    assert "historial" not in capsys.readouterr().out


def test_estado_linea_de_historial_corrupta_se_descarta_con_una_nota(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from duna_buzon import historial

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)

    def _linea(vistos: int, finalizado_en: str) -> str:
        return json.dumps(
            {
                "finalizado_en": finalizado_en,
                "vistos": vistos,
                "reenviados": vistos,
                "duplicados": 0,
                "omitidos": 0,
                "errors": None,
            }
        )

    # Written directly to the file (never through `agregar_pasada`, which
    # would self-heal the corrupt line away before `estado` ever reads it)
    # -- a valid pass, a corrupt line, then another valid (the "today")
    # pass.
    (directorio / historial.NOMBRE_ARCHIVO).write_text(
        _linea(1, "2026-11-01T10:00:00Z")
        + "\n"
        + "esto no es json\n"
        + _linea(2, "2026-11-02T10:00:00Z")
        + "\n",
        encoding="utf-8",
    )

    # The corrupt line must not fail the command, and the valid pass
    # around it still shows.
    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr()
    assert "1 linea(s) descartada(s)" in salida.err
    assert "fuente=hotmail-carlos" in salida.err
    assert "vistos=1" in salida.out


# ---------------------------------------------------------------------------
# `estado` shows today's own running total, surviving `historial.jsonl`'s
# own 20-pass window (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-H)
# ---------------------------------------------------------------------------


def test_estado_sin_total_diario_no_muestra_la_linea_de_hoy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path)

    assert cli.comando_estado(config) == 0
    assert "hoy(" not in capsys.readouterr().out


def test_estado_muestra_el_total_diario_de_hoy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon import historial as modulo_historial

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    monkeypatch.setattr(
        cli, "_ahora", lambda: datetime.datetime(2026, 12, 4, 12, 0, tzinfo=datetime.UTC)
    )
    modulo_historial.acumular_total_diario(
        str(directorio),
        modulo_historial.RegistroPasada(
            finalizado_en="2026-12-04T09:00:00Z",
            vistos=3,
            reenviados=2,
            duplicados=1,
            omitidos=0,
        ),
        fecha="2026-12-04",
    )
    modulo_historial.acumular_total_diario(
        str(directorio),
        modulo_historial.RegistroPasada(
            finalizado_en="2026-12-04T09:10:00Z",
            vistos=1,
            reenviados=1,
            duplicados=0,
            omitidos=1,
        ),
        fecha="2026-12-04",
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert (
        "fuente=hotmail-carlos hoy(2026-12-04) vistos=4 reenviados=3 duplicados=1 ya_enviados=0 "
        "omitidos=1 pasadas=2"
        in salida
    )


def test_estado_total_diario_de_ayer_no_se_muestra_como_si_fuera_hoy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A source stuck for days (dead credential, mailbox gone quiet) still
    # has YESTERDAY's own total on disk -- showing it labelled "hoy" would
    # claim activity that never happened; the ALERTA/silence line above
    # already explains why there is nothing for today.
    from duna_buzon import historial as modulo_historial

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    monkeypatch.setattr(
        cli, "_ahora", lambda: datetime.datetime(2026, 12, 4, 12, 0, tzinfo=datetime.UTC)
    )
    modulo_historial.acumular_total_diario(
        str(directorio),
        modulo_historial.RegistroPasada(
            finalizado_en="2026-12-03T09:00:00Z", vistos=9, reenviados=9, duplicados=0, omitidos=0
        ),
        fecha="2026-12-03",
    )

    assert cli.comando_estado(config) == 0
    assert "hoy(" not in capsys.readouterr().out


def test_total_diario_persistido_tras_una_pasada_real(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """End to end through `comando_sincronizar`: a real pass's own counts
    land in `total_diario.json`, and `estado` reads them back on the very
    next run -- no separate wiring needed between the two commands."""
    from duna_buzon import historial as modulo_historial
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    momento = datetime.datetime(2026, 12, 4, 9, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: momento)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado_falso = ResultadoPasada(contadores=Contadores(vistos=2, reenviados=2), motivo=None)
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)

    assert cli.comando_sincronizar(config) == 0
    capsys.readouterr()

    total = modulo_historial.cargar_total_diario(str(directorio))
    assert total is not None
    assert (total.fecha, total.vistos, total.reenviados, total.pasadas) == ("2026-12-04", 2, 2, 1)

    assert cli.comando_estado(config) == 0
    assert "fuente=hotmail-carlos hoy(2026-12-04) vistos=2 reenviados=2" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# `total_diario.json` is keyed by Bogota's own calendar date, never UTC's
# (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP) -- Colombia is UTC-05:00 with
# no DST, so from 19:00 Bogota time onward UTC's own date already reads as
# tomorrow.
# ---------------------------------------------------------------------------


def test_fecha_negocio_antes_de_las_19_bogota_coincide_con_la_utc() -> None:
    # Bogota 18:30 on the 4th == UTC 23:30 on the 4th -- both still read
    # the 4th; the two schemes agree for all but the last 5 hours of the
    # Bogota day.
    momento = datetime.datetime(2026, 12, 4, 23, 30, tzinfo=datetime.UTC)
    assert cli._fecha_negocio(momento) == "2026-12-04"


def test_fecha_negocio_despues_de_las_19_bogota_sigue_siendo_hoy() -> None:
    # Bogota 21:00 on the 4th == UTC 02:00 on the 5th -- UTC's own date has
    # already rolled to the 5th, but Bogota's business day is still the
    # 4th; this is the exact mislabeling this slice fixes.
    momento = datetime.datetime(2026, 12, 5, 2, 0, tzinfo=datetime.UTC)
    assert cli._fecha_negocio(momento) == "2026-12-04"


def test_total_diario_pasada_despues_de_las_19_bogota_cuenta_para_hoy_bogota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """End to end through `comando_sincronizar`: a pass that finishes at
    UTC 02:00 on the 5th (Bogota 21:00 on the 4th, still the 4th's own
    business day) must land in `total_diario.json` under `fecha=2026-12-04`,
    never `2026-12-05` -- the old UTC-keyed bug this slice fixes."""
    from duna_buzon import historial as modulo_historial
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    momento = datetime.datetime(2026, 12, 5, 2, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: momento)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado_falso = ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1), motivo=None)
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)

    assert cli.comando_sincronizar(config) == 0
    capsys.readouterr()

    total = modulo_historial.cargar_total_diario(str(directorio))
    assert total is not None
    assert (total.fecha, total.vistos, total.reenviados, total.pasadas) == ("2026-12-04", 1, 1, 1)


def test_entrar_delega_en_auth_entrar_con_la_sola_fuente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    llamado_con: list[tuple[Config, str]] = []

    def falso_entrar(cfg: Config, directorio_fuente: str) -> None:
        llamado_con.append((cfg, directorio_fuente))

    monkeypatch.setattr(auth, "entrar", falso_entrar)
    assert cli.comando_entrar(config, None) == 0
    assert llamado_con == [(config, str(directorio))]


def test_entrar_sobre_microsoft_con_codigo_vencido_es_error_sin_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path)

    def falso_entrar(cfg: Config, directorio_fuente: str) -> None:
        raise auth.FlujoExpiradoError("el codigo expiro: ejecute el mismo comando otra vez")

    monkeypatch.setattr(auth, "entrar", falso_entrar)
    assert cli.comando_entrar(config, None) == 1
    assert "el codigo expiro" in capsys.readouterr().err


def test_entrar_sobre_microsoft_rechazado_es_error_sin_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path)

    def falso_entrar(cfg: Config, directorio_fuente: str) -> None:
        raise auth.FlujoRechazadoError("AADSTS70015: this request was denied")

    monkeypatch.setattr(auth, "entrar", falso_entrar)
    assert cli.comando_entrar(config, None) == 1
    assert "AADSTS70015" in capsys.readouterr().err


def test_entrar_sin_fuente_y_varias_configuradas_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos")
    _escribir_fuente(tmp_path, id="gmail-carlos", proveedor="imap")

    assert cli.comando_entrar(config, None) == 1
    assert "--fuente" in capsys.readouterr().err


def test_entrar_con_id_desconocido_es_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path)

    assert cli.comando_entrar(config, "no-existe") == 1
    assert "no-existe" in capsys.readouterr().err


def test_entrar_sobre_fuente_imap_delega_en_credencial_imap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path,
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        host="imap.zoho.com",
        port=993,
    )
    llamado_con: list[tuple[Config, str, str, int, str]] = []

    def falso_entrar(cfg: Config, directorio_fuente: str, *, host: str, puerto: int, usuario: str) -> None:
        llamado_con.append((cfg, directorio_fuente, host, puerto, usuario))

    monkeypatch.setattr(credencial_imap, "entrar", falso_entrar)
    assert cli.comando_entrar(config, "legal-duna") == 0
    assert llamado_con == [(config, str(directorio), "imap.zoho.com", 993, "legal@duna.solutions")]


def test_entrar_sobre_fuente_imap_con_login_invalido_es_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(
        tmp_path,
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        host="imap.zoho.com",
        port=993,
    )

    def falso_entrar(cfg: Config, directorio_fuente: str, *, host: str, puerto: int, usuario: str) -> None:
        raise credencial_imap.VerificacionLoginError("IMAP4.error")

    monkeypatch.setattr(credencial_imap, "entrar", falso_entrar)
    assert cli.comando_entrar(config, "legal-duna") == 1
    assert "imap login failed" in capsys.readouterr().err


def _falso_entrar_que_guarda_credencial(cfg: Config, directorio_fuente: str, *, host: str, puerto: int, usuario: str) -> None:
    """Stands in for the real network-reaching `credencial_imap.entrar` in
    tests below: simulates a successful login by writing the same
    encrypted credential the real one would have, so the post-login
    carpetas check (`_verificar_carpetas_tras_entrar`) has something to
    decrypt."""
    cripto.escribir_archivo_sensible(
        Path(directorio_fuente) / "credencial.bin",
        cripto.cifrar(b"app-password", cfg.clave_cifrado),
    )


def test_entrar_sobre_fuente_imap_con_carpetas_sin_coincidencia_es_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-W -- a typo'd (or stale)
    `--carpeta` value writes and signs in cleanly today, then reads
    nothing from this source, forever, every pass, with no signal until
    the silence alert fires a day later. `entrar` now catches it right
    here, at connect time."""
    from duna_buzon.cliente_imap import ClienteImap

    from .test_cliente_imap import _CarpetaFalsa, _ServidorImapFalso, _conectar_a

    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path,
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        host="imap.zoho.com",
        port=993,
        carpetas=("Lega",),  # typo -- the real folder is "Legal"
    )
    monkeypatch.setattr(credencial_imap, "entrar", _falso_entrar_que_guarda_credencial)

    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={})
    legal = _CarpetaFalsa(nombre="Legal", mensajes={})
    with _ServidorImapFalso(carpetas=[inbox, legal]) as servidor:
        monkeypatch.setattr(
            cli,
            "ClienteImap",
            lambda **kwargs: ClienteImap(**{**kwargs, "construir_conexion": _conectar_a(servidor)}),
        )
        assert cli.comando_entrar(config, "legal-duna") == 1

    salida = capsys.readouterr().err
    assert "matches no folder" in salida
    assert "legal-duna" in salida
    assert "fijar-carpetas" in salida
    # The login itself was genuinely valid -- the credential stays stored.
    assert (directorio / "credencial.bin").is_file()


def test_entrar_sobre_fuente_imap_con_carpetas_que_coinciden_es_exitoso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.cliente_imap import ClienteImap

    from .test_cliente_imap import _CarpetaFalsa, _ServidorImapFalso, _conectar_a

    config = _config(tmp_path)
    _escribir_fuente(
        tmp_path,
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        host="imap.zoho.com",
        port=993,
        carpetas=("Legal",),
    )
    monkeypatch.setattr(credencial_imap, "entrar", _falso_entrar_que_guarda_credencial)

    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={})
    legal = _CarpetaFalsa(nombre="Legal", mensajes={})
    with _ServidorImapFalso(carpetas=[inbox, legal]) as servidor:
        monkeypatch.setattr(
            cli,
            "ClienteImap",
            lambda **kwargs: ClienteImap(**{**kwargs, "construir_conexion": _conectar_a(servidor)}),
        )
        assert cli.comando_entrar(config, "legal-duna") == 0
    assert capsys.readouterr().err == ""


def test_entrar_sobre_fuente_imap_con_carpetas_y_chequeo_posterior_roto_sigue_exitoso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A connection-level hiccup on this SECOND, best-effort connection --
    right after the login that just succeeded -- never turns an otherwise
    successful `entrar` into a failure: the carpetas check is a diagnostic,
    not a requirement."""
    from duna_buzon.cliente_imap import ClienteImapErrorTransitorio

    config = _config(tmp_path)
    _escribir_fuente(
        tmp_path,
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        host="imap.zoho.com",
        port=993,
        carpetas=("Legal",),
    )
    monkeypatch.setattr(credencial_imap, "entrar", _falso_entrar_que_guarda_credencial)

    class _ClienteRoto:
        def __init__(self, **kwargs: object) -> None:
            pass

        def listar_carpetas_con_estado(self) -> list[tuple[str, tuple[str, ...], bool]]:
            raise ClienteImapErrorTransitorio("conectar", detalle="ConnectionRefusedError")

    monkeypatch.setattr(cli, "ClienteImap", _ClienteRoto)
    assert cli.comando_entrar(config, "legal-duna") == 0
    assert capsys.readouterr().err == ""


def test_entrar_con_pase_vivo_ya_corriendo_no_escribe_la_credencial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AK -- `entrar` must be refused,
    the same clean, non-blocking way `comando_sincronizar` already refuses
    itself, while a `sincronizar` pass (the timer's own, or another manual
    run) still holds the pass lock: a concurrent device-code sign-in and that
    pass's own silent token refresh for the SAME Microsoft source both read
    then write the SAME `credencial.bin`, and whichever write lands last
    silently discards the other's. `bloqueo.py` is exercised for real here,
    not monkeypatched, and the held lock's own pid is THIS test process's --
    genuinely alive -- so `auth.entrar` must never even be called."""
    from duna_buzon import bloqueo

    config = _config(tmp_path)
    _escribir_fuente(tmp_path)

    llamado_con: list[tuple[Config, str]] = []

    def _entrar_no_debe_llamarse(cfg: Config, directorio_fuente: str) -> None:
        llamado_con.append((cfg, directorio_fuente))

    monkeypatch.setattr(auth, "entrar", _entrar_no_debe_llamarse)

    bloqueo.adquirir_bloqueo_pasada(config.directorio_datos)
    try:
        assert cli.comando_entrar(config, None) == 1
        salida = capsys.readouterr()
        assert "another sincronizar pass is already running" in salida.err
        assert str(os.getpid()) in salida.err
    finally:
        bloqueo.liberar_bloqueo_pasada(config.directorio_datos)

    assert llamado_con == []


def test_entrar_libera_el_bloqueo_al_terminar_asi_sincronizar_corre_despues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon import bloqueo

    config = _config(tmp_path)
    _escribir_fuente(tmp_path)
    monkeypatch.setattr(auth, "entrar", lambda cfg, directorio_fuente: None)

    assert cli.comando_entrar(config, None) == 0
    assert not (tmp_path / bloqueo.NOMBRE_ARCHIVO).exists()


def test_sincronizar_sin_fuentes_activas_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    assert cli.comando_sincronizar(config) == 1
    assert "no active sources" in capsys.readouterr().err


def test_sincronizar_repara_permisos_antes_de_la_pasada_e_imprime_la_linea(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # BUZON-PERMISOS-EXISTENTES-1 -- the repair runs even when there is
    # nothing else for this pass to do (no active sources), and prints
    # ONLY when something was actually tightened.
    config = _config(tmp_path)
    monkeypatch.setattr(
        cripto,
        "reparar_permisos_datos",
        lambda _: cripto.ResultadoReparacionPermisos(directorios=2, archivos=3, fallos=0),
    )

    assert cli.comando_sincronizar(config) == 1
    salida = capsys.readouterr()
    assert "permisos: directorios=2 archivos=3" in salida.out
    assert "no active sources" in salida.err


def test_sincronizar_no_imprime_permisos_cuando_nada_se_corrigio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(
        cripto,
        "reparar_permisos_datos",
        lambda _: cripto.ResultadoReparacionPermisos(directorios=0, archivos=0, fallos=0),
    )

    cli.comando_sincronizar(config)
    salida = capsys.readouterr()
    assert "permisos:" not in salida.out
    assert "permisos:" not in salida.err


def test_sincronizar_permisos_con_fallos_los_registra_en_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(
        cripto,
        "reparar_permisos_datos",
        lambda _: cripto.ResultadoReparacionPermisos(directorios=0, archivos=0, fallos=2),
    )

    cli.comando_sincronizar(config)
    salida = capsys.readouterr()
    assert "permisos: fallos=2" in salida.err


def test_estado_repara_permisos_e_imprime_la_linea(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # BUZON-PERMISOS-EXISTENTES-1 -- `estado` is the one subcommand
    # `deploy`'s own health check already runs as `duna`
    # (`_chequear_salud`, deploy/host/duna-deploy-buzon), so the repair
    # runs there too, with no change to the entry script itself.
    config = _config(tmp_path)
    monkeypatch.setattr(
        cripto,
        "reparar_permisos_datos",
        lambda _: cripto.ResultadoReparacionPermisos(directorios=1, archivos=1, fallos=0),
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr()
    assert "permisos: directorios=1 archivos=1" in salida.out


def test_estado_imprime_permisos_por_fuente(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], no_es_windows: None
) -> None:
    """BUZON-ESTADO-UNIDAD-HONESTA-1 -- one line per source, naming its own
    directory's mode and owner and a count of files under it NOT at 0600,
    so read-only can be confirmed on the host without a hand `stat`."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    cripto.escribir_archivo_sensible(directorio / "credencial.bin", b"contenido")
    archivo_suelto = directorio / "legado.bin"
    archivo_suelto.write_bytes(b"x")
    os.chmod(archivo_suelto, 0o644)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos permisos directorio=0700 propietario=" in salida
    assert "archivos_no_0600=1" in salida


def test_estado_imprime_permisos_por_fuente_en_windows_no_revienta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos permisos directorio=" in salida
    assert "archivos_no_0600=" in salida


def test_sincronizar_sin_cuenta_no_es_fallo_del_pase_y_nunca_toca_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-ESTADO-UNIDAD-HONESTA-1 -- an auth stop that needs `entrar` is
    already alerted (`alertas --json`, the Cuenta heartbeat), so it no
    longer fails the unit's own exit code -- it is still printed and
    marked exactly as before."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _escribir_reglas_vacias(directorio)

    def falso_obtener_token(cfg: Config, directorio_fuente: str):  # type: ignore[no-untyped-def]
        raise auth.SinCuentaError("no account is signed in: run entrar")

    monkeypatch.setattr(auth, "obtener_token", falso_obtener_token)

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "entrar" in salida.err
    assert "fuente=hotmail-carlos" in salida.err


def _escribir_fuente_y_reglas(tmp_path: Path) -> Path:
    directorio = _escribir_fuente(tmp_path)
    _escribir_reglas_vacias(directorio)
    return directorio


class _ProveedorFalso:
    def cerrar(self) -> None:
        pass


class _ProveedorFalsoConCarpetas:
    """BUZON-SILENCIO-SIN-CORREO-NUEVO-1 -- stands in for `ClienteImap`
    whenever a test needs `_ejecutar_una_fuente` to see a per-folder
    UIDNEXT map after the pass, the same way `_ProveedorFalso` stands in
    for a provider with no such concept at all."""

    def __init__(self, carpetas_uidnext: dict[str, int]) -> None:
        self.carpetas_uidnext = carpetas_uidnext

    def cerrar(self) -> None:
        pass


class _ProveedorFalsoConCarpetasSinCoincidencia:
    """BUZON-CARPETAS-RENOMBRADA-TRAS-SYNC-1 -- stands in for `ClienteImap`
    whenever a test needs `_ejecutar_una_fuente` to see which configured
    `--carpeta` entries matched nothing THIS pass, the same way
    `_ProveedorFalsoConCarpetas` stands in for the UIDNEXT map above."""

    def __init__(self, faltantes: tuple[str, ...]) -> None:
        self._faltantes = faltantes
        self.carpetas_uidnext: dict[str, int] = {}

    def carpetas_configuradas_sin_coincidencia(self) -> tuple[str, ...]:
        return self._faltantes

    def cerrar(self) -> None:
        pass


class _ProveedorFalsoConMarcaBuzon:
    """BUZON-SILENCIO-INFO-GMAIL-GRAPH-1 -- stands in for `GmailClient`/
    `GraphClient`: no folder-watermark byproduct of its own (unlike
    `_ProveedorFalsoConCarpetas`), only a `medir_marca_buzon` method
    `_ejecutar_una_fuente` must call once per pass, right after
    `ejecutar_pasada` returns and before `cerrar()`."""

    def __init__(self, marca: dict[str, str], *, falla: bool = False) -> None:
        self._marca = marca
        self._falla = falla
        self.carpetas_uidnext: dict[str, str] = {}
        self.marca_buzon_fallo = 0
        self.veces_llamado = 0

    def medir_marca_buzon(self) -> None:
        self.veces_llamado += 1
        if self._falla:
            self.carpetas_uidnext = {}
            self.marca_buzon_fallo = 1
        else:
            self.carpetas_uidnext = self._marca

    def cerrar(self) -> None:
        pass


@pytest.mark.parametrize(
    "resultado_falso_kwargs,motivo_esperado,exit_code_esperado,es_auth",
    [
        # BUZON-ESTADO-UNIDAD-HONESTA-1 -- a permanent Finanzas rejection
        # and an auth stop are both already alerted elsewhere, so neither
        # fails the unit's own exit code; a transient error still does.
        (
            {"detenida_por_rechazo_permanente": True, "motivo": "finanzas enviar http=403"},
            "finanzas enviar http=403",
            0,
            False,
        ),
        (
            {"detenida_por_error_transitorio": True, "motivo": "finanzas enviar http=503"},
            "finanzas enviar http=503",
            1,
            False,
        ),
        (
            {"detenida_por_autenticacion": True, "motivo": "graph listar http=401"},
            "graph listar http=401",
            0,
            True,
        ),
        (
            {"detenida_por_error_transitorio": True, "motivo": "graph adjuntos error=ConnectError"},
            "graph adjuntos error=ConnectError",
            1,
            False,
        ),
    ],
)
def test_sincronizar_detenida_imprime_el_motivo_en_stderr_y_en_estado(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    resultado_falso_kwargs: dict,
    motivo_esperado: str,
    exit_code_esperado: int,
    es_auth: bool,
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=2, omitidos_por_reglas=1), **resultado_falso_kwargs
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)

    assert cli.comando_sincronizar(config) == exit_code_esperado

    salida = capsys.readouterr()
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-V -- an auth stop's own stderr
    # line now carries the same remedy `estado`/`alertas --json` already
    # print for this source, from the FIRST failure, never gated on the
    # alert threshold.
    linea_esperada = f"fuente=hotmail-carlos parada: {motivo_esperado}"
    if es_auth:
        linea_esperada += (
            " remedio=el inicio de sesion expiro: ejecute "
            "'sudo -n /usr/local/sbin/duna-deploy-buzon entrar hotmail-carlos' para firmar"
        )
    assert salida.err.strip() == linea_esperada
    assert f"fuente=hotmail-carlos vistos=2" in salida.out
    assert f"parada={motivo_esperado}" in salida.out

    assert cli.comando_estado(config) == 0
    salida_estado = capsys.readouterr()
    assert f"parada={motivo_esperado}" in salida_estado.out


def test_sincronizar_sin_detenerse_no_imprime_nada_en_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    resultado_falso = ResultadoPasada(contadores=Contadores(vistos=1))
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert salida.err == ""
    assert "parada=" not in salida.out


def test_sincronizar_fallo_inesperado_en_una_fuente_no_detiene_las_demas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-CLI-PER-SOURCE-CATCHALL-1 -- an exception neither
    `_ejecutar_una_fuente` nor `_ejecutar_una_fuente_reenvio` already turns
    into a clean stop (anything outside the per-message loop: rules
    loading, cursor I/O, a token-cache read...) must not stop every OTHER
    source. Simulated here as directly as possible: `_ejecutar_una_fuente`
    itself raises an arbitrary, unclassified exception for one source only."""
    config = _config(tmp_path)
    directorio_rota = _escribir_fuente(tmp_path, id="fuente-rota")
    _escribir_reglas_vacias(directorio_rota)
    directorio_b = _escribir_fuente(tmp_path, id="otra-fuente", direccion="otra@hotmail.com")
    _escribir_reglas_vacias(directorio_b)

    def falso_ejecutar_una_fuente(cfg, fuente, cliente_finanzas, *, token_cuenta=None):  # type: ignore[no-untyped-def]
        if fuente.id == "fuente-rota":
            raise ValueError("algo nunca antes visto")
        return "vistos=3 reenviados=3", None, False, False

    monkeypatch.setattr(cli, "_ejecutar_una_fuente", falso_ejecutar_una_fuente)

    assert cli.comando_sincronizar(config) == 1

    salida = capsys.readouterr()
    assert salida.err.strip() == "fuente=fuente-rota parada: error inesperado=ValueError"
    assert "fuente=fuente-rota" in salida.out
    assert "error inesperado=ValueError" in salida.out
    # The second, healthy source still ran, in the SAME pass.
    assert "fuente=otra-fuente vistos=3 reenviados=3" in salida.out

    from duna_buzon import historial as modulo_historial

    registros, _ = modulo_historial.leer_historial(str(directorio_rota))
    assert len(registros) == 1
    assert registros[0].errors == "error inesperado=ValueError"
    assert registros[0].leyo_buzon is False
    # Never the exception's own message -- only its class name.
    assert "algo nunca antes visto" not in (registros[0].errors or "")

    contenido_estado = (directorio_rota / cli.NOMBRE_ARCHIVO_ESTADO).read_text(encoding="utf-8")
    assert "parada=error inesperado=ValueError" in contenido_estado
    assert "algo nunca antes visto" not in contenido_estado


def test_sincronizar_fallo_inesperado_deja_sin_tocar_el_cursor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The failed source's own cursor is simply never reached -- the
    exception this boundary catches happens before (or instead of) any
    cursor write, so there is nothing to roll back."""
    from duna_buzon import cursor as modulo_cursor

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)

    def falso_ejecutar_una_fuente(cfg, fuente, cliente_finanzas, *, token_cuenta=None):  # type: ignore[no-untyped-def]
        raise RuntimeError("fallo inesperado")

    monkeypatch.setattr(cli, "_ejecutar_una_fuente", falso_ejecutar_una_fuente)

    assert cli.comando_sincronizar(config) == 1
    capsys.readouterr()

    assert not (directorio / modulo_cursor.NOMBRE_ARCHIVO).exists()


def test_sincronizar_punto_de_control_sobrevive_a_un_fallo_inesperado_a_mitad_de_pasada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F -- a DIFFERENT boundary
    from the test above: there, `_ejecutar_una_fuente` itself (every call
    into `ejecutar_pasada` included) is swapped out wholesale, so there is
    genuinely nothing to persist. Here `ejecutar_pasada` is left wired
    exactly as `_ejecutar_una_fuente` calls it -- including its own new
    `punto_de_control` kwarg -- and the FAKE `ejecutar_pasada` calls that
    callback with real progress before crashing, standing in for a
    provider's own generator raising an unanticipated exception partway
    through a large recovery backlog (never caught by `ejecutar_pasada`'s
    own two specific `except` clauses, nor by `_ejecutar_una_fuente`'s
    bare `try/finally`). The checkpoint already written to disk before
    that crash must survive it."""
    from duna_buzon import cursor as modulo_cursor

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    momento_checkpoint = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=datetime.UTC)

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        kwargs["punto_de_control"](momento_checkpoint, None, {})
        raise RuntimeError("fallo inesperado a mitad de la pasada")

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 1
    salida = capsys.readouterr()
    assert "error inesperado=RuntimeError" in salida.err

    assert (
        modulo_cursor.cargar_cursor(str(directorio), valor_inicial=datetime.datetime.min)
        == momento_checkpoint
    )


def test_sincronizar_punto_de_control_persiste_ids_ventana_a_mitad_de_pasada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-B -- closes `BUZON-RELEE-
    ULTIMO-1`'s own follow-up #1: the SAME crash-mid-pass shape as the test
    right above, now asserting on `cursor.json`'s own `ids_ventana` key
    rather than its `cursor` one. Before this slice, `_punto_de_control`
    only ever persisted the cursor date at a live checkpoint -- the
    `ids_ventana` the pass had already built stayed in memory alone and
    was lost along with everything else an unanticipated mid-pass crash
    throws away."""
    from duna_buzon import cursor as modulo_cursor

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    momento_checkpoint = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=datetime.UTC)
    ids_ventana_checkpoint = {"m1": momento_checkpoint}

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        kwargs["punto_de_control"](momento_checkpoint, None, ids_ventana_checkpoint)
        raise RuntimeError("fallo inesperado a mitad de la pasada")

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 1
    capsys.readouterr()

    assert modulo_cursor.cargar_ids_ventana(str(directorio)) == ids_ventana_checkpoint


def test_sincronizar_carga_y_persiste_ids_ventana(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BUZON-RELEE-ULTIMO-1 -- `_ejecutar_una_fuente` loads whatever
    `ids_ventana` the last pass left on disk, wires it into `ejecutar_pasada`
    as `ids_ventana_inicial`, and persists the fresh one the pass returns --
    the same round trip `cursor_final` already gets."""
    from duna_buzon import cursor as modulo_cursor
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    cursor_previo = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=datetime.UTC)
    modulo_cursor.guardar_cursor(str(directorio), cursor_previo, {"m1": cursor_previo})

    cursor_nuevo = datetime.datetime(2026, 12, 3, 9, 5, tzinfo=datetime.UTC)
    ids_ventana_nuevo = {"m1": cursor_previo, "m2": cursor_nuevo}
    kwargs_capturados: dict = {}

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        kwargs_capturados.update(kwargs)
        return ResultadoPasada(
            contadores=Contadores(vistos=1, reenviados=1),
            cursor_final=cursor_nuevo,
            ids_ventana_final=ids_ventana_nuevo,
        )

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 0

    assert kwargs_capturados["ids_ventana_inicial"] == {"m1": cursor_previo}
    assert modulo_cursor.cargar_ids_ventana(str(directorio)) == ids_ventana_nuevo


def test_sincronizar_pasa_un_progreso_que_imprime_solo_conteos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-PASE-LARGO-RECUPERACION-1 -- `_ejecutar_una_fuente` wires its
    own `progreso` kwarg into `ejecutar_pasada`, the same way it already
    wires `punto_de_control` (see the test right above). The FAKE
    `ejecutar_pasada` here calls it directly with a `Contadores` carrying
    real numbers, standing in for a provider deep in a large backlog --
    this proves the printed line names the source and only counts, never
    anything from a message."""
    from duna_buzon.sincronizar import Contadores

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        kwargs["progreso"](Contadores(vistos=250, reenviados=240, duplicados=5))
        from duna_buzon.sincronizar import ResultadoPasada

        return ResultadoPasada(contadores=Contadores(vistos=250, reenviados=240, duplicados=5))

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "fuente=hotmail-carlos progreso vistos=250 reenviados=240 duplicados=5" in salida.out


def test_sincronizar_registra_finalizado_en_y_reintentos_en_estado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-GRAPH-TIMEOUT-1: `estado.json` (and `estado`'s own stdout)
    now carry when the pass finished and how many Graph retries it used,
    so `duna-deploy-buzon status` can tell a stuck timer from repeated
    failures."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    class _ProveedorConReintentos:
        reintentos_usados = 2

        def cerrar(self) -> None:
            pass

    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorConReintentos(),
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1))
    )
    monkeypatch.setattr(
        cli, "_ahora", lambda: datetime.datetime(2026, 11, 12, 17, 5, tzinfo=datetime.UTC)
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "reintentos=2" in salida.out
    assert "finalizado_en=2026-11-12T17:05:00Z" in salida.out

    assert cli.comando_estado(config) == 0
    salida_estado = capsys.readouterr()
    assert "reintentos=2" in salida_estado.out
    assert "finalizado_en=2026-11-12T17:05:00Z" in salida_estado.out


def test_reintentos_finanzas_se_atribuye_a_la_fuente_que_los_causo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ -- `cliente_finanzas` is
    ONE `FinanzasClient` shared across every source in a pass, so its own
    `reintentos_usados` is a RUNNING TOTAL across the whole pass. `estado`
    (and `linea_resumen`'s own printed line) must report each source's own
    SHARE of it -- a delta measured right before and right after that
    source's own pass -- never the client's cumulative total, or a source
    that never once retried Finanzas would read as having done so simply
    because an EARLIER source in the same pass did."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    directorio_b = _escribir_fuente(tmp_path, id="otra-fuente", direccion="otra@hotmail.com")
    _escribir_reglas_vacias(directorio_b)

    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        # Sources run sorted by id (`hotmail-carlos` before `otra-fuente`);
        # only the FIRST source to run this pass hits the simulated
        # Finanzas retry, on the SAME shared `cliente_finanzas` every
        # source gets -- exactly what a real `enviar_entrada` retry would
        # have done to this same counter.
        if kwargs["cliente_finanzas"].reintentos_usados == 0:
            kwargs["cliente_finanzas"].reintentos_usados += 2
        return ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1))

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    lineas = {
        linea.split(" ", 1)[0].removeprefix("fuente="): linea
        for linea in salida.out.splitlines()
        if linea.startswith("fuente=") and "vistos=" in linea
    }
    assert "reintentos_finanzas=2" in lineas["hotmail-carlos"]
    assert "reintentos_finanzas" not in lineas["otra-fuente"]


def test_sincronizar_registra_el_top_de_graph_en_estado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-GRAPH-502-1: `estado.json` (and `estado`'s own stdout) now
    also carry the `$top` the Graph LIST call was last using, next to the
    stop reason -- a provider with no such concept (IMAP, Gmail, every
    test fake that is not `GraphClient`) simply omits the field."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    class _ProveedorConTop:
        reintentos_usados = 1
        top_lista_usado = 10

        def cerrar(self) -> None:
            pass

    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorConTop(),
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "top=10" in salida.out

    assert cli.comando_estado(config) == 0
    salida_estado = capsys.readouterr()
    assert "top=10" in salida_estado.out


def test_sincronizar_sin_top_de_graph_no_lo_imprime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A provider with no `top_lista_usado` at all (IMAP, Gmail, the plain
    `_ProveedorFalso` test fake) never gets a guessed `top=` in the status
    line."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "top=" not in salida.out


def test_sincronizar_registra_omitidos_por_error_proveedor_en_estado_y_en_historial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-IMAP-MENSAJE-AISLADO-1: a provider that skipped a folder or a
    message of its own (`ClienteImap.omitidos_por_error_proveedor`, read
    the same way `top_lista_usado` already is) gets it printed in
    `estado`'s own line and folded into `historial.jsonl`'s `omitidos`
    total -- a provider with no such concept (Microsoft, Gmail,
    `_ProveedorFalso`) reports 0 and prints nothing, exactly like today."""
    from duna_buzon import historial
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    class _ProveedorConOmitidos:
        omitidos_por_error_proveedor = 3

        def cerrar(self) -> None:
            pass

    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorConOmitidos(),
    )
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: ResultadoPasada(
            contadores=Contadores(vistos=4, reenviados=1, omitidos_por_reglas=0, omitidos_por_413_422=0)
        ),
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "omitidos_por_error_proveedor=3" in salida.out

    registros, descartadas = historial.leer_historial(directorio)
    assert descartadas == 0
    assert registros[-1].omitidos == 3


def test_sincronizar_registra_omitidos_por_fecha_proveedor_en_estado_y_en_historial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-IMAP-FECHA-DROP-VISIBLE-1: same shape as
    `omitidos_por_error_proveedor` above, for `ClienteImap.
    omitidos_por_fecha_proveedor` -- a message its own date-bounded SINCE
    fallback deliberately skipped."""
    from duna_buzon import historial
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    class _ProveedorConOmitidosPorFecha:
        omitidos_por_fecha_proveedor = 2

        def cerrar(self) -> None:
            pass

    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorConOmitidosPorFecha(),
    )
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: ResultadoPasada(
            contadores=Contadores(vistos=4, reenviados=1, omitidos_por_reglas=0, omitidos_por_413_422=0)
        ),
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "omitidos_por_fecha_proveedor=2" in salida.out

    registros, descartadas = historial.leer_historial(directorio)
    assert descartadas == 0
    assert registros[-1].omitidos == 2


def test_sincronizar_sin_omitidos_de_proveedor_no_lo_imprime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A provider with no `omitidos_por_error_proveedor` at all (the plain
    `_ProveedorFalso` test fake, and every Microsoft/Gmail pass) never gets
    a guessed `omitidos_por_error_proveedor=` in the status line."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "omitidos_por_error_proveedor=" not in salida.out
    assert "omitidos_por_fecha_proveedor=" not in salida.out


def test_sincronizar_sin_enviar_origen_no_pasa_etiqueta_ni_imprime_nada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-ORIGEN-WIRE-1, off by default: no label is computed and
    nothing is printed about it."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    capturado: dict[str, object] = {}

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        capturado.update(kwargs)
        return ResultadoPasada(contadores=Contadores(vistos=1))

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 0
    assert capturado["etiqueta_origen"] is None
    assert capsys.readouterr().err == ""


def test_sincronizar_con_enviar_origen_pasa_la_etiqueta_de_la_fuente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-ORIGEN-WIRE-1: the label is this source's own
    `"<proveedor>:<id>"` -- here a Microsoft source, `microsoft:hotmail-
    carlos`."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_origen(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    capturado: dict[str, object] = {}

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        capturado.update(kwargs)
        return ResultadoPasada(contadores=Contadores(vistos=1))

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 0
    assert capturado["etiqueta_origen"] == "microsoft:hotmail-carlos"
    assert capsys.readouterr().err == ""


def test_sincronizar_con_enviar_origen_etiqueta_imap_tiene_forma_proveedor_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_origen(tmp_path)
    _escribir_fuente(tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions")
    _escribir_reglas_vacias(tmp_path / "fuentes" / "legal-duna")
    monkeypatch.setattr(credencial_imap, "obtener_credencial", lambda cfg, directorio: "credencial-falsa")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    capturado: dict[str, object] = {}

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        capturado.update(kwargs)
        return ResultadoPasada(contadores=Contadores(vistos=0))

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 0
    assert capturado["etiqueta_origen"] == "imap:legal-duna"
    # Never a password, token or address in the label -- only the
    # provider and this connector's own source id.
    assert "legal@duna.solutions" not in capturado["etiqueta_origen"]
    assert "credencial-falsa" not in capturado["etiqueta_origen"]


def test_sincronizar_con_etiqueta_sobre_el_tope_la_omite_y_avisa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-ORIGEN-WIRE-1's >64 fallback: only reachable here because this
    source was written directly (bypassing `agregar-fuente`'s own
    48-character guard), exactly like a Cuenta-pulled source would be."""
    from duna_buzon.limites import LIMITE_ORIGEN
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    id_fuente = "a" * (LIMITE_ORIGEN - len("imap:") + 1)
    assert len(f"imap:{id_fuente}") == LIMITE_ORIGEN + 1

    config = _config_con_origen(tmp_path)
    _escribir_fuente(tmp_path, id=id_fuente, proveedor="imap", direccion="legal@duna.solutions")
    _escribir_reglas_vacias(tmp_path / "fuentes" / id_fuente)
    monkeypatch.setattr(credencial_imap, "obtener_credencial", lambda cfg, directorio: "credencial-falsa")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    capturado: dict[str, object] = {}

    def falso_ejecutar_pasada(**kwargs):  # type: ignore[no-untyped-def]
        capturado.update(kwargs)
        return ResultadoPasada(contadores=Contadores(vistos=0))

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 0
    assert capturado["etiqueta_origen"] is None
    error = capsys.readouterr().err
    assert f"fuente={id_fuente}" in error
    assert str(LIMITE_ORIGEN) in error


def test_una_fuente_fallando_no_detiene_a_las_demas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    directorio_b = _escribir_fuente(tmp_path, id="otra-fuente")
    _escribir_reglas_vacias(directorio_b)

    def falso_obtener_token(cfg: Config, directorio_fuente: str) -> str:
        if directorio_fuente.endswith("otra-fuente"):
            raise auth.SinCuentaError("no account is signed in: run entrar")
        return "token-falso"

    monkeypatch.setattr(auth, "obtener_token", falso_obtener_token)
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=3))
    )

    # BUZON-ESTADO-UNIDAD-HONESTA-1 -- the only failure here is an auth
    # stop, already alerted elsewhere, so this does not fail the pass.
    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "fuente=hotmail-carlos vistos=3" in salida.out
    assert "fuente=otra-fuente" in salida.err
    assert "entrar" in salida.err


def test_todas_las_fuentes_sanas_sale_cero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-ESTADO-UNIDAD-HONESTA-1 -- a pass where every source finishes
    cleanly (no `motivo` at all) exits 0, exactly as before this slice."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    directorio_b = _escribir_fuente(tmp_path, id="otra-fuente", direccion="otra@hotmail.com")
    _escribir_reglas_vacias(directorio_b)

    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert salida.err == ""


def test_una_fuente_auth_y_otra_con_error_inesperado_falla_el_pase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-ESTADO-UNIDAD-HONESTA-1 -- the exit code is 0 only when EVERY
    stopped source stopped on an already-alerted kind (auth, or a
    permanent Finanzas rejection). One source stopped on auth (alerted)
    alongside another stopped on an unexpected exception (never alerted,
    BUZON-CLI-PER-SOURCE-CATCHALL-1) still fails the pass."""

    def falso_ejecutar_una_fuente(cfg, fuente, cliente_finanzas, *, token_cuenta=None):  # type: ignore[no-untyped-def]
        if fuente.id == "otra-fuente":
            raise ValueError("algo nunca antes visto")
        return "vistos=0", "auth error=no account is signed in: run entrar", True, False

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    directorio_b = _escribir_fuente(tmp_path, id="otra-fuente", direccion="otra@hotmail.com")
    _escribir_reglas_vacias(directorio_b)

    monkeypatch.setattr(cli, "_ejecutar_una_fuente", falso_ejecutar_una_fuente)

    assert cli.comando_sincronizar(config) == 1
    salida = capsys.readouterr()
    assert "fuente=hotmail-carlos parada: auth error=" in salida.err
    assert "fuente=otra-fuente parada: error inesperado=ValueError" in salida.err


def test_parada_nunca_imprime_el_token_el_remitente_ni_el_asunto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import httpx

    from duna_buzon.finanzas import FinanzasClient
    from duna_buzon.graph import GraphClient

    token_graph = "TOKEN-GRAPH-SECRETO-NO-DEBE-APARECER"
    token_finanzas = "TOKEN-FINANZAS-SECRETO-NO-DEBE-APARECER"
    remitente = "secreto-remitente@no-debe-aparecer.com"
    asunto = "ASUNTO-SECRETO-NO-DEBE-APARECER"

    config = Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": token_finanzas,
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )
    directorio = _escribir_fuente(tmp_path)
    (directorio / "reglas.json").write_text(
        json.dumps({"desde": "2026-01-01T00:00:00+00:00", "remitentes": [remitente], "palabras": []}),
        encoding="utf-8",
    )

    def graph_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "m1",
                        "internetMessageId": "<m1@mail.example>",
                        "from": {"emailAddress": {"address": remitente}},
                        "subject": asunto,
                        "receivedDateTime": "2026-03-01T10:00:00Z",
                        "hasAttachments": False,
                    }
                ]
            },
        )

    def finanzas_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "nope"})

    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: token_graph)
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: GraphClient(
            token, transport=httpx.MockTransport(graph_handler)
        ),
    )
    monkeypatch.setattr(
        cli,
        "FinanzasClient",
        lambda cfg: FinanzasClient(cfg, transport=httpx.MockTransport(finanzas_handler)),
    )

    # BUZON-ESTADO-UNIDAD-HONESTA-1 -- a permanent Finanzas rejection (403)
    # is already alerted elsewhere, so it does not fail the unit's exit
    # code either; the redaction this test checks is unaffected.
    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert salida.err.strip() == "fuente=hotmail-carlos parada: finanzas enviar http=403"
    assert "parada=finanzas enviar http=403" in salida.out
    for marcador in (token_graph, token_finanzas, remitente, asunto):
        assert marcador not in salida.out
        assert marcador not in salida.err


def test_fuentes_lista_sin_secretos(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", direccion="carlos@hotmail.com")
    _escribir_fuente(
        tmp_path, id="legal-duna", proveedor="imap", activa=False, host="imap.zoho.com", port=993
    )

    assert cli.comando_fuentes(config) == 0
    salida = capsys.readouterr().out
    assert "hotmail-carlos proveedor=microsoft direccion=carlos@hotmail.com" in salida
    assert "estado=activa" in salida
    assert "legal-duna proveedor=imap" in salida
    assert "estado=inactiva" in salida


def test_fuentes_sin_nada_configurado(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    assert cli.comando_fuentes(config) == 0
    assert "no sources configured" in capsys.readouterr().out


def test_fuentes_una_fuente_rota_no_aborta_la_lista_de_las_sanas(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # BUZON-FUENTES-LISTAR-RESILIENTE-1 -- one bad `fuente.json` used to
    # make `fuentes` (and every other command) raise and print nothing.
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", direccion="carlos@hotmail.com")
    ruta_rota = tmp_path / "fuentes" / "legal-rota"
    ruta_rota.mkdir(parents=True)
    (ruta_rota / "fuente.json").write_text(
        json.dumps({"proveedor": "imap", "direccion": "a@b.com"}), encoding="utf-8"
    )

    assert cli.comando_fuentes(config) == 1
    salida = capsys.readouterr()
    assert "hotmail-carlos proveedor=microsoft direccion=carlos@hotmail.com" in salida.out
    assert "fuente=legal-rota error:" in salida.err
    assert "missing required field" in salida.err


def test_agregar_fuente_imap_escribe_fuente_json_sin_firmar(tmp_path: Path) -> None:
    from duna_buzon.fuentes import cargar_fuente

    config = _config(tmp_path)
    assert (
        cli.comando_agregar_fuente(
            config,
            proveedor="imap",
            id_fuente="legal-duna",
            direccion="legal@duna.solutions",
            host="imap.zoho.com",
            puerto=993,
            token_finanzas="carlos",
            etiqueta=None,
        )
        == 0
    )

    fuente = cargar_fuente(str(tmp_path), "legal-duna")
    assert fuente.proveedor == "imap"
    assert fuente.direccion == "legal@duna.solutions"
    assert fuente.host == "imap.zoho.com"
    assert fuente.port == 993
    assert fuente.token_finanzas_ref == "carlos"
    assert fuente.activa is True
    assert fuente.etiqueta == "legal@duna.solutions"
    # Never signs in -- no credential file exists yet.
    assert not (tmp_path / "fuentes" / "legal-duna" / "credencial.bin").exists()


def test_agregar_fuente_imap_con_carpetas_las_guarda(tmp_path: Path) -> None:
    from duna_buzon.fuentes import cargar_fuente

    config = _config(tmp_path)
    assert (
        cli.comando_agregar_fuente(
            config,
            proveedor="imap",
            id_fuente="legal-duna",
            direccion="legal@duna.solutions",
            host="imap.zoho.com",
            puerto=993,
            token_finanzas="carlos",
            etiqueta=None,
            carpetas=["Legal", "Compartidos/Facturas"],
        )
        == 0
    )

    fuente = cargar_fuente(str(tmp_path), "legal-duna")
    assert fuente.carpetas == ("Legal", "Compartidos/Facturas")


def test_agregar_fuente_con_id_repetido_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="legal-duna", proveedor="imap")

    assert (
        cli.comando_agregar_fuente(
            config,
            proveedor="imap",
            id_fuente="legal-duna",
            direccion="legal@duna.solutions",
            host="imap.zoho.com",
            puerto=993,
            token_finanzas="carlos",
            etiqueta=None,
        )
        == 1
    )
    assert "legal-duna" in capsys.readouterr().err


def test_agregar_fuente_id_en_el_tope_se_acepta(tmp_path: Path) -> None:
    from duna_buzon.fuentes import cargar_fuente

    config = _config(tmp_path)
    id_fuente = "a" * cli.LIMITE_ID_FUENTE_AGREGAR
    assert (
        cli.comando_agregar_fuente(
            config,
            proveedor="imap",
            id_fuente=id_fuente,
            direccion="legal@duna.solutions",
            host="imap.zoho.com",
            puerto=993,
            token_finanzas="carlos",
            etiqueta=None,
        )
        == 0
    )
    assert cargar_fuente(str(tmp_path), id_fuente).id == id_fuente


def test_agregar_fuente_id_sobre_el_tope_se_rechaza(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    id_fuente = "a" * (cli.LIMITE_ID_FUENTE_AGREGAR + 1)
    assert (
        cli.comando_agregar_fuente(
            config,
            proveedor="imap",
            id_fuente=id_fuente,
            direccion="legal@duna.solutions",
            host="imap.zoho.com",
            puerto=993,
            token_finanzas="carlos",
            etiqueta=None,
        )
        == 1
    )
    error = capsys.readouterr().err
    assert str(cli.LIMITE_ID_FUENTE_AGREGAR) in error
    assert not (tmp_path / "fuentes" / id_fuente).exists()


def test_agregar_fuente_proveedor_no_imap_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    assert (
        cli.comando_agregar_fuente(
            config,
            proveedor="microsoft",
            id_fuente="otra",
            direccion="x@y.com",
            host="h",
            puerto=1,
            token_finanzas="carlos",
            etiqueta=None,
        )
        == 1
    )
    assert "microsoft" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# `carpetas <id>` (BUZON-IMAP-CARPETAS-INCLUIDAS-1)
# ---------------------------------------------------------------------------


def test_comando_carpetas_sin_filtro_marca_todo_lo_no_excluido(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.cliente_imap import ClienteImap

    from .test_cliente_imap import _CarpetaFalsa, _ServidorImapFalso, _conectar_a

    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions"
    )
    cripto.escribir_archivo_sensible(
        directorio / "credencial.bin", cripto.cifrar(b"app-password", config.clave_cifrado)
    )

    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={})
    legal = _CarpetaFalsa(nombre="Legal", mensajes={})
    trash = _CarpetaFalsa(nombre="Trash", banderas=("\\Trash",), mensajes={})
    with _ServidorImapFalso(carpetas=[inbox, legal, trash]) as servidor:
        monkeypatch.setattr(
            cli,
            "ClienteImap",
            lambda **kwargs: ClienteImap(**{**kwargs, "construir_conexion": _conectar_a(servidor)}),
        )
        assert cli.comando_carpetas(config, "legal-duna") == 0

    salida = capsys.readouterr().out
    assert "carpeta='INBOX' banderas=- leida=si" in salida
    assert "carpeta='Legal' banderas=- leida=si" in salida
    assert "carpeta='Trash' banderas=\\Trash leida=no" in salida


def test_comando_carpetas_con_filtro_marca_solo_las_incluidas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.cliente_imap import ClienteImap

    from .test_cliente_imap import _CarpetaFalsa, _ServidorImapFalso, _conectar_a

    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path,
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        carpetas=("Legal",),
    )
    cripto.escribir_archivo_sensible(
        directorio / "credencial.bin", cripto.cifrar(b"app-password", config.clave_cifrado)
    )

    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={})
    legal = _CarpetaFalsa(nombre="Legal", mensajes={})
    with _ServidorImapFalso(carpetas=[inbox, legal]) as servidor:
        monkeypatch.setattr(
            cli,
            "ClienteImap",
            lambda **kwargs: ClienteImap(**{**kwargs, "construir_conexion": _conectar_a(servidor)}),
        )
        assert cli.comando_carpetas(config, "legal-duna") == 0

    salida = capsys.readouterr().out
    assert "carpeta='INBOX' banderas=- leida=no" in salida
    assert "carpeta='Legal' banderas=- leida=si" in salida


def test_comando_carpetas_con_marca_imprime_conteos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon import cursor as modulo_cursor
    from duna_buzon.cliente_imap import ClienteImap

    from .test_cliente_imap import _CarpetaFalsa, _ServidorImapFalso, _conectar_a, _mensaje_simple

    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions"
    )
    cripto.escribir_archivo_sensible(
        directorio / "credencial.bin", cripto.cifrar(b"app-password", config.clave_cifrado)
    )
    modulo_cursor.guardar_cursor_proveedor(str(directorio), '{"Legal": "1000:2"}')

    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={})
    legal = _CarpetaFalsa(
        nombre="Legal",
        mensajes={i: _mensaje_simple(i) for i in range(1, 5)},
        uidvalidity=1000,
        uidnext=5,
    )
    with _ServidorImapFalso(carpetas=[inbox, legal]) as servidor:
        monkeypatch.setattr(
            cli,
            "ClienteImap",
            lambda **kwargs: ClienteImap(**{**kwargs, "construir_conexion": _conectar_a(servidor)}),
        )
        assert cli.comando_carpetas(config, "legal-duna") == 0

    salida = capsys.readouterr().out
    assert (
        "carpeta='Legal' banderas=- leida=si mensajes=4 uidnext=5 uidvalidity=1000 "
        "marca=1000:2 nuevos=2" in salida
    )
    # INBOX has no stored watermark at all -- "sin marca", both fields.
    assert (
        "carpeta='INBOX' banderas=- leida=si mensajes=0 uidnext=1 uidvalidity=1000 "
        "marca=sin marca nuevos=sin marca" in salida
    )


def test_comando_carpetas_excluida_tambien_imprime_mensajes_y_uidnext(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # BUZON-CARPETAS-CONTEO-NO-LEIDAS-1 -- an excluded folder is NOT read by
    # a live pass, but this diagnostic command EXAMINEs it anyway (same
    # read-only EXAMINE) to report MESSAGES/UIDNEXT, so an operator can tell
    # a genuinely empty folder apart from one with mail piling up unseen.
    from duna_buzon.cliente_imap import ClienteImap

    from .test_cliente_imap import _CarpetaFalsa, _ServidorImapFalso, _conectar_a

    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions"
    )
    cripto.escribir_archivo_sensible(
        directorio / "credencial.bin", cripto.cifrar(b"app-password", config.clave_cifrado)
    )

    trash = _CarpetaFalsa(
        nombre="Trash", banderas=("\\Trash",), mensajes={}, uidvalidity=1000, uidnext=1
    )
    with _ServidorImapFalso(carpetas=[trash]) as servidor:
        monkeypatch.setattr(
            cli,
            "ClienteImap",
            lambda **kwargs: ClienteImap(**{**kwargs, "construir_conexion": _conectar_a(servidor)}),
        )
        assert cli.comando_carpetas(config, "legal-duna") == 0

    salida = capsys.readouterr().out
    assert salida.strip() == "carpeta='Trash' banderas=\\Trash leida=no mensajes=0 uidnext=1"
    # Read-only EXAMINE, never SELECT, even for an excluded folder.
    assert any('"Trash"' in c for c in servidor.comandos if "EXAMINE" in c)
    # Not Junk/Spam -- no 7-day count asked for at all.
    assert not any("UID SEARCH" in c for c in servidor.comandos)


def test_comando_carpetas_spam_no_leida_imprime_llegados_7_dias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.cliente_imap import ClienteImap

    from .test_cliente_imap import _CarpetaFalsa, _ServidorImapFalso, _conectar_a, _mensaje_simple

    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions"
    )
    cripto.escribir_archivo_sensible(
        directorio / "credencial.bin", cripto.cifrar(b"app-password", config.clave_cifrado)
    )

    monkeypatch.setattr(cli, "_ahora", lambda: datetime.datetime(2026, 3, 10, tzinfo=datetime.UTC))

    spam = _CarpetaFalsa(
        nombre="Spam",
        banderas=("\\Junk",),
        mensajes={
            1: _mensaje_simple(1, internaldate="01-Feb-2026 10:00:00 +0000"),  # older than 7 days
            2: _mensaje_simple(2, internaldate="09-Mar-2026 10:00:00 +0000"),  # within 7 days
        },
    )
    with _ServidorImapFalso(carpetas=[spam]) as servidor:
        monkeypatch.setattr(
            cli,
            "ClienteImap",
            lambda **kwargs: ClienteImap(**{**kwargs, "construir_conexion": _conectar_a(servidor)}),
        )
        assert cli.comando_carpetas(config, "legal-duna") == 0

    salida = capsys.readouterr().out
    assert (
        "carpeta='Spam' banderas=\\Junk leida=no mensajes=2 uidnext=3 ultimos_7_dias=1" in salida
    )


def test_comando_carpetas_examine_fallido_en_no_leida_imprime_error_y_continua(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.cliente_imap import ClienteImap

    from .test_cliente_imap import _CarpetaFalsa, _ServidorImapFalso, _conectar_a

    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions"
    )
    cripto.escribir_archivo_sensible(
        directorio / "credencial.bin", cripto.cifrar(b"app-password", config.clave_cifrado)
    )

    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={})
    trash = _CarpetaFalsa(nombre="Trash", banderas=("\\Trash",), mensajes={})
    with _ServidorImapFalso(
        carpetas=[inbox, trash], carpetas_examine_falla=frozenset({"Trash"})
    ) as servidor:
        monkeypatch.setattr(
            cli,
            "ClienteImap",
            lambda **kwargs: ClienteImap(**{**kwargs, "construir_conexion": _conectar_a(servidor)}),
        )
        assert cli.comando_carpetas(config, "legal-duna") == 0

    salida = capsys.readouterr().out
    assert "carpeta='Trash' banderas=\\Trash leida=no error=imap" in salida
    # One broken folder never stops the rest of the listing.
    assert "carpeta='INBOX' banderas=- leida=si mensajes=0" in salida


def test_comando_carpetas_id_desconocido_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    assert cli.comando_carpetas(config, "no-existe") == 1
    assert "no-existe" in capsys.readouterr().err


def test_comando_carpetas_fuente_no_imap_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    assert cli.comando_carpetas(config, "hotmail-carlos") == 1
    assert "not an imap source" in capsys.readouterr().err


def test_comando_carpetas_sin_credencial_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions")
    assert cli.comando_carpetas(config, "legal-duna") == 1
    assert "entrar" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# `carpetas-graph <id>` (BUZON-CARPETAS-MICROSOFT-CLI-1)
# ---------------------------------------------------------------------------


def test_comando_carpetas_graph_lista_nombre_id_y_bien_conocida(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.graph import GraphClient

    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        assert request.method == "GET"
        if segmentos[-1] == "mailFolders":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"displayName": "Bandeja de entrada", "id": "AAA"},
                        {"displayName": "Archivo", "id": "BBB"},
                    ]
                },
            )
        # A well-known-name probe: only "inbox" exists in this fake mailbox.
        if segmentos[-1] == "inbox":
            return httpx.Response(200, json={"id": "AAA"})
        return httpx.Response(404, json={"error": "not found"})

    monkeypatch.setattr(
        cli, "GraphClient", lambda token: GraphClient(token, transport=httpx.MockTransport(handler))
    )
    assert cli.comando_carpetas_graph(config, "hotmail-carlos") == 0

    salida = capsys.readouterr().out
    assert "carpeta='Archivo' bien_conocida=- id=BBB" in salida
    assert "carpeta='Bandeja de entrada' bien_conocida=inbox id=AAA" in salida


def test_comando_carpetas_graph_junk_email_imprime_total_junk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.graph import GraphClient

    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        assert request.method == "GET"
        if segmentos[-1] == "mailFolders":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"displayName": "Bandeja de entrada", "id": "AAA"},
                        {"displayName": "Correo no deseado", "id": "CCC"},
                    ]
                },
            )
        if segmentos[-1] == "inbox":
            return httpx.Response(200, json={"id": "AAA"})
        if segmentos[-1] == "junkemail":
            return httpx.Response(200, json={"id": "CCC", "totalItemCount": 37})
        if segmentos[-1] == "messages":
            return httpx.Response(200, json={"value": [{"id": "m1"}]})
        return httpx.Response(404, json={"error": "not found"})

    monkeypatch.setattr(
        cli, "GraphClient", lambda token: GraphClient(token, transport=httpx.MockTransport(handler))
    )
    assert cli.comando_carpetas_graph(config, "hotmail-carlos") == 0

    lineas = capsys.readouterr().out.strip().splitlines()
    assert "carpeta='Bandeja de entrada' bien_conocida=inbox id=AAA" in lineas
    assert (
        "carpeta='Correo no deseado' bien_conocida=junkemail id=CCC total_junk=37"
        " ultimos_7_dias=1" in lineas
    )


def test_comando_carpetas_graph_junk_email_7_dias_falla_imprime_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.graph import GraphClient

    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "mailFolders":
            return httpx.Response(
                200, json={"value": [{"displayName": "Correo no deseado", "id": "CCC"}]}
            )
        if segmentos[-1] == "junkemail":
            return httpx.Response(200, json={"id": "CCC", "totalItemCount": 37})
        if segmentos[-1] == "messages":
            return httpx.Response(503, json={"error": "unavailable"})
        return httpx.Response(404, json={"error": "not found"})

    monkeypatch.setattr(
        cli,
        "GraphClient",
        lambda token: GraphClient(
            token, transport=httpx.MockTransport(handler), dormir=lambda segundos: None
        ),
    )
    assert cli.comando_carpetas_graph(config, "hotmail-carlos") == 0

    salida = capsys.readouterr().out
    lineas = salida.strip().splitlines()
    assert (
        "carpeta='Correo no deseado' bien_conocida=junkemail id=CCC total_junk=37"
        " ultimos_7_dias=desconocido error=graph carpetas http=503" in lineas
    )
    # The error string already carries its own "graph" prefix (`GraphError.
    # motivo`) -- never doubled.
    assert "error=graph graph" not in salida


def test_comando_carpetas_graph_id_desconocido_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    assert cli.comando_carpetas_graph(config, "no-existe") == 1
    assert "no-existe" in capsys.readouterr().err


def test_comando_carpetas_graph_fuente_no_microsoft_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions")
    assert cli.comando_carpetas_graph(config, "legal-duna") == 1
    assert "not a microsoft source" in capsys.readouterr().err


def test_comando_carpetas_graph_sin_cuenta_es_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")

    def falso_obtener_token(cfg: Config, directorio_fuente: str) -> str:
        raise auth.SinCuentaError("no account is signed in: run entrar")

    monkeypatch.setattr(auth, "obtener_token", falso_obtener_token)
    assert cli.comando_carpetas_graph(config, "hotmail-carlos") == 1
    assert "entrar" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# `fijar-carpetas <id> ...` (BUZON-CARPETAS-MICROSOFT-CLI-1)
# ---------------------------------------------------------------------------


def test_fijar_carpetas_fija_y_luego_quita_con_todas(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")

    assert (
        cli.comando_fijar_carpetas(
            config, "hotmail-carlos", carpetas=["inbox", "archive"], todas=False
        )
        == 0
    )
    salida = capsys.readouterr().out
    assert "antes=[]" in salida
    assert "despues=['inbox', 'archive']" in salida
    assert cargar_fuente(str(tmp_path), "hotmail-carlos").carpetas == ("inbox", "archive")

    assert cli.comando_fijar_carpetas(config, "hotmail-carlos", carpetas=None, todas=True) == 0
    salida = capsys.readouterr().out
    assert "antes=['inbox', 'archive']" in salida
    assert "despues=[]" in salida
    assert cargar_fuente(str(tmp_path), "hotmail-carlos").carpetas is None


def test_fijar_carpetas_funciona_para_imap(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions")

    assert (
        cli.comando_fijar_carpetas(config, "legal-duna", carpetas=["Legal"], todas=False) == 0
    )
    assert cargar_fuente(str(tmp_path), "legal-duna").carpetas == ("Legal",)


def test_fijar_carpetas_id_desconocido_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    assert cli.comando_fijar_carpetas(config, "no-existe", carpetas=["inbox"], todas=False) == 1
    assert "no-existe" in capsys.readouterr().err


def test_fijar_carpetas_proveedor_google_es_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-abc",
            proveedor="google",
            direccion="carlos@gmail.com",
            etiqueta="carlos@gmail.com",
            token_finanzas_ref="carlos",
            activa=True,
            origen="cuenta",
        ),
    )
    assert cli.comando_fijar_carpetas(config, "cuenta-abc", carpetas=["inbox"], todas=False) == 1
    assert "google" in capsys.readouterr().err


def test_fijar_carpetas_preserva_las_otras_claves(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path,
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        etiqueta="Legal Duna",
        token_finanzas_ref="ref-legal",
        activa=True,
    )
    cripto.escribir_archivo_sensible(directorio / "credencial.bin", b"no-tocar")

    assert (
        cli.comando_fijar_carpetas(config, "legal-duna", carpetas=["Legal"], todas=False) == 0
    )

    fuente = cargar_fuente(str(tmp_path), "legal-duna")
    assert fuente.direccion == "legal@duna.solutions"
    assert fuente.etiqueta == "Legal Duna"
    assert fuente.token_finanzas_ref == "ref-legal"
    assert fuente.activa is True
    assert fuente.host == "imap.zoho.com"
    assert fuente.port == 993
    assert (directorio / "credencial.bin").read_bytes() == b"no-tocar"


def test_fijar_carpetas_escritura_es_atomica_y_no_deja_tmp(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")

    assert (
        cli.comando_fijar_carpetas(config, "hotmail-carlos", carpetas=["inbox"], todas=False) == 0
    )

    nombres = [p.name for p in directorio.iterdir()]
    assert "fuente.json" in nombres
    assert not any(n.endswith(".tmp") for n in nombres)


def test_migracion_automatica_desde_sincronizar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The legacy single-mailbox layout at the data root migrates itself
    into `fuentes/hotmail-carlos/` the first time any command runs, and
    the pass then proceeds against the migrated source."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    (tmp_path / "cursor.json").write_text('{"cursor": "2026-03-01T10:00:00+00:00"}', encoding="utf-8")
    _escribir_reglas_vacias(tmp_path)

    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=5))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "fuente=hotmail-carlos vistos=5" in salida.out
    assert not (tmp_path / "cursor.json").exists()
    assert (tmp_path / "fuentes" / "hotmail-carlos" / "cursor.json").is_file()


# ---------------------------------------------------------------------------
# Cuenta Duna pull (BUZON-FUENTES-PULL-1)
# ---------------------------------------------------------------------------


def _config_con_cuenta(tmp_path: Path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
            "BUZON_CUENTA_URL": "https://cuenta.duna.internal",
            "BUZON_CUENTA_CLIENT_ID": "buzon",
            "BUZON_CUENTA_CLIENT_SECRET": "secreto-cuenta",
            "BUZON_CUENTA_SUB": "sub-carlos",
        }
    )


def _escribir_reglas_vacias_en(directorio: Path) -> None:
    directorio.mkdir(parents=True, exist_ok=True)
    (directorio / "reglas.json").write_text(
        '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": [], "palabras": []}',
        encoding="utf-8",
    )


class _CuentaClienteFalso:
    """Replaces `cli.CuentaClient` -- never touches the network. `resultado`
    is either a `list[FuenteCuenta]` (pull succeeds) or a `CuentaPullError`
    instance (pull fails)."""

    def __init__(self, resultado: list[FuenteCuenta] | CuentaPullError, **kwargs) -> None:
        self._resultado = resultado
        self.cerrado = False

    def listar_fuentes(self) -> list[FuenteCuenta]:
        if isinstance(self._resultado, CuentaPullError):
            raise self._resultado
        return self._resultado

    def cerrar(self) -> None:
        self.cerrado = True


def test_sin_cuenta_configurada_nunca_construye_un_cuenta_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)  # no BUZON_CUENTA_* set at all
    assert config.cuenta_configurada is False
    _escribir_fuente_y_reglas(tmp_path)

    def _nunca_llamar(*args, **kwargs):
        raise AssertionError("CuentaClient must never be constructed when Cuenta is not configured")

    monkeypatch.setattr(cli, "CuentaClient", _nunca_llamar)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0


def test_pull_exitoso_ejecuta_la_fuente_de_cuenta_con_el_token_pulled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.fuentes import cargar_fuente
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-abc123")

    fuente_cuenta = FuenteCuenta(
        id="abc123",
        proveedor="google",
        direccion="carlos@gmail.com",
        access_token="token-cuenta-secreto",
        expira_en_segundos=3600,
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))

    tokens_vistos: list[str] = []

    def falso_construir_proveedor(fuente, token, cursor_proveedor_inicial=None):
        tokens_vistos.append(token)
        return _ProveedorFalso()

    monkeypatch.setattr(cli, "construir_proveedor", falso_construir_proveedor)
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=2))
    )

    def _nunca_auth_local(*args, **kwargs):
        raise AssertionError("a cuenta-origin source must never call auth.obtener_token")

    monkeypatch.setattr(auth, "obtener_token", _nunca_auth_local)

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "fuente=cuenta-abc123 vistos=2" in salida.out
    assert tokens_vistos == ["token-cuenta-secreto"]

    fuente = cargar_fuente(str(tmp_path), "cuenta-abc123")
    assert fuente.proveedor == "google"
    assert fuente.direccion == "carlos@gmail.com"
    assert fuente.origen == "cuenta"
    assert fuente.activa is True

    # Never writes a credential, and never writes the pulled token to disk
    # anywhere -- not in `fuente.json`, not in a `credencial.bin`.
    directorio_cuenta = tmp_path / "fuentes" / "cuenta-abc123"
    assert not (directorio_cuenta / "credencial.bin").exists()
    assert "token-cuenta-secreto" not in (directorio_cuenta / "fuente.json").read_text(encoding="utf-8")


def test_pull_404_omite_fuentes_de_cuenta_pero_las_locales_siguen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)  # the usual LOCAL "hotmail-carlos" source

    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso(CuentaPullError(http_status=404)))
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=3))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "cuenta: cuenta fuentes http=404" in salida.err
    assert "fuente=hotmail-carlos vistos=3" in salida.out


def test_fuente_de_cuenta_revocada_se_marca_inactiva_y_deja_de_ejecutarse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.fuentes import cargar_fuente
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-abc123")

    fuente_cuenta = FuenteCuenta(
        id="abc123",
        proveedor="google",
        direccion="carlos@gmail.com",
        access_token="token-1",
        expira_en_segundos=3600,
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    assert cargar_fuente(str(tmp_path), "cuenta-abc123").activa is True
    capsys.readouterr()

    # Second pass: Cuenta Duna no longer returns this source (revoked).
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([]))
    llamadas_ejecutadas: list[str] = []
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: (
            llamadas_ejecutadas.append("llamado") or ResultadoPasada(contadores=Contadores(vistos=1))
        ),
    )

    assert cli.comando_sincronizar(config) == 1  # no active sources left at all
    fuente_revocada = cargar_fuente(str(tmp_path), "cuenta-abc123")
    assert fuente_revocada.activa is False
    assert not llamadas_ejecutadas
    # The cursor/rules directory itself is untouched -- a reconnect can
    # resume it.
    assert (tmp_path / "fuentes" / "cuenta-abc123" / "reglas.json").is_file()


# ---------------------------------------------------------------------------
# BUZON-PERSONAS-RESPUESTA-RARA-1 -- a 200 whose `fuentes` body does not
# have the contract's shape is a FAILED pull, end to end through the REAL
# `cuenta.CuentaClient`: no source is inactivated, the local source still
# runs, and the pass still reaches the heartbeat.
# ---------------------------------------------------------------------------


def test_pull_forma_invalida_no_inactiva_nada_y_llega_al_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.cuenta import CuentaClient as _CuentaClienteReal
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
            "BUZON_CUENTA_URL": "https://cuenta.duna.internal",
            "BUZON_CUENTA_CLIENT_ID": "buzon",
            "BUZON_CUENTA_CLIENT_SECRET": "secreto-cuenta",
            "BUZON_CUENTA_SUB": "sub-carlos",
            "BUZON_ENVIAR_ESTADO_CUENTA": "1",
        }
    )
    _escribir_fuente_y_reglas(tmp_path)  # the usual LOCAL "hotmail-carlos" source
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-vieja",
            proveedor="google",
            direccion="carlos@gmail.com",
            etiqueta="carlos@gmail.com",
            token_finanzas_ref="sub-carlos",
            activa=True,
            origen="cuenta",
        ),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/servicio/fuentes/sub-carlos":
            return httpx.Response(200, content=b'{"fuentes": "no-es-una-lista"}')
        if request.url.path == "/servicio/buzon/estado/sub-carlos":
            return httpx.Response(204)
        raise AssertionError(f"ruta inesperada {request.url.path}")

    def _construir_con_transporte_de_prueba(**kwargs: object) -> _CuentaClienteReal:
        kwargs["transport"] = httpx.MockTransport(handler)
        return _CuentaClienteReal(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(cli, "CuentaClient", _construir_con_transporte_de_prueba)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert "cuenta: cuenta fuentes error=RespuestaInvalida" in salida.err
    # The malformed body never leaked into the log line.
    assert "no-es-una-lista" not in salida.err
    assert "no-es-una-lista" not in salida.out
    # The local source still ran.
    assert "fuente=hotmail-carlos vistos=1" in salida.out
    # The pass still reached the heartbeat.
    assert "cuenta: estado enviado" in salida.out

    # No source changed `activa` because of the malformed pull.
    assert cargar_fuente(str(tmp_path), "cuenta-vieja").activa is True


def _config_con_cuenta_y_r2(tmp_path: Path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
            "BUZON_CUENTA_URL": "https://cuenta.duna.internal",
            "BUZON_CUENTA_CLIENT_ID": "buzon",
            "BUZON_CUENTA_CLIENT_SECRET": "secreto-cuenta",
            "BUZON_CUENTA_SUB": "sub-carlos",
            "BUZON_REENVIO_R2_ENDPOINT": "https://r2.example.com",
            "BUZON_REENVIO_R2_BUCKET": "duna-entrada",
            "BUZON_REENVIO_R2_ACCESS_KEY_ID": "clave-acceso",
            "BUZON_REENVIO_R2_SECRET_ACCESS_KEY": "clave-secreta",
        }
    )


def test_pull_dispatcha_una_fuente_reenvio_a_ejecutar_pasada_reenvio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-REENVIO-RECEPTOR-1 -- a `proveedor == "reenvio"` source pulled
    from Cuenta Duna goes through `_ejecutar_una_fuente_reenvio`, never
    through `_ejecutar_una_fuente`/`construir_proveedor` (there is no
    `Proveedor` for this source kind -- see `reenvio.py`'s own docstring),
    and `R2Client`/`CuentaClient` are each built exactly once for the whole
    pass even if several reenvio sources were active."""
    from duna_buzon.reenvio import ResultadoPasadaReenvio
    from duna_buzon.sincronizar import Contadores

    config = _config_con_cuenta_y_r2(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-tok123")

    fuente_reenvio = FuenteCuenta(
        id="tok123",
        proveedor="reenvio",
        direccion="tok123@entrada.duna.solutions",
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_reenvio]))

    def _nunca_construir_proveedor(*args, **kwargs):
        raise AssertionError("a reenvio source must never go through construir_proveedor")

    monkeypatch.setattr(cli, "construir_proveedor", _nunca_construir_proveedor)

    tokens_vistos: list[str] = []

    def falso_ejecutar_pasada_reenvio(
        *,
        cliente_r2,
        cliente_finanzas,
        cliente_cuenta,
        reglas,
        token,
        etiqueta_origen=None,
        progreso=None,
        reloj=None,
        obtener_asercion=None,
        sub_cuenta=None,
    ):
        tokens_vistos.append(token)
        return ResultadoPasadaReenvio(contadores=Contadores(vistos=5, reenviados=5))

    monkeypatch.setattr(cli, "ejecutar_pasada_reenvio", falso_ejecutar_pasada_reenvio)

    def _nunca_auth_local(*args, **kwargs):
        raise AssertionError("a reenvio source must never call auth.obtener_token")

    monkeypatch.setattr(auth, "obtener_token", _nunca_auth_local)

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "fuente=cuenta-tok123 vistos=5" in salida.out
    assert tokens_vistos == ["tok123"]


def test_reenvio_pasa_un_progreso_que_imprime_solo_conteos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-REENVIO-PROGRESO-OPERADOR-1 -- `_ejecutar_una_fuente_reenvio`
    wires its own `progreso` kwarg into `ejecutar_pasada_reenvio`, the same
    way `_ejecutar_una_fuente` already wires it into `ejecutar_pasada` (see
    `test_sincronizar_pasa_un_progreso_que_imprime_solo_conteos` above).
    The FAKE `ejecutar_pasada_reenvio` here calls it directly with a
    `Contadores` carrying real numbers, standing in for a long `reenvio`
    backlog -- this proves the printed line names the source and only
    counts, never an object key or its content."""
    from duna_buzon.reenvio import ResultadoPasadaReenvio
    from duna_buzon.sincronizar import Contadores

    config = _config_con_cuenta_y_r2(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-tok123")

    fuente_reenvio = FuenteCuenta(
        id="tok123",
        proveedor="reenvio",
        direccion="tok123@entrada.duna.solutions",
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_reenvio]))
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    def falso_ejecutar_pasada_reenvio(
        *,
        cliente_r2,
        cliente_finanzas,
        cliente_cuenta,
        reglas,
        token,
        etiqueta_origen=None,
        progreso=None,
        reloj=None,
        obtener_asercion=None,
        sub_cuenta=None,
    ):
        progreso(Contadores(vistos=250, reenviados=240, duplicados=5))
        return ResultadoPasadaReenvio(contadores=Contadores(vistos=250, reenviados=240, duplicados=5))

    monkeypatch.setattr(cli, "ejecutar_pasada_reenvio", falso_ejecutar_pasada_reenvio)

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "fuente=cuenta-tok123 progreso vistos=250 reenviados=240 duplicados=5" in salida.out


# ---------------------------------------------------------------------------
# BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1 -- a revoked `reenvio` source's
# own `pendientes/<token>/` backlog is kept 30 days, then deleted by the
# next ordinary pass.
# ---------------------------------------------------------------------------


class _R2Falso:
    """Replaces `cli.R2Client` -- never touches the network. Only the
    methods this cleanup sweep actually calls."""

    def __init__(self, objetos: dict[str, bytes]) -> None:
        self.objetos = dict(objetos)
        self.eliminados: list[str] = []
        self.cerrado = False

    def listar_objetos(self, prefijo: str):
        from duna_buzon.r2 import ObjetoR2

        return [
            ObjetoR2(clave=clave, tamano=len(contenido))
            for clave, contenido in sorted(self.objetos.items())
            if clave.startswith(prefijo)
        ]

    def eliminar_objeto(self, clave: str) -> None:
        self.eliminados.append(clave)
        del self.objetos[clave]

    def cerrar(self) -> None:
        self.cerrado = True


def _escribir_fuente_reenvio_revocada(tmp_path: Path, *, id: str, token: str) -> Path:
    directorio = tmp_path / "fuentes" / id
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id=id,
            proveedor="reenvio",
            direccion=f"{token}@entrada.duna.solutions",
            etiqueta=f"{token}@entrada.duna.solutions",
            token_finanzas_ref="sub-carlos",
            activa=False,
            origen="cuenta",
        ),
    )
    return directorio


def test_revocar_una_fuente_reenvio_marca_revocada_desde(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The FIRST pull that no longer returns a `reenvio` source already
    active marks `revocada_desde` to that pass's own moment -- the 30-day
    retention clock starts here, not later when some cleanup pass happens
    to notice."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_r2(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-tok123")
    fuente_reenvio = FuenteCuenta(id="tok123", proveedor="reenvio", direccion="tok123@entrada.duna.solutions")
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_reenvio]))
    monkeypatch.setattr(cli, "R2Client", lambda **kw: _R2Falso({}))

    def falso_ejecutar_pasada_reenvio(**kwargs):
        from duna_buzon.reenvio import ResultadoPasadaReenvio

        return ResultadoPasadaReenvio(contadores=Contadores(vistos=1))

    monkeypatch.setattr(cli, "ejecutar_pasada_reenvio", falso_ejecutar_pasada_reenvio)
    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_revocada_desde(str(tmp_path / "fuentes" / "cuenta-tok123")) is None

    # Second pass: Cuenta Duna no longer returns this source.
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([]))
    _escribir_fuente_y_reglas(tmp_path)  # a local active source so the pass still runs
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )
    antes = datetime.datetime.now(datetime.UTC)
    assert cli.comando_sincronizar(config) == 0
    despues = datetime.datetime.now(datetime.UTC)

    desde = modulo_alerta.cargar_revocada_desde(str(tmp_path / "fuentes" / "cuenta-tok123"))
    assert desde is not None
    assert antes <= desde <= despues


def test_reconectar_una_fuente_reenvio_limpia_revocada_desde(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A source reconnected (Cuenta Duna returns it again) must never carry
    a stale `revocada_desde` forward -- the next revocation, if any, starts
    its own fresh 30-day clock."""
    from duna_buzon.reenvio import ResultadoPasadaReenvio
    from duna_buzon.sincronizar import Contadores

    config = _config_con_cuenta_y_r2(tmp_path)
    directorio = _escribir_fuente_reenvio_revocada(tmp_path, id="cuenta-tok123", token="tok123")
    _escribir_reglas_vacias_en(directorio)
    modulo_alerta.marcar_revocada(str(directorio), datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC))

    fuente_reenvio = FuenteCuenta(id="tok123", proveedor="reenvio", direccion="tok123@entrada.duna.solutions")
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_reenvio]))
    monkeypatch.setattr(cli, "R2Client", lambda **kw: _R2Falso({}))
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada_reenvio",
        lambda **kwargs: ResultadoPasadaReenvio(contadores=Contadores(vistos=1)),
    )

    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_revocada_desde(str(directorio)) is None


def test_limpieza_elimina_tras_30_dias_e_informa_en_el_resumen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_r2(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)  # a local active source so the pass runs at all
    directorio = _escribir_fuente_reenvio_revocada(tmp_path, id="cuenta-tok999", token="tok999")
    hace_31_dias = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=31)
    modulo_alerta.marcar_revocada(str(directorio), hace_31_dias)

    r2 = _R2Falso({"pendientes/tok999/1.eml": b"uno", "pendientes/tok999/2.eml": b"dos"})
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([]))
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert r2.eliminados == ["pendientes/tok999/1.eml", "pendientes/tok999/2.eml"]
    assert salida.out.count("fuente=cuenta-tok999 revocado limpieza eliminado") == 2
    assert "reenvio: limpieza revocados eliminados=2 fuentes_revisadas=1" in salida.out


def test_limpieza_antes_de_30_dias_no_elimina_nada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_r2(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    directorio = _escribir_fuente_reenvio_revocada(tmp_path, id="cuenta-tok999", token="tok999")
    hace_5_dias = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=5)
    modulo_alerta.marcar_revocada(str(directorio), hace_5_dias)

    r2 = _R2Falso({"pendientes/tok999/1.eml": b"uno"})
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([]))
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert r2.eliminados == []
    assert "pendientes/tok999/1.eml" in r2.objetos
    assert "limpieza" not in salida.out


def test_limpieza_sin_marcador_previo_lo_registra_ahora_y_no_elimina(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A source revoked before this marker existed (or whose write never
    happened for any other reason) is never deleted on the first pass that
    notices the marker absent -- it starts the 30-day clock from NOW."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_r2(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    directorio = _escribir_fuente_reenvio_revocada(tmp_path, id="cuenta-tok999", token="tok999")
    assert modulo_alerta.cargar_revocada_desde(str(directorio)) is None

    r2 = _R2Falso({"pendientes/tok999/1.eml": b"uno"})
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([]))
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert r2.eliminados == []
    assert "pendientes/tok999/1.eml" in r2.objetos
    assert modulo_alerta.cargar_revocada_desde(str(directorio)) is not None
    assert "limpieza" not in salida.out


def test_limpieza_corre_aunque_no_haya_ninguna_fuente_activa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-SINCRONIZAR-SIN-ACTIVAS-BLOQUEA-LIMPIEZA-1 -- an install whose
    ONLY ever-configured source is a now-revoked `reenvio` one has no
    active source at all, so the pass still reports "no active sources"
    (and still exits 1) -- but its 30-day-old R2 backlog must be deleted
    on this very pass, not held forever waiting for an active source that
    will never come back."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_r2(tmp_path)
    directorio = _escribir_fuente_reenvio_revocada(tmp_path, id="cuenta-tok999", token="tok999")
    hace_31_dias = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=31)
    modulo_alerta.marcar_revocada(str(directorio), hace_31_dias)

    r2 = _R2Falso({"pendientes/tok999/1.eml": b"uno", "pendientes/tok999/2.eml": b"dos"})
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([]))
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    llamado_ejecutar_pasada = []
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: (
            llamado_ejecutar_pasada.append("llamado") or ResultadoPasada(contadores=Contadores(vistos=1))
        ),
    )

    assert cli.comando_sincronizar(config) == 1
    salida = capsys.readouterr()
    assert "no active sources" in salida.err
    assert not llamado_ejecutar_pasada  # no active source means no provider pass runs
    assert r2.eliminados == ["pendientes/tok999/1.eml", "pendientes/tok999/2.eml"]
    assert salida.out.count("fuente=cuenta-tok999 revocado limpieza eliminado") == 2
    assert "reenvio: limpieza revocados eliminados=2 fuentes_revisadas=1" in salida.out
    assert r2.cerrado is True


def test_limpieza_nunca_toca_una_fuente_reenvio_todavia_activa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.reenvio import ResultadoPasadaReenvio
    from duna_buzon.sincronizar import Contadores

    config = _config_con_cuenta_y_r2(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-tok123")
    fuente_reenvio = FuenteCuenta(id="tok123", proveedor="reenvio", direccion="tok123@entrada.duna.solutions")
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_reenvio]))

    r2 = _R2Falso({"pendientes/tok123/1.eml": b"uno"})
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada_reenvio",
        lambda **kwargs: ResultadoPasadaReenvio(contadores=Contadores(vistos=1)),
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert r2.eliminados == []
    assert "pendientes/tok123/1.eml" in r2.objetos
    assert "limpieza" not in salida.out


def test_fuente_zoho_sin_servidor_cuentas_se_marca_inactiva_y_no_se_ejecuta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BUZON-ZOHO-REST-1 -- Cuenta Duna has not yet learned a data centre
    for this Zoho mailbox (`servidor_cuentas is None`): it is flagged for
    reconnection, exactly like a revoked source, on the FIRST pull that
    sees it -- never read against a guessed host."""
    from duna_buzon.fuentes import cargar_fuente
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-zoho1")

    fuente_cuenta = FuenteCuenta(
        id="zoho1",
        proveedor="zoho",
        direccion="persona@zoho.eu",
        access_token="token-zoho",
        expira_en_segundos=3600,
        servidor_cuentas=None,
        dominio_api=None,
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))

    llamadas_ejecutadas: list[str] = []

    def _nunca_construir_proveedor(*args, **kwargs):
        llamadas_ejecutadas.append("llamado")
        raise AssertionError("a reconnect-flagged Zoho source must never build a provider")

    monkeypatch.setattr(cli, "construir_proveedor", _nunca_construir_proveedor)
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 1  # no active sources at all
    assert not llamadas_ejecutadas

    fuente = cargar_fuente(str(tmp_path), "cuenta-zoho1")
    assert fuente.proveedor == "zoho"
    assert fuente.activa is False
    assert fuente.servidor_cuentas is None


def test_fuente_zoho_con_servidor_cuentas_eu_se_ejecuta_activa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.fuentes import cargar_fuente
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-zoho1")

    fuente_cuenta = FuenteCuenta(
        id="zoho1",
        proveedor="zoho",
        direccion="persona@zoho.eu",
        access_token="token-zoho-secreto",
        expira_en_segundos=3600,
        servidor_cuentas="https://accounts.zoho.eu",
        dominio_api="https://www.zohoapis.eu",
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))

    tokens_vistos: list[str] = []

    def falso_construir_proveedor(fuente, token, cursor_proveedor_inicial=None):
        tokens_vistos.append(token)
        assert fuente.servidor_cuentas == "https://accounts.zoho.eu"
        return _ProveedorFalso()

    monkeypatch.setattr(cli, "construir_proveedor", falso_construir_proveedor)
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=4))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "fuente=cuenta-zoho1 vistos=4" in salida.out
    assert tokens_vistos == ["token-zoho-secreto"]

    fuente = cargar_fuente(str(tmp_path), "cuenta-zoho1")
    assert fuente.proveedor == "zoho"
    assert fuente.activa is True
    assert fuente.servidor_cuentas == "https://accounts.zoho.eu"
    assert fuente.dominio_api == "https://www.zohoapis.eu"


def test_fuente_zoho_primera_pasada_fija_el_corte_de_identidad_en_el_cursor_inicial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1 -- the very first pass this code
    ever runs for a Zoho source has no `corte_identidad_zoho.json` yet
    (`cargar_corte_identidad_zoho` returns `None`), so `_ejecutar_una_fuente`
    fixes it to THIS pass's own `cursor_inicial` -- here, `reglas.desde`,
    since there is no `cursor.json` either -- writes it to disk, and passes
    that exact value on to `ejecutar_pasada` as `corte_identidad_contenido`."""
    from duna_buzon import cursor as modulo_cursor
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    directorio_fuente = tmp_path / "fuentes" / "cuenta-zoho1"
    _escribir_reglas_vacias_en(directorio_fuente)

    fuente_cuenta = FuenteCuenta(
        id="zoho1",
        proveedor="zoho",
        direccion="persona@zoho.eu",
        access_token="token-zoho-secreto",
        expira_en_segundos=3600,
        servidor_cuentas="https://accounts.zoho.eu",
        dominio_api="https://www.zohoapis.eu",
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    kwargs_capturados: dict = {}

    def _ejecutar_pasada_falsa(**kwargs):
        kwargs_capturados.update(kwargs)
        return ResultadoPasada(contadores=Contadores(vistos=0))

    monkeypatch.setattr(cli, "ejecutar_pasada", _ejecutar_pasada_falsa)

    assert cli.comando_sincronizar(config) == 0

    esperado = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)  # reglas.desde, no cursor.json yet
    assert kwargs_capturados["corte_identidad_contenido"] == esperado
    assert modulo_cursor.cargar_corte_identidad_zoho(str(directorio_fuente)) == esperado


def test_fuente_zoho_segunda_pasada_reutiliza_el_corte_ya_fijado_sin_moverlo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boundary is read-only from the second pass on, however far
    `cursor.json` has since advanced -- never re-derived from the current
    `cursor_inicial`. See `cursor.py`'s own docstring for why a MOVING
    boundary would manufacture a duplicate out of the ordinary overlap
    re-scan instead of preventing one."""
    from duna_buzon import cursor as modulo_cursor
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    directorio_fuente = tmp_path / "fuentes" / "cuenta-zoho1"
    _escribir_reglas_vacias_en(directorio_fuente)

    corte_ya_fijado = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)
    modulo_cursor.guardar_corte_identidad_zoho(str(directorio_fuente), corte_ya_fijado)
    # The cursor has since moved well past the fixed boundary -- an
    # ordinary later pass, not the first one.
    modulo_cursor.guardar_cursor(str(directorio_fuente), datetime.datetime(2026, 6, 1, tzinfo=datetime.UTC))

    fuente_cuenta = FuenteCuenta(
        id="zoho1",
        proveedor="zoho",
        direccion="persona@zoho.eu",
        access_token="token-zoho-secreto",
        expira_en_segundos=3600,
        servidor_cuentas="https://accounts.zoho.eu",
        dominio_api="https://www.zohoapis.eu",
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    kwargs_capturados: dict = {}

    def _ejecutar_pasada_falsa(**kwargs):
        kwargs_capturados.update(kwargs)
        return ResultadoPasada(contadores=Contadores(vistos=0))

    monkeypatch.setattr(cli, "ejecutar_pasada", _ejecutar_pasada_falsa)

    assert cli.comando_sincronizar(config) == 0

    assert kwargs_capturados["corte_identidad_contenido"] == corte_ya_fijado
    assert kwargs_capturados["cursor_inicial"] == datetime.datetime(2026, 6, 1, tzinfo=datetime.UTC)
    # Still exactly what was there before this pass -- never rewritten.
    assert modulo_cursor.cargar_corte_identidad_zoho(str(directorio_fuente)) == corte_ya_fijado


def test_fuente_de_cuenta_reconectada_reanuda_el_cursor_existente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime

    from duna_buzon import cursor as modulo_cursor
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    directorio_cuenta = tmp_path / "fuentes" / "cuenta-abc123"
    _escribir_reglas_vacias_en(directorio_cuenta)
    cursor_previo = datetime.datetime(2026, 6, 1, tzinfo=datetime.UTC)
    modulo_cursor.guardar_cursor(str(directorio_cuenta), cursor_previo)

    fuente_cuenta = FuenteCuenta(
        id="abc123",
        proveedor="google",
        direccion="carlos@gmail.com",
        access_token="token-reconectado",
        expira_en_segundos=3600,
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    cursores_vistos: list[datetime.datetime] = []

    def falso_ejecutar_pasada(*, cursor_inicial, **kwargs):
        cursores_vistos.append(cursor_inicial)
        return ResultadoPasada(contadores=Contadores(vistos=1))

    monkeypatch.setattr(cli, "ejecutar_pasada", falso_ejecutar_pasada)

    assert cli.comando_sincronizar(config) == 0
    assert cursores_vistos == [cursor_previo]


# ---------------------------------------------------------------------------
# Estado heartbeat push to Cuenta Duna (BUZON-ESTADO-A-CUENTA-1)
# ---------------------------------------------------------------------------


def _config_con_cuenta_y_estado(tmp_path: Path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
            "BUZON_CUENTA_URL": "https://cuenta.duna.internal",
            "BUZON_CUENTA_CLIENT_ID": "buzon",
            "BUZON_CUENTA_CLIENT_SECRET": "secreto-cuenta",
            "BUZON_CUENTA_SUB": "sub-carlos",
            "BUZON_ENVIAR_ESTADO_CUENTA": "1",
        }
    )


class _CuentaClienteEstadoFalso:
    """Replaces `cli.CuentaClient` for the heartbeat tests below -- fakes
    BOTH `listar_fuentes` (the existing pull, which `_pull_fuentes_cuenta`
    always attempts the moment Cuenta is configured) and `enviar_estado`
    (this slice's own push), never touching the network."""

    def __init__(
        self,
        *,
        pull_resultado: list[FuenteCuenta] | CuentaPullError | None = None,
        estado_resultado: CuentaPullError | None = None,
        **kwargs: object,
    ) -> None:
        self._pull_resultado = pull_resultado if pull_resultado is not None else []
        self._estado_resultado = estado_resultado
        self.cerrado = False
        self.estado_llamado = False
        self.fuentes_enviadas: list | None = None
        self.enviado_en: datetime.datetime | None = None

    def listar_fuentes(self) -> list[FuenteCuenta]:
        if isinstance(self._pull_resultado, CuentaPullError):
            raise self._pull_resultado
        return self._pull_resultado

    def enviar_estado(self, fuentes: list, *, enviado_en: datetime.datetime) -> None:
        self.estado_llamado = True
        self.fuentes_enviadas = fuentes
        self.enviado_en = enviado_en
        if self._estado_resultado is not None:
            raise self._estado_resultado

    def cerrar(self) -> None:
        self.cerrado = True


def test_estado_cuenta_apagado_nunca_llama_a_enviar_estado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The switch defaults OFF: even with Cuenta fully configured (so the
    EXISTING pull still runs), this slice's own push is never attempted."""
    config = _config_con_cuenta(tmp_path)  # BUZON_ENVIAR_ESTADO_CUENTA not set
    assert config.enviar_estado_cuenta is False
    _escribir_fuente_y_reglas(tmp_path)

    instancias: list[_CuentaClienteEstadoFalso] = []

    def fabrica(**kw: object) -> _CuentaClienteEstadoFalso:
        instancia = _CuentaClienteEstadoFalso()
        instancias.append(instancia)
        return instancia

    monkeypatch.setattr(cli, "CuentaClient", fabrica)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    assert not any(i.estado_llamado for i in instancias)


def _correr_pasada_local_con_estado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, vistos: int = 12, reenviados: int = 3
) -> list:
    """Runs one clean `sincronizar` pass over the usual LOCAL
    `hotmail-carlos` source, with the estado push switched on and a fake
    `CuentaClient` that records exactly what `enviar_estado` was called
    with. Returns that call's own `fuentes` list."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_estado(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)

    instancias: list[_CuentaClienteEstadoFalso] = []

    def fabrica(**kw: object) -> _CuentaClienteEstadoFalso:
        instancia = _CuentaClienteEstadoFalso()
        instancias.append(instancia)
        return instancia

    monkeypatch.setattr(cli, "CuentaClient", fabrica)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=vistos, reenviados=reenviados)),
    )

    assert cli.comando_sincronizar(config) == 0

    llamadas_estado = [i for i in instancias if i.estado_llamado]
    assert len(llamadas_estado) == 1
    assert llamadas_estado[0].fuentes_enviadas is not None
    return llamadas_estado[0].fuentes_enviadas


def test_estado_cuenta_prendido_envia_la_fuente_local_con_el_cuerpo_del_contrato(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fuentes_enviadas = _correr_pasada_local_con_estado(tmp_path, monkeypatch, vistos=12, reenviados=3)

    assert len(fuentes_enviadas) == 1
    fila = fuentes_enviadas[0]
    assert fila.fuente_id == "hotmail-carlos"
    assert fila.proveedor == "microsoft"
    assert fila.direccion == "carlos@hotmail.com"  # unmasked here -- `CuentaClient.enviar_estado` masks it
    assert fila.etiqueta == "Hotmail"
    assert fila.origen == "buzon"
    assert fila.vistos == 12
    assert fila.reenviados == 3
    assert fila.alerta is None


def test_estado_cuenta_nunca_manda_mas_que_los_campos_enumerados(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing but what `FuenteEstadoWire` itself carries ever reaches
    `enviar_estado` -- no subject, sender, token, or address beyond this
    one field, which `cuenta.py`'s own wire builder then masks."""
    import dataclasses

    from duna_buzon.cuenta import FuenteEstadoWire

    fuentes_enviadas = _correr_pasada_local_con_estado(tmp_path, monkeypatch)
    campos = {f.name for f in dataclasses.fields(FuenteEstadoWire)}
    assert campos == {
        "fuente_id",
        "proveedor",
        "direccion",
        "etiqueta",
        "origen",
        "ultimo_paso_en",
        "vistos",
        "reenviados",
        "alerta",
        "fuente_conectada_id",
    }


def test_estado_cuenta_incluye_fuente_de_cuenta_pulled_con_origen_cuenta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_estado(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-abc123")

    fuente_cuenta = FuenteCuenta(
        id="abc123",
        proveedor="google",
        direccion="carlos@gmail.com",
        access_token="token-cuenta-secreto",
        expira_en_segundos=3600,
    )

    instancias: list[_CuentaClienteEstadoFalso] = []

    def fabrica(**kw: object) -> _CuentaClienteEstadoFalso:
        instancia = _CuentaClienteEstadoFalso(pull_resultado=[fuente_cuenta])
        instancias.append(instancia)
        return instancia

    monkeypatch.setattr(cli, "CuentaClient", fabrica)
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=2))
    )

    assert cli.comando_sincronizar(config) == 0

    llamadas_estado = [i for i in instancias if i.estado_llamado]
    assert len(llamadas_estado) == 1
    fuentes_enviadas = llamadas_estado[0].fuentes_enviadas
    assert len(fuentes_enviadas) == 1
    assert fuentes_enviadas[0].fuente_id == "cuenta-abc123"
    assert fuentes_enviadas[0].origen == "cuenta"
    assert fuentes_enviadas[0].direccion == "carlos@gmail.com"


def test_estado_cuenta_fuente_de_cuenta_revocada_se_marca_reingreso_requerido(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_estado(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-abc123")

    fuente_cuenta = FuenteCuenta(
        id="abc123",
        proveedor="google",
        direccion="carlos@gmail.com",
        access_token="token-1",
        expira_en_segundos=3600,
    )
    instancias: list[_CuentaClienteEstadoFalso] = []

    def fabrica_primera_pasada(**kw: object) -> _CuentaClienteEstadoFalso:
        instancia = _CuentaClienteEstadoFalso(pull_resultado=[fuente_cuenta])
        instancias.append(instancia)
        return instancia

    monkeypatch.setattr(cli, "CuentaClient", fabrica_primera_pasada)
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0  # first pass: source connects and runs

    # Second pass: Cuenta Duna no longer returns this source (revoked) --
    # no OTHER active source exists, so the pass itself reports "no active
    # sources" (exit 1) and never reaches the push; what matters here is
    # that the revoked, still-on-disk source is reachable for a LATER push
    # once some other source is active again. Add a local source so the
    # pass (and the push) still runs.
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")

    instancias.clear()

    def fabrica_segunda_pasada(**kw: object) -> _CuentaClienteEstadoFalso:
        instancia = _CuentaClienteEstadoFalso(pull_resultado=[])
        instancias.append(instancia)
        return instancia

    monkeypatch.setattr(cli, "CuentaClient", fabrica_segunda_pasada)

    assert cli.comando_sincronizar(config) == 0

    llamadas_estado = [i for i in instancias if i.estado_llamado]
    assert len(llamadas_estado) == 1
    fuentes_enviadas = {f.fuente_id: f for f in llamadas_estado[0].fuentes_enviadas}
    assert fuentes_enviadas["cuenta-abc123"].alerta == "reingreso_requerido"
    assert fuentes_enviadas["hotmail-carlos"].alerta is None


def test_estado_cuenta_fuente_nunca_sincronizada_se_omite_del_envio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A source that was just added but never completed a single pass has
    no `historial.jsonl` yet -- nothing true to report, so it is left out
    of the heartbeat rather than sent with a fabricated 0/0. An INACTIVE
    source is the only way to have one on disk that the main loop never
    even attempts (every active source gets a pass attempt, successful or
    not, the moment `sincronizar` runs)."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_estado(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)

    # A second source, inactive and never run -- no historial.jsonl exists
    # for it at all.
    _escribir_fuente(
        tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions", activa=False
    )

    instancias: list[_CuentaClienteEstadoFalso] = []

    def fabrica(**kw: object) -> _CuentaClienteEstadoFalso:
        instancia = _CuentaClienteEstadoFalso()
        instancias.append(instancia)
        return instancia

    monkeypatch.setattr(cli, "CuentaClient", fabrica)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0

    llamadas_estado = [i for i in instancias if i.estado_llamado]
    assert len(llamadas_estado) == 1
    ids_enviados = {f.fuente_id for f in llamadas_estado[0].fuentes_enviadas}
    assert ids_enviados == {"hotmail-carlos"}
    assert not (tmp_path / "fuentes" / "legal-duna" / "historial.jsonl").exists()


def test_estado_cuenta_falla_nunca_falla_la_pasada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_estado(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)

    def fabrica(**kw: object) -> _CuentaClienteEstadoFalso:
        return _CuentaClienteEstadoFalso(estado_resultado=CuentaPullError(paso="estado", http_status=500))

    monkeypatch.setattr(cli, "CuentaClient", fabrica)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0  # the push's own failure never fails the pass
    salida = capsys.readouterr()
    assert "cuenta: cuenta estado http=500" in salida.err


# ---------------------------------------------------------------------------
# `fuente_conectada_id` on the heartbeat row (CUENTA-BUZON-FUENTE-ID-ECO-2)
# ---------------------------------------------------------------------------


def _fuente_cuenta_directorio(tmp_path: Path, **over: object) -> tuple[Path, FuenteConfig]:
    base: dict[str, object] = dict(
        id="cuenta-3fa85f64-5717-4562-b3fc-2c963f66afa6",
        proveedor="google",
        direccion="carlos@gmail.com",
        etiqueta="carlos@gmail.com",
        token_finanzas_ref="sub-carlos",
        activa=True,
        origen="cuenta",
        id_fuente_conectada="3fa85f64-5717-4562-b3fc-2c963f66afa6",
    )
    base.update(over)
    fuente = FuenteConfig(**base)  # type: ignore[arg-type]
    guardar_fuente(str(tmp_path), fuente)
    return tmp_path / "fuentes" / fuente.id, fuente


def test_estado_wire_para_fuente_de_cuenta_manda_su_uuid(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio, fuente = _fuente_cuenta_directorio(tmp_path)
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-26T10:00:00Z", vistos=2)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.fuente_conectada_id == "3fa85f64-5717-4562-b3fc-2c963f66afa6"


def test_estado_wire_para_fuente_local_manda_nulo(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-26T10:00:00Z", vistos=2)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.fuente_conectada_id is None


def test_estado_wire_para_fuente_json_legado_recupera_el_id_del_prefijo(tmp_path: Path) -> None:
    # No `id_fuente_conectada` key at all -- a `fuente.json` written before
    # this slice.
    config = _config(tmp_path)
    directorio, fuente = _fuente_cuenta_directorio(tmp_path, id_fuente_conectada=None)
    assert fuente.id_fuente_conectada is None
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-26T10:00:00Z", vistos=2)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.fuente_conectada_id == "3fa85f64-5717-4562-b3fc-2c963f66afa6"


def test_estado_wire_para_fuente_de_cuenta_inactiva_sigue_mandando_su_id(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio, fuente = _fuente_cuenta_directorio(tmp_path, activa=False)
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-26T10:00:00Z", vistos=2)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "reingreso_requerido"
    assert wire.fuente_conectada_id == "3fa85f64-5717-4562-b3fc-2c963f66afa6"


def test_estado_wire_para_id_malformado_no_lanza(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio, fuente = _fuente_cuenta_directorio(tmp_path, id_fuente_conectada="no-es-un-uuid")
    _agregar_pasada_historial(directorio, finalizado_en="2026-11-26T10:00:00Z", vistos=2)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    # `_estado_wire_para` still carries the malformed value through --
    # `CuentaClient.enviar_estado` is the one place that nulls it before
    # the wire, so a request never built never needs to raise either.
    assert wire.fuente_conectada_id == "no-es-un-uuid"


# ---------------------------------------------------------------------------
# The heartbeat tells the truth (BUZON-ESTADO-REAL-1)
# ---------------------------------------------------------------------------


def test_estado_wire_para_auth_fallando_alerta_sin_esperar_el_umbral(tmp_path: Path) -> None:
    """A local source whose LATEST pass failed on auth gets
    `alerta="reingreso_requerido"` on the Cuenta heartbeat immediately --
    well before `BUZON_ALERTA_AUTH_HORAS` (default 24h) would have let the
    OPERATOR-facing `estado`/`alertas` call it an ALERTA. `ultimo_paso_en`/
    `vistos` come from the earlier pass that actually read the mailbox, not
    from the failed attempt."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(directorio, finalizado_en="2026-12-01T09:00:00Z", vistos=5)
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-03T14:40:00Z",
        vistos=0,
        errors="auth error=token refresh failed: run entrar",
    )
    ahora = datetime.datetime(2026, 12, 3, 15, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), ahora - datetime.timedelta(hours=1))

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "reingreso_requerido"
    assert wire.ultimo_paso_en == "2026-12-01T09:00:00Z"
    assert wire.vistos == 5
    assert wire.reenviados == 5


def test_estado_wire_para_auth_fallando_un_dia_entero_no_cambia_la_alerta_del_operador(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Same source, same one-hour-old auth failure as above: the person's
    heartbeat already shows `reingreso_requerido`, but the operator's own
    `estado` (BUZON_ALERTA_AUTH_HORAS still 24 by default) shows no ALERTA
    at all yet -- the threshold is a noise control for the operator's
    console only, untouched by this slice."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(directorio, finalizado_en="2026-12-01T09:00:00Z", vistos=5)
    ahora = datetime.datetime(2026, 12, 3, 15, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), ahora - datetime.timedelta(hours=1))

    wire = cli._estado_wire_para(config, fuente)
    assert wire is not None
    assert wire.alerta == "reingreso_requerido"

    monkeypatch.setattr(cli, "_ahora", lambda: ahora)
    assert cli.comando_estado(config) == 0
    assert "ALERTA" not in capsys.readouterr().out


def test_estado_wire_para_recuperacion_limpia_la_alerta(tmp_path: Path) -> None:
    """The next pass that authenticates again clears
    `auth_fallando_desde` (`alerta.limpiar_auth_fallando`, called by
    `_ejecutar_una_fuente`) -- the heartbeat for the SAME source then shows
    no alert, and its own fresh numbers."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-01T09:00:00Z",
        vistos=0,
        errors="auth error=token refresh failed: run entrar",
    )
    _agregar_pasada_historial(directorio, finalizado_en="2026-12-03T14:40:00Z", vistos=7)
    # No `alerta.json` on disk -- the recovering pass already removed it.

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta is None
    assert wire.ultimo_paso_en == "2026-12-03T14:40:00Z"
    assert wire.vistos == 7


def test_estado_wire_para_fuente_nunca_exitosa_se_omite(tmp_path: Path) -> None:
    """A source whose EVERY recorded pass failed before reaching the
    mailbox (every one here is an auth failure) has nothing true to report
    for the wire's own REQUIRED `ultimo_paso_en` -- left out of the
    heartbeat entirely, same as a source with no `historial.jsonl` at all."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    for momento in ("2026-12-01T09:00:00Z", "2026-12-02T09:00:00Z", "2026-12-03T09:00:00Z"):
        _agregar_pasada_historial(
            directorio, finalizado_en=momento, vistos=0, errors="auth error=token refresh failed: run entrar"
        )

    wire = cli._estado_wire_para(config, fuente)

    assert wire is None


def test_estado_wire_para_pasada_de_reglas_error_no_cuenta_como_lectura(tmp_path: Path) -> None:
    """A `reglas error=...` stop never reaches `listar_mensajes` either --
    not an auth problem (so it never sets `alerta`), but still not a pass
    whose numbers the heartbeat should report."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(directorio, finalizado_en="2026-12-01T09:00:00Z", vistos=2)
    _agregar_pasada_historial(
        directorio, finalizado_en="2026-12-03T09:00:00Z", vistos=0, errors="reglas error=json invalido"
    )

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta is None
    assert wire.ultimo_paso_en == "2026-12-01T09:00:00Z"
    assert wire.vistos == 2


def test_estado_wire_para_fallo_inesperado_manda_alerta_error(tmp_path: Path) -> None:
    """BUZON-CLI-PER-SOURCE-CATCHALL-1 -- a source whose MOST RECENT
    retained pass stopped on `comando_sincronizar`'s own per-source
    boundary (never an auth problem) reports the contract's OTHER alerta
    member on the heartbeat: `"error"` (`cuenta.AlertaEstadoWire`,
    `cuenta.py:92`)."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(directorio, finalizado_en="2026-12-01T09:00:00Z", vistos=2, leyo_buzon=True)
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-03T09:00:00Z",
        vistos=0,
        errors="error inesperado=RuntimeError",
        leyo_buzon=False,
    )

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "error"
    assert wire.ultimo_paso_en == "2026-12-01T09:00:00Z"
    assert wire.vistos == 2


def test_estado_wire_para_fallo_inesperado_no_pisa_la_alerta_de_auth(tmp_path: Path) -> None:
    """An active auth alert always wins over the new `"error"` one -- the
    two never fire together by construction, but if a stale unexpected-
    failure line were ever the latest retained pass alongside a LIVE auth
    marker, `reingreso_requerido` is still the one sent."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-03T09:00:00Z",
        vistos=0,
        errors="error inesperado=RuntimeError",
        leyo_buzon=False,
    )
    modulo_alerta.marcar_auth_fallando(str(directorio), datetime.datetime(2026, 12, 3, tzinfo=datetime.UTC))

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "reingreso_requerido"


# ---------------------------------------------------------------------------
# A source never vanishes while alerting, however long it has failed
# (BUZON-ESTADO-REAL-2, closing BUZON-ESTADO-REAL-1-1 and BUZON-ESTADO-REAL-1-2)
# ---------------------------------------------------------------------------


def test_estado_wire_para_25_fallos_de_auth_tras_un_exito_sigue_mandando_el_exito_viejo(
    tmp_path: Path,
) -> None:
    """BUZON-ESTADO-REAL-1-2 -- a source whose retained window (the most
    recent `historial.CAPACIDAD`, 20) is now entirely auth failures still
    reports its earlier TRUE success and the alert, because that success was
    also persisted outside the bounded log (`historial.ultimo_exito.json`,
    written by `_agregar_historial` the one time it actually happened). It
    never vanishes just because the failing streak outlasted the cap."""
    from duna_buzon import historial as modulo_historial

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")

    modulo_historial.guardar_ultimo_exito(
        str(directorio),
        modulo_historial.UltimoExito(finalizado_en="2026-11-10T09:00:00Z", vistos=5, reenviados=5),
    )
    for n in range(25):
        _agregar_pasada_historial(
            directorio,
            finalizado_en=f"2026-12-01T09:{n:02d}:00Z",
            vistos=0,
            errors="auth error=token refresh failed: run entrar",
        )
    ahora = datetime.datetime(2026, 12, 3, 15, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), ahora - datetime.timedelta(days=2))

    registros, _ = modulo_historial.leer_historial(str(directorio))
    assert len(registros) == modulo_historial.CAPACIDAD
    assert all(r.errors is not None for r in registros)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "reingreso_requerido"
    assert wire.ultimo_paso_en == "2026-11-10T09:00:00Z"
    assert wire.vistos == 5
    assert wire.reenviados == 5


def test_estado_wire_para_fuente_nunca_exitosa_fallando_auth_se_envia_con_alerta(tmp_path: Path) -> None:
    """BUZON-ESTADO-REAL-1-2's other half -- a source with no success
    recorded ANYWHERE (no retained pass ever read the mailbox, and
    `ultimo_exito.json` was never written either, because none ever has)
    is still sent, WITH the alert, as long as it is failing on auth right
    now: `ultimo_paso_en` names the one real instant this connector can --
    when the current unbroken run of auth failures began -- with `vistos`/
    `reenviados` both `0`, true rather than fabricated, since nothing has
    ever been read. Never dropped just because it has never once worked."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    for momento in ("2026-12-01T09:00:00Z", "2026-12-02T09:00:00Z", "2026-12-03T09:00:00Z"):
        _agregar_pasada_historial(
            directorio, finalizado_en=momento, vistos=0, errors="auth error=token refresh failed: run entrar"
        )
    desde = datetime.datetime(2026, 12, 1, 9, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "reingreso_requerido"
    assert wire.ultimo_paso_en == "2026-12-01T09:00:00Z"
    assert wire.vistos == 0
    assert wire.reenviados == 0


def test_estado_wire_para_fuente_nunca_exitosa_y_sin_fallo_de_auth_se_omite(tmp_path: Path) -> None:
    """The one case this slice deliberately leaves exactly as it was: a
    source with no success anywhere and NOT currently failing on auth
    either (e.g. every retained pass is a `reglas error=...`) still has
    nothing true to report, so it stays out of the heartbeat -- same as
    before BUZON-ESTADO-REAL-2."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(
        directorio, finalizado_en="2026-12-01T09:00:00Z", vistos=0, errors="reglas error=json invalido"
    )

    wire = cli._estado_wire_para(config, fuente)

    assert wire is None


def test_leyo_buzon_linea_legada_cae_al_prefijo_pero_la_persistida_manda(tmp_path: Path) -> None:
    """A `RegistroPasada` with no persisted `leyo_buzon` (`None`, exactly
    what a line written before BUZON-ESTADO-REAL-2 deserializes to) falls
    back to the old prefix rule; one that DOES carry the boolean is read
    directly, even when it disagrees with what the prefix guess would have
    said -- proving the persisted value is authoritative, not merely
    agreeing with the heuristic by coincidence."""
    from duna_buzon import historial

    legado_limpio = historial.RegistroPasada(
        finalizado_en="2026-12-01T09:00:00Z", vistos=1, reenviados=1, duplicados=0, omitidos=0, errors=None
    )
    legado_auth = historial.RegistroPasada(
        finalizado_en="2026-12-01T09:00:00Z",
        vistos=0,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        errors="auth error=x",
    )
    assert legado_limpio.leyo_buzon is None
    assert cli._leyo_buzon(legado_limpio) is True
    assert cli._leyo_buzon(legado_auth) is False

    persistido_false = historial.RegistroPasada(
        finalizado_en="2026-12-01T09:00:00Z",
        vistos=1,
        reenviados=1,
        duplicados=0,
        omitidos=0,
        errors=None,
        leyo_buzon=False,
    )
    persistido_true = historial.RegistroPasada(
        finalizado_en="2026-12-01T09:00:00Z",
        vistos=0,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        errors="auth error=x",
        leyo_buzon=True,
    )
    assert cli._leyo_buzon(persistido_false) is False
    assert cli._leyo_buzon(persistido_true) is True


# ---------------------------------------------------------------------------
# A successful pull/push is now VISIBLE (BUZON-CUENTA-PULL-VISIBLE-1)
# ---------------------------------------------------------------------------


def test_pull_exitoso_imprime_linea_de_conteo_sin_secretos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-abc123")

    fuente_cuenta = FuenteCuenta(
        id="abc123",
        proveedor="google",
        direccion="carlos@gmail.com",
        access_token="token-cuenta-secreto",
        expira_en_segundos=3600,
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "cuenta: pull ok fuentes=1 inactivadas=0" in salida.out
    assert "cuenta.duna.internal" not in salida.out
    assert "sub-carlos" not in salida.out
    assert "token-cuenta-secreto" not in salida.out


def test_pull_exitoso_persiste_cuenta_estado_json_sin_secretos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    _escribir_reglas_vacias_en(tmp_path / "fuentes" / "cuenta-abc123")

    fuente_cuenta = FuenteCuenta(
        id="abc123",
        proveedor="google",
        direccion="carlos@gmail.com",
        access_token="token-cuenta-secreto",
        expira_en_segundos=3600,
    )
    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso([fuente_cuenta]))
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0

    ruta = tmp_path / "cuenta_estado.json"
    texto = ruta.read_text(encoding="utf-8")
    assert "cuenta.duna.internal" not in texto
    assert "sub-carlos" not in texto
    assert "token-cuenta-secreto" not in texto

    contenido = json.loads(texto)
    assert contenido["ultimo_pull"]["fuentes"] == 1
    assert contenido["ultimo_pull"]["inactivadas"] == 0
    assert "en" in contenido["ultimo_pull"]


def test_pull_fallido_no_persiste_ni_imprime_la_linea_de_exito(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)

    monkeypatch.setattr(cli, "CuentaClient", lambda **kw: _CuentaClienteFalso(CuentaPullError(http_status=404)))
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "cuenta: pull ok" not in salida.out
    assert "cuenta: cuenta fuentes http=404" in salida.err
    assert not (tmp_path / "cuenta_estado.json").exists()


def test_estado_cuenta_exitoso_imprime_linea_de_conteo_sin_secretos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _correr_pasada_local_con_estado(tmp_path, monkeypatch)
    salida = capsys.readouterr()
    assert "cuenta: estado enviado fuentes=1 http=204" in salida.out
    assert "cuenta.duna.internal" not in salida.out
    assert "sub-carlos" not in salida.out
    assert "secreto-cuenta" not in salida.out


def test_estado_cuenta_exitoso_persiste_cuenta_estado_json_sin_secretos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _correr_pasada_local_con_estado(tmp_path, monkeypatch, vistos=5, reenviados=1)

    ruta = tmp_path / "cuenta_estado.json"
    texto = ruta.read_text(encoding="utf-8")
    assert "cuenta.duna.internal" not in texto
    assert "sub-carlos" not in texto
    assert "secreto-cuenta" not in texto

    contenido = json.loads(texto)
    assert contenido["ultimo_estado"]["fuentes"] == 1
    assert contenido["ultimo_estado"]["http"] == 204
    assert "en" in contenido["ultimo_estado"]
    # the pull `_correr_pasada_local_con_estado` always attempts (Cuenta is
    # configured) also succeeded (0 fuentes pulled) and left its own key.
    assert contenido["ultimo_pull"]["fuentes"] == 0


def test_estado_cuenta_fallido_no_persiste_ni_imprime_su_linea_de_exito(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config_con_cuenta_y_estado(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)

    def fabrica(**kw: object) -> _CuentaClienteEstadoFalso:
        return _CuentaClienteEstadoFalso(estado_resultado=CuentaPullError(paso="estado", http_status=500))

    monkeypatch.setattr(cli, "CuentaClient", fabrica)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "cuenta: estado enviado" not in salida.out
    assert "cuenta: cuenta estado http=500" in salida.err

    contenido = json.loads((tmp_path / "cuenta_estado.json").read_text(encoding="utf-8"))
    assert "ultimo_estado" not in contenido  # the push failed -- only the pull's own success is there


def test_comando_estado_muestra_ultimo_pull_y_estado_cuando_existen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    cripto.asegurar_directorio_datos(tmp_path)
    (tmp_path / "cuenta_estado.json").write_text(
        json.dumps(
            {
                "ultimo_pull": {"en": "2026-11-27T10:00:00Z", "fuentes": 2, "inactivadas": 1},
                "ultimo_estado": {"en": "2026-11-27T10:00:05Z", "fuentes": 3, "http": 204},
            }
        ),
        encoding="utf-8",
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr()
    assert "cuenta: ultimo pull en=2026-11-27T10:00:00Z fuentes=2 inactivadas=1" in salida.out
    assert "cuenta: ultimo estado en=2026-11-27T10:00:05Z fuentes=3 http=204" in salida.out


def test_comando_estado_sin_cuenta_estado_no_imprime_nada_nuevo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cuenta never configured (or configured but never once successful) --
    no `cuenta_estado.json` at all, so `estado` prints nothing new."""
    config = _config(tmp_path)
    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr()
    assert "cuenta:" not in salida.out


# ---------------------------------------------------------------------------
# `rebobinar-cursor <fuente> <fecha> [--aplicar]` (BUZON-CURSOR-REBOBINAR-CLI-1)
# ---------------------------------------------------------------------------


def _pinned_now(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> datetime.datetime:
    # Midnight-aligned so "N days back" lands on a clean calendar date --
    # 2026-11-19T00:00:00 minus 90 days is exactly 2026-08-21T00:00:00.
    ahora = datetime.datetime(2026, 11, 19, 0, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: ahora)
    return ahora


def test_rebobinar_cursor_id_desconocido_es_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _pinned_now(tmp_path, monkeypatch)
    assert cli.comando_rebobinar_cursor(config, "no-existe", "2026-11-01", aplicar=False) == 1
    assert "no-existe" in capsys.readouterr().err


def test_rebobinar_cursor_fecha_invalida_es_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "no-es-una-fecha", aplicar=False) == 1
    salida = capsys.readouterr().err
    assert "not a valid" in salida.lower()


def test_rebobinar_cursor_rechaza_fecha_futura(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-12-01", aplicar=False) == 1
    assert "future" in capsys.readouterr().err.lower()


def test_rebobinar_cursor_rechaza_mas_de_90_dias_atras(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    # "now" is pinned to 2026-11-19; 91 days back is 2026-08-20.
    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-08-20", aplicar=False) == 1
    assert "90" in capsys.readouterr().err


def test_rebobinar_cursor_acepta_exactamente_90_dias_atras(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    # 90 days back from 2026-11-19 is 2026-08-21.
    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-08-21", aplicar=False) == 0


def test_rebobinar_cursor_dry_run_no_escribe_nada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon import cursor as modulo_cursor

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    cursor_previo = datetime.datetime(2026, 10, 1, tzinfo=datetime.UTC)
    modulo_cursor.guardar_cursor(str(directorio), cursor_previo)

    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-11-01", aplicar=False) == 0
    salida = capsys.readouterr().out
    assert "cursor antes=2026-10-01T00:00:00+00:00" in salida
    assert "cursor despues=2026-11-01T00:00:00+00:00" in salida
    assert "dry-run" in salida.lower()

    # Nothing changed on disk.
    recargado = modulo_cursor.cargar_cursor(
        str(directorio), valor_inicial=datetime.datetime(2000, 1, 1, tzinfo=datetime.UTC)
    )
    assert recargado == cursor_previo


def test_rebobinar_cursor_dry_run_sin_cursor_previo_muestra_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)

    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-11-01", aplicar=False) == 0
    salida = capsys.readouterr().out
    assert "cursor antes=none" in salida


def test_rebobinar_cursor_aplicar_escribe_atomicamente_y_sin_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon import cursor as modulo_cursor

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    cursor_previo = datetime.datetime(2026, 10, 1, tzinfo=datetime.UTC)
    modulo_cursor.guardar_cursor(str(directorio), cursor_previo)

    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-11-01", aplicar=True) == 0
    salida = capsys.readouterr().out
    assert "cursor antes=2026-10-01T00:00:00+00:00" in salida
    assert "cursor despues=2026-11-01T00:00:00+00:00" in salida

    recargado = modulo_cursor.cargar_cursor(
        str(directorio), valor_inicial=datetime.datetime(2000, 1, 1, tzinfo=datetime.UTC)
    )
    assert recargado == datetime.datetime(2026, 11, 1, tzinfo=datetime.UTC)

    nombres = [p.name for p in directorio.iterdir()]
    assert modulo_cursor.NOMBRE_ARCHIVO in nombres
    assert not any(n.endswith(".tmp") for n in nombres)


def test_rebobinar_cursor_aplicar_borra_el_cursor_proveedor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rewind clears the IMAP per-folder UID watermark too, so the next
    pass actually re-reads from the rewound date instead of resuming past
    it -- without this, `cliente_imap.py`'s own UID-resume path would
    silently override the rewound date cursor (`cursor.borrar_cursor_
    proveedor`'s own docstring)."""
    from duna_buzon import cursor as modulo_cursor

    config = _config(tmp_path)
    directorio = _escribir_fuente(
        tmp_path, id="legal-duna", proveedor="imap", direccion="legal@duna.solutions"
    )
    _pinned_now(tmp_path, monkeypatch)
    modulo_cursor.guardar_cursor(str(directorio), datetime.datetime(2026, 10, 1, tzinfo=datetime.UTC))
    modulo_cursor.guardar_cursor_proveedor(str(directorio), '{"INBOX": "1:42"}')

    assert cli.comando_rebobinar_cursor(config, "legal-duna", "2026-11-01", aplicar=True) == 0
    assert modulo_cursor.cargar_cursor_proveedor(str(directorio)) is None


def test_rebobinar_cursor_aplicar_sin_cursor_proveedor_no_falla(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-11-01", aplicar=True) == 0


def test_rebobinar_cursor_aplicar_con_pase_vivo_ya_corriendo_no_escribe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-REBOBINAR-CURSOR-BLOQUEO-1 -- a rewind that lands while a
    `sincronizar` pass (the timer's own, or another manual run) still
    holds the pass lock must be refused, never race that pass's own
    cursor read-modify-write. `bloqueo.py` is exercised for real here,
    not monkeypatched, and the held lock's own pid is THIS test
    process's -- genuinely alive -- so the cursor is never touched."""
    from duna_buzon import bloqueo, cursor as modulo_cursor

    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    cursor_previo = datetime.datetime(2026, 10, 1, tzinfo=datetime.UTC)
    modulo_cursor.guardar_cursor(str(directorio), cursor_previo)

    bloqueo.adquirir_bloqueo_pasada(config.directorio_datos)
    try:
        assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-11-01", aplicar=True) == 1
        salida = capsys.readouterr()
        assert "another sincronizar pass is already running" in salida.err
        assert str(os.getpid()) in salida.err
    finally:
        bloqueo.liberar_bloqueo_pasada(config.directorio_datos)

    recargado = modulo_cursor.cargar_cursor(
        str(directorio), valor_inicial=datetime.datetime(2000, 1, 1, tzinfo=datetime.UTC)
    )
    assert recargado == cursor_previo


def test_rebobinar_cursor_aplicar_libera_el_bloqueo_al_terminar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon import bloqueo

    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)

    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-11-01", aplicar=True) == 0
    assert not (tmp_path / bloqueo.NOMBRE_ARCHIVO).exists()
    # A following sincronizar pass is never blocked by the rewind's own,
    # already-released lock.
    assert not (tmp_path / bloqueo.NOMBRE_ARCHIVO).is_file()


def test_rebobinar_cursor_dry_run_con_pase_vivo_ya_corriendo_no_se_bloquea(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dry-run path writes nothing, so it never needs the pass lock --
    it must still succeed while a `sincronizar` pass is running."""
    from duna_buzon import bloqueo

    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)

    bloqueo.adquirir_bloqueo_pasada(config.directorio_datos)
    try:
        assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-11-01", aplicar=False) == 0
    finally:
        bloqueo.liberar_bloqueo_pasada(config.directorio_datos)


def test_rebobinar_cursor_fecha_sin_zona_se_asume_utc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path, id="hotmail-carlos", proveedor="microsoft")
    _pinned_now(tmp_path, monkeypatch)
    assert cli.comando_rebobinar_cursor(config, "hotmail-carlos", "2026-11-01T08:00:00", aplicar=False) == 0
    assert "cursor despues=2026-11-01T08:00:00+00:00" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# `validar-reglas` (BUZON-REGLAS-ENTRADA-1) -- reads stdin, builds no Config.
# ---------------------------------------------------------------------------


def test_validar_reglas_acepta_json_valido(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io

    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO('{"desde": "2026-01-01T00:00:00+00:00", "remitentes": ["a@b.com"], "palabras": []}'),
    )
    assert cli.comando_validar_reglas() == 0
    assert capsys.readouterr().err == ""


def test_validar_reglas_rechaza_json_invalido(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("esto no es json"))
    assert cli.comando_validar_reglas() == 1
    assert "error:" in capsys.readouterr().err.lower()


def test_validar_reglas_rechaza_campo_faltante(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io

    monkeypatch.setattr(
        "sys.stdin", io.StringIO('{"desde": "2026-01-01T00:00:00+00:00", "remitentes": []}')
    )
    assert cli.comando_validar_reglas() == 1
    assert "error:" in capsys.readouterr().err.lower()


def test_validar_reglas_nunca_imprime_nada_en_exito(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import io

    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO(
            '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": ["a@b.com"], "palabras": ["factura"]}'
        ),
    )
    assert cli.comando_validar_reglas() == 0
    salida = capsys.readouterr()
    assert salida.out == ""


# ---------------------------------------------------------------------------
# BUZON-ALERTA-AUTH-1 -- a dead credential becomes visible: per-source
# `auth_fallando_desde`, a derived ALERTA once it passes the threshold, in
# `estado`, in the sincronizar journal line, and in `alertas --json`.
# ---------------------------------------------------------------------------


def test_fallo_de_auth_temprano_marca_la_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    momento = datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: momento)

    def falso_obtener_token(cfg: Config, directorio_fuente: str) -> str:
        raise auth.SinCuentaError("no account is signed in: run entrar")

    monkeypatch.setattr(auth, "obtener_token", falso_obtener_token)
    # BUZON-ESTADO-UNIDAD-HONESTA-1 -- an auth stop is already alerted
    # elsewhere, so it is no longer a unit failure, even though the alert
    # marker it checks below is still set exactly as before.
    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_auth_fallando_desde(str(directorio)) == momento


def test_renovacion_transitoria_de_microsoft_no_marca_la_alerta_de_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Z -- `auth.obtener_token`
    raising `RenovacionTransitoriaError` (Microsoft's token endpoint
    throttling or erroring on this one refresh, never `invalid_grant`) is
    not one of the exceptions `_ejecutar_una_fuente` treats as an auth
    failure -- it reaches `comando_sincronizar`'s own per-source catch-all
    exactly like any other unclassified exception, and must NOT set
    `alerta.json` (which would flip Carlos's own `reingreso_requerido`
    alert with no hour threshold, telling him to reconnect an account that
    was never actually broken)."""
    from duna_buzon import historial as modulo_historial

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    momento = datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: momento)

    def falso_obtener_token(cfg: Config, directorio_fuente: str) -> str:
        raise auth.RenovacionTransitoriaError("temporarily_unavailable")

    monkeypatch.setattr(auth, "obtener_token", falso_obtener_token)

    # An unexpected stop is NOT one of the two already-alerted cases
    # (BUZON-ESTADO-UNIDAD-HONESTA-1), so the unit still fails.
    assert cli.comando_sincronizar(config) == 1
    assert modulo_alerta.cargar_auth_fallando_desde(str(directorio)) is None

    registros, _ = modulo_historial.leer_historial(str(directorio))
    assert registros[-1].errors == "error inesperado=RenovacionTransitoriaError"
    assert registros[-1].leyo_buzon is False


def test_fallo_de_auth_repetido_conserva_el_primer_momento(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)

    def falso_obtener_token(cfg: Config, directorio_fuente: str) -> str:
        raise auth.SinCuentaError("no account is signed in: run entrar")

    monkeypatch.setattr(auth, "obtener_token", falso_obtener_token)

    primero = datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: primero)
    assert cli.comando_sincronizar(config) == 0

    segundo = datetime.datetime(2026, 11, 20, 20, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: segundo)
    assert cli.comando_sincronizar(config) == 0

    assert modulo_alerta.cargar_auth_fallando_desde(str(directorio)) == primero


def test_fallo_de_auth_durante_la_pasada_marca_la_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=1), detenida_por_autenticacion=True, motivo="graph listar http=401"
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)

    momento = datetime.datetime(2026, 11, 20, 9, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: momento)
    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_auth_fallando_desde(str(directorio)) == momento


def test_error_transitorio_no_marca_ni_limpia_la_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    momento_previo = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), momento_previo)

    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=1),
        detenida_por_error_transitorio=True,
        motivo="finanzas enviar http=503",
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)
    monkeypatch.setattr(cli, "_ahora", lambda: datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC))
    assert cli.comando_sincronizar(config) == 1
    assert modulo_alerta.cargar_auth_fallando_desde(str(directorio)) == momento_previo


def test_reglas_invalidas_limpia_la_alerta_porque_el_token_si_funciono(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    (directorio / "reglas.json").write_text("esto no es json", encoding="utf-8")

    momento_previo = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), momento_previo)

    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    assert cli.comando_sincronizar(config) == 1
    assert modulo_alerta.cargar_auth_fallando_desde(str(directorio)) is None


def test_pasada_limpia_sin_fallos_limpia_la_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    momento_previo = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), momento_previo)

    resultado_falso = ResultadoPasada(contadores=Contadores(vistos=1))
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)
    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_auth_fallando_desde(str(directorio)) is None


def test_rechazo_permanente_limpia_la_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    momento_previo = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), momento_previo)

    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=1),
        detenida_por_rechazo_permanente=True,
        motivo="finanzas enviar http=403",
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)
    # BUZON-ESTADO-UNIDAD-HONESTA-1 -- a permanent Finanzas rejection is
    # already alerted elsewhere, so it is no longer a unit failure either.
    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_auth_fallando_desde(str(directorio)) is None


def test_remedio_credencial_microsoft_local(tmp_path: Path) -> None:
    fuente = FuenteConfig(
        id="hotmail-carlos",
        proveedor="microsoft",
        direccion="carlos@hotmail.com",
        etiqueta="Hotmail",
        token_finanzas_ref="carlos",
        activa=True,
    )
    assert cli._remedio_credencial(fuente) == (
        "el inicio de sesion expiro: ejecute "
        "'sudo -n /usr/local/sbin/duna-deploy-buzon entrar hotmail-carlos' para firmar"
    )


def test_remedio_credencial_imap_menciona_contrasena_de_aplicacion(tmp_path: Path) -> None:
    fuente = FuenteConfig(
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        etiqueta="Legal",
        token_finanzas_ref="carlos",
        activa=True,
        host="imap.zoho.com",
        port=993,
    )
    remedio = cli._remedio_credencial(fuente)
    assert "contrasena de aplicacion" in remedio
    assert "sudo -n /usr/local/sbin/duna-deploy-buzon entrar legal-duna" in remedio


def test_remedio_credencial_fuente_cuenta_menciona_cuenta_duna() -> None:
    fuente = FuenteConfig(
        id="cuenta-abc",
        proveedor="microsoft",
        direccion="carlos@outlook.com",
        etiqueta="Outlook",
        token_finanzas_ref="carlos",
        activa=True,
        origen="cuenta",
    )
    assert cli._remedio_credencial(fuente) == "reconecte en Cuenta Duna"


def test_comando_entrar_host_nombra_el_comando_reconocible() -> None:
    # BUZON-REMEDIO-COMANDO-HOST-1 -- the one helper every "sign in again"
    # remedy builds its command from, so the two can never drift apart.
    assert cli._comando_entrar_host("hotmail-carlos") == (
        "sudo -n /usr/local/sbin/duna-deploy-buzon entrar hotmail-carlos"
    )


def test_remedio_credencial_microsoft_usa_el_mismo_comando_que_el_helper() -> None:
    fuente = FuenteConfig(
        id="gmail-carlos",
        proveedor="microsoft",
        direccion="carlos@outlook.com",
        etiqueta="Outlook",
        token_finanzas_ref="carlos",
        activa=True,
    )
    remedio = cli._remedio_credencial(fuente)
    assert cli._comando_entrar_host("gmail-carlos") in remedio
    assert "el inicio de sesion expiro" in remedio
    # Never python's own unreachable form.
    assert "--fuente" not in remedio


def test_remedio_credencial_imap_usa_el_mismo_comando_que_el_helper() -> None:
    fuente = FuenteConfig(
        id="legal-duna",
        proveedor="imap",
        direccion="legal@duna.solutions",
        etiqueta="Legal",
        token_finanzas_ref="carlos",
        activa=True,
        host="imap.zoho.com",
        port=993,
    )
    remedio = cli._remedio_credencial(fuente)
    assert cli._comando_entrar_host("legal-duna") in remedio
    assert "la contrasena cambio" in remedio
    assert "--fuente" not in remedio


def test_estado_sin_pasar_el_umbral_no_muestra_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    ahora = datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), ahora - datetime.timedelta(hours=23))
    monkeypatch.setattr(cli, "_ahora", lambda: ahora)

    assert cli.comando_estado(config) == 0
    assert "ALERTA" not in capsys.readouterr().out


def test_estado_pasado_el_umbral_muestra_alerta_con_remedio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert (
        "fuente=hotmail-carlos ALERTA credencial caida desde 2026-11-19T08:00:00Z (25 h)" in salida
    )
    assert "sudo -n /usr/local/sbin/duna-deploy-buzon entrar hotmail-carlos" in salida


def test_estado_en_el_umbral_exacto_muestra_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=24))

    assert cli.comando_estado(config) == 0
    assert "ALERTA" in capsys.readouterr().out


def test_estado_silencio_sin_pasar_el_umbral_no_muestra_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=23))

    assert cli.comando_estado(config) == 0
    assert "ALERTA" not in capsys.readouterr().out


def test_estado_silencio_pasado_el_umbral_muestra_alerta_con_remedio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # BUZON-ESTADO-ALERTA-SILENCIO-1 -- `alertas --json` has shown a
    # silence entry since BUZON-IMAP-FECHA-DROP-Y-SILENCIO-1; `estado`
    # (what `duna-deploy-buzon status` actually runs) must show its own
    # twin, the same way it already shows an auth alert.
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos ALERTA silencio desde 2026-11-19T08:00:00Z (25 h)" in salida
    assert cli._remedio_silencio(cargar_fuente(str(tmp_path), "hotmail-carlos")) in salida


def test_estado_auth_tiene_prioridad_sobre_silencio_en_la_linea_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A source already failing auth never also gets a redundant "silencio"
    # line for the same underlying cause -- same priority `alertas --json`
    # already gives the two.
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA credencial caida" in salida
    assert "ALERTA silencio" not in salida


# ---------------------------------------------------------------------------
# A source stuck on a permanent Finanzas rejection becomes visible too
# (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A)
# ---------------------------------------------------------------------------


def test_estado_rechazo_permanente_muestra_alerta_sin_umbral(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Unlike the auth or silence alert, this one needs no threshold at
    all: the very first pass whose MOST RECENT historial entry carries
    `rechazo_permanente=True` already means the cursor is frozen on that
    message, forever, with nothing marked via `alerta.marcar_*` at all."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=403",
        leyo_buzon=True,
        rechazo_permanente=True,
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos ALERTA rechazo permanente desde 2026-12-04T09:00:00Z" in salida
    assert "finanzas enviar http=403" in salida


def test_estado_rechazo_permanente_tiene_prioridad_sobre_silencio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A source stuck on a permanent rejection keeps "seeing" the one stuck
    message every pass, so `ultimo_visto_en` never goes stale on its own --
    but even if it somehow did, the rechazo check must still win: a stuck
    source is never merely "quiet"."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=400",
        leyo_buzon=True,
        rechazo_permanente=True,
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA rechazo permanente" in salida
    assert "ALERTA silencio" not in salida


def test_estado_auth_tiene_prioridad_sobre_rechazo_permanente(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_auth_fallando(str(directorio), datetime.datetime(2026, 11, 19, 8, tzinfo=datetime.UTC))
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=400",
        leyo_buzon=True,
        rechazo_permanente=True,
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA credencial caida" in salida
    assert "ALERTA rechazo permanente" not in salida


def test_estado_una_pasada_limpia_tras_el_rechazo_permanente_limpia_la_alerta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the MOST RECENT retained pass is read: once a source clears
    (the stuck message was fixed, or the connector was), the next clean
    pass's own entry stops the alert -- there is no separate marker file
    to clear by hand."""
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=400",
        leyo_buzon=True,
        rechazo_permanente=True,
    )
    _agregar_pasada_historial(
        directorio, finalizado_en="2026-12-04T09:10:00Z", vistos=1, leyo_buzon=True, rechazo_permanente=False
    )

    assert cli.comando_estado(config) == 0
    assert "ALERTA" not in capsys.readouterr().out


def test_alertas_json_lista_rechazo_permanente(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=404",
        leyo_buzon=True,
        rechazo_permanente=True,
    )

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert len(salida) == 1
    assert salida[0]["fuente"] == "hotmail-carlos"
    assert salida[0]["tipo"] == "rechazo_permanente"
    assert salida[0]["desde"] == "2026-12-04T09:00:00Z"
    assert "finanzas enviar http=404" in salida[0]["remedio"]


def test_alertas_json_rechazo_permanente_tiene_prioridad_sobre_silencio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=400",
        leyo_buzon=True,
        rechazo_permanente=True,
    )

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert [entrada["tipo"] for entrada in salida] == ["rechazo_permanente"]


def test_rechazo_permanente_persistido_en_el_historial_tras_una_pasada_real(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """End to end through `comando_sincronizar`: a pass that stops on a
    permanent Finanzas rejection writes `rechazo_permanente=True` into this
    source's own `historial.jsonl`, and `estado`/`alertas --json` pick it
    up on the very next read -- no separate wiring needed between the two
    commands."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=1),
        detenida_por_rechazo_permanente=True,
        motivo="finanzas enviar http=400",
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)

    # BUZON-ESTADO-UNIDAD-HONESTA-1 -- already alerted, so not a unit
    # failure; the historial entry it writes is still checked below.
    assert cli.comando_sincronizar(config) == 0
    capsys.readouterr()

    from duna_buzon import historial as modulo_historial

    registros, _ = modulo_historial.leer_historial(str(directorio))
    assert registros[-1].rechazo_permanente is True

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert [entrada["tipo"] for entrada in salida] == ["rechazo_permanente"]


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG -- a message a provider
# isolates is retried, and re-skipped, forever with no escalation; this
# counts consecutive passes with at least one isolated message and alerts
# past `UMBRAL_AISLADOS_CONSECUTIVOS`.
# ---------------------------------------------------------------------------


def test_estado_mensaje_aislado_por_debajo_del_umbral_no_alerta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS - 1)

    assert cli.comando_estado(config) == 0
    assert "ALERTA mensaje aislado" not in capsys.readouterr().out


def test_estado_mensaje_aislado_en_el_umbral_alerta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert (
        f"fuente=hotmail-carlos ALERTA mensaje aislado durante "
        f"{cli.UMBRAL_AISLADOS_CONSECUTIVOS} pasadas seguidas" in salida
    )


def test_estado_mensaje_aislado_tiene_prioridad_sobre_silencio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA mensaje aislado" in salida
    assert "ALERTA silencio" not in salida


def test_estado_auth_tiene_prioridad_sobre_mensaje_aislado(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_auth_fallando(str(directorio), datetime.datetime(2026, 11, 19, 8, tzinfo=datetime.UTC))
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA credencial caida" in salida
    assert "ALERTA mensaje aislado" not in salida


def test_estado_rechazo_permanente_tiene_prioridad_sobre_mensaje_aislado(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=403",
        leyo_buzon=True,
        rechazo_permanente=True,
    )
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS)

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA rechazo permanente" in salida
    assert "ALERTA mensaje aislado" not in salida


def test_alertas_json_lista_mensaje_aislado(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS)

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert len(salida) == 1
    assert salida[0]["fuente"] == "hotmail-carlos"
    assert salida[0]["tipo"] == "mensaje_aislado"
    assert salida[0]["pasadas_consecutivas"] == cli.UMBRAL_AISLADOS_CONSECUTIVOS


def test_alertas_json_por_debajo_del_umbral_no_lista_nada(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS - 1)

    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_estado_wire_para_mensaje_aislado_manda_alerta_error(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS)
    _agregar_pasada_historial(directorio, finalizado_en="2026-12-04T09:00:00Z", vistos=5, leyo_buzon=True)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "error"


def test_estado_wire_para_mensaje_aislado_no_pisa_la_alerta_de_auth(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS)
    modulo_alerta.marcar_auth_fallando(str(directorio), datetime.datetime(2026, 12, 4, tzinfo=datetime.UTC))

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "reingreso_requerido"


def test_sincronizar_cuenta_consecutivas_y_una_pasada_limpia_las_reinicia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """End to end through `comando_sincronizar`: below the threshold no
    alert fires, at the threshold exactly one fires, and a later pass with
    nothing isolated clears the count back to zero -- a success clears the
    count."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")

    class _ProveedorConOmitidos:
        def __init__(self, omitidos: int) -> None:
            self.omitidos_por_error_proveedor = omitidos

        def cerrar(self) -> None:
            pass

    estado_omitidos = {"valor": 1}
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorConOmitidos(estado_omitidos["valor"]),
    )
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1)),
    )

    umbral = cli.UMBRAL_AISLADOS_CONSECUTIVOS
    for _ in range(umbral - 1):
        assert cli.comando_sincronizar(config) == 0
        capsys.readouterr()
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []

    assert cli.comando_sincronizar(config) == 0
    capsys.readouterr()
    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert [entrada["tipo"] for entrada in salida] == ["mensaje_aislado"]
    assert salida[0]["pasadas_consecutivas"] == umbral

    estado_omitidos["valor"] = 0
    assert cli.comando_sincronizar(config) == 0
    capsys.readouterr()
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO -- `aislados_consecutivos`'s own
# fix: it must track the streak of the SAME message id, never "any message
# isolated this pass", so a source whose isolated message changes every pass
# never alerts, and one truly wedged on the same message does, and recovers
# cleanly.
# ---------------------------------------------------------------------------


def _preparar_fuente_con_mensajes_aislados(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ids_por_pasada: list[list[str]]
) -> Config:
    """Runs one pass per entry of `ids_por_pasada`, each isolating exactly
    those message ids (`ClienteImap`'s own shape: a provider that counts
    `omitidos_por_error_proveedor` and names each one in `mensajes_
    aislados`), and returns the config so the caller can inspect `alertas
    --json`/`estado` afterwards."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")

    class _ProveedorConMensajesAislados:
        def __init__(self, ids: list[str]) -> None:
            self.omitidos_por_error_proveedor = len(ids)
            self.mensajes_aislados = list(ids)

        def cerrar(self) -> None:
            pass

    estado_pasada = {"indice": 0}

    def _construir(fuente: object, token: object, cursor_proveedor_inicial: object = None) -> object:
        ids = ids_por_pasada[estado_pasada["indice"]]
        estado_pasada["indice"] += 1
        return _ProveedorConMensajesAislados(ids)

    monkeypatch.setattr(cli, "construir_proveedor", _construir)
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )
    for ids in ids_por_pasada:
        assert cli.comando_sincronizar(config) == 0
    return config


def test_mensaje_aislado_distinto_cada_pasada_nunca_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The exact bug this slice fixes: a DIFFERENT message isolated on each
    of `UMBRAL_AISLADOS_CONSECUTIVOS` passes in a row must never read as one
    message stuck forever."""
    umbral = cli.UMBRAL_AISLADOS_CONSECUTIVOS
    config = _preparar_fuente_con_mensajes_aislados(
        tmp_path, monkeypatch, [[f"msg-{i}"] for i in range(umbral + 2)]
    )
    capsys.readouterr()

    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []

    assert cli.comando_estado(config) == 0
    assert "ALERTA mensaje aislado" not in capsys.readouterr().out


def test_mensaje_aislado_la_misma_id_cada_pasada_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The SAME message id isolated on every pass, past the threshold, must
    still alert exactly as `aislados_consecutivos` always has -- and now
    names the culprit id."""
    umbral = cli.UMBRAL_AISLADOS_CONSECUTIVOS
    config = _preparar_fuente_con_mensajes_aislados(tmp_path, monkeypatch, [["msg-stuck"]] * umbral)
    capsys.readouterr()

    salida_cruda = capsys.readouterr()
    assert cli.comando_alertas(config) == 0
    salida_texto = capsys.readouterr().out
    salida = json.loads(salida_texto)
    assert len(salida) == 1
    assert salida[0]["tipo"] == "mensaje_aislado"
    assert salida[0]["pasadas_consecutivas"] == umbral
    # Never the raw provider id -- invariant 2 (`CLAUDE.md`) forbids it from
    # ever being printed. `mensajes` names its HASH instead
    # (`cli._huella_mensaje_aislado`), which still lets an operator tell "the
    # same one" apart from "a new one" without ever seeing the real id.
    assert salida[0]["mensajes"] == [cli._huella_mensaje_aislado("msg-stuck")]
    assert "msg-stuck" not in salida_texto
    assert "msg-stuck" not in salida_cruda.out


def test_mensaje_aislado_recuperado_limpia_la_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The same message stuck for `UMBRAL_AISLADOS_CONSECUTIVOS` passes
    alerts; the pass after it finally clears (nothing isolated) must clear
    the alert immediately, even though `historial`/`estado` already crossed
    the threshold once."""
    umbral = cli.UMBRAL_AISLADOS_CONSECUTIVOS
    config = _preparar_fuente_con_mensajes_aislados(
        tmp_path, monkeypatch, [["msg-stuck"]] * umbral + [[]]
    )
    capsys.readouterr()

    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_mensaje_aislado_otro_mensaje_distinto_no_mantiene_viva_la_alerta_del_primero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The second half of the bug: once the ORIGINAL stuck message recovers,
    a brand-new, unrelated message failing on the very next pass must not
    keep the old alert alive -- it starts its own streak at 1, below the
    threshold."""
    umbral = cli.UMBRAL_AISLADOS_CONSECUTIVOS
    config = _preparar_fuente_con_mensajes_aislados(
        tmp_path, monkeypatch, [["msg-stuck"]] * umbral + [["msg-nuevo"]]
    )
    capsys.readouterr()

    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- a source that hits the SAME
# Finanzas-specific transient condition on every pass, after its own
# in-pass retries run out, has no dedicated alert; this counts consecutive
# passes stopped this way and alerts past
# `UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS`.
# ---------------------------------------------------------------------------


def test_estado_finanzas_transitorio_por_debajo_del_umbral_no_alerta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS - 1
    )

    assert cli.comando_estado(config) == 0
    assert "ALERTA Finanzas transitorio" not in capsys.readouterr().out


def test_estado_finanzas_transitorio_en_el_umbral_alerta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert (
        f"fuente=hotmail-carlos ALERTA Finanzas transitorio durante "
        f"{cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS} pasadas seguidas" in salida
    )


def test_estado_finanzas_transitorio_tiene_prioridad_sobre_silencio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA Finanzas transitorio" in salida
    assert "ALERTA silencio" not in salida


def test_estado_auth_tiene_prioridad_sobre_finanzas_transitorio(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_auth_fallando(str(directorio), datetime.datetime(2026, 11, 19, 8, tzinfo=datetime.UTC))
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA credencial caida" in salida
    assert "ALERTA Finanzas transitorio" not in salida


def test_estado_rechazo_permanente_tiene_prioridad_sobre_finanzas_transitorio(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=403",
        leyo_buzon=True,
        rechazo_permanente=True,
    )
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA rechazo permanente" in salida
    assert "ALERTA Finanzas transitorio" not in salida


def test_estado_mensaje_aislado_tiene_prioridad_sobre_finanzas_transitorio(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_aislados_consecutivos(str(directorio), cli.UMBRAL_AISLADOS_CONSECUTIVOS)
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    )

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA mensaje aislado" in salida
    assert "ALERTA Finanzas transitorio" not in salida


def test_alertas_json_lista_finanzas_transitorio(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    )

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert len(salida) == 1
    assert salida[0]["fuente"] == "hotmail-carlos"
    assert salida[0]["tipo"] == "finanzas_transitorio"
    assert salida[0]["pasadas_consecutivas"] == cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS


def test_alertas_json_finanzas_transitorio_por_debajo_del_umbral_no_lista_nada(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS - 1
    )

    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_estado_wire_para_finanzas_transitorio_manda_alerta_error(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    )
    _agregar_pasada_historial(directorio, finalizado_en="2026-12-04T09:00:00Z", vistos=5, leyo_buzon=True)

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "error"


def test_estado_wire_para_finanzas_transitorio_no_pisa_la_alerta_de_auth(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(
        str(directorio), cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    )
    modulo_alerta.marcar_auth_fallando(str(directorio), datetime.datetime(2026, 12, 4, tzinfo=datetime.UTC))

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "reingreso_requerido"


def test_sincronizar_finanzas_transitorio_consecutivas_y_una_pasada_limpia_las_reinicia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """End to end through `comando_sincronizar`: below the threshold no
    alert fires, at the threshold exactly one fires, and a later pass that
    does NOT stop this way clears the count back to zero."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    estado_detenida = {"valor": True}
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: ResultadoPasada(
            contadores=Contadores(vistos=1),
            detenida_por_error_transitorio=estado_detenida["valor"],
            detenida_por_error_transitorio_finanzas=estado_detenida["valor"],
            motivo="finanzas enviar http=503" if estado_detenida["valor"] else None,
        ),
    )

    umbral = cli.UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    for _ in range(umbral - 1):
        assert cli.comando_sincronizar(config) == 1
        capsys.readouterr()
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []

    assert cli.comando_sincronizar(config) == 1
    capsys.readouterr()
    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert [entrada["tipo"] for entrada in salida] == ["finanzas_transitorio"]
    assert salida[0]["pasadas_consecutivas"] == umbral

    estado_detenida["valor"] = False
    assert cli.comando_sincronizar(config) == 0
    capsys.readouterr()
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


# ---------------------------------------------------------------------------
# The Cuenta heartbeat gets the same visibility (BUZON-SIGUIENTE-
# SEGUIMIENTO-2026-12-04-A)
# ---------------------------------------------------------------------------


def test_estado_wire_para_rechazo_permanente_manda_alerta_error(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(directorio, finalizado_en="2026-12-01T09:00:00Z", vistos=2, leyo_buzon=True)
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=403",
        leyo_buzon=True,
        rechazo_permanente=True,
    )

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "error"
    # The LAST pass that reached the mailbox is this stuck one itself
    # (`leyo_buzon=True`): its own (small, stuck-forever) numbers are what
    # the heartbeat reports, never the earlier clean pass's.
    assert wire.ultimo_paso_en == "2026-12-04T09:00:00Z"
    assert wire.vistos == 1


def test_estado_wire_para_rechazo_permanente_no_pisa_la_alerta_de_auth(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    _agregar_pasada_historial(
        directorio,
        finalizado_en="2026-12-04T09:00:00Z",
        vistos=1,
        errors="finanzas enviar http=403",
        leyo_buzon=True,
        rechazo_permanente=True,
    )
    modulo_alerta.marcar_auth_fallando(str(directorio), datetime.datetime(2026, 12, 4, tzinfo=datetime.UTC))

    wire = cli._estado_wire_para(config, fuente)

    assert wire is not None
    assert wire.alerta == "reingreso_requerido"


def test_estado_umbral_personalizado_via_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
            "BUZON_ALERTA_AUTH_HORAS": "2",
        }
    )
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=3))

    assert cli.comando_estado(config) == 0
    assert "ALERTA" in capsys.readouterr().out


def test_estado_y_alertas_nunca_imprimen_el_token_finanzas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secreto = "TOKEN-FINANZAS-SECRETO-NO-DEBE-APARECER"
    config = Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": secreto,
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))

    assert cli.comando_estado(config) == 0
    assert secreto not in capsys.readouterr().out

    assert cli.comando_alertas(config) == 0
    assert secreto not in capsys.readouterr().out


def test_alertas_json_vacio_sin_fuentes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_alertas_json_vacio_cuando_ninguna_fuente_esta_en_alerta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    _escribir_fuente(tmp_path)
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_alertas_json_lista_la_fuente_en_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida == [
        {
            "fuente": "hotmail-carlos",
            "tipo": "auth",
            "desde": "2026-11-19T08:00:00Z",
            "horas": 30,
            "remedio": (
                "el inicio de sesion expiro: ejecute "
                "'sudo -n /usr/local/sbin/duna-deploy-buzon entrar hotmail-carlos' para firmar"
            ),
        }
    ]


def test_alertas_json_omite_una_fuente_con_fuente_json_roto(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    (tmp_path / "fuentes" / "rota").mkdir(parents=True)
    (tmp_path / "fuentes" / "rota" / "fuente.json").write_text("esto no es json", encoding="utf-8")
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_parada_de_auth_en_el_journal_lleva_alerta_si_tras_el_umbral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)

    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=1), detenida_por_autenticacion=True, motivo="graph listar http=401"
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=26))

    # BUZON-ESTADO-UNIDAD-HONESTA-1 -- an auth stop is already alerted
    # elsewhere (the "alerta=si" line below), so it is not a unit failure.
    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert salida.err.strip() == (
        "fuente=hotmail-carlos parada: graph listar http=401 remedio=el inicio de sesion expiro: "
        "ejecute 'sudo -n /usr/local/sbin/duna-deploy-buzon entrar hotmail-carlos' para firmar "
        "alerta=si"
    )


def test_parada_de_auth_sin_pasar_el_umbral_no_lleva_alerta_si(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=1), detenida_por_autenticacion=True, motivo="graph listar http=401"
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-V -- the remedy appears from
    # the FIRST auth failure, well before the alert threshold; only
    # `alerta=si` itself is gated on it, proven by its absence here.
    assert salida.err.strip() == (
        "fuente=hotmail-carlos parada: graph listar http=401 remedio=el inicio de sesion expiro: "
        "ejecute 'sudo -n /usr/local/sbin/duna-deploy-buzon entrar hotmail-carlos' para firmar"
    )


def test_parada_no_auth_nunca_lleva_alerta_si_aunque_haya_alerta_vieja(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A transient stop never carries alerta=si even when an OLD, already
    # past-threshold auth marker still sits on disk from a previous run --
    # bullet 4 names "a pass that stops on auth", not every stop.
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )

    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)

    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=1),
        detenida_por_error_transitorio=True,
        motivo="finanzas enviar http=503",
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=26))

    assert cli.comando_sincronizar(config) == 1
    salida = capsys.readouterr()
    assert salida.err.strip() == "fuente=hotmail-carlos parada: finanzas enviar http=503"


# ---------------------------------------------------------------------------
# BUZON-ALERTA-SILENCIO-1 -- a durable per-source "last pass with
# vistos>0" marker (`alerta.ultimo_visto_en`): a source that used to see
# mail and has gone quiet for `BUZON_ALERTA_SILENCIO_HORAS` raises a
# "silencio" alert through `alertas`, and clears the moment a pass sees
# mail again.
# ---------------------------------------------------------------------------


def test_pasada_con_vistos_marca_el_ultimo_visto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1))
    )

    momento = datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: momento)
    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_ultimo_visto_en(str(directorio)) == momento


def test_pasada_sin_vistos_no_marca_el_ultimo_visto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_ultimo_visto_en(str(directorio)) is None


def test_pasada_con_vistos_pero_detenida_igual_marca_el_ultimo_visto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The mailbox HAD mail this pass, whatever happened to it afterwards --
    # a transient Finanzas error does not make the source "silent".
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    resultado_falso = ResultadoPasada(
        contadores=Contadores(vistos=1),
        detenida_por_error_transitorio=True,
        motivo="finanzas enviar http=503",
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: resultado_falso)

    momento = datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: momento)
    assert cli.comando_sincronizar(config) == 1
    assert modulo_alerta.cargar_ultimo_visto_en(str(directorio)) == momento


def test_alertas_json_lista_la_fuente_en_silencio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida == [
        {
            "fuente": "hotmail-carlos",
            "tipo": "silencio",
            "desde": "2026-11-19T08:00:00Z",
            "horas": 25,
            "remedio": cli._remedio_silencio(cargar_fuente(str(tmp_path), "hotmail-carlos")),
        }
    ]


def test_alertas_json_sin_pasar_el_umbral_de_silencio_queda_vacio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=23))

    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_alertas_json_fuente_que_nunca_vio_correo_nunca_esta_en_silencio(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Neither `ultimo_visto_en` NOR `primera_pasada_en` exists -- this
    # source has never even attempted a single pass yet, so there is
    # nothing to measure silence from.
    config = _config(tmp_path)
    _escribir_fuente(tmp_path)
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_alertas_json_fuente_que_nunca_vio_correo_pero_ya_fue_pasada_cae_en_silencio_tras_el_umbral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # No `ultimo_visto_en` at all (this source has NEVER once seen mail),
    # but it HAS been checked before (`primera_pasada_en` is set) -- past
    # BUZON_ALERTA_SILENCIO_HORAS since that first pass, this must raise,
    # not stay quiet forever (BUZON-CARPETAS-CONTEO-1).
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_primera_pasada(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida == [
        {
            "fuente": "hotmail-carlos",
            "tipo": "silencio",
            "desde": "2026-11-19T08:00:00Z",
            "horas": 25,
            "remedio": cli._remedio_silencio(cargar_fuente(str(tmp_path), "hotmail-carlos")),
        }
    ]


def test_alertas_json_fuente_que_nunca_vio_correo_antes_del_umbral_queda_vacio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_primera_pasada(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=23))

    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_alertas_json_ultimo_visto_tiene_prioridad_sobre_primera_pasada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A source that DID once see mail measures silence from THAT sighting,
    # never from the older `primera_pasada_en` -- `ultimo_visto_en` is the
    # one that moves forward.
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    primera_pasada = datetime.datetime(2026, 11, 1, 8, 0, tzinfo=datetime.UTC)
    ultimo_visto = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_primera_pasada(str(directorio), primera_pasada)
    modulo_alerta.marcar_ultimo_visto(str(directorio), ultimo_visto)
    # Past the threshold since `primera_pasada`, but NOT since `ultimo_visto`.
    monkeypatch.setattr(cli, "_ahora", lambda: ultimo_visto + datetime.timedelta(hours=23))

    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_sincronizar_marca_primera_pasada_en_la_primera_corrida(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    momento = datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: momento)
    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_primera_pasada_en(str(directorio)) == momento


def test_sincronizar_no_sobrescribe_primera_pasada_en_corridas_siguientes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    primero = datetime.datetime(2026, 11, 20, 8, 0, tzinfo=datetime.UTC)
    segundo = datetime.datetime(2026, 11, 20, 8, 10, tzinfo=datetime.UTC)
    monkeypatch.setattr(cli, "_ahora", lambda: primero)
    assert cli.comando_sincronizar(config) == 0
    monkeypatch.setattr(cli, "_ahora", lambda: segundo)
    assert cli.comando_sincronizar(config) == 0

    assert modulo_alerta.cargar_primera_pasada_en(str(directorio)) == primero


def test_alertas_json_silencio_se_limpia_tras_una_pasada_con_correo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    ahora = desde + datetime.timedelta(hours=30)
    monkeypatch.setattr(cli, "_ahora", lambda: ahora)
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) != []

    # The next pass sees mail again -- the marker moves forward to now,
    # and the alert clears immediately.
    modulo_alerta.marcar_ultimo_visto(str(directorio), ahora)
    assert cli.comando_alertas(config) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_alertas_json_auth_tiene_prioridad_sobre_silencio_para_la_misma_fuente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A source already failing auth never also gets a redundant "silencio"
    # entry for the same underlying cause.
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert [entrada["tipo"] for entrada in salida] == ["auth"]


def test_estado_y_alertas_nunca_imprimen_el_token_finanzas_con_silencio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secreto = "TOKEN-FINANZAS-SECRETO-NO-DEBE-APARECER"
    config = Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": secreto,
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))

    assert cli.comando_alertas(config) == 0
    assert secreto not in capsys.readouterr().out


def test_estado_nunca_imprime_el_token_finanzas_con_silencio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secreto = "TOKEN-FINANZAS-SECRETO-NO-DEBE-APARECER"
    config = Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": secreto,
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))

    assert cli.comando_estado(config) == 0
    assert secreto not in capsys.readouterr().out


# ---------------------------------------------------------------------------
# BUZON-SILENCIO-SIN-CORREO-NUEVO-1 -- the silence alert split in two:
# "the provider itself has nothing new" (every read folder's own UIDNEXT
# unchanged since the window started) prints INFO, never ALERTA; "the
# provider moved while Buzon forwarded nothing", or its own folder data
# could not be measured at all, keeps today's ALERTA.
# ---------------------------------------------------------------------------


def test_pasada_con_carpetas_uidnext_guarda_actual_y_base_la_primera_vez(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetas({"INBOX": 36}),
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_carpetas_actual(str(directorio)) == {"INBOX": 36}
    assert modulo_alerta.cargar_carpetas_base(str(directorio)) == {"INBOX": 36}


def test_pasada_sin_vistos_nunca_sobrescribe_una_base_de_carpetas_ya_existente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The provider moved (UIDNEXT 36 -> 40) on a silent pass -- `actual`
    # follows it, but `base` stays at the window's own starting point, so
    # the comparison can still see that something changed.
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36})
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetas({"INBOX": 40}),
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_carpetas_actual(str(directorio)) == {"INBOX": 40}
    assert modulo_alerta.cargar_carpetas_base(str(directorio)) == {"INBOX": 36}


def test_pasada_con_vistos_reinicia_la_base_de_carpetas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36})
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetas({"INBOX": 40}),
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1))
    )

    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_carpetas_base(str(directorio)) == {"INBOX": 40}


def test_pasada_sin_ninguna_carpeta_medida_borra_el_actual_rancio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every included folder's own EXAMINE/SEARCH failed this pass --
    # `ClienteImap.carpetas_uidnext` stays `{}`, never a stale guess
    # (BUZON-IMAP-MENSAJE-AISLADO-1). Before BUZON-SIGUIENTE-SEGUIMIENTO-
    # 2026-11-28-B, `carpetas_actual.json` from an earlier healthy pass
    # was left untouched, so it could sit there matching `carpetas_base.
    # json` and read as "the provider has nothing new" even though THIS
    # pass could not read a single folder -- this pass must clear it
    # instead, so the next read calls it "could not measure".
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"INBOX": 36})
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetas({}),
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_carpetas_actual(str(directorio)) is None
    # The baseline itself is untouched -- it is not what this pass measured.
    assert modulo_alerta.cargar_carpetas_base(str(directorio)) == {"INBOX": 36}


def test_pasada_sin_concepto_de_carpetas_nunca_toca_el_actual(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A Microsoft/Gmail-shaped provider has no `carpetas_uidnext` attribute
    # at all -- `getattr(..., None)` reads `None`, never an empty dict, so
    # this pass must not go anywhere near `carpetas_actual.json`.
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"INBOX": 36})
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    assert modulo_alerta.cargar_carpetas_actual(str(directorio)) == {"INBOX": 36}


# ---------------------------------------------------------------------------
# BUZON-CARPETAS-RENOMBRADA-TRAS-SYNC-1 -- unlike the UIDNEXT silence check
# above (which only ever asks "did THIS source as a whole see mail"), a
# watched folder renamed or deleted on a LATER pass -- after `entrar`'s own
# ONE-TIME check already passed -- stayed invisible forever as long as any
# sibling folder kept seeing mail. This is the per-pass, per-folder signal
# that closes that gap.
# ---------------------------------------------------------------------------


def test_sincronizar_avisa_cuando_una_carpeta_configurada_deja_de_coincidir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetasSinCoincidencia(
            ("Bancos",)
        ),
    )
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1, reenviados=1)),
    )

    # A real, healthy pass -- not a stop -- so the unit's own exit code
    # must stay 0: this is a loud warning, never a failure.
    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr().err
    assert "fuente=hotmail-carlos" in salida
    assert "carpetas=['Bancos']" in salida
    assert "no longer match an included folder on the server" in salida
    assert "fijar-carpetas hotmail-carlos" in salida


def test_sincronizar_sin_carpetas_faltantes_no_imprime_ningun_aviso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetasSinCoincidencia(()),
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    assert capsys.readouterr().err == ""


def test_sincronizar_proveedor_sin_concepto_de_carpetas_nunca_revienta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A Microsoft/Gmail/Zoho-shaped provider has no `carpetas_configurada_
    # sin_coincidencia` method at all -- `getattr(..., None)` reads `None`,
    # so this pass must never call it and never print anything.
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    assert capsys.readouterr().err == ""


class _ProveedorFalsoConCarpetasYCuentasZoho:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS -- stands in for
    `ZohoMailClient`: exposes `carpetas_vistas`/`cuentas_totales`, neither
    of which `_ProveedorFalso`/`_ProveedorFalsoConCarpetas` above has."""

    def __init__(self, carpetas_vistas: dict[str, object], cuentas_totales: int | None) -> None:
        self.carpetas_vistas = carpetas_vistas
        self.cuentas_totales = cuentas_totales

    def cerrar(self) -> None:
        pass


def test_sincronizar_zoho_varias_carpetas_vistas_aparece_en_la_linea(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetasYCuentasZoho(
            {"f1": object(), "f9": object()}, 1
        ),
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=2, reenviados=2))
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr().out
    assert "zoho_carpetas_vistas=2" in salida
    assert "zoho_cuentas_totales" not in salida


def test_sincronizar_zoho_mas_de_una_cuenta_aparece_en_la_linea(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetasYCuentasZoho(
            {"f1": object()}, 2
        ),
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr().out
    assert "zoho_cuentas_totales=2" in salida
    assert "zoho_carpetas_vistas" not in salida


def test_sincronizar_zoho_una_sola_carpeta_y_cuenta_no_imprime_nada_nuevo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The ordinary case: a Zoho mailbox whose own pass saw exactly one
    folder and one account -- a byte-identical line to before this slice."""
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli,
        "construir_proveedor",
        lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalsoConCarpetasYCuentasZoho(
            {"f1": object()}, 1
        ),
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr().out
    assert "zoho_carpetas_vistas" not in salida
    assert "zoho_cuentas_totales" not in salida


# ---------------------------------------------------------------------------
# BUZON-SILENCIO-INFO-GMAIL-GRAPH-1 -- Gmail/Graph get the SAME split, fed
# by their own dedicated `medir_marca_buzon` call rather than a byproduct of
# `listar_mensajes` the way IMAP's UIDNEXT is.
# ---------------------------------------------------------------------------


def test_medir_marca_buzon_se_llama_una_vez_y_guarda_actual_y_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    proveedor_falso = _ProveedorFalsoConMarcaBuzon({"_buzon": "12345"})
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: proveedor_falso
    )
    monkeypatch.setattr(cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores()))

    assert cli.comando_sincronizar(config) == 0
    assert proveedor_falso.veces_llamado == 1
    assert modulo_alerta.cargar_carpetas_actual(str(directorio)) == {"_buzon": "12345"}
    assert modulo_alerta.cargar_carpetas_base(str(directorio)) == {"_buzon": "12345"}


def test_medir_marca_buzon_sin_cambios_pasa_a_silencio_info_en_estado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The exact same `_proveedor_sin_cambios` comparison IMAP's own UIDNEXT
    # already feeds -- fed here by Gmail/Graph's own dedicated marker call.
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"_buzon": "12345"})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"_buzon": "12345"})
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA" not in salida
    assert "sin correo nuevo en el proveedor" in salida


def test_medir_marca_buzon_fallo_no_rompe_la_pasada_y_queda_en_estado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # BUZON-SILENCIO-INFO-GMAIL-GRAPH-1 item 3 -- the marker call's own
    # failure never fails the pass, and the forwarding counts it would have
    # printed anyway are untouched; only a count-only line is added.
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    directorio = _escribir_fuente_y_reglas(tmp_path)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"_buzon": "old"})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"_buzon": "old"})
    proveedor_falso = _ProveedorFalsoConMarcaBuzon({}, falla=True)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio_fuente: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: proveedor_falso
    )
    monkeypatch.setattr(
        cli,
        "ejecutar_pasada",
        lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=2, reenviados=2)),
    )

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos vistos=2 reenviados=2" in salida
    assert "marca_buzon_fallo=1" in salida
    # A stale "actual" map from a healthy earlier pass must never sit there
    # looking like a fresh measurement this pass never made.
    assert modulo_alerta.cargar_carpetas_actual(str(directorio)) is None
    assert modulo_alerta.cargar_carpetas_base(str(directorio)) == {"_buzon": "old"}


def test_estado_silencio_uidnext_sin_cambios_es_info_nunca_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 26, 10, 10, 2, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36, "Newsletter": 2})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"INBOX": 36, "Newsletter": 2})
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=41))

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "ALERTA" not in salida
    assert (
        "fuente=hotmail-carlos sin correo nuevo en el proveedor desde "
        "2026-11-26T10:10:02Z (41 h): nada que revisar en Buzon" in salida
    )


def test_estado_silencio_uidnext_avanzo_sigue_siendo_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"INBOX": 40})
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos ALERTA silencio desde 2026-11-19T08:00:00Z (25 h)" in salida
    assert cli._remedio_silencio(cargar_fuente(str(tmp_path), "hotmail-carlos")) in salida


def test_estado_silencio_sin_datos_de_carpetas_sigue_siendo_alerta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Neither `carpetas_actual.json` nor `carpetas_base.json` exists at all
    # (a Microsoft/Graph source, or an IMAP source with no folder data yet)
    # -- never claims "nothing to check" without the measurement.
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_estado(config) == 0
    salida = capsys.readouterr().out
    assert "fuente=hotmail-carlos ALERTA silencio desde 2026-11-19T08:00:00Z (25 h)" in salida


def test_alertas_json_silencio_info_cuando_el_proveedor_no_tiene_nada_nuevo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"INBOX": 36})
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida == [
        {
            "fuente": "hotmail-carlos",
            "tipo": "silencio_info",
            "desde": "2026-11-19T08:00:00Z",
            "horas": 25,
            "remedio": None,
        }
    ]


def test_alertas_json_silencio_alerta_cuando_el_proveedor_avanzo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_ultimo_visto(str(directorio), desde)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"INBOX": 40})
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=25))

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida == [
        {
            "fuente": "hotmail-carlos",
            "tipo": "silencio",
            "desde": "2026-11-19T08:00:00Z",
            "horas": 25,
            "remedio": cli._remedio_silencio(cargar_fuente(str(tmp_path), "hotmail-carlos")),
        }
    ]


def test_alertas_json_auth_tiene_prioridad_sobre_silencio_info(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # An auth failure already explains the silence, whatever the provider's
    # own folder data says -- never a redundant "silencio_info" alongside it.
    config = _config(tmp_path)
    directorio = _escribir_fuente(tmp_path)
    desde = datetime.datetime(2026, 11, 19, 8, 0, tzinfo=datetime.UTC)
    modulo_alerta.marcar_auth_fallando(str(directorio), desde)
    modulo_alerta.marcar_carpetas_base(str(directorio), {"INBOX": 36})
    modulo_alerta.marcar_carpetas_actual(str(directorio), {"INBOX": 36})
    monkeypatch.setattr(cli, "_ahora", lambda: desde + datetime.timedelta(hours=30))

    assert cli.comando_alertas(config) == 0
    salida = json.loads(capsys.readouterr().out)
    assert [entrada["tipo"] for entrada in salida] == ["auth"]


def test_sincronizar_con_otro_pase_vivo_ya_corriendo_no_lo_ejecuta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA -- an operator running
    `sincronizar` by hand while another invocation (the timer's own, or
    another manual one) is still active must be refused cleanly, never
    race the first one's own cursor/historial/estado writes. `bloqueo.py`
    is exercised for real here, not monkeypatched, and the held lock's own
    pid is THIS test process's -- genuinely alive -- so no source is ever
    touched at all."""
    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    from duna_buzon import bloqueo

    bloqueo.adquirir_bloqueo_pasada(config.directorio_datos)
    try:
        assert cli.comando_sincronizar(config) == 1
        salida = capsys.readouterr()
        assert "another sincronizar pass is already running" in salida.err
        assert str(os.getpid()) in salida.err
        # Never ran: no estado.json for the one configured source at all.
        assert not (tmp_path / "fuentes" / "hotmail-carlos" / "estado.json").exists()
    finally:
        bloqueo.liberar_bloqueo_pasada(config.directorio_datos)


def test_sincronizar_libera_el_bloqueo_al_terminar_asi_el_siguiente_pase_corre(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from duna_buzon import bloqueo
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    assert not (tmp_path / bloqueo.NOMBRE_ARCHIVO).exists()
    # A second, sequential pass is never blocked by the first one's own,
    # already-released lock.
    assert cli.comando_sincronizar(config) == 0


def test_sincronizar_reclama_un_bloqueo_cuyo_dueno_ya_no_existe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The spec's own 'a stale lock that blocks every future pass' risk: a
    prior pass killed without releasing (OOM, systemd's own
    `TimeoutStartSec`, a host crash) must not wedge every later pass
    forever."""
    from duna_buzon import bloqueo
    from duna_buzon.sincronizar import Contadores, ResultadoPasada

    config = _config(tmp_path)
    _escribir_fuente_y_reglas(tmp_path)
    (tmp_path / bloqueo.NOMBRE_ARCHIVO).write_text("4242", encoding="ascii")
    monkeypatch.setattr(bloqueo, "_proceso_vivo", lambda pid: False)
    monkeypatch.setattr(auth, "obtener_token", lambda cfg, directorio: "token-falso")
    monkeypatch.setattr(
        cli, "construir_proveedor", lambda fuente, token, cursor_proveedor_inicial=None: _ProveedorFalso()
    )
    monkeypatch.setattr(
        cli, "ejecutar_pasada", lambda **kwargs: ResultadoPasada(contadores=Contadores(vistos=1))
    )

    assert cli.comando_sincronizar(config) == 0
    assert capsys.readouterr().err == ""
