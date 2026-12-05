from __future__ import annotations

import base64
import datetime

import httpx
import pytest

from duna_buzon import temporizadores
from duna_buzon.gmail import (
    AdjuntoMetadata,
    GmailAutenticacionError,
    GmailClient,
    GmailErrorTransitorio,
    GmailMensajeAusenteError,
)

_DESDE = datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)


def _b64url(texto: bytes) -> str:
    return base64.urlsafe_b64encode(texto).decode("ascii").rstrip("=")


def _epoch_ms(momento: datetime.datetime) -> str:
    return str(int(momento.timestamp() * 1000))


def _mensaje_json(
    id_: str,
    *,
    remitente: str = "a@b.com",
    asunto: str | None = "hola",
    fecha: datetime.datetime = _DESDE + datetime.timedelta(hours=10),
    message_id: str | None = "<m1@mail.example>",
    payload: dict | None = None,
) -> dict:
    headers = [{"name": "From", "value": remitente}]
    if asunto is not None:
        headers.append({"name": "Subject", "value": asunto})
    if message_id is not None:
        headers.append({"name": "Message-ID", "value": message_id})
    cuerpo = dict(payload) if payload is not None else {
        "mimeType": "text/plain",
        "body": {"size": 5, "data": _b64url(b"hola")},
    }
    # Gmail always carries the message's own headers on the TOP-level
    # payload, multipart or not -- overwritten here regardless of what
    # `payload` passed in, since none of this file's test payloads set it.
    cuerpo["headers"] = headers
    return {"id": id_, "internalDate": _epoch_ms(fecha), "payload": cuerpo}


def _parte_adjunto(
    *, nombre: str = "factura.pdf", id_adjunto: str = "a1", tamano: int = 123, en_linea: bool = False
) -> dict:
    headers = [{"name": "Content-Disposition", "value": "inline" if en_linea else "attachment"}]
    return {
        "mimeType": "application/pdf",
        "filename": nombre,
        "headers": headers,
        "body": {"attachmentId": id_adjunto, "size": tamano},
    }


def _parte_cuerpo(tipo: str, texto: bytes) -> dict:
    return {"mimeType": tipo, "headers": [], "body": {"size": len(texto), "data": _b64url(texto)}}


def _parte_adjunto_en_linea_api(
    *, nombre: str = "factura.pdf", contenido: bytes = b"%PDF-chico", en_linea: bool = False
) -> dict:
    """BUZON-GMAIL-ADJUNTO-SIN-ID-1 -- an attachment small enough that
    Gmail's own `format=full` response embeds its bytes directly in
    `body.data`, carrying NO `attachmentId` at all (the Gmail API's own
    documented alternative to `_parte_adjunto`'s shape, never both)."""
    headers = [{"name": "Content-Disposition", "value": "inline" if en_linea else "attachment"}]
    return {
        "mimeType": "application/pdf",
        "filename": nombre,
        "headers": headers,
        "body": {"size": len(contenido), "data": _b64url(contenido)},
    }


def _cliente_con(handler) -> GmailClient:
    return GmailClient("token-falso", transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# GET-only
# ---------------------------------------------------------------------------


def test_todas_las_llamadas_a_gmail_son_get() -> None:
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        assert request.method == "GET", f"non-GET call to Gmail: {request.method} {request.url}"
        if request.url.path.endswith("/attachments/a1"):
            return httpx.Response(200, json={"size": 3, "data": _b64url(b"abc")})
        if "/users/me/messages/" in request.url.path:
            return httpx.Response(
                200, json=_mensaje_json("m1", payload={"mimeType": "multipart/mixed", "parts": [_parte_adjunto()]})
            )
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.listar_adjuntos_metadata("m1")
    cliente.obtener_mensaje_completo("m1", [AdjuntoMetadata(id="a1", nombre="factura.pdf", tamano=123, es_en_linea=False, tipo_odata="application/pdf")])
    cliente.cerrar()

    assert llamadas
    assert all(m == "GET" for m in llamadas)


# ---------------------------------------------------------------------------
# Listing, paging, and the day-granularity filter
# ---------------------------------------------------------------------------


def test_listar_mensajes_simple_sin_adjuntos() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/attachments/" in request.url.path:
            raise AssertionError("no attachment call expected")
        if request.url.path.endswith("/users/me/messages") and "pageToken" not in request.url.params:
            return httpx.Response(200, json={"messages": [{"id": "m1"}]})
        return httpx.Response(200, json=_mensaje_json("m1", remitente="carlos@gmail.com", asunto="hola"))

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert len(mensajes) == 1
    assert mensajes[0].id == "m1"
    assert mensajes[0].remitente == "carlos@gmail.com"
    assert mensajes[0].asunto == "hola"
    assert mensajes[0].internet_message_id == "<m1@mail.example>"
    assert mensajes[0].tiene_adjuntos is False


def test_listar_sigue_el_nextpagetoken() -> None:
    llamadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1"))
        if request.url.path.endswith("/users/me/messages/m2"):
            return httpx.Response(200, json=_mensaje_json("m2", message_id="<m2@mail.example>"))
        if "pageToken" not in request.url.params:
            return httpx.Response(200, json={"messages": [{"id": "m1"}], "nextPageToken": "pagina-2"})
        return httpx.Response(200, json={"messages": [{"id": "m2"}]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["m1", "m2"]
    peticiones_lista = [p for p in llamadas if p.url.path.endswith("/users/me/messages")]
    assert len(peticiones_lista) == 2
    assert peticiones_lista[1].url.params.get("pageToken") == "pagina-2"
    # Every listing call still carries the same `q` -- Gmail's `pageToken`
    # does not stand in for it.
    assert peticiones_lista[0].url.params.get("q") == peticiones_lista[1].url.params.get("q")


def test_la_busqueda_usa_after_con_un_dia_de_holgura() -> None:
    capturada: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages"):
            capturada["q"] = request.url.params.get("q", "")
            return httpx.Response(200, json={"messages": []})
        return httpx.Response(200, json={"messages": []})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    esperado = int((_DESDE - datetime.timedelta(days=1)).timestamp())
    assert capturada["q"] == f"after:{esperado}"


def test_mensaje_anterior_a_desde_se_filtra_en_python() -> None:
    """The day-granularity `after:` query can over-fetch; this client must
    still filter exactly, the same discipline `cliente_imap.py`'s own
    SINCE-date fallback uses."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/viejo"):
            return httpx.Response(200, json=_mensaje_json("viejo", fecha=_DESDE - datetime.timedelta(hours=1)))
        if request.url.path.endswith("/users/me/messages/nuevo"):
            return httpx.Response(200, json=_mensaje_json("nuevo", fecha=_DESDE + datetime.timedelta(hours=1)))
        return httpx.Response(200, json={"messages": [{"id": "viejo"}, {"id": "nuevo"}]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["nuevo"]


def test_listar_401_lanza_error_de_autenticacion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    cliente = _cliente_con(handler)
    with pytest.raises(GmailAutenticacionError) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "gmail listar http=401"


def test_listar_500_lanza_error_transitorio() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    cliente = _cliente_con(handler)
    with pytest.raises(GmailErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "gmail listar http=500"


def test_error_de_conexion_lanza_error_transitorio() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    with pytest.raises(GmailErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "gmail listar error=ConnectError"


def test_el_cliente_usa_el_timeout_explicito_compartido() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"messages": []}))
    try:
        assert cliente._cliente.timeout == temporizadores.TIMEOUT_HTTPX
    finally:
        cliente.cerrar()


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AD -- a message's own attachment
# vanishing between `listar_mensajes` and `obtener_mensaje_completo`'s own
# later `attachments.get` call no longer stops the whole pass, mirroring
# `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AB`'s identical fix for Graph/IMAP.
# ---------------------------------------------------------------------------


def test_gmail_404_en_adjunto_no_es_transitorio() -> None:
    # The account's own owner can delete or move a message (or Gmail can
    # drop just this one attachment) AFTER the message's own `format=full`
    # fetch already cached its metadata and BEFORE this later, separate
    # `attachments.get` call for its content.
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [_parte_cuerpo("text/plain", b"cuerpo"), _parte_adjunto(nombre="factura.pdf", id_adjunto="a1")],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/attachments/a1"):
            return httpx.Response(404, json={"error": {"code": 404, "message": "Not Found"}})
        return httpx.Response(200, json=_mensaje_json("m1", payload=payload))

    cliente = _cliente_con(handler)
    metadatos = cliente.listar_adjuntos_metadata("m1")
    with pytest.raises(GmailMensajeAusenteError) as excinfo:
        cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()
    assert excinfo.value.motivo == "gmail adjunto http=404"
    # NOT `ProveedorErrorTransitorio`: `sincronizar.py`'s own per-message
    # `try` re-raises every one of those unchanged (meant for a genuine,
    # possibly-recurring protocol problem), which would stop the WHOLE pass
    # over one email the owner simply moved while this pass was reading it.
    assert not isinstance(excinfo.value, GmailErrorTransitorio)
    from duna_buzon.proveedor_errores import ProveedorErrorTransitorio

    assert not isinstance(excinfo.value, ProveedorErrorTransitorio)


def test_gmail_404_en_listar_sigue_siendo_transitorio() -> None:
    # `"listar"` is a mailbox-wide collection query, never keyed by one
    # message id -- a 404 there stays exactly what it already was.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not found"})

    cliente = _cliente_con(handler)
    with pytest.raises(GmailErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "gmail listar http=404"


def test_obtener_adjunto_crudo_404_en_attachments_get_devuelve_none_nunca_lanza() -> None:
    # `obtener_adjunto_crudo`'s own promise ("never raises on a transient
    # failure") must hold for a vanished attachment too, exactly like it
    # already does for `GmailErrorTransitorio`.
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            _parte_cuerpo("text/plain", b""),
            _parte_mensaje_anidado(contenido=b"", con_attachment_id=True),
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/attachments/rfc822-1"):
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(200, json=_mensaje_json("m1", payload=payload))

    cliente = _cliente_con(handler)
    metadatos = cliente.listar_adjuntos_metadata("m1")
    metadato = next(m for m in metadatos if m.es_mensaje_anidado)
    crudo = cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()

    assert crudo is None


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J -- retrying the transient class
# (a transport failure, or 429/500/502/503/504) in-pass, mirroring
# `GraphClient._get` exactly.
# ---------------------------------------------------------------------------


def test_transporte_se_reintenta_y_despues_tiene_exito() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, json={"messages": []})

    dormidas: list[float] = []
    cliente = GmailClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert mensajes == []
    assert llamadas == 2
    assert dormidas == [1.0]
    assert cliente.reintentos_usados == 1


def test_transporte_persistente_x3_agota_los_reintentos_y_lanza() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        raise httpx.ReadTimeout("timeout")

    dormidas: list[float] = []
    cliente = GmailClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    with pytest.raises(GmailErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    # The original attempt plus the two allowed retries -- never a fourth.
    assert llamadas == 3
    assert dormidas == [1.0, 4.0]
    assert cliente.reintentos_usados == 2
    assert excinfo.value.motivo == "gmail listar error=ReadTimeout"


def test_429_respeta_retry_after_acotado_a_30s() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(429, headers={"Retry-After": "90"})
        return httpx.Response(200, json={"messages": []})

    dormidas: list[float] = []
    cliente = GmailClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert llamadas == 2
    # The server asked for 90s; this client never waits more than 30.
    assert dormidas == [30.0]
    assert cliente.reintentos_usados == 1


def test_503_sin_retry_after_usa_el_backoff_por_defecto() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(503, text="no disponible")
        return httpx.Response(200, json={"messages": []})

    dormidas: list[float] = []
    cliente = GmailClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert llamadas == 2
    assert dormidas == [1.0]


# ---------------------------------------------------------------------------
# Message-ID fallback
# ---------------------------------------------------------------------------


def test_sin_message_id_usa_el_id_de_gmail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", message_id=None))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert mensajes[0].internet_message_id == "m1"


# ---------------------------------------------------------------------------
# Attachments: detection, download, inline skip, caching
# ---------------------------------------------------------------------------


def test_adjunto_se_detecta_y_se_descarga() -> None:
    contenido = b"%PDF-contenido"
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [_parte_cuerpo("text/plain", b"cuerpo"), _parte_adjunto(nombre="factura.pdf", id_adjunto="a1")],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1/attachments/a1"):
            return httpx.Response(200, json={"size": len(contenido), "data": _b64url(contenido)})
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    assert mensajes[0].tiene_adjuntos is True

    metadatos = cliente.listar_adjuntos_metadata("m1")
    assert len(metadatos) == 1
    assert metadatos[0].nombre == "factura.pdf"
    assert metadatos[0].es_en_linea is False
    assert metadatos[0].tamano == 123

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "factura.pdf"
    assert completo.adjuntos[0].contenido == contenido
    assert completo.cuerpo_html == "cuerpo"


def test_adjunto_sobre_el_limite_de_tamano_no_se_descarga() -> None:
    """BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- the SAME `format=full` fetch
    that built this metadata already reported this attachment's own size;
    a file already known to be over `adjuntos.LIMITE_TAMANO_ARCHIVO_BYTES`
    must never reach the dedicated `attachments.get` call at all."""
    from duna_buzon.adjuntos import LIMITE_TAMANO_ARCHIVO_BYTES

    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            _parte_cuerpo("text/plain", b"cuerpo"),
            _parte_adjunto(
                nombre="grande.pdf", id_adjunto="a1", tamano=LIMITE_TAMANO_ARCHIVO_BYTES + 1
            ),
        ],
    }
    llamadas_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1/attachments/a1"):
            llamadas_adjunto.append(request)
            return httpx.Response(200, json={"size": 1, "data": _b64url(b"x")})
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    assert metadatos[0].tamano == LIMITE_TAMANO_ARCHIVO_BYTES + 1

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert not llamadas_adjunto
    assert completo.adjuntos == ()


def test_adjunto_sin_tamano_reportado_sigue_el_camino_viejo() -> None:
    """A `size` of 0 can never exceed the cap, so this attachment is still
    fetched and left for `empacar` to judge on its real bytes -- unchanged
    from before this slice."""
    contenido = b"%PDF-chico"
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            _parte_cuerpo("text/plain", b"cuerpo"),
            _parte_adjunto(nombre="chico.pdf", id_adjunto="a1", tamano=0),
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1/attachments/a1"):
            return httpx.Response(200, json={"size": len(contenido), "data": _b64url(contenido)})
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].contenido == contenido


def test_adjunto_en_linea_no_se_descarga() -> None:
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            _parte_cuerpo("text/html", b"<p>hola</p>"),
            _parte_adjunto(nombre="en-linea.png", id_adjunto="a1", en_linea=True),
        ],
    }
    llamadas_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1/attachments/a1"):
            llamadas_adjunto.append(request)
            return httpx.Response(200, json={"size": 1, "data": _b64url(b"x")})
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    assert metadatos[0].es_en_linea is True

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()
    assert not llamadas_adjunto
    assert completo.adjuntos == ()
    assert completo.cuerpo_html == "<p>hola</p>"


def test_adjunto_en_linea_con_nombre_financiero_se_descarga_de_todos_modos() -> None:
    """A bank that marks a real PDF statement `Content-Disposition: inline`
    must not have it silently dropped -- that same filename is exactly why
    `reglas.coincide` matched the message in the first place
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G)."""
    contenido = b"%PDF-extracto"
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            _parte_cuerpo("text/html", b"<p>hola</p>"),
            _parte_adjunto(nombre="extracto.pdf", id_adjunto="a1", en_linea=True),
        ],
    }
    llamadas_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1/attachments/a1"):
            llamadas_adjunto.append(request)
            return httpx.Response(200, json={"size": len(contenido), "data": _b64url(contenido)})
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    assert metadatos[0].es_en_linea is True

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert len(llamadas_adjunto) == 1
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "extracto.pdf"
    assert completo.adjuntos[0].contenido == contenido
    assert completo.adjuntos_en_linea_incluidos == 1


def test_adjunto_en_linea_embebido_con_nombre_financiero_se_incluye() -> None:
    """Same rescue, for an inline attachment Gmail also embedded directly
    (no real `attachmentId` at all) -- the OTHER shape BUZON-GMAIL-ADJUNTO-
    SIN-ID-1 already handles."""
    contenido = b"%PDF-chico"
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [_parte_adjunto_en_linea_api(nombre="recibo.pdf", contenido=contenido, en_linea=True)],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if "/attachments/" in request.url.path:
            raise AssertionError("no attachment call expected: the bytes are already embedded")
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    assert metadatos[0].es_en_linea is True

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "recibo.pdf"
    assert completo.adjuntos[0].contenido == contenido
    assert completo.adjuntos_en_linea_incluidos == 1


def test_adjunto_sin_attachment_id_se_usa_desde_la_respuesta_embebida() -> None:
    """BUZON-GMAIL-ADJUNTO-SIN-ID-1: Gmail embedded this attachment's own
    bytes directly in the SAME `format=full` fetch (no `attachmentId` at
    all) -- this must be forwarded using those bytes, with no separate
    `attachments.get` call (there is no id to fetch with; one would 404)."""
    contenido = b"%PDF-chico"
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            _parte_cuerpo("text/plain", b"cuerpo"),
            _parte_adjunto_en_linea_api(nombre="recibo.pdf", contenido=contenido),
        ],
    }
    llamadas_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "/attachments/" in request.url.path:
            llamadas_adjunto.append(request)
            raise AssertionError("no attachment call expected: the bytes are already embedded")
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    assert mensajes[0].tiene_adjuntos is True

    metadatos = cliente.listar_adjuntos_metadata("m1")
    assert len(metadatos) == 1
    # Never empty -- an empty id is exactly what `obtener_mensaje_completo`
    # used to read as "nothing to forward" and silently drop.
    assert metadatos[0].id != ""

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert not llamadas_adjunto
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "recibo.pdf"
    assert completo.adjuntos[0].contenido == contenido


def test_dos_adjuntos_sin_attachment_id_en_el_mismo_mensaje_no_se_confunden() -> None:
    """Two embedded attachments in the SAME message each get their own
    synthetic id -- neither one's bytes overwrite the other's."""
    contenido_1 = b"%PDF-uno"
    contenido_2 = b"%PDF-dos"
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            _parte_adjunto_en_linea_api(nombre="uno.pdf", contenido=contenido_1),
            _parte_adjunto_en_linea_api(nombre="dos.pdf", contenido=contenido_2),
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if "/attachments/" in request.url.path:
            raise AssertionError("no attachment call expected")
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    assert len({m.id for m in metadatos}) == 2

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    por_nombre = {a.nombre: a.contenido for a in completo.adjuntos}
    assert por_nombre == {"uno.pdf": contenido_1, "dos.pdf": contenido_2}


def test_adjunto_en_linea_embebido_sigue_sin_descargarse() -> None:
    """An INLINE attachment (e.g. a signature image) that Gmail also
    happened to embed directly is still skipped on `es_en_linea` alone,
    exactly like the `attachmentId`-fetched inline case already is."""
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [_parte_adjunto_en_linea_api(nombre="firma.png", en_linea=True)],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if "/attachments/" in request.url.path:
            raise AssertionError("no attachment call expected")
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    assert metadatos[0].es_en_linea is True

    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()
    assert completo.adjuntos == ()


def test_cuerpo_html_preferido_sobre_texto_plano() -> None:
    payload = {
        "mimeType": "multipart/alternative",
        "parts": [_parte_cuerpo("text/plain", b"texto plano"), _parte_cuerpo("text/html", b"<p>html</p>")],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    completo = cliente.obtener_mensaje_completo("m1", [])
    cliente.cerrar()
    assert completo.cuerpo_html == "<p>html</p>"


def test_el_mensaje_completo_se_cachea_durante_el_turno_de_un_mensaje() -> None:
    """`sincronizar.ejecutar_pasada`'s own per-message loop always reads
    listing, metadata and content for THIS message before ever asking
    `listar_mensajes` for the next one (never draining the whole listing
    first) -- the cache still serves all three calls with a single fetch
    inside that one turn. BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B narrowed
    this cache to exactly that turn, never the whole pass -- see
    `test_cache_de_mensaje_se_libera_tras_cada_mensaje_del_pase` below."""
    llamadas_mensaje: list[httpx.Request] = []
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [_parte_cuerpo("text/plain", b"cuerpo"), _parte_adjunto()],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1/attachments/a1"):
            return httpx.Response(200, json={"size": 3, "data": _b64url(b"abc")})
        if request.url.path.endswith("/users/me/messages/m1"):
            llamadas_mensaje.append(request)
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    mensaje = next(iter(cliente.listar_mensajes(_DESDE)))
    metadatos = cliente.listar_adjuntos_metadata(mensaje.id)
    cliente.obtener_mensaje_completo(mensaje.id, metadatos)
    cliente.cerrar()

    # Exactly ONE `format=full` fetch for m1, even though listing,
    # metadata and content were all read off it, because the generator was
    # never asked for a second message in between -- still suspended right
    # after yielding m1, so its cache entry was never evicted.
    assert len(llamadas_mensaje) == 1


def test_cache_de_mensaje_se_libera_tras_cada_mensaje_del_pase() -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B -- a first sync of a mailbox
    with thousands of messages must never hold every one's full `format=full`
    body (and any attachment bytes Gmail embedded in it, BUZON-GMAIL-
    ADJUNTO-SIN-ID-1) in memory for the whole pass. Interleaved exactly like
    `sincronizar.ejecutar_pasada`'s own loop -- metadata and content read for
    THIS message before the generator is ever asked for the next one -- the
    cache must never hold more than that one message at a time."""
    ids = [f"m{i}" for i in range(50)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages"):
            return httpx.Response(200, json={"messages": [{"id": id_} for id_ in ids]})
        id_mensaje = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(
            200, json=_mensaje_json(id_mensaje, message_id=f"<{id_mensaje}@mail.example>")
        )

    cliente = _cliente_con(handler)
    tamanos_cache: list[int] = []
    for mensaje in cliente.listar_mensajes(_DESDE):
        metadatos = cliente.listar_adjuntos_metadata(mensaje.id)
        cliente.obtener_mensaje_completo(mensaje.id, metadatos)
        tamanos_cache.append(len(cliente._cache))
    cliente.cerrar()

    assert len(tamanos_cache) == len(ids)
    assert max(tamanos_cache) <= 1


# ---------------------------------------------------------------------------
# BUZON-GMAIL-MENSAJE-AISLADO-1: one message's own fetch or content is
# skipped and counted, never kills the rest of the pass.
# ---------------------------------------------------------------------------


def test_fallo_transitorio_en_un_mensaje_no_bloquea_los_siguientes() -> None:
    # m2's own `format=full` fetch answers 500 -- a transient problem with
    # THAT message, while m1 and m3 fetch fine on either side of it.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m2"):
            return httpx.Response(500, text="boom")
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", asunto="buena"))
        if request.url.path.endswith("/users/me/messages/m3"):
            return httpx.Response(200, json=_mensaje_json("m3", asunto="tambien buena"))
        return httpx.Response(200, json={"messages": [{"id": "m1"}, {"id": "m2"}, {"id": "m3"}]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert {m.id for m in mensajes} == {"m1", "m3"}
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["m2"]


def test_internal_date_invalida_se_omite_y_no_bloquea_el_resto() -> None:
    # m2's own `internalDate` is not a number this parser can read --
    # deterministic, never a transport failure -- while m1 fetches fine.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m2"):
            rota = _mensaje_json("m2", asunto="rota")
            rota["internalDate"] = "no-es-un-numero"
            return httpx.Response(200, json=rota)
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", asunto="buena"))
        return httpx.Response(200, json={"messages": [{"id": "m1"}, {"id": "m2"}]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert {m.id for m in mensajes} == {"m1"}
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["m2"]


def test_internal_date_numerico_fuera_de_rango_se_omite_y_no_bloquea_el_resto() -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D -- a NUMERIC but out-of-
    # range `internalDate` (confirmed: `datetime.fromtimestamp` on a value
    # this large raises `OverflowError`, never `ValueError`) slipped past
    # the tuple the test above already pins for a non-numeric string.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m2"):
            rota = _mensaje_json("m2", asunto="rota")
            rota["internalDate"] = str(10**20)
            return httpx.Response(200, json=rota)
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", asunto="buena"))
        return httpx.Response(200, json={"messages": [{"id": "m1"}, {"id": "m2"}]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert {m.id for m in mensajes} == {"m1"}
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["m2"]


def test_401_a_mitad_del_listado_sigue_deteniendo_la_pasada() -> None:
    # m2's own fetch answers 401 -- never isolated: a dead token kills
    # every further call this pass would make, not just one message's own
    # fetch, so this still propagates and stops the whole source.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m2"):
            return httpx.Response(401, json={"error": "token expired"})
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1"))
        return httpx.Response(200, json={"messages": [{"id": "m1"}, {"id": "m2"}]})

    cliente = _cliente_con(handler)
    with pytest.raises(GmailAutenticacionError):
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert cliente.omitidos_por_error_proveedor == 0


def test_sin_omisiones_el_contador_queda_en_cero() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"messages": []}))
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert cliente.omitidos_por_error_proveedor == 0


def test_medir_marca_buzon_no_se_llama_desde_listar_mensajes() -> None:
    """The one call every other test in this file never sees: `listar_
    mensajes` itself issues none of this -- `carpetas_uidnext` and
    `marca_buzon_fallo` both stay at their untouched defaults."""
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"messages": []}))
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert cliente.carpetas_uidnext == {}
    assert cliente.marca_buzon_fallo == 0


def test_token_expirado_a_mitad_de_pasada_lanza_error_de_autenticacion() -> None:
    """A 401 while fetching attachment CONTENT (the pulled Cuenta Duna
    token expired mid-pass) stops the pass the same generic way every
    other provider error does -- no special handling needed."""
    payload = {"mimeType": "multipart/mixed", "parts": [_parte_adjunto()]}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m1/attachments/a1"):
            return httpx.Response(401, json={"error": "token expired"})
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=_mensaje_json("m1", payload=payload))
        return httpx.Response(200, json={"messages": [{"id": "m1"}]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    with pytest.raises(GmailAutenticacionError) as excinfo:
        cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()
    assert excinfo.value.motivo == "gmail adjunto http=401"


# ---------------------------------------------------------------------------
# `medir_marca_buzon` (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1) -- a separate,
# dedicated per-pass call, never issued from `listar_mensajes` itself.
# ---------------------------------------------------------------------------


def test_medir_marca_buzon_pide_el_perfil() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(
            200,
            json={"emailAddress": "carlos@gmail.com", "historyId": "12345", "messagesTotal": 1},
        )

    cliente = _cliente_con(handler)
    cliente.medir_marca_buzon()
    cliente.cerrar()

    assert len(capturadas) == 1
    assert capturadas[0].url.path.endswith("/users/me/profile")
    assert cliente.carpetas_uidnext == {"_buzon": "12345"}
    assert cliente.marca_buzon_fallo == 0


def test_medir_marca_buzon_no_cambia_si_el_historyid_es_el_mismo() -> None:
    cliente = _cliente_con(
        lambda request: httpx.Response(200, json={"historyId": "12345"})
    )
    cliente.medir_marca_buzon()
    primera = cliente.carpetas_uidnext
    cliente.medir_marca_buzon()
    segunda = cliente.carpetas_uidnext
    cliente.cerrar()

    assert primera == segunda  # unchanged across two passes -> "silencio_info"


def test_medir_marca_buzon_cambia_si_el_historyid_avanza() -> None:
    respuestas = [{"historyId": "12345"}, {"historyId": "12346"}]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=respuestas.pop(0))

    cliente = _cliente_con(handler)
    cliente.medir_marca_buzon()
    primera = cliente.carpetas_uidnext
    cliente.medir_marca_buzon()
    segunda = cliente.carpetas_uidnext
    cliente.cerrar()

    assert primera != segunda  # moved -> "silencio" stays the louder default


def test_medir_marca_buzon_401_no_lanza_y_marca_el_fallo() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(401, json={"error": "unauthorized"}))
    cliente.medir_marca_buzon()  # must never raise
    cliente.cerrar()

    assert cliente.carpetas_uidnext == {}
    assert cliente.marca_buzon_fallo == 1


def test_medir_marca_buzon_500_no_lanza_y_marca_el_fallo() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(500, text="boom"))
    cliente.medir_marca_buzon()
    cliente.cerrar()

    assert cliente.carpetas_uidnext == {}
    assert cliente.marca_buzon_fallo == 1


def test_medir_marca_buzon_error_de_conexion_no_lanza_y_marca_el_fallo() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    cliente.medir_marca_buzon()
    cliente.cerrar()

    assert cliente.carpetas_uidnext == {}
    assert cliente.marca_buzon_fallo == 1


def test_medir_marca_buzon_sin_historyid_no_lanza_y_marca_el_fallo() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"emailAddress": "x@y.com"}))
    cliente.medir_marca_buzon()
    cliente.cerrar()

    assert cliente.carpetas_uidnext == {}
    assert cliente.marca_buzon_fallo == 1


# ---------------------------------------------------------------------------
# BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- the nested `message/rfc822`
# "forward as attachment" shape: `es_mensaje_anidado` detection and
# `obtener_adjunto_crudo`'s own safe-failure contract.
# ---------------------------------------------------------------------------


def _parte_mensaje_anidado(*, nombre: str = "mensaje.eml", contenido: bytes, con_attachment_id: bool = False) -> dict:
    body: dict = {"size": len(contenido)}
    if con_attachment_id:
        body["attachmentId"] = "rfc822-1"
    else:
        body["data"] = _b64url(contenido)
    return {"mimeType": "message/rfc822", "filename": nombre, "headers": [], "body": body}


_RFC822_ANIDADO = b"From: banco@ejemplo.com\r\nSubject: hola\r\n\r\ncuerpo"


def test_listar_adjuntos_metadata_marca_mensaje_anidado_por_mime_type() -> None:
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [_parte_cuerpo("text/plain", b""), _parte_mensaje_anidado(contenido=_RFC822_ANIDADO)],
    }
    cliente = _cliente_con(lambda request: httpx.Response(200, json=_mensaje_json("m1", payload=payload)))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.cerrar()

    assert len(metadatos) == 1
    assert metadatos[0].es_mensaje_anidado is True


def test_obtener_adjunto_crudo_bytes_ya_embebidos_sin_llamada_extra() -> None:
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [_parte_cuerpo("text/plain", b""), _parte_mensaje_anidado(contenido=_RFC822_ANIDADO)],
    }
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(str(request.url))
        return httpx.Response(200, json=_mensaje_json("m1", payload=payload))

    cliente = _cliente_con(handler)
    metadatos = cliente.listar_adjuntos_metadata("m1")
    metadato = next(m for m in metadatos if m.es_mensaje_anidado)
    crudo = cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()

    assert crudo == _RFC822_ANIDADO
    # One `format=full` fetch for `listar_adjuntos_metadata`, reused (the
    # same cache `obtener_mensaje_completo` already relies on) -- never a
    # second call for `obtener_adjunto_crudo` to fetch bytes already in hand.
    assert len(llamadas) == 1


def test_obtener_adjunto_crudo_sin_bytes_embebidos_llama_attachments_get() -> None:
    payload = {
        "mimeType": "multipart/mixed",
        "parts": [
            _parte_cuerpo("text/plain", b""),
            _parte_mensaje_anidado(contenido=b"", con_attachment_id=True),
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/attachments/rfc822-1"):
            return httpx.Response(200, json={"data": _b64url(_RFC822_ANIDADO)})
        return httpx.Response(200, json=_mensaje_json("m1", payload=payload))

    cliente = _cliente_con(handler)
    metadatos = cliente.listar_adjuntos_metadata("m1")
    metadato = next(m for m in metadatos if m.es_mensaje_anidado)
    crudo = cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()

    assert crudo == _RFC822_ANIDADO


def test_obtener_adjunto_crudo_error_transitorio_devuelve_none_nunca_lanza() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(500, text="boom"))
    metadato = AdjuntoMetadata(
        id="rfc822-1", nombre="mensaje.eml", tamano=0, es_en_linea=False, tipo_odata="message/rfc822",
        es_mensaje_anidado=True,
    )
    crudo = cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()

    assert crudo is None


def test_obtener_adjunto_crudo_401_propaga_autenticacion() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(401))
    metadato = AdjuntoMetadata(
        id="rfc822-1", nombre="mensaje.eml", tamano=0, es_en_linea=False, tipo_odata="message/rfc822",
        es_mensaje_anidado=True,
    )
    with pytest.raises(GmailAutenticacionError):
        cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()
