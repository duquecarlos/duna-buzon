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


def _envoltura(data: object, *, codigo: int = 200, descripcion: str = "success") -> dict:
    """Zoho's own documented response envelope: `{"status": {"code": ...,
    "description": ...}, "data": ...}` for every response, success or
    failure (zoho.com/mail/help/api)."""
    return {"status": {"code": codigo, "description": descripcion}, "data": data}


def _fila_mensaje(
    id_: str,
    *,
    carpeta: str = "f1",
    remitente: str = "a@b.com",
    nombre_remitente: str = "Alguien",
    asunto: str | None = "hola",
    fecha: datetime.datetime = _DESDE + datetime.timedelta(hours=10),
    tiene_adjuntos: bool = False,
) -> dict:
    return {
        "messageId": id_,
        "folderId": carpeta,
        "receivedTime": _epoch_ms(fecha),
        "subject": asunto,
        # `sender` is a DISPLAY NAME (Zoho's own docs sample); the address
        # is `fromAddress`.
        "sender": nombre_remitente,
        "fromAddress": remitente,
        # Documented as the STRING "0"/"1", never a real boolean.
        "hasAttachment": "1" if tiene_adjuntos else "0",
    }


def _respuesta_cuentas(account_id: str = _ACCOUNT_ID) -> httpx.Response:
    return httpx.Response(200, json=_envoltura([{"accountId": account_id}]))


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
        return httpx.Response(200, json=_envoltura([]))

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
        return httpx.Response(200, json=_envoltura([]))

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
        return httpx.Response(200, json=_envoltura([]))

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
                json=_envoltura(
                    [
                        {
                            "attachmentId": "a1",
                            "attachmentName": "factura.pdf",
                            "attachmentSize": 9,
                            "isInline": False,
                        }
                    ]
                ),
            )
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json=_envoltura({"content": "<p>hola</p>"}))
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", tiene_adjuntos=True)]))
        raise AssertionError(f"unexpected path {request.url.path}")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert llamadas
    assert all(m == "GET" for m in llamadas)


def test_el_cliente_usa_el_timeout_explicito_compartido() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json=_envoltura([])))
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
            200, json=_envoltura([_fila_mensaje("m1", remitente="carlos@zoho.eu", asunto="hola")])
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
    # BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1 -- always `True` for Zoho, never
    # conditional: no row Zoho returns ever carries a real `Message-ID` to
    # fall back to instead (see `zoho.py`'s own module docstring).
    assert mensajes[0].es_identidad_de_contenido is True


def test_remitente_viene_de_fromaddress_nunca_del_nombre_de_sender() -> None:
    """The docs' own sample row: `sender` is a bare display name
    ("rebecca") with no address in it at all -- `fromAddress` is the only
    field that carries the address. This is the defect this slice fixes:
    before, `parseaddr("rebecca")` yielded an empty address."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    {
                        "messageId": "m1",
                        "folderId": "f1",
                        "receivedTime": _epoch_ms(_DESDE + datetime.timedelta(hours=1)),
                        "subject": "hola",
                        "sender": "rebecca",
                        "fromAddress": "rebecca@zylker.com",
                        "hasAttachment": "0",
                    }
                ]
            ),
        )

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert mensajes[0].remitente == "rebecca@zylker.com"


def test_fromaddress_codificado_como_entidad_html_se_decodifica() -> None:
    """Zoho's own docs show at least one address-shaped field (`toAddress`)
    HTML-entity encoded; this client decodes every address field it reads
    through `html.unescape` in case `fromAddress` ever comes the same
    way."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    {
                        "messageId": "m1",
                        "folderId": "f1",
                        "receivedTime": _epoch_ms(_DESDE + datetime.timedelta(hours=1)),
                        "subject": "hola",
                        "sender": "rebecca",
                        "fromAddress": "&quot;rebecca&quot;&lt;rebecca@zylker.com&gt;",
                        "hasAttachment": "0",
                    }
                ]
            ),
        )

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert mensajes[0].remitente == "rebecca@zylker.com"


def test_hasattachment_cadena_cero_no_es_verdadero() -> None:
    """`hasAttachment` is documented as the STRING `"0"`/`"1"` -- a naive
    `bool("0")` is `True` in Python, which was the bug: every message
    would have read as having an attachment."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", tiene_adjuntos=False)]))

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert mensajes[0].tiene_adjuntos is False


def test_hasattachment_cadena_uno_es_verdadero() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", tiene_adjuntos=True)]))

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert mensajes[0].tiene_adjuntos is True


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
            return httpx.Response(200, json=_envoltura(filas))
        assert inicio == "51"
        return httpx.Response(200, json=_envoltura([_fila_mensaje("m50")]))

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert len(mensajes) == 51
    peticiones_lista = [r for r in llamadas if r.url.path.endswith("/messages/view")]
    assert [r.url.params["start"] for r in peticiones_lista] == ["1", "51"]
    assert all(r.url.params["limit"] == "50" for r in peticiones_lista)


def test_listar_pide_orden_por_fecha_descendente_explicitamente() -> None:
    """Closes `BUZON-ZOHO-SORT-ORDER-CONFIRM-1`: Zoho's docs confirm
    `sortorder=false` (descending, newest first) is the default, but this
    client requests it explicitly rather than relying on an undocumented
    default."""
    llamadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(200, json=_envoltura([]))

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    peticiones_lista = [r for r in llamadas if r.url.path.endswith("/messages/view")]
    assert peticiones_lista
    assert all(r.url.params["sortBy"] == "date" for r in peticiones_lista)
    assert all(r.url.params["sortorder"] == "false" for r in peticiones_lista)


def test_listar_detiene_la_paginacion_en_la_primera_fila_mas_vieja() -> None:
    """With the documented newest-first default confirmed, a page shorter
    than `limit` is never reached: the first old row stops the whole
    pass, and no second page is ever requested."""
    llamadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        # A FULL page (50 rows) whose LAST row is already older than
        # `desde` -- if paging did not stop early, a second page would be
        # requested next.
        filas = [_fila_mensaje(f"m{i}", fecha=_DESDE + datetime.timedelta(hours=1)) for i in range(49)]
        filas.append(_fila_mensaje("viejo", fecha=_DESDE - datetime.timedelta(hours=1)))
        return httpx.Response(200, json=_envoltura(filas))

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert len(mensajes) == 49
    assert all(m.id != "viejo" for m in mensajes)
    peticiones_lista = [r for r in llamadas if r.url.path.endswith("/messages/view")]
    assert len(peticiones_lista) == 1


def test_mensaje_anterior_a_desde_se_filtra() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        # Newest-first (the documented default this client now requests)
        # -- "nuevo" ahead of "viejo".
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    _fila_mensaje("nuevo", fecha=_DESDE + datetime.timedelta(hours=1)),
                    _fila_mensaje("viejo", fecha=_DESDE - datetime.timedelta(hours=1)),
                ]
            ),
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
            json=_envoltura(
                [
                    {"folderId": "f1", "receivedTime": _epoch_ms(_DESDE), "subject": "sin-id"},
                    _fila_mensaje("bueno"),
                ]
            ),
        )

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["bueno"]
    assert cliente.omitidos_por_error_proveedor == 1
    # No `messageId` at all for this row -- nothing stable to track it by
    # (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO).
    assert cliente.mensajes_aislados == []


def test_receivedtime_numerico_fuera_de_rango_se_omite_sin_matar_las_demas() -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D -- a NUMERIC but out-of-
    # range `receivedTime` (confirmed: `datetime.fromtimestamp` on a value
    # this large raises `OverflowError`, never `ValueError`/`TypeError`,
    # the same class of gap this slice's own census found and closed for
    # `gmail.py`'s identical `internalDate` parse) must not kill every
    # other row in the same page.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    {
                        "messageId": "rota",
                        "folderId": "f1",
                        "receivedTime": str(10**20),
                        "subject": "rota",
                        "sender": "x",
                        "fromAddress": "a@b.com",
                        "hasAttachment": "0",
                    },
                    _fila_mensaje("bueno"),
                ]
            ),
        )

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["bueno"]
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["rota"]


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS -- the two things already
# reachable from `GET /api/accounts`/`messages/view` without any new call:
# how many accounts the mailbox actually has, and how many DISTINCT folders
# this pass's own rows actually came from.
# ---------------------------------------------------------------------------


def test_cuentas_totales_refleja_una_sola_cuenta() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(200, json=_envoltura([_fila_mensaje("m1")]))

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert cliente.cuentas_totales == 1


def test_cuentas_totales_refleja_mas_de_una_cuenta_sin_dejar_de_usar_la_primera() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return httpx.Response(
                200, json=_envoltura([{"accountId": _ACCOUNT_ID}, {"accountId": "acc-2"}])
            )
        assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/messages/view"
        return httpx.Response(200, json=_envoltura([_fila_mensaje("m1")]))

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    # Still reads the FIRST account's own mail (unchanged behaviour) --
    # this slice only makes the real count VISIBLE, never changes which
    # account is read.
    assert [m.id for m in mensajes] == ["m1"]
    assert cliente.cuentas_totales == 2


def test_cuentas_totales_es_none_antes_de_cualquier_pasada() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json=_envoltura([])))
    assert cliente.cuentas_totales is None
    cliente.cerrar()


def test_carpetas_vistas_una_sola_carpeta_con_varios_mensajes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    _fila_mensaje("m2", carpeta="f1", fecha=_DESDE + datetime.timedelta(hours=5)),
                    _fila_mensaje("m1", carpeta="f1", fecha=_DESDE + datetime.timedelta(hours=1)),
                ]
            ),
        )

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    # The NEWEST `recibido_en` for that one folder, never the oldest and
    # never a running count of rows.
    assert cliente.carpetas_vistas == {"f1": _DESDE + datetime.timedelta(hours=5)}


def test_carpetas_vistas_mas_de_una_carpeta_en_la_misma_pasada() -> None:
    """If a real Zoho mailbox's own `messages/view` ever answers with rows
    from more than one `folderId` in a single call with no `folderId`
    parameter, THIS is the only thing that can prove it -- see `zoho.py`'s
    own module docstring for why this slice never guesses the reverse."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    _fila_mensaje("m1", carpeta="f1", fecha=_DESDE + datetime.timedelta(hours=1)),
                    _fila_mensaje("m2", carpeta="f9", fecha=_DESDE + datetime.timedelta(hours=2)),
                ]
            ),
        )

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert set(cliente.carpetas_vistas) == {"f1", "f9"}


def test_carpetas_vistas_nunca_incluye_una_fila_anterior_a_desde() -> None:
    """A row older than `desde` stops the generator (newest-first,
    confirmed order) before it is ever yielded -- `carpetas_vistas` must
    never carry a folder whose only row this pass was that stale one."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    _fila_mensaje("m1", carpeta="f1", fecha=_DESDE + datetime.timedelta(hours=1)),
                    _fila_mensaje("m0", carpeta="f9", fecha=_DESDE - datetime.timedelta(hours=1)),
                ]
            ),
        )

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert set(cliente.carpetas_vistas) == {"f1"}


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


def test_listar_envoltura_con_codigo_400_lanza_error_transitorio() -> None:
    """HTTP 200 can still carry a failing Zoho envelope -- confirmed by the
    docs' own failure shape, `{"status": {"code": 400, "description":
    "Invalid Input"}, "data": {"moreInfo": "..."}}`."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json={
                "status": {"code": 400, "description": "Invalid Input"},
                "data": {"moreInfo": "folderId is invalid"},
            },
        )

    cliente = _cliente_con(handler)
    with pytest.raises(ZohoErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "zoho listar http=400"


def test_listar_envoltura_con_codigo_401_lanza_error_de_autenticacion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        return httpx.Response(
            200,
            json={"status": {"code": 401, "description": "Unauthorized"}, "data": {}},
        )

    cliente = _cliente_con(handler)
    with pytest.raises(ZohoAutenticacionError) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "zoho listar http=401"


def test_error_de_transporte_lanza_error_transitorio_con_la_clase() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    with pytest.raises(ZohoErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.clase_excepcion == "ConnectError"


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J -- retrying the transient class
# (a transport failure, or 429/500/502/503/504) in-pass, mirroring
# `GraphClient._get`/`GmailClient._get` exactly.
# ---------------------------------------------------------------------------


def test_transporte_se_reintenta_y_despues_tiene_exito() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        llamadas += 1
        if llamadas == 1:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, json=_envoltura([]))

    dormidas: list[float] = []
    cliente = ZohoMailClient(
        "token-falso",
        servidor_cuentas="https://accounts.zoho.eu",
        transport=httpx.MockTransport(handler),
        dormir=dormidas.append,
    )
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert mensajes == []
    assert llamadas == 2
    assert dormidas == [1.0]
    assert cliente.reintentos_usados == 1


def test_429_respeta_retry_after_acotado_a_30s() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(429, headers={"Retry-After": "90"})
        return httpx.Response(200, json=_envoltura([]))

    dormidas: list[float] = []
    cliente = ZohoMailClient(
        "token-falso",
        servidor_cuentas="https://accounts.zoho.eu",
        transport=httpx.MockTransport(handler),
        dormir=dormidas.append,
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
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(503, text="no disponible")
        return httpx.Response(200, json=_envoltura([]))

    dormidas: list[float] = []
    cliente = ZohoMailClient(
        "token-falso",
        servidor_cuentas="https://accounts.zoho.eu",
        transport=httpx.MockTransport(handler),
        dormir=dormidas.append,
    )
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert llamadas == 2
    assert dormidas == [1.0]


def test_transporte_persistente_x3_agota_los_reintentos_y_lanza() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        llamadas += 1
        raise httpx.ReadTimeout("timeout")

    dormidas: list[float] = []
    cliente = ZohoMailClient(
        "token-falso",
        servidor_cuentas="https://accounts.zoho.eu",
        transport=httpx.MockTransport(handler),
        dormir=dormidas.append,
    )
    with pytest.raises(ZohoErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    # The original attempt plus the two allowed retries -- never a fourth.
    assert llamadas == 3
    assert dormidas == [1.0, 4.0]
    assert cliente.reintentos_usados == 2
    assert excinfo.value.motivo == "zoho listar error=ReadTimeout"


# ---------------------------------------------------------------------------
# Attachments
# ---------------------------------------------------------------------------


def test_listar_adjuntos_metadata() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", carpeta="f9")]))
        assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/attachmentinfo"
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    {
                        "attachmentId": "a1",
                        "attachmentName": "factura.pdf",
                        "attachmentSize": 42,
                        "isInline": False,
                    }
                ]
            ),
        )

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.cerrar()

    assert metadatos == [
        AdjuntoMetadata(id="a1", nombre="factura.pdf", tamano=42, es_en_linea=False, tipo_odata="")
    ]


def test_listar_adjuntos_metadata_tamano_no_numerico_no_crashea() -> None:
    """BUZON-ZOHO-ATTACHMENTSIZE-NUMERIC-GUARD-1 -- an `attachmentSize` that
    is not a clean integer no longer raises `ValueError` out of
    `listar_adjuntos_metadata` (uncaught by `sincronizar.ejecutar_pasada`,
    which would crash every source queued behind this one); it falls back
    to `tamano=0`, a field no caller in this codebase reads to decide
    anything, while the attachment's own id and name come through intact."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", carpeta="f9")]))
        assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/attachmentinfo"
        return httpx.Response(
            200,
            json=_envoltura(
                [
                    {
                        "attachmentId": "a1",
                        "attachmentName": "factura.pdf",
                        "attachmentSize": "no-numerico",
                        "isInline": False,
                    }
                ]
            ),
        )

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.cerrar()

    assert metadatos == [
        AdjuntoMetadata(id="a1", nombre="factura.pdf", tamano=0, es_en_linea=False, tipo_odata="")
    ]


def test_obtener_mensaje_completo_descarga_el_adjunto() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", carpeta="f9")]))
        if request.url.path.endswith("/content"):
            assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/content"
            return httpx.Response(200, json=_envoltura({"content": "<p>hola</p>"}))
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


def test_attachment_name_pasa_intacto_nunca_tratado_como_parametro_rfc2231() -> None:
    """`attachmentName` is Zoho's own already-decoded JSON string
    (`listar_adjuntos_metadata` above) -- unlike `cliente_imap.py`'s raw
    BODYSTRUCTURE `FILENAME`/`NAME`, it is never a MIME parameter this
    client itself parses, so there is nothing here for `cliente_imap._
    parametro_rfc2231`'s own charset/percent-decoding to ever apply to
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-D, correcting `BUZON-
    SIGUIENTE-SEGUIMIENTO-2026-12-09-C`'s own closing census, which named
    this as an open gap without reading this module's own source first:
    there is no raw-header parse here at all to extend). A name that
    merely LOOKS like an RFC 2231 extended value (`UTF-8''...`) or carries
    a literal, un-encoded `%` must still reach `AdjuntoDescargado.nombre`
    byte for byte -- running it through `_separar_charset_lang`/percent-
    decoding, the mistake this test guards against, would silently mangle
    a real filename that never needed any such decoding."""
    nombre_real = "UTF-8''recibo 100%.pdf"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", carpeta="f9")]))
        if request.url.path.endswith("/attachmentinfo"):
            return httpx.Response(
                200,
                json=_envoltura(
                    [
                        {
                            "attachmentId": "a1",
                            "attachmentName": nombre_real,
                            "attachmentSize": 14,
                            "isInline": False,
                        }
                    ]
                ),
            )
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json=_envoltura({"content": "<p>hola</p>"}))
        assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/attachments/a1"
        return httpx.Response(200, content=b"%PDF-contenido")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = cliente.listar_adjuntos_metadata("m1")
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert metadatos == [
        AdjuntoMetadata(id="a1", nombre=nombre_real, tamano=14, es_en_linea=False, tipo_odata="")
    ]
    assert completo.adjuntos[0].nombre == nombre_real


def test_adjunto_sobre_el_limite_de_tamano_no_se_descarga() -> None:
    """BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- `listar_adjuntos_metadata`
    already read `attachmentSize`; a file already known to be over
    `adjuntos.LIMITE_TAMANO_ARCHIVO_BYTES` must never reach the dedicated
    `attachments/{id}` GET at all."""
    from duna_buzon.adjuntos import LIMITE_TAMANO_ARCHIVO_BYTES

    llamadas_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", carpeta="f9")]))
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json=_envoltura({"content": "<p>hola</p>"}))
        llamadas_adjunto.append(request)
        return httpx.Response(200, content=b"no-deberia-pedirse")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = [
        AdjuntoMetadata(
            id="a1", nombre="grande.pdf", tamano=LIMITE_TAMANO_ARCHIVO_BYTES + 1,
            es_en_linea=False, tipo_odata="",
        )
    ]
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert not llamadas_adjunto
    assert completo.adjuntos == ()
    assert completo.adjuntos_descartados_por_tamano == 1


def test_adjunto_sin_tamano_reportado_sigue_el_camino_viejo() -> None:
    """A `tamano` of 0 can never exceed the cap, so this attachment is
    still fetched and left for `empacar` to judge on its real bytes --
    unchanged from before this slice."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", carpeta="f9")]))
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json=_envoltura({"content": "<p>hola</p>"}))
        return httpx.Response(200, content=b"%PDF-contenido")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = [
        AdjuntoMetadata(id="a1", nombre="chico.pdf", tamano=0, es_en_linea=False, tipo_odata="")
    ]
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].contenido == b"%PDF-contenido"
    assert completo.adjuntos_descartados_por_tamano == 0


def test_adjunto_en_linea_no_se_descarga() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1")]))
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json=_envoltura({"content": ""}))
        raise AssertionError("no attachment call expected for an inline attachment")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = [AdjuntoMetadata(id="a1", nombre="logo.png", tamano=5, es_en_linea=True, tipo_odata="")]
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert completo.adjuntos == ()
    assert completo.adjuntos_en_linea_incluidos == 0


def test_obtener_mensaje_completo_incluye_adjunto_en_linea_con_nombre_financiero() -> None:
    """A bank that marks a real PDF statement `isInline` (rather than the
    usual non-inline attachment) must not have it silently dropped -- that
    same filename is exactly why `reglas.coincide` matched the message in
    the first place (BUZON-ZOHO-ADJUNTO-EN-LINEA-FINANCIERO-1, mirroring
    `graph.py`'s/`gmail.py`'s/`cliente_imap.py`'s own identical fix,
    BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G)."""
    llamadas_a_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", carpeta="f9")]))
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json=_envoltura({"content": "<p>hola</p>"}))
        llamadas_a_adjunto.append(request)
        assert request.url.path == f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/attachments/a1"
        return httpx.Response(200, content=b"%PDF-extracto")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = [
        AdjuntoMetadata(id="a1", nombre="extracto.pdf", tamano=14, es_en_linea=True, tipo_odata="")
    ]
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert len(llamadas_a_adjunto) == 1
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "extracto.pdf"
    assert completo.adjuntos[0].contenido == b"%PDF-extracto"
    assert completo.adjuntos_en_linea_incluidos == 1


def test_obtener_mensaje_completo_mezcla_adjunto_en_linea_financiero_y_decorativo() -> None:
    """A real receipt marked inline is fetched and counted; a decorative
    inline image in the SAME message is still never fetched at all."""
    llamadas_a_adjunto: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return _respuesta_cuentas()
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(200, json=_envoltura([_fila_mensaje("m1", carpeta="f9")]))
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json=_envoltura({"content": "<p>hola</p>"}))
        llamadas_a_adjunto.append(request.url.path)
        return httpx.Response(200, content=b"%PDF-extracto")

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    metadatos = [
        AdjuntoMetadata(id="a1", nombre="extracto.pdf", tamano=14, es_en_linea=True, tipo_odata=""),
        AdjuntoMetadata(id="a2", nombre="logo.png", tamano=5, es_en_linea=True, tipo_odata=""),
    ]
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert llamadas_a_adjunto == [
        f"/api/accounts/{_ACCOUNT_ID}/folders/f9/messages/m1/attachments/a1"
    ]
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "extracto.pdf"
    assert completo.adjuntos_en_linea_incluidos == 1
