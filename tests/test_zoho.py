from __future__ import annotations

import datetime

import httpx
import pytest

from duna_buzon import temporizadores
from duna_buzon.graph import AdjuntoMetadata
from duna_buzon.zoho import (
    ServidorCuentasInvalidoError,
    ZohoAutenticacionError,
    ZohoErrorTransitorio,
    ZohoMailClient,
    _host_correo_desde_servidor_cuentas,
)

_DESDE = datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)
_ACCOUNT_ID = "acc-1"


def _epoch_ms(momento: datetime.datetime) -> str:
    return str(int(momento.timestamp() * 1000))


def _fila_mensaje(
    id_: str,
    *,
    carpeta: str = "f1",
    remitente: str = "a@b.com",
    asunto: str | None = "hola",
    fecha: datetime.datetime = _DESDE + datetime.timedelta(hours=10),
    tiene_adjuntos: bool = False,
) -> dict:
    return {
        "messageId": id_,
        "folderId": carpeta,
        "receivedTime": _epoch_ms(fecha),
        "subject": asunto,
        "sender": remitente,
        "hasAttachment": tiene_adjuntos,
    }


def _respuesta_cuentas(account_id: str = _ACCOUNT_ID) -> httpx.Response:
    return httpx.Response(200, json={"data": [{"accountId": account_id}]})


def _cliente_con(handler, *, servidor_cuentas: str = "https://accounts.zoho.eu") -> ZohoMailClient:
    return ZohoMailClient(
        "token-falso", servidor_cuentas=servidor_cuentas, transport=httpx.MockTransport(handler)
    )


# ---------------------------------------------------------------------------
# Regional host derivation (the ruling's own core requirement)
# ---------------------------------------------------------------------------


def test_host_correo_eu_desde_servidor_cuentas_eu() -> None:
    assert _host_correo_desde_servidor_cuentas("https://accounts.zoho.eu") == "https://mail.zoho.eu"


def test_host_correo_com_desde_servidor_cuentas_com() -> None:
    assert _host_correo_desde_servidor_cuentas("https://accounts.zoho.com") == "https://mail.zoho.com"


def test_host_correo_in_desde_servidor_cuentas_in() -> None:
    assert _host_correo_desde_servidor_cuentas("https://accounts.zoho.in") == "https://mail.zoho.in"


def test_servidor_cuentas_que_no_es_de_zoho_se_rechaza() -> None:
    with pytest.raises(ServidorCuentasInvalidoError):
        _host_correo_desde_servidor_cuentas("https://evil.example.com")


def test_una_fuente_eu_pega_al_host_eu_nunca_al_default() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(200, json={"data": []})

    cliente = _cliente_con(handler, servidor_cuentas="https://accounts.zoho.eu")
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert capturadas
    assert all(r.url.host == "mail.zoho.eu" for r in capturadas)


def test_una_fuente_com_pega_al_host_com() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(200, json={"data": []})

    cliente = _cliente_con(handler, servidor_cuentas="https://accounts.zoho.com")
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert capturadas
    assert all(r.url.host == "mail.zoho.com" for r in capturadas)


# ---------------------------------------------------------------------------
# Auth header and GET-only
# ---------------------------------------------------------------------------


def test_usa_el_encabezado_zoho_oauthtoken() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(200, json={"data": []})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert capturadas[0].headers["Authorization"] == "Zoho-oauthtoken token-falso"


def test_todas_las_llamadas_a_zoho_son_get() -> None:
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        assert request.method == "GET", f"non-GET call to Zoho: {request.method} {request.url}"
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/attachments/a1"):
            return httpx.Response(200, content=b"contenido")
        if request.url.path.endswith("/attachmentinfo"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attachmentId": "a1",
                            "attachmentName": "factura.pdf",
                            "attachmentSize": 9,
                            "isInline": False,
                        }
                    ]
                },
            )
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json={"data": {"content": "<p>hola</p>"}})
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json={"data": [_fila_mensaje("m1", tiene_adjuntos=True)]})
        raise AssertionError(f"unexpected path {request.url.path}")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert llamadas
    assert all(m == "GET" for m in llamadas)


def test_el_cliente_usa_el_timeout_explicito_compartido() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"data": []}))
    try:
        assert cliente._cliente.timeout == temporizadores.TIMEOUT_HTTPX
    finally:
        cliente.cerrar()


# ---------------------------------------------------------------------------
# Listing and paging via start/limit
# ---------------------------------------------------------------------------


def test_listar_mensajes_simple() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200, json={"data": [_fila_mensaje("m1", remitente="carlos@zoho.eu", asunto="hola")]}
        )

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert len(mensajes) == 1
    assert mensajes[0].id == "m1"
    assert mensajes[0].remitente == "carlos@zoho.eu"
    assert mensajes[0].asunto == "hola"
    # No RFC 822 Message-ID at this level -- falls back to Zoho's own id.
    assert mensajes[0].internet_message_id == "m1"
    assert mensajes[0].tiene_adjuntos is False


def test_listar_pagina_por_start_y_limit() -> None:
    llamadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        inicio = request.url.params.get("start")
        if inicio == "1":
            # A full page (50 rows) -- paging must continue.
            filas = [_fila_mensaje(f"m{i}") for i in range(50)]
            return httpx.Response(200, json={"data": filas})
        assert inicio == "51"
        return httpx.Response(200, json={"data": [_fila_mensaje("m50")]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert len(mensajes) == 51
    peticiones_lista = [r for r in llamadas if r.url.path.endswith("/messages/view")]
    assert [r.url.params["start"] for r in peticiones_lista] == ["1", "51"]
    assert all(r.url.params["limit"] == "50" for r in peticiones_lista)


def test_mensaje_anterior_a_desde_se_filtra() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json={
                "data": [
                    _fila_mensaje("viejo", fecha=_DESDE - datetime.timedelta(hours=1)),
                    _fila_mensaje("nuevo", fecha=_DESDE + datetime.timedelta(hours=1)),
                ]
            },
        )

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["nuevo"]


def test_fila_malformada_se_omite_y_se_cuenta_sin_matar_las_demas() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json={
                "data": [
                    {"folderId": "f1", "receivedTime": _epoch_ms(_DESDE), "subject": "sin-id"},
                    _fila_mensaje("bueno"),
                ]
            },
        )

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["bueno"]
    assert cliente.omitidos_por_error_proveedor == 1


def test_listar_401_lanza_error_de_autenticacion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(401, json={"error": "unauthorized"})

    cliente = _cliente_con(handler)
    with pytest.raises(ZohoAutenticacionError) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "zoho listar http=401"


def test_listar_500_lanza_error_transitorio() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(500, text="boom")

    cliente = _cliente_con(handler)
    with pytest.raises(ZohoErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "zoho listar http=500"


def test_error_de_transporte_lanza_error_transitorio_con_la_clase() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    with pytest.raises(ZohoErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.clase_excepcion == "ConnectError"


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------


def test_listar_adjuntos_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json={"data": [_fila_mensaje("m1", carpeta="f9")]})
        assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/attachmentinfo"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "attachmentId": "a1",
                        "attachmentName": "factura.pdf",
                        "attachmentSize": 42,
                        "isInline": False,
                    }
                ]
            },
        )

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.cerrar()

    assert metadatos == [
        AdjuntoMetadata(id="a1", nombre="factura.pdf", tamano=42, es_en_linea=False, tipo_odata="")
    ]


def test_obtener_mensaje_completo_descarga_el_adjunto() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json={"data": [_fila_mensaje("m1", carpeta="f9")]})
        if request.url.path.endswith("/content"):
            assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/content"
            return httpx.Response(200, json={"data": {"content": "<p>hola</p>"}})
        assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/attachments/a1"
        return httpx.Response(200, content=b"%PDF-contenido")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = [AdjuntoMetadata(id="a1", nombre="factura.pdf", tamano=14, es_en_linea=False, tipo_odata="")]
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert completo.cuerpo_html == "<p>hola</p>"
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "factura.pdf"
    assert completo.adjuntos[0].contenido == b"%PDF-contenido"


def test_adjunto_en_linea_no_se_descarga() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json={"data": [_fila_mensaje("m1")]})
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json={"data": {"content": ""}})
        raise AssertionError("no attachment call expected for an inline attachment")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = [AdjuntoMetadata(id="a1", nombre="logo.png", tamano=5, es_en_linea=True, tipo_odata="")]
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert completo.adjuntos == ()
