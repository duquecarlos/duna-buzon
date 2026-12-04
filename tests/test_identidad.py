"""BUZON-DEDUPE-SIN-MESSAGE-ID-1 -- `identidad.identidad_de_contenido` in
isolation, never through a real provider: the properties the overlap tests
in `test_dedupe_cuenta_y_local.py` rely on, proven directly against the
function itself."""

from __future__ import annotations

import datetime

from duna_buzon.identidad import PREFIJO, identidad_de_contenido

_REMITENTE = "notificaciones@banco-ejemplo.com"
_FECHA = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
_ASUNTO = "tu factura de marzo"


def _identidad(**overrides) -> str:
    base = dict(remitente=_REMITENTE, recibido_en=_FECHA, asunto=_ASUNTO, adjuntos=[])
    base.update(overrides)
    return identidad_de_contenido(**base)


def test_mismos_campos_producen_el_mismo_valor() -> None:
    assert _identidad() == _identidad()


def test_lleva_el_prefijo_que_lo_distingue_de_un_message_id_real() -> None:
    assert _identidad().startswith(PREFIJO)


def test_remitente_distinto_produce_un_valor_distinto() -> None:
    assert _identidad() != _identidad(remitente="otro@banco-ejemplo.com")


def test_fecha_distinta_produce_un_valor_distinto() -> None:
    otra_fecha = _FECHA + datetime.timedelta(seconds=1)
    assert _identidad() != _identidad(recibido_en=otra_fecha)


def test_asunto_distinto_produce_un_valor_distinto() -> None:
    assert _identidad() != _identidad(asunto="otro asunto")


def test_adjunto_distinto_produce_un_valor_distinto() -> None:
    con_adjunto = _identidad(adjuntos=[("factura.pdf", 100)])
    con_otro_adjunto = _identidad(adjuntos=[("factura.pdf", 200)])
    assert con_adjunto != con_otro_adjunto
    assert _identidad() != con_adjunto


def test_orden_de_los_adjuntos_no_importa() -> None:
    a = _identidad(adjuntos=[("a.pdf", 1), ("b.pdf", 2)])
    b = _identidad(adjuntos=[("b.pdf", 2), ("a.pdf", 1)])
    assert a == b


def test_mayusculas_en_remitente_asunto_y_nombre_de_adjunto_no_importan() -> None:
    minuscula = _identidad(
        remitente=_REMITENTE.lower(), asunto=_ASUNTO.lower(), adjuntos=[("factura.pdf", 1)]
    )
    mayuscula = _identidad(
        remitente=_REMITENTE.upper(), asunto=_ASUNTO.upper(), adjuntos=[("FACTURA.PDF", 1)]
    )
    assert minuscula == mayuscula


def test_fecha_sin_zona_se_trata_como_utc() -> None:
    con_zona = _identidad(recibido_en=_FECHA)
    sin_zona = _identidad(recibido_en=_FECHA.replace(tzinfo=None))
    assert con_zona == sin_zona


def test_fecha_en_otra_zona_equivalente_en_utc_produce_el_mismo_valor() -> None:
    zona_menos_cinco = datetime.timezone(datetime.timedelta(hours=-5))
    fecha_local = _FECHA.astimezone(zona_menos_cinco)
    assert _identidad(recibido_en=_FECHA) == _identidad(recibido_en=fecha_local)
