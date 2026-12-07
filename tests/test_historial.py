from __future__ import annotations

import json
from pathlib import Path

from duna_buzon import historial


def _registro(n: int) -> historial.RegistroPasada:
    return historial.RegistroPasada(
        finalizado_en=f"2026-11-{n:02d}T10:00:00Z",
        vistos=n,
        reenviados=n,
        duplicados=0,
        omitidos=0,
        errors=None,
    )


def test_sin_archivo_es_historial_vacio(tmp_path: Path) -> None:
    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert registros == []
    assert descartadas == 0


def test_agregar_y_leer_ida_y_vuelta(tmp_path: Path) -> None:
    historial.agregar_pasada(str(tmp_path), _registro(1))
    historial.agregar_pasada(str(tmp_path), _registro(2))

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert descartadas == 0
    assert [r.vistos for r in registros] == [1, 2]
    assert registros[0].finalizado_en == "2026-11-01T10:00:00Z"
    assert registros[1].errors is None


def test_agregar_conserva_el_error_de_la_pasada(tmp_path: Path) -> None:
    con_error = historial.RegistroPasada(
        finalizado_en="2026-11-05T10:00:00Z",
        vistos=0,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        errors="finanzas enviar http=500",
    )
    historial.agregar_pasada(str(tmp_path), con_error)

    registros, _ = historial.leer_historial(str(tmp_path))
    assert registros[0].errors == "finanzas enviar http=500"


def test_se_recorta_a_la_capacidad(tmp_path: Path) -> None:
    for n in range(1, historial.CAPACIDAD + 6):
        historial.agregar_pasada(str(tmp_path), _registro(n))

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert descartadas == 0
    assert len(registros) == historial.CAPACIDAD
    # The cap drops the OLDEST entries first -- the most recent
    # `CAPACIDAD` passes survive, oldest-first within that window.
    esperados = list(range(6, historial.CAPACIDAD + 6))
    assert [r.vistos for r in registros] == esperados


def test_una_linea_corrupta_se_descarta_y_se_cuenta(tmp_path: Path) -> None:
    ruta = tmp_path / historial.NOMBRE_ARCHIVO
    ruta.write_text(
        json.dumps(
            {
                "finalizado_en": "2026-11-01T10:00:00Z",
                "vistos": 1,
                "reenviados": 1,
                "duplicados": 0,
                "omitidos": 0,
                "errors": None,
            }
        )
        + "\n"
        + "esto no es json\n"
        + json.dumps(
            {
                "finalizado_en": "2026-11-02T10:00:00Z",
                "vistos": 2,
                "reenviados": 2,
                "duplicados": 0,
                "omitidos": 0,
                "errors": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert descartadas == 1
    assert [r.vistos for r in registros] == [1, 2]


def test_una_linea_con_campo_faltante_se_descarta_y_se_cuenta(tmp_path: Path) -> None:
    ruta = tmp_path / historial.NOMBRE_ARCHIVO
    ruta.write_text(json.dumps({"finalizado_en": "2026-11-01T10:00:00Z", "vistos": 1}) + "\n", encoding="utf-8")

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert registros == []
    assert descartadas == 1


def test_agregar_sobre_una_linea_corrupta_la_descarta_del_archivo(tmp_path: Path) -> None:
    ruta = tmp_path / historial.NOMBRE_ARCHIVO
    ruta.write_text("esto no es json\n", encoding="utf-8")

    historial.agregar_pasada(str(tmp_path), _registro(1))

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert descartadas == 0
    assert [r.vistos for r in registros] == [1]


def test_archivo_de_historial_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    from duna_buzon import cripto

    historial.agregar_pasada(str(tmp_path), _registro(1))
    ruta = tmp_path / historial.NOMBRE_ARCHIVO
    assert cripto.modo_octal(ruta) == 0o600


# ---------------------------------------------------------------------------
# `leyo_buzon` persisted on the pass record (BUZON-ESTADO-REAL-2)
# ---------------------------------------------------------------------------


def test_leyo_buzon_ausente_en_una_linea_legada_es_none(tmp_path: Path) -> None:
    """A line with no `leyo_buzon` key at all -- exactly what every line
    written before this slice looks like -- deserializes to `None`, never
    to `False`: the absence itself must survive the round trip, so
    `cli._leyo_buzon` can tell "never recorded" apart from "recorded as not
    having read the mailbox"."""
    ruta = tmp_path / historial.NOMBRE_ARCHIVO
    ruta.write_text(
        json.dumps(
            {
                "finalizado_en": "2026-11-01T10:00:00Z",
                "vistos": 1,
                "reenviados": 1,
                "duplicados": 0,
                "omitidos": 0,
                "errors": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert descartadas == 0
    assert registros[0].leyo_buzon is None


def test_leyo_buzon_se_conserva_ida_y_vuelta(tmp_path: Path) -> None:
    con_lectura = historial.RegistroPasada(
        finalizado_en="2026-12-01T10:00:00Z",
        vistos=1,
        reenviados=1,
        duplicados=0,
        omitidos=0,
        errors=None,
        leyo_buzon=True,
    )
    sin_lectura = historial.RegistroPasada(
        finalizado_en="2026-12-02T10:00:00Z",
        vistos=0,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        errors="auth error=x",
        leyo_buzon=False,
    )
    historial.agregar_pasada(str(tmp_path), con_lectura)
    historial.agregar_pasada(str(tmp_path), sin_lectura)

    registros, _ = historial.leer_historial(str(tmp_path))
    assert [r.leyo_buzon for r in registros] == [True, False]


# ---------------------------------------------------------------------------
# `rechazo_permanente` persisted on the pass record
# (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A)
# ---------------------------------------------------------------------------


def test_rechazo_permanente_ausente_en_una_linea_legada_es_false(tmp_path: Path) -> None:
    """A line with no `rechazo_permanente` key at all -- exactly what every
    line written before this field existed looks like -- deserializes to
    `False`, not an error and not a guess: that pass was never flagged by
    the alert this field drives, which is exactly what `False` means here,
    unlike `leyo_buzon`'s own `None` (there is no ambiguous third state to
    preserve)."""
    ruta = tmp_path / historial.NOMBRE_ARCHIVO
    ruta.write_text(
        json.dumps(
            {
                "finalizado_en": "2026-11-01T10:00:00Z",
                "vistos": 1,
                "reenviados": 1,
                "duplicados": 0,
                "omitidos": 0,
                "errors": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert descartadas == 0
    assert registros[0].rechazo_permanente is False


def test_rechazo_permanente_se_conserva_ida_y_vuelta(tmp_path: Path) -> None:
    atascada = historial.RegistroPasada(
        finalizado_en="2026-12-04T10:00:00Z",
        vistos=1,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        errors="finanzas enviar http=403",
        leyo_buzon=True,
        rechazo_permanente=True,
    )
    limpia = historial.RegistroPasada(
        finalizado_en="2026-12-05T10:00:00Z",
        vistos=1,
        reenviados=1,
        duplicados=0,
        omitidos=0,
        errors=None,
        leyo_buzon=True,
        rechazo_permanente=False,
    )
    historial.agregar_pasada(str(tmp_path), atascada)
    historial.agregar_pasada(str(tmp_path), limpia)

    registros, _ = historial.leer_historial(str(tmp_path))
    assert [r.rechazo_permanente for r in registros] == [True, False]


# ---------------------------------------------------------------------------
# `reintentos_finanzas` persisted on the pass record
# (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ)
# ---------------------------------------------------------------------------


def test_reintentos_finanzas_ausente_en_una_linea_legada_es_cero(tmp_path: Path) -> None:
    """A line with no `reintentos_finanzas` key at all -- exactly what every
    line written before this field existed looks like -- deserializes to
    `0`, not an error and not a guess: that pass's own Finanzas retries, if
    any, were simply never recorded, the same reasoning `rechazo_permanente`
    already established for its own default."""
    ruta = tmp_path / historial.NOMBRE_ARCHIVO
    ruta.write_text(
        json.dumps(
            {
                "finalizado_en": "2026-11-01T10:00:00Z",
                "vistos": 1,
                "reenviados": 1,
                "duplicados": 0,
                "omitidos": 0,
                "errors": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert descartadas == 0
    assert registros[0].reintentos_finanzas == 0


def test_reintentos_finanzas_se_conserva_ida_y_vuelta(tmp_path: Path) -> None:
    con_reintentos = historial.RegistroPasada(
        finalizado_en="2026-12-04T10:00:00Z",
        vistos=1,
        reenviados=1,
        duplicados=0,
        omitidos=0,
        errors=None,
        reintentos_finanzas=2,
    )
    sin_reintentos = historial.RegistroPasada(
        finalizado_en="2026-12-05T10:00:00Z",
        vistos=1,
        reenviados=1,
        duplicados=0,
        omitidos=0,
        errors=None,
        reintentos_finanzas=0,
    )
    historial.agregar_pasada(str(tmp_path), con_reintentos)
    historial.agregar_pasada(str(tmp_path), sin_reintentos)

    registros, _ = historial.leer_historial(str(tmp_path))
    assert [r.reintentos_finanzas for r in registros] == [2, 0]


# ---------------------------------------------------------------------------
# `ya_enviados` persisted on the pass record (BUZON-YA-ENVIADOS-CONTADOR-1)
# ---------------------------------------------------------------------------


def test_ya_enviados_ausente_en_una_linea_legada_es_cero(tmp_path: Path) -> None:
    """A line with no `ya_enviados` key at all -- exactly what every line
    written before this field existed looks like -- deserializes to `0`, not
    an error and not a guess: that pass's own local skips, if any, were
    simply folded into `duplicados` back then, never recorded separately."""
    ruta = tmp_path / historial.NOMBRE_ARCHIVO
    ruta.write_text(
        json.dumps(
            {
                "finalizado_en": "2026-11-01T10:00:00Z",
                "vistos": 1,
                "reenviados": 1,
                "duplicados": 2,
                "omitidos": 0,
                "errors": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    registros, descartadas = historial.leer_historial(str(tmp_path))
    assert descartadas == 0
    assert registros[0].ya_enviados == 0
    assert registros[0].duplicados == 2


def test_ya_enviados_se_conserva_ida_y_vuelta(tmp_path: Path) -> None:
    con_ya_enviados = historial.RegistroPasada(
        finalizado_en="2026-12-07T10:00:00Z",
        vistos=1,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        errors=None,
        ya_enviados=1,
    )
    sin_ya_enviados = historial.RegistroPasada(
        finalizado_en="2026-12-07T10:10:00Z",
        vistos=1,
        reenviados=1,
        duplicados=0,
        omitidos=0,
        errors=None,
        ya_enviados=0,
    )
    historial.agregar_pasada(str(tmp_path), con_ya_enviados)
    historial.agregar_pasada(str(tmp_path), sin_ya_enviados)

    registros, _ = historial.leer_historial(str(tmp_path))
    assert [r.ya_enviados for r in registros] == [1, 0]


# ---------------------------------------------------------------------------
# `ultimo_exito.json`, outside `historial.jsonl`'s own bound (BUZON-ESTADO-REAL-2)
# ---------------------------------------------------------------------------


def test_ultimo_exito_sin_archivo_es_none(tmp_path: Path) -> None:
    assert historial.cargar_ultimo_exito(str(tmp_path)) is None


def test_ultimo_exito_guardar_y_cargar_ida_y_vuelta(tmp_path: Path) -> None:
    historial.guardar_ultimo_exito(
        str(tmp_path), historial.UltimoExito(finalizado_en="2026-11-10T09:00:00Z", vistos=5, reenviados=5)
    )

    cargado = historial.cargar_ultimo_exito(str(tmp_path))
    assert cargado == historial.UltimoExito(finalizado_en="2026-11-10T09:00:00Z", vistos=5, reenviados=5)


def test_ultimo_exito_se_sobrescribe_sin_condicion(tmp_path: Path) -> None:
    historial.guardar_ultimo_exito(
        str(tmp_path), historial.UltimoExito(finalizado_en="2026-11-10T09:00:00Z", vistos=5, reenviados=5)
    )
    historial.guardar_ultimo_exito(
        str(tmp_path), historial.UltimoExito(finalizado_en="2026-12-01T09:00:00Z", vistos=9, reenviados=1)
    )

    cargado = historial.cargar_ultimo_exito(str(tmp_path))
    assert cargado == historial.UltimoExito(finalizado_en="2026-12-01T09:00:00Z", vistos=9, reenviados=1)


def test_ultimo_exito_archivo_corrupto_es_none(tmp_path: Path) -> None:
    ruta = tmp_path / historial.NOMBRE_ARCHIVO_ULTIMO_EXITO
    ruta.write_text("esto no es json", encoding="utf-8")

    assert historial.cargar_ultimo_exito(str(tmp_path)) is None


def test_ultimo_exito_archivo_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    from duna_buzon import cripto

    historial.guardar_ultimo_exito(
        str(tmp_path), historial.UltimoExito(finalizado_en="2026-11-10T09:00:00Z", vistos=1, reenviados=1)
    )
    ruta = tmp_path / historial.NOMBRE_ARCHIVO_ULTIMO_EXITO
    assert cripto.modo_octal(ruta) == 0o600


# ---------------------------------------------------------------------------
# `total_diario.json`, surviving `historial.jsonl`'s own 20-pass window
# (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-H)
# ---------------------------------------------------------------------------


def test_total_diario_sin_archivo_es_none(tmp_path: Path) -> None:
    assert historial.cargar_total_diario(str(tmp_path)) is None


def test_total_diario_primera_pasada_del_dia_arranca_desde_cero(tmp_path: Path) -> None:
    nuevo = historial.acumular_total_diario(str(tmp_path), _registro(1), fecha="2026-12-04")

    assert nuevo == historial.TotalDiario(
        fecha="2026-12-04", vistos=1, reenviados=1, duplicados=0, omitidos=0, pasadas=1
    )
    assert historial.cargar_total_diario(str(tmp_path)) == nuevo


def test_total_diario_suma_varias_pasadas_del_mismo_dia(tmp_path: Path) -> None:
    historial.acumular_total_diario(str(tmp_path), _registro(3), fecha="2026-12-04")
    historial.acumular_total_diario(str(tmp_path), _registro(4), fecha="2026-12-04")

    total = historial.cargar_total_diario(str(tmp_path))
    assert total == historial.TotalDiario(
        fecha="2026-12-04", vistos=7, reenviados=7, duplicados=0, omitidos=0, pasadas=2
    )


def test_total_diario_una_pasada_fallida_sigue_contando_con_ceros(tmp_path: Path) -> None:
    historial.acumular_total_diario(str(tmp_path), _registro(2), fecha="2026-12-04")
    fallida = historial.RegistroPasada(
        finalizado_en="2026-12-04T11:00:00Z",
        vistos=0,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        errors="auth error=invalid_grant",
        leyo_buzon=False,
    )
    historial.acumular_total_diario(str(tmp_path), fallida, fecha="2026-12-04")

    total = historial.cargar_total_diario(str(tmp_path))
    assert total == historial.TotalDiario(
        fecha="2026-12-04", vistos=2, reenviados=2, duplicados=0, omitidos=0, pasadas=2
    )


def test_total_diario_un_nuevo_dia_nunca_hereda_el_total_anterior(tmp_path: Path) -> None:
    historial.acumular_total_diario(str(tmp_path), _registro(5), fecha="2026-12-03")
    nuevo = historial.acumular_total_diario(str(tmp_path), _registro(1), fecha="2026-12-04")

    assert nuevo == historial.TotalDiario(
        fecha="2026-12-04", vistos=1, reenviados=1, duplicados=0, omitidos=0, pasadas=1
    )
    assert historial.cargar_total_diario(str(tmp_path)) == nuevo


def test_total_diario_fecha_adelantada_no_se_resetea_se_acumula(tmp_path: Path) -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP -- the one historical file
    # ever written under the old UTC-keyed scheme can carry a `fecha` one
    # day AHEAD of what `cli.ZONA_NEGOCIO` now computes for "today" (UTC
    # already rolled into tomorrow from 19:00 Bogota onward, while Bogota's
    # own day has not). The migration must fold that count into today's
    # total, never discard it with a reset, and never duplicate it either
    # -- `_registro(1)`'s own vistos/reenviados appear exactly once.
    historial.acumular_total_diario(str(tmp_path), _registro(5), fecha="2026-12-05")

    nuevo = historial.acumular_total_diario(str(tmp_path), _registro(1), fecha="2026-12-04")

    assert nuevo == historial.TotalDiario(
        fecha="2026-12-04", vistos=6, reenviados=6, duplicados=0, omitidos=0, pasadas=2
    )
    assert historial.cargar_total_diario(str(tmp_path)) == nuevo


def test_total_diario_archivo_corrupto_es_none(tmp_path: Path) -> None:
    ruta = tmp_path / historial.NOMBRE_ARCHIVO_TOTAL_DIARIO
    ruta.write_text("esto no es json", encoding="utf-8")

    assert historial.cargar_total_diario(str(tmp_path)) is None


def test_total_diario_archivo_corrupto_se_reemplaza_en_la_siguiente_pasada(tmp_path: Path) -> None:
    ruta = tmp_path / historial.NOMBRE_ARCHIVO_TOTAL_DIARIO
    ruta.write_text("esto no es json", encoding="utf-8")

    nuevo = historial.acumular_total_diario(str(tmp_path), _registro(1), fecha="2026-12-04")

    assert nuevo == historial.TotalDiario(
        fecha="2026-12-04", vistos=1, reenviados=1, duplicados=0, omitidos=0, pasadas=1
    )


def test_total_diario_archivo_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    from duna_buzon import cripto

    historial.acumular_total_diario(str(tmp_path), _registro(1), fecha="2026-12-04")
    ruta = tmp_path / historial.NOMBRE_ARCHIVO_TOTAL_DIARIO
    assert cripto.modo_octal(ruta) == 0o600


# ---------------------------------------------------------------------------
# `total_diario.json` gains `ya_enviados` (BUZON-YA-ENVIADOS-CONTADOR-1)
# ---------------------------------------------------------------------------


def test_total_diario_ya_enviados_se_acumula_entre_pasadas(tmp_path: Path) -> None:
    con_ya_enviados = historial.RegistroPasada(
        finalizado_en="2026-12-07T10:00:00Z",
        vistos=1,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        ya_enviados=1,
    )
    otra = historial.RegistroPasada(
        finalizado_en="2026-12-07T10:10:00Z",
        vistos=1,
        reenviados=0,
        duplicados=0,
        omitidos=0,
        ya_enviados=2,
    )
    historial.acumular_total_diario(str(tmp_path), con_ya_enviados, fecha="2026-12-07")
    total = historial.acumular_total_diario(str(tmp_path), otra, fecha="2026-12-07")

    assert total == historial.TotalDiario(
        fecha="2026-12-07", vistos=2, reenviados=0, duplicados=0, omitidos=0, pasadas=2, ya_enviados=3
    )
    assert historial.cargar_total_diario(str(tmp_path)) == total


def test_total_diario_ya_enviados_ausente_en_un_archivo_legado_es_cero(tmp_path: Path) -> None:
    ruta = tmp_path / historial.NOMBRE_ARCHIVO_TOTAL_DIARIO
    ruta.write_text(
        json.dumps(
            {
                "fecha": "2026-12-07",
                "vistos": 3,
                "reenviados": 3,
                "duplicados": 0,
                "omitidos": 0,
                "pasadas": 1,
            }
        ),
        encoding="utf-8",
    )

    total = historial.cargar_total_diario(str(tmp_path))
    assert total is not None
    assert total.ya_enviados == 0
