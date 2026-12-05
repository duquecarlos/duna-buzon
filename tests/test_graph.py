from __future__ import annotations

import base64
import datetime

import httpx
import pytest

from duna_buzon import temporizadores
from duna_buzon.graph import (
    AdjuntoMetadata,
    GraphAutenticacionError,
    GraphClient,
    GraphErrorTransitorio,
    GraphMensajeAusenteError,
)
from duna_buzon.proveedor_errores import ProveedorErrorTransitorio

_DESDE = datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)


def _mensaje_json(
    id_: str,
    *,
    remitente: str = "a@b.com",
    asunto: str | None = "hola",
    recibido: str = "2026-03-01T10:00:00Z",
) -> dict:
    return {
        "id": id_,
        "internetMessageId": f"<{id_}@mail.example>",
        "from": {"emailAddress": {"address": remitente}},
        "subject": asunto,
        "receivedDateTime": recibido,
        "hasAttachments": False,
    }


def _cliente_con(handler) -> GraphClient:
    transporte = httpx.MockTransport(handler)
    return GraphClient("token-falso", transport=transporte)


def _metadato(
    *, id: str = "a1", nombre: str = "factura.pdf", tamano: int = 0, es_en_linea: bool = False,
    tipo_odata: str = "#microsoft.graph.fileAttachment",
) -> AdjuntoMetadata:
    return AdjuntoMetadata(
        id=id, nombre=nombre, tamano=tamano, es_en_linea=es_en_linea, tipo_odata=tipo_odata
    )


# ---------------------------------------------------------------------------
# GET-only: no method this client ever sends is anything but GET.
# ---------------------------------------------------------------------------


def test_todas_las_llamadas_a_graph_son_get() -> None:
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        assert request.method == "GET", f"non-GET call made to Graph: {request.method} {request.url}"
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            return httpx.Response(200, json={"contentBytes": ""})
        if segmentos[-1] == "attachments":
            return httpx.Response(200, json={"value": []})
        if segmentos[-1] != "messages":
            return httpx.Response(200, json={"body": {"content": "<p>hola</p>"}})
        return httpx.Response(200, json={"value": [_mensaje_json("m1")]})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.listar_adjuntos_metadata("m1")
    cliente.obtener_mensaje_completo("m1", [_metadato()])
    cliente.cerrar()

    assert llamadas
    assert all(metodo == "GET" for metodo in llamadas)


# ---------------------------------------------------------------------------
# Listing and pagination
# ---------------------------------------------------------------------------


def test_listar_mensajes_sigue_el_nextlink() -> None:
    paginas = [
        {
            "value": [_mensaje_json("m1")],
            "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/messages?$skip=1",
        },
        {"value": [_mensaje_json("m2")]},
    ]
    llamadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        return httpx.Response(200, json=paginas.pop(0))

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["m1", "m2"]
    assert len(llamadas) == 2
    assert llamadas[0].url.params.get("$filter") is not None
    # The second call hits the nextLink verbatim -- no $filter re-added.
    assert "skip=1" in str(llamadas[1].url)


# ---------------------------------------------------------------------------
# BUZON-GMAIL-MENSAJE-AISLADO-1's own census of this client: one malformed
# LIST row is skipped and counted, never kills the rest of the page.
# ---------------------------------------------------------------------------


def test_fila_sin_received_date_time_se_omite_y_no_bloquea_el_resto() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        rota = _mensaje_json("m2")
        del rota["receivedDateTime"]
        return httpx.Response(200, json={"value": [_mensaje_json("m1"), rota, _mensaje_json("m3")]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert {m.id for m in mensajes} == {"m1", "m3"}
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["m2"]


def test_fila_con_fecha_invalida_se_omite_y_no_bloquea_el_resto() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        rota = _mensaje_json("m2", recibido="no-es-una-fecha")
        return httpx.Response(200, json={"value": [_mensaje_json("m1"), rota, _mensaje_json("m3")]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert {m.id for m in mensajes} == {"m1", "m3"}
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["m2"]


def test_fila_sin_id_se_omite_y_no_bloquea_el_resto() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        rota = _mensaje_json("m2")
        del rota["id"]
        return httpx.Response(200, json={"value": [_mensaje_json("m1"), rota, _mensaje_json("m3")]})

    cliente = _cliente_con(handler)
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert {m.id for m in mensajes} == {"m1", "m3"}
    assert cliente.omitidos_por_error_proveedor == 1
    # No id at all for this row -- nothing stable to track it by, unlike
    # the two tests above (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO).
    assert cliente.mensajes_aislados == []


def test_sin_omisiones_el_contador_queda_en_cero() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"value": [_mensaje_json("m1")]}))
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert cliente.omitidos_por_error_proveedor == 0


def test_401_de_pagina_sigue_deteniendo_la_pasada_sin_contar_omision() -> None:
    # A page-level failure is never a per-row content problem -- it still
    # propagates and stops the whole pass, uncounted.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    cliente = _cliente_con(handler)
    with pytest.raises(GraphAutenticacionError):
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert cliente.omitidos_por_error_proveedor == 0


def test_el_filtro_usa_la_fecha_desde_en_utc() -> None:
    capturada: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        capturada["filtro"] = request.url.params.get("$filter", "")
        return httpx.Response(200, json={"value": []})

    cliente = _cliente_con(handler)
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert "2026-03-01T00:00:00Z" in capturada["filtro"]


def test_graph_401_lanza_error_de_autenticacion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    cliente = _cliente_con(handler)
    with pytest.raises(GraphAutenticacionError) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.paso == "listar"
    assert excinfo.value.motivo == "graph listar http=401"


def test_graph_500_lanza_error_transitorio() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    cliente = _cliente_con(handler)
    with pytest.raises(GraphErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "graph listar http=500"


def test_error_de_conexion_lanza_error_transitorio() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        raise httpx.ConnectError("no se pudo conectar")

    transporte = httpx.MockTransport(handler)
    dormidas: list[float] = []
    cliente = GraphClient("token-falso", transport=transporte, dormir=dormidas.append)
    with pytest.raises(GraphErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "graph listar error=ConnectError"
    # BUZON-GRAPH-TIMEOUT-1 -- a transport failure is retried twice (three
    # attempts total) before this raises.
    assert llamadas == 3
    assert dormidas == [1.0, 4.0]
    assert cliente.reintentos_usados == 2


def test_graph_error_en_adjuntos_nombra_el_paso() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    cliente = _cliente_con(handler)
    with pytest.raises(GraphErrorTransitorio) as excinfo:
        cliente.listar_adjuntos_metadata("m1")
    cliente.cerrar()
    assert excinfo.value.motivo == "graph adjuntos http=500"


def test_graph_error_en_mensaje_completo_nombra_el_paso() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="boom")

    cliente = _cliente_con(handler)
    with pytest.raises(GraphErrorTransitorio) as excinfo:
        cliente.obtener_mensaje_completo("m1", [])
    cliente.cerrar()
    assert excinfo.value.motivo == "graph mensaje http=403"


def test_graph_error_en_adjunto_individual_nombra_el_paso() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"body": {"content": "<p>hola</p>"}})

    cliente = _cliente_con(handler)
    with pytest.raises(GraphErrorTransitorio) as excinfo:
        cliente.obtener_mensaje_completo("m1", [_metadato()])
    cliente.cerrar()
    assert excinfo.value.motivo == "graph adjunto http=500"


def test_graph_404_en_mensaje_no_es_transitorio() -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AB -- the account's own owner
    # can move, archive or delete a message AFTER `listar_mensajes` already
    # listed it and BEFORE `obtener_mensaje_completo`'s own later GET of
    # the SAME id -- Graph answers that GET 404, not a protocol problem.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})

    cliente = _cliente_con(handler)
    with pytest.raises(GraphMensajeAusenteError) as excinfo:
        cliente.obtener_mensaje_completo("m1", [])
    cliente.cerrar()
    assert excinfo.value.motivo == "graph mensaje http=404"
    # NOT `ProveedorErrorTransitorio`: `sincronizar.py`'s own per-message
    # `try` re-raises every one of those unchanged (meant for a genuine,
    # possibly-recurring protocol problem), which would stop the WHOLE pass
    # over one email the owner simply moved while this pass was reading it.
    assert not isinstance(excinfo.value, GraphErrorTransitorio)
    assert not isinstance(excinfo.value, ProveedorErrorTransitorio)


def test_graph_404_en_adjuntos_y_adjunto_tampoco_es_transitorio() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})

    cliente = _cliente_con(handler)
    with pytest.raises(GraphMensajeAusenteError):
        cliente.listar_adjuntos_metadata("m1")
    with pytest.raises(GraphMensajeAusenteError):
        cliente.obtener_mensaje_completo("m1", [_metadato()])
    cliente.cerrar()


def test_graph_404_en_listar_sigue_siendo_transitorio() -> None:
    # `"listar"` is a mailbox-wide collection query, never keyed by one
    # message id -- a 404 there is a real configuration problem (a bad
    # folder id), never "one message vanished", so it must stay exactly
    # what it already was.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"code": "ErrorFolderNotFound"}})

    cliente = _cliente_con(handler)
    with pytest.raises(GraphErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()
    assert excinfo.value.motivo == "graph listar http=404"


def test_obtener_adjunto_crudo_404_devuelve_none_nunca_lanza() -> None:
    # `obtener_adjunto_crudo`'s own promise ("never raises on a transient
    # failure") must hold for a vanished attachment too, exactly like it
    # already does for `GraphErrorTransitorio`.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})

    cliente = _cliente_con(handler)
    crudo = cliente.obtener_adjunto_crudo("m1", _metadato())
    cliente.cerrar()
    assert crudo is None


# ---------------------------------------------------------------------------
# Attachment metadata (never content) and the full message (body + content)
# ---------------------------------------------------------------------------


def test_listar_adjuntos_metadata_no_trae_contenido() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "contentBytes" not in str(request.url)
        assert request.url.params.get("$select") == "name,size,isInline,contentType"
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "a1",
                        "name": "factura.pdf",
                        "size": 123,
                        "isInline": False,
                        "@odata.type": "#microsoft.graph.fileAttachment",
                        "contentType": "application/pdf",
                    }
                ]
            },
        )

    cliente = _cliente_con(handler)
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.cerrar()

    assert len(metadatos) == 1
    assert metadatos[0].nombre == "factura.pdf"
    assert metadatos[0].tamano == 123
    assert metadatos[0].es_en_linea is False
    assert metadatos[0].es_mensaje_anidado is False
    assert metadatos[0].tipo_odata == "#microsoft.graph.fileAttachment"


def test_obtener_mensaje_completo_pide_el_cuerpo_sin_expand() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, json={"body": {"content": "<p>hola</p>"}})

    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", [])
    cliente.cerrar()

    assert len(capturadas) == 1
    peticion = capturadas[0]
    assert peticion.url.path.endswith("/me/messages/m1")
    assert peticion.url.params.get("$select") == "body"
    assert "$expand" not in peticion.url.params
    assert completo.cuerpo_html == "<p>hola</p>"
    assert completo.adjuntos == ()
    assert completo.adjuntos_descartados == 0


def test_obtener_mensaje_completo_pide_cada_adjunto_no_en_linea_por_separado() -> None:
    contenido_a = base64.b64encode(b"%PDF-a").decode("ascii")
    contenido_b = base64.b64encode(b"%PDF-b").decode("ascii")
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            contenido = contenido_a if segmentos[-1] == "a1" else contenido_b
            return httpx.Response(200, json={"contentBytes": contenido})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    metadatos = [
        _metadato(id="a1", nombre="uno.pdf"),
        _metadato(id="a2", nombre="dos.pdf"),
    ]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    peticiones_adjunto = [p for p in capturadas if p.url.path.endswith("/attachments/a1")
                          or p.url.path.endswith("/attachments/a2")]
    assert len(peticiones_adjunto) == 2
    for peticion in peticiones_adjunto:
        # No `$select` at all on the per-attachment fetch -- the derived
        # type's own `contentBytes` is read from the whole response.
        assert dict(peticion.url.params) == {}
        assert peticion.url.path.endswith("/me/messages/m1/attachments/a1") or peticion.url.path.endswith(
            "/me/messages/m1/attachments/a2"
        )

    assert {a.nombre: a.contenido for a in completo.adjuntos} == {
        "uno.pdf": b"%PDF-a",
        "dos.pdf": b"%PDF-b",
    }
    assert completo.adjuntos_descartados == 0


def test_obtener_mensaje_completo_omite_adjuntos_en_linea_sin_pedirlos() -> None:
    llamadas_a_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            llamadas_a_adjunto.append(request)
            return httpx.Response(200, json={"contentBytes": "deberia-no-pedirse"})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    metadatos = [_metadato(id="a1", nombre="en-linea.png", es_en_linea=True)]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert not llamadas_a_adjunto
    assert completo.adjuntos == ()
    assert completo.adjuntos_descartados == 0


def test_obtener_mensaje_completo_incluye_adjunto_en_linea_con_nombre_financiero() -> None:
    """A bank that marks a real PDF statement `Content-Disposition: inline`
    (rather than the usual `attachment`) must not have it silently dropped
    -- that same filename is exactly why `reglas.coincide` matched the
    message in the first place (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G)."""
    contenido = base64.b64encode(b"%PDF-extracto").decode("ascii")
    llamadas_a_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            llamadas_a_adjunto.append(request)
            return httpx.Response(200, json={"contentBytes": contenido})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    metadatos = [_metadato(id="a1", nombre="extracto.pdf", es_en_linea=True)]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert len(llamadas_a_adjunto) == 1
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "extracto.pdf"
    assert completo.adjuntos[0].contenido == b"%PDF-extracto"
    assert completo.adjuntos_descartados == 0
    assert completo.adjuntos_en_linea_incluidos == 1


@pytest.mark.parametrize(
    "tipo_odata", ["#microsoft.graph.itemAttachment", "#microsoft.graph.referenceAttachment"]
)
def test_obtener_mensaje_completo_descarta_adjuntos_que_no_son_fileattachment(tipo_odata: str) -> None:
    llamadas_a_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            llamadas_a_adjunto.append(request)
            return httpx.Response(200, json={"contentBytes": "deberia-no-pedirse"})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    metadatos = [_metadato(id="a1", nombre="otro.msg", tipo_odata=tipo_odata)]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert not llamadas_a_adjunto
    assert completo.adjuntos == ()
    assert completo.adjuntos_descartados == 1


def test_obtener_mensaje_completo_adjunto_sobre_el_limite_de_tamano_no_se_descarga() -> None:
    """BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- Graph's own attachment LIST
    already reports `size`; a file already known to be over `adjuntos.
    LIMITE_TAMANO_ARCHIVO_BYTES` must never reach the per-attachment GET at
    all, not just get dropped afterwards by `empacar`."""
    from duna_buzon.adjuntos import LIMITE_TAMANO_ARCHIVO_BYTES

    llamadas_a_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            llamadas_a_adjunto.append(request)
            return httpx.Response(200, json={"contentBytes": "deberia-no-pedirse"})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    metadatos = [_metadato(id="a1", nombre="grande.pdf", tamano=LIMITE_TAMANO_ARCHIVO_BYTES + 1)]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert not llamadas_a_adjunto
    assert completo.adjuntos == ()
    assert completo.adjuntos_descartados == 0
    assert completo.adjuntos_descartados_por_tamano == 1


def test_obtener_mensaje_completo_adjunto_sin_tamano_reportado_sigue_el_camino_viejo() -> None:
    """A `size` of 0 (Graph never reported one, or it genuinely is empty)
    can never exceed the cap, so this attachment is still fetched and then
    left for `empacar` to judge on its real bytes -- the behaviour from
    before this slice, unchanged."""
    contenido = base64.b64encode(b"%PDF-chico").decode("ascii")
    llamadas_a_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            llamadas_a_adjunto.append(request)
            return httpx.Response(200, json={"contentBytes": contenido})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    metadatos = [_metadato(id="a1", nombre="chico.pdf", tamano=0)]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert len(llamadas_a_adjunto) == 1
    assert completo.adjuntos[0].contenido == b"%PDF-chico"
    assert completo.adjuntos_descartados_por_tamano == 0


def test_obtener_mensaje_completo_inline_financiero_que_no_es_fileattachment_sigue_descartado() -> None:
    """A financial-looking NAME is not enough on its own: an `itemAttachment`
    or `referenceAttachment` still has no `contentBytes` to fetch, inline or
    not -- the name-based rescue only ever applies to the inline SKIP, never
    to the separate `tipo_odata` check right after it."""
    llamadas_a_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            llamadas_a_adjunto.append(request)
            return httpx.Response(200, json={"contentBytes": "deberia-no-pedirse"})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    metadatos = [
        _metadato(
            id="a1", nombre="extracto.pdf", es_en_linea=True, tipo_odata="#microsoft.graph.itemAttachment"
        )
    ]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert not llamadas_a_adjunto
    assert completo.adjuntos == ()
    assert completo.adjuntos_descartados == 1
    assert completo.adjuntos_en_linea_incluidos == 0


def test_obtener_mensaje_completo_mezcla_incluidos_en_linea_y_descartados() -> None:
    contenido = base64.b64encode(b"%PDF-contenido").decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            return httpx.Response(200, json={"contentBytes": contenido})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo html</p>"}})

    metadatos = [
        _metadato(id="a1", nombre="en-linea.png", es_en_linea=True),
        _metadato(id="a2", nombre="factura.pdf", es_en_linea=False),
        _metadato(id="a3", nombre="algo.msg", tipo_odata="#microsoft.graph.itemAttachment"),
    ]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert completo.cuerpo_html == "<p>cuerpo html</p>"
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "factura.pdf"
    assert completo.adjuntos[0].contenido == b"%PDF-contenido"
    assert completo.adjuntos_descartados == 1


def test_obtener_mensaje_completo_descarta_adjunto_con_contentbytes_invalido() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            return httpx.Response(200, json={"contentBytes": "abc"})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    metadatos = [_metadato(id="a1", nombre="factura.pdf")]
    cliente = _cliente_con(handler)
    completo = cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert completo.cuerpo_html == "<p>cuerpo</p>"
    assert completo.adjuntos == ()
    assert completo.adjuntos_descartados == 1


# ---------------------------------------------------------------------------
# Guard: no request this client builds ever names `contentBytes` inside a
# `$select` or `$expand` -- that is exactly the shape that produced the real
# 400 this slice fixes (`contentBytes` only exists on the derived
# `fileAttachment` type, not on the base `attachment` type `$expand` selects
# over).
# ---------------------------------------------------------------------------


def test_ningun_request_pone_contentbytes_en_select_ni_expand() -> None:
    contenido = base64.b64encode(b"%PDF-contenido").decode("ascii")
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            return httpx.Response(200, json={"contentBytes": contenido})
        if segmentos[-1] == "attachments":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "a1",
                            "name": "factura.pdf",
                            "size": 14,
                            "isInline": False,
                            "@odata.type": "#microsoft.graph.fileAttachment",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    cliente = _cliente_con(handler)
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.obtener_mensaje_completo("m1", metadatos)
    cliente.cerrar()

    assert capturadas
    for peticion in capturadas:
        seleccion = peticion.url.params.get("$select", "")
        expansion = peticion.url.params.get("$expand", "")
        assert "contentBytes" not in seleccion
        assert "contentBytes" not in expansion
        assert "$expand" not in peticion.url.params


# ---------------------------------------------------------------------------
# The real bug this slice fixes: `contentBytes` inside `$expand` over the
# base `attachment` type is what Graph answers 400 to. This fake reproduces
# that exact rejection, so it would catch a regression back to the old
# query shape.
# ---------------------------------------------------------------------------


def _handler_realista_que_rechaza_la_forma_vieja(request: httpx.Request) -> httpx.Response:
    segmentos = [s for s in request.url.path.split("/") if s]
    expansion = request.url.params.get("$expand", "")
    if "contentBytes" in expansion:
        return httpx.Response(400, json={"error": {"code": "BadRequest"}})
    if segmentos[-2] == "attachments":
        return httpx.Response(200, json={"contentBytes": base64.b64encode(b"ok").decode("ascii")})
    if segmentos[-1] == "attachments":
        return httpx.Response(200, json={"value": []})
    return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})


def test_la_forma_vieja_de_la_peticion_recibe_400_en_el_fake_realista() -> None:
    cliente = _cliente_con(_handler_realista_que_rechaza_la_forma_vieja)
    # Builds the exact OLD request shape by hand (this client no longer
    # produces it): `$expand` naming `contentBytes` over the base
    # `attachment` type.
    respuesta = cliente._cliente.get(
        "/me/messages/m1",
        params={"$select": "body", "$expand": "attachments($select=name,contentBytes,isInline)"},
    )
    cliente.cerrar()
    assert respuesta.status_code == 400


def test_obtener_mensaje_completo_funciona_contra_el_fake_realista() -> None:
    cliente = _cliente_con(_handler_realista_que_rechaza_la_forma_vieja)
    completo = cliente.obtener_mensaje_completo("m1", [])
    cliente.cerrar()
    assert completo.cuerpo_html == "<p>cuerpo</p>"


# ---------------------------------------------------------------------------
# BUZON-GRAPH-TIMEOUT-1 -- explicit timeouts, and retrying the transient
# class only (a transport failure, or 429/503) inside the same pass.
# ---------------------------------------------------------------------------


def test_el_cliente_usa_el_timeout_explicito_compartido() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"value": []}))
    try:
        assert cliente._cliente.timeout == temporizadores.TIMEOUT_HTTPX
    finally:
        cliente.cerrar()


def test_timeout_se_reintenta_y_despues_tiene_exito() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, json={"value": [_mensaje_json("m1")]})

    dormidas: list[float] = []
    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["m1"]
    assert llamadas == 2
    assert dormidas == [1.0]
    assert cliente.reintentos_usados == 1


def test_timeout_persistente_x3_agota_los_reintentos_y_lanza() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        raise httpx.ReadTimeout("timeout")

    dormidas: list[float] = []
    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    with pytest.raises(GraphErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    # The original attempt plus the two allowed retries -- never a fourth.
    assert llamadas == 3
    assert dormidas == [1.0, 4.0]
    assert cliente.reintentos_usados == 2
    assert excinfo.value.motivo == "graph listar error=ReadTimeout"


def test_429_respeta_retry_after_acotado_a_30s() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(429, headers={"Retry-After": "90"})
        return httpx.Response(200, json={"value": []})

    dormidas: list[float] = []
    cliente = GraphClient(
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
        return httpx.Response(200, json={"value": []})

    dormidas: list[float] = []
    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert llamadas == 2
    assert dormidas == [1.0]


def test_500_se_reintenta_igual_que_503() -> None:
    """BUZON-GRAPH-502-1: 500 joined the retried class alongside 429/503 --
    before this slice it was never retried at all."""
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"value": []})

    dormidas: list[float] = []
    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert llamadas == 2
    assert dormidas == [1.0]


# ---------------------------------------------------------------------------
# BUZON-GRAPH-502-1 -- 500/502/504 join the retried class, and a LIST page
# that keeps failing even after its retry budget is spent degrades its own
# `$top` (50 -> 10 -> 1) before giving up.
# ---------------------------------------------------------------------------


def test_502_se_reintenta_y_tiene_exito() -> None:
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"value": [_mensaje_json("m1")]})

    dormidas: list[float] = []
    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=dormidas.append
    )
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["m1"]
    assert llamadas == 2
    assert dormidas == [1.0]
    assert cliente.top_lista_usado == 50


def test_502_persistente_degrada_a_top_10_y_tiene_exito() -> None:
    tops_vistos: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        top = request.url.params.get("$top")
        tops_vistos.append(top)
        if top == "10":
            return httpx.Response(200, json={"value": [_mensaje_json("m1")]})
        return httpx.Response(502, text="bad gateway")

    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["m1"]
    # $top=50 tried three times (the original attempt plus its two
    # retries), all 502, then the single degraded attempt at $top=10
    # succeeds -- $top=1 is never even tried.
    assert tops_vistos == ["50", "50", "50", "10"]
    assert cliente.top_lista_usado == 10


def test_502_persistente_en_todo_tamano_se_rinde_y_registra_el_top_mas_chico() -> None:
    tops_vistos: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        tops_vistos.append(request.url.params.get("$top"))
        return httpx.Response(502, text="bad gateway")

    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    with pytest.raises(GraphErrorTransitorio) as excinfo:
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert tops_vistos == ["50", "50", "50", "10", "1"]
    assert excinfo.value.motivo == "graph listar http=502"
    assert cliente.top_lista_usado == 1


def test_carpetas_configuradas_lee_solo_esas_carpetas_en_orden_ascendente() -> None:
    peticiones: list[str] = []
    mensajes_por_carpeta = {
        "inbox": [_mensaje_json("m1", recibido="2026-03-01T09:00:00Z")],
        "archive": [_mensaje_json("m2", recibido="2026-03-01T11:00:00Z")],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(request.url.path)
        segmentos = [s for s in request.url.path.split("/") if s]
        carpeta = segmentos[-2]
        assert segmentos[-3] == "mailFolders"
        return httpx.Response(200, json={"value": mensajes_por_carpeta[carpeta]})

    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), carpetas=("inbox", "archive")
    )
    mensajes = list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert [m.id for m in mensajes] == ["m1", "m2"]  # no duplicate, folder order kept
    assert [m.recibido_en for m in mensajes] == sorted(m.recibido_en for m in mensajes)
    assert any(p.endswith("/me/mailFolders/inbox/messages") for p in peticiones)
    assert any(p.endswith("/me/mailFolders/archive/messages") for p in peticiones)
    assert not any(p.endswith("/me/messages") for p in peticiones)


def test_carpetas_no_configuradas_mantiene_la_peticion_de_hoy_byte_a_byte() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, json={"value": []})

    cliente = GraphClient("token-falso", transport=httpx.MockTransport(handler))
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert len(capturadas) == 1
    peticion = capturadas[0]
    assert peticion.url.path.endswith("/me/messages")
    assert "mailFolders" not in peticion.url.path
    assert dict(peticion.url.params) == {
        "$filter": "receivedDateTime ge 2026-03-01T00:00:00Z",
        "$orderby": "receivedDateTime asc",
        "$select": "id,internetMessageId,from,subject,receivedDateTime,hasAttachments",
        "$top": "50",
    }


# ---------------------------------------------------------------------------
# `listar_carpetas` (BUZON-CARPETAS-MICROSOFT-CLI-1) -- read-only operator
# helper, never called from the sync path above.
# ---------------------------------------------------------------------------


def test_listar_carpetas_marca_la_bien_conocida_y_ordena_por_nombre() -> None:
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        assert request.method == "GET"
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "mailFolders":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"displayName": "Archivo", "id": "BBB"},
                        {"displayName": "Bandeja de entrada", "id": "AAA"},
                    ]
                },
            )
        if segmentos[-1] == "inbox":
            return httpx.Response(200, json={"id": "AAA"})
        return httpx.Response(404, json={"error": {"message": "not found"}})

    cliente = _cliente_con(handler)
    carpetas = cliente.listar_carpetas()
    cliente.cerrar()

    assert all(metodo == "GET" for metodo in llamadas)
    assert [c.nombre for c in carpetas] == ["Archivo", "Bandeja de entrada"]  # sorted by name
    archivo, bandeja = carpetas
    assert archivo.id == "BBB"
    assert archivo.bien_conocida is None
    assert bandeja.id == "AAA"
    assert bandeja.bien_conocida == "inbox"


def test_listar_carpetas_sin_ninguna_bien_conocida() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "mailFolders":
            return httpx.Response(200, json={"value": [{"displayName": "Clientes", "id": "X1"}]})
        return httpx.Response(404, json={"error": {"message": "not found"}})

    cliente = _cliente_con(handler)
    carpetas = cliente.listar_carpetas()
    cliente.cerrar()

    assert len(carpetas) == 1
    assert carpetas[0].bien_conocida is None


def test_listar_carpetas_junk_email_lleva_total_junk() -> None:
    # BUZON-CARPETAS-CONTEO-NO-LEIDAS-1 -- the Junk Email probe's own
    # `totalItemCount`, read off the SAME GET, never an extra call.
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.url.path)
        segmentos = [s for s in request.url.path.split("/") if s]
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
            return httpx.Response(200, json={"id": "CCC", "totalItemCount": 9})
        return httpx.Response(404, json={"error": {"message": "not found"}})

    cliente = _cliente_con(handler)
    carpetas = cliente.listar_carpetas()
    cliente.cerrar()

    por_nombre = {c.nombre: c for c in carpetas}
    assert por_nombre["Correo no deseado"].bien_conocida == "junkemail"
    assert por_nombre["Correo no deseado"].total_junk == 9
    # Never carried on an unrelated row.
    assert por_nombre["Bandeja de entrada"].total_junk is None
    # One GET for the junkemail probe, same as every other well-known-name
    # probe -- no second call for the count.
    assert sum(1 for ruta in llamadas if ruta.endswith("junkemail")) == 1


def test_listar_carpetas_sin_junk_email_total_junk_es_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "mailFolders":
            return httpx.Response(200, json={"value": [{"displayName": "Clientes", "id": "X1"}]})
        return httpx.Response(404, json={"error": {"message": "not found"}})

    cliente = _cliente_con(handler)
    carpetas = cliente.listar_carpetas()
    cliente.cerrar()

    assert carpetas[0].total_junk is None


def test_listar_carpetas_401_lanza_error_de_autenticacion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "nope"})

    cliente = _cliente_con(handler)
    with pytest.raises(GraphAutenticacionError):
        cliente.listar_carpetas()
    cliente.cerrar()


# BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1 -- the actual Microsoft
# twin of the IMAP report's own Junk/Spam 7-day ARRIVAL count, never the
# plain running total `total_junk` already carried.


def test_listar_carpetas_sin_desde_7_dias_no_hace_llamada_extra() -> None:
    # `desde_7_dias=None` (the default, and every call before this slice)
    # means today's behaviour exactly: no second GET for the count.
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.url.path)
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "mailFolders":
            return httpx.Response(
                200, json={"value": [{"displayName": "Correo no deseado", "id": "CCC"}]}
            )
        if segmentos[-1] == "junkemail":
            return httpx.Response(200, json={"id": "CCC", "totalItemCount": 9})
        return httpx.Response(404, json={"error": {"message": "not found"}})

    cliente = _cliente_con(handler)
    carpetas = cliente.listar_carpetas()
    cliente.cerrar()

    assert carpetas[0].ultimos_7_dias is None
    assert carpetas[0].ultimos_7_dias_error is None
    assert sum(1 for ruta in llamadas if "/messages" in ruta) == 0


def test_listar_carpetas_con_desde_7_dias_cuenta_mensajes_de_junk() -> None:
    llamadas_messages: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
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
            return httpx.Response(200, json={"id": "CCC", "totalItemCount": 9})
        if segmentos[-1] == "messages":
            llamadas_messages.append(request)
            assert dict(request.url.params) == {
                "$filter": "receivedDateTime ge 2026-03-01T00:00:00Z",
                "$select": "id",
                "$top": "50",
            }
            return httpx.Response(200, json={"value": [{"id": "m1"}, {"id": "m2"}]})
        return httpx.Response(404, json={"error": {"message": "not found"}})

    cliente = _cliente_con(handler)
    carpetas = cliente.listar_carpetas(desde_7_dias=_DESDE)
    cliente.cerrar()

    por_nombre = {c.nombre: c for c in carpetas}
    assert por_nombre["Correo no deseado"].ultimos_7_dias == 2
    assert por_nombre["Correo no deseado"].ultimos_7_dias_error is None
    # Still carries the unrelated running total too, unaffected.
    assert por_nombre["Correo no deseado"].total_junk == 9
    # Never on an unrelated row.
    assert por_nombre["Bandeja de entrada"].ultimos_7_dias is None
    assert len(llamadas_messages) == 1
    assert llamadas_messages[0].url.path.endswith("/me/mailFolders/CCC/messages")


def test_listar_carpetas_cuenta_pagina_hasta_agotar_nextlink() -> None:
    paginas = [
        {
            "value": [{"id": "m1"}, {"id": "m2"}],
            "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/mailFolders/CCC/messages?$skip=2",
        },
        {"value": [{"id": "m3"}]},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "mailFolders":
            return httpx.Response(
                200, json={"value": [{"displayName": "Correo no deseado", "id": "CCC"}]}
            )
        if segmentos[-1] == "junkemail":
            return httpx.Response(200, json={"id": "CCC"})
        if segmentos[-1] == "messages":
            return httpx.Response(200, json=paginas.pop(0))
        return httpx.Response(404, json={"error": {"message": "not found"}})

    cliente = _cliente_con(handler)
    carpetas = cliente.listar_carpetas(desde_7_dias=_DESDE)
    cliente.cerrar()

    assert carpetas[0].ultimos_7_dias == 3
    assert not paginas  # both pages were actually fetched, not just the first


def test_listar_carpetas_7_dias_falla_sin_perder_total_junk_ni_mensajes() -> None:
    # The count's own failure never drops this row or its other fields --
    # `ultimos_7_dias_error` carries the reason instead.
    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "mailFolders":
            return httpx.Response(
                200, json={"value": [{"displayName": "Correo no deseado", "id": "CCC"}]}
            )
        if segmentos[-1] == "junkemail":
            return httpx.Response(200, json={"id": "CCC", "totalItemCount": 9})
        if segmentos[-1] == "messages":
            return httpx.Response(503, json={"error": {"message": "unavailable"}})
        return httpx.Response(404, json={"error": {"message": "not found"}})

    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    carpetas = cliente.listar_carpetas(desde_7_dias=_DESDE)
    cliente.cerrar()

    assert carpetas[0].total_junk == 9
    assert carpetas[0].ultimos_7_dias is None
    assert carpetas[0].ultimos_7_dias_error == "graph carpetas http=503"


# ---------------------------------------------------------------------------
# `medir_marca_buzon` (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1) -- a separate,
# dedicated per-pass call, never issued from `listar_mensajes` itself (every
# test above calls `listar_mensajes` without ever touching this attribute,
# proving that generator's own request shape is unchanged).
# ---------------------------------------------------------------------------


def test_medir_marca_buzon_pide_el_top_1_mas_reciente() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(
            200, json={"value": [{"id": "m9", "receivedDateTime": "2026-03-01T12:00:00Z"}]}
        )

    cliente = _cliente_con(handler)
    cliente.medir_marca_buzon()
    cliente.cerrar()

    assert len(capturadas) == 1
    peticion = capturadas[0]
    assert peticion.url.path.endswith("/me/messages")
    assert "mailFolders" not in peticion.url.path
    assert dict(peticion.url.params) == {
        "$top": "1",
        "$orderby": "receivedDateTime desc",
        "$select": "id,receivedDateTime",
    }
    assert cliente.carpetas_uidnext == {"_buzon": "2026-03-01T12:00:00Z|m9"}
    assert cliente.marca_buzon_fallo == 0


def test_medir_marca_buzon_no_cambia_si_el_mensaje_mas_nuevo_es_el_mismo() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"value": [{"id": "m9", "receivedDateTime": "2026-03-01T12:00:00Z"}]}
        )

    cliente = _cliente_con(handler)
    cliente.medir_marca_buzon()
    primera = cliente.carpetas_uidnext
    cliente.medir_marca_buzon()
    segunda = cliente.carpetas_uidnext
    cliente.cerrar()

    assert primera == segunda  # unchanged across two passes -> "silencio_info"


def test_medir_marca_buzon_cambia_si_llega_un_mensaje_mas_nuevo() -> None:
    respuestas = [
        {"value": [{"id": "m9", "receivedDateTime": "2026-03-01T12:00:00Z"}]},
        {"value": [{"id": "m10", "receivedDateTime": "2026-03-01T13:00:00Z"}]},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=respuestas.pop(0))

    cliente = _cliente_con(handler)
    cliente.medir_marca_buzon()
    primera = cliente.carpetas_uidnext
    cliente.medir_marca_buzon()
    segunda = cliente.carpetas_uidnext
    cliente.cerrar()

    assert primera != segunda  # moved -> "silencio" stays the louder default


def test_medir_marca_buzon_buzon_vacio_da_una_marca_estable() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"value": []}))
    cliente.medir_marca_buzon()
    primera = dict(cliente.carpetas_uidnext)
    cliente.medir_marca_buzon()
    segunda = dict(cliente.carpetas_uidnext)
    cliente.cerrar()

    assert primera == segunda == {"_buzon": ""}
    assert cliente.marca_buzon_fallo == 0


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

    cliente = GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    cliente.medir_marca_buzon()
    cliente.cerrar()

    assert cliente.carpetas_uidnext == {}
    assert cliente.marca_buzon_fallo == 1
    # Never retried -- a diagnostic call's own failure must stay cheap.
    assert cliente.reintentos_usados == 0


def test_medir_marca_buzon_fila_sin_received_date_time_no_lanza_y_marca_el_fallo() -> None:
    cliente = _cliente_con(
        lambda request: httpx.Response(200, json={"value": [{"id": "m9"}]})
    )
    cliente.medir_marca_buzon()
    cliente.cerrar()

    assert cliente.carpetas_uidnext == {}
    assert cliente.marca_buzon_fallo == 1


def test_medir_marca_buzon_no_se_llama_desde_listar_mensajes() -> None:
    """The one call every other test in this file never sees: `listar_
    mensajes` itself issues none of this -- `carpetas_uidnext` and
    `marca_buzon_fallo` both stay at their untouched defaults."""
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"value": [_mensaje_json("m1")]}))
    list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()

    assert cliente.carpetas_uidnext == {}
    assert cliente.marca_buzon_fallo == 0


# ---------------------------------------------------------------------------
# BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- the nested `message/rfc822`
# "forward as attachment" shape: `es_mensaje_anidado` detection and
# `obtener_adjunto_crudo`'s two distinct wire paths (`fileAttachment`,
# `itemAttachment`), plus its own safe-failure contract.
# ---------------------------------------------------------------------------


def test_listar_adjuntos_metadata_marca_mensaje_anidado_por_content_type() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "a1",
                        "name": "mensaje.eml",
                        "size": 10,
                        "isInline": False,
                        "@odata.type": "#microsoft.graph.fileAttachment",
                        "contentType": "message/rfc822",
                    },
                    {
                        "id": "a2",
                        "name": "factura.pdf",
                        "size": 5,
                        "isInline": False,
                        "@odata.type": "#microsoft.graph.fileAttachment",
                        "contentType": "application/pdf",
                    },
                ]
            },
        )

    cliente = _cliente_con(handler)
    metadatos = cliente.listar_adjuntos_metadata("m1")
    cliente.cerrar()

    assert metadatos[0].es_mensaje_anidado is True
    assert metadatos[1].es_mensaje_anidado is False


def test_obtener_adjunto_crudo_file_attachment_decodifica_contentbytes() -> None:
    crudo_esperado = b"From: banco@ejemplo.com\r\nSubject: hola\r\n\r\ncuerpo"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"contentBytes": base64.b64encode(crudo_esperado).decode("ascii")})

    cliente = _cliente_con(handler)
    metadato = _metadato(tipo_odata="#microsoft.graph.fileAttachment")
    crudo = cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()

    assert crudo == crudo_esperado


def test_obtener_adjunto_crudo_item_attachment_construye_rfc822_sintetico() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("$expand") == "microsoft.graph.itemAttachment/item($expand=attachments)"
        return httpx.Response(
            200,
            json={
                "item": {
                    "from": {"emailAddress": {"address": "banco@ejemplo.com"}},
                    "subject": "Aviso",
                    "body": {"contentType": "text", "content": "hola"},
                    "attachments": [
                        {
                            "@odata.type": "#microsoft.graph.fileAttachment",
                            "name": "estado.pdf",
                            "contentBytes": base64.b64encode(b"%PDF-1.4").decode("ascii"),
                        }
                    ],
                }
            },
        )

    cliente = _cliente_con(handler)
    metadato = _metadato(tipo_odata="#microsoft.graph.itemAttachment")
    crudo = cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()

    assert crudo is not None
    import email

    mensaje = email.message_from_bytes(crudo)
    assert mensaje.get("From") == "banco@ejemplo.com"
    assert mensaje.get("Subject") == "Aviso"
    nombres = [p.get_filename() for p in mensaje.walk() if p.get_filename()]
    assert nombres == ["estado.pdf"]


def test_obtener_adjunto_crudo_item_attachment_sin_from_devuelve_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"item": {"subject": "sin remitente"}})

    cliente = _cliente_con(handler)
    metadato = _metadato(tipo_odata="#microsoft.graph.itemAttachment")
    crudo = cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()

    assert crudo is None


def test_obtener_adjunto_crudo_error_transitorio_devuelve_none_nunca_lanza() -> None:
    """A wrong, unconfirmed assumption about this endpoint's own shape
    must never stop a whole pass -- `None` back, exactly like "no such
    shape here", never a propagated `GraphErrorTransitorio`."""
    cliente = _cliente_con(lambda request: httpx.Response(500, text="boom"))
    metadato = _metadato(tipo_odata="#microsoft.graph.itemAttachment")
    crudo = cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()

    assert crudo is None


def test_obtener_adjunto_crudo_401_propaga_autenticacion() -> None:
    """A dead token still stops the whole pass, unchanged -- this is the
    ONE failure `obtener_adjunto_crudo` never swallows."""
    cliente = _cliente_con(lambda request: httpx.Response(401))
    metadato = _metadato(tipo_odata="#microsoft.graph.fileAttachment")
    with pytest.raises(GraphAutenticacionError):
        cliente.obtener_adjunto_crudo("m1", metadato)
    cliente.cerrar()
