from __future__ import annotations

import base64
import datetime
import json
import re
from dataclasses import dataclass, field

import httpx
import pytest

from duna_buzon.config import Config
from duna_buzon.finanzas import FinanzasClient
from duna_buzon.gmail import GmailClient
from duna_buzon.graph import GraphClient, MensajeCompleto, MensajeResumen
from duna_buzon.limites import LIMITE_ASUNTO, LIMITE_ID_EXTERNO, LIMITE_REMITENTE
from duna_buzon.proveedor_errores import ProveedorAutenticacionError, ProveedorErrorTransitorio
from duna_buzon.reglas import Reglas
from duna_buzon.sincronizar import ejecutar_pasada

from .conftest import CLAVE_VALIDA_BASE64


@dataclass
class MensajeFalso:
    id: str
    remitente: str = "alguien@otro-dominio.com"
    asunto: str | None = "hola"
    recibido_en: str = "2026-03-01T10:00:00Z"
    adjuntos: list[tuple[str, bytes]] = field(default_factory=list)
    # Positions within `adjuntos` (above) that `_transporte_graph` reports
    # as `isInline: true` -- BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G's own
    # integration test uses this to prove a REAL `GraphClient` still fetches
    # and forwards an inline attachment whose own name is why the message
    # matched a rule in the first place. Empty for every test that does not
    # set it, unchanged from before this field existed.
    indices_adjuntos_en_linea: frozenset[int] = field(default_factory=frozenset)


def _meta_json_desde_multipart(cuerpo: bytes) -> dict:
    """Pulls the `meta` form part's JSON value back out of an encoded
    multipart body, so a test can assert on the exact value sent."""
    coincidencia = re.search(r'name="meta"\r\n\r\n(.*?)\r\n--', cuerpo.decode("utf-8"), re.DOTALL)
    assert coincidencia is not None, "no 'meta' part found in the multipart body"
    return json.loads(coincidencia.group(1))


def _transporte_graph(mensajes: list[MensajeFalso]) -> httpx.MockTransport:
    por_id = {m.id: m for m in mensajes}

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        # segmentos is like ["v1.0", "me", "messages"] or [..., "messages",
        # "<id>"] or [..., "messages", "<id>", "attachments"] or [...,
        # "messages", "<id>", "attachments", "<aid>"].
        if segmentos[-2] == "attachments":
            id_mensaje, id_adjunto = segmentos[-3], segmentos[-1]
            mensaje = por_id[id_mensaje]
            indice = int(id_adjunto.rsplit("-", 1)[-1])
            _, contenido = mensaje.adjuntos[indice]
            return httpx.Response(
                200, json={"contentBytes": base64.b64encode(contenido).decode("ascii")}
            )
        if segmentos[-1] == "attachments":
            id_mensaje = segmentos[-2]
            mensaje = por_id[id_mensaje]
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": f"{id_mensaje}-{i}",
                            "name": nombre,
                            "size": len(contenido),
                            "isInline": i in mensaje.indices_adjuntos_en_linea,
                            "@odata.type": "#microsoft.graph.fileAttachment",
                        }
                        for i, (nombre, contenido) in enumerate(mensaje.adjuntos)
                    ]
                },
            )
        if segmentos[-1] != "messages":
            id_mensaje = segmentos[-1]
            return httpx.Response(
                200,
                json={"body": {"content": f"<p>cuerpo de {id_mensaje}</p>"}},
            )
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": m.id,
                        "internetMessageId": f"<{m.id}@mail.example>",
                        "from": {"emailAddress": {"address": m.remitente}},
                        "subject": m.asunto,
                        "receivedDateTime": m.recibido_en,
                        "hasAttachments": bool(m.adjuntos),
                    }
                    for m in mensajes
                ]
            },
        )

    return httpx.MockTransport(handler)


def _reglas() -> Reglas:
    return Reglas(
        desde=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        remitentes=("notificaciones@banco-ejemplo.com",),
        palabras=("factura",),
    )


def _config_finanzas(tmp_path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )


def _cliente_finanzas(tmp_path, handler, *, dormir=lambda segundos: None) -> FinanzasClient:
    # `dormir` defaults to a no-op so a test simulating a persistent
    # transient failure never actually sleeps through the in-pass retry
    # backoff (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R).
    return FinanzasClient(
        _config_finanzas(tmp_path), transport=httpx.MockTransport(handler), dormir=dormir
    )


_CURSOR_INICIAL = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)


def _finanzas_siempre_201(request: httpx.Request) -> httpx.Response:
    return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})


def test_mensaje_que_coincide_se_reenvia_y_avanza_el_cursor(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.vistos == 1
    assert resultado.contadores.reenviados == 1
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    assert resultado.debe_persistir_cursor


def test_mensaje_sin_coincidencia_se_omite_sin_leer_cuerpo_ni_adjuntos(tmp_path) -> None:
    llamadas_de_cuerpo: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/me/messages/m1" in url and "attachments" not in url:
            llamadas_de_cuerpo.append(url)
        if "/me/messages/" in url:
            if "attachments" in url:
                return httpx.Response(200, json={"value": []})
            return httpx.Response(200, json={"body": {"content": "<p>nunca deberia leerse</p>"}, "attachments": []})
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "m1",
                        "internetMessageId": "<m1@mail.example>",
                        "from": {"emailAddress": {"address": "alguien@otro-dominio.com"}},
                        "subject": "nada relevante",
                        "receivedDateTime": "2026-03-01T10:00:00Z",
                        "hasAttachments": False,
                    }
                ]
            },
        )

    cliente_graph = GraphClient("token", transport=httpx.MockTransport(handler))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.vistos == 1
    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.reenviados == 0
    assert not llamadas_de_cuerpo
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)


def test_mensaje_con_pdf_que_no_coincide_marca_el_contador_de_riesgo(tmp_path) -> None:
    mensajes = [
        MensajeFalso(
            id="m1",
            remitente="alguien@banco-nuevo-sin-configurar.com",
            asunto="tu resumen del mes",
            adjuntos=[("resumen.pdf", b"contenido-pdf")],
        )
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.omitidos_por_reglas_con_adjunto_financiero == 1
    assert resultado.contadores.reenviados == 0


def test_mensaje_sin_coincidencia_ni_adjunto_no_marca_el_contador_de_riesgo(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="alguien@otro-dominio.com", asunto="hola")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.omitidos_por_reglas_con_adjunto_financiero == 0


def test_401_de_finanzas_detiene_la_pasada_y_no_persiste_cursor(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_401(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "unauthorized"})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_401)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_autenticacion
    assert not resultado.debe_persistir_cursor
    assert resultado.motivo == "finanzas enviar http=401"


def test_503_de_finanzas_detiene_la_pasada_y_no_persiste_cursor(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_503(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="no file store")

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_503)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_error_transitorio
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- a Finanzas-side transient
    # stop also sets the Finanzas-specific flag `alerta.py`'s new per-source
    # marker reads.
    assert resultado.detenida_por_error_transitorio_finanzas
    assert not resultado.debe_persistir_cursor
    assert resultado.motivo == "finanzas enviar http=503"


def test_conexion_rota_con_finanzas_detiene_la_pasada_con_la_clase_de_excepcion(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_rota(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_rota)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_error_transitorio
    assert resultado.detenida_por_error_transitorio_finanzas
    assert not resultado.debe_persistir_cursor
    assert resultado.motivo == "finanzas enviar error=ConnectError"


@pytest.mark.parametrize("codigo", [400, 403, 404, 405])
def test_4xx_no_transitorio_de_finanzas_detiene_la_pasada_como_rechazo_permanente(
    tmp_path, codigo: int
) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_rechazo(request: httpx.Request) -> httpx.Response:
        return httpx.Response(codigo, json={"detail": "nope"})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_rechazo)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_rechazo_permanente
    assert not resultado.detenida_por_error_transitorio
    assert not resultado.debe_persistir_cursor
    assert resultado.motivo == f"finanzas enviar http={codigo}"


# ---------------------------------------------------------------------------
# BUZON-VARIAS-PERSONAS-1 -- `obtener_asercion` threaded to
# `cliente_finanzas.enviar_entrada`, and the two new estados it can only
# ever return under that credential.
# ---------------------------------------------------------------------------


def test_usuario_no_existe_detiene_sin_ser_rechazo_permanente_ni_fallo_unitario(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_usuario_no_existe(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "x", "motivo": "usuario_no_existe"})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_usuario_no_existe)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        obtener_asercion=lambda: "jwt-persona",
    )

    assert resultado.detenida_por_usuario_no_existe
    assert not resultado.detenida_por_rechazo_permanente
    assert not resultado.detenida_por_autenticacion
    assert not resultado.detenida_por_error_transitorio
    assert not resultado.debe_persistir_cursor
    assert resultado.motivo == "cuenta/finanzas usuario_no_existe http=404"


def test_cuenta_rechazo_cliente_detiene_sin_persistir_cursor(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    from duna_buzon.cuenta import CuentaPullError

    def obtener_asercion() -> str:
        raise CuentaPullError(paso="aserciones", http_status=401)

    cliente_finanzas = _cliente_finanzas(tmp_path, lambda request: httpx.Response(500))

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        obtener_asercion=obtener_asercion,
    )

    assert resultado.detenida_por_cuenta_rechazo_cliente
    assert not resultado.detenida_por_rechazo_permanente
    assert not resultado.debe_persistir_cursor
    assert resultado.motivo == "cuenta rechazo_cliente http=401"


def test_sin_obtener_asercion_nunca_puede_devolver_los_nuevos_estados(tmp_path) -> None:
    """The bearer-token path (`obtener_asercion=None`, every caller before
    this slice) can never reach `usuario_no_existe`: a 404 with that exact
    `motivo` would still classify as `rechazo_permanente`, byte-identical
    to before this slice."""
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_404_con_motivo(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "x", "motivo": "usuario_no_existe"})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_404_con_motivo)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_rechazo_permanente
    assert not resultado.detenida_por_usuario_no_existe


def test_graph_401_detiene_la_pasada(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized"})

    cliente_graph = GraphClient("token", transport=httpx.MockTransport(handler))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_autenticacion
    assert not resultado.debe_persistir_cursor
    assert resultado.motivo == "graph listar http=401"


def test_graph_error_transitorio_nombra_el_paso_de_adjuntos(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "attachments":
            return httpx.Response(500, text="boom")
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "m1",
                        "internetMessageId": "<m1@mail.example>",
                        "from": {"emailAddress": {"address": "notificaciones@banco-ejemplo.com"}},
                        "subject": "hola",
                        "receivedDateTime": "2026-03-01T10:00:00Z",
                        "hasAttachments": True,
                    }
                ]
            },
        )

    cliente_graph = GraphClient("token", transport=httpx.MockTransport(handler))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_error_transitorio
    assert resultado.motivo == "graph adjuntos http=500"


def test_mensaje_desaparecido_de_graph_no_detiene_la_pasada_ni_el_siguiente(tmp_path) -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AB -- `m1` matches the rule in
    # the listing, but is already gone (moved, archived or deleted by the
    # account's own owner) by the time this pass fetches its content: Graph
    # answers 404 to every call keyed by `m1`'s own id, while `m2`, listed
    # right behind it, is untouched. Before this slice, that 404 raised
    # `GraphErrorTransitorio` -- a `ProveedorErrorTransitorio`
    # `ejecutar_pasada`'s own per-message `try` re-raises rather than
    # isolates -- so the WHOLE pass stopped on `m1` and `m2` was never even
    # attempted.
    def handler_graph(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "messages":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": m_id,
                            "internetMessageId": f"<{m_id}@mail.example>",
                            "from": {"emailAddress": {"address": "notificaciones@banco-ejemplo.com"}},
                            "subject": asunto,
                            "receivedDateTime": recibido,
                            "hasAttachments": False,
                        }
                        for m_id, asunto, recibido in (
                            ("m1", "factura 1 (se movera)", "2026-03-01T10:00:00Z"),
                            ("m2", "factura 2", "2026-03-01T11:00:00Z"),
                        )
                    ]
                },
            )
        id_mensaje = segmentos[-2] if segmentos[-1] == "attachments" else segmentos[-1]
        if id_mensaje == "m1":
            return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})
        if segmentos[-1] == "attachments":
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})

    cliente_graph = GraphClient("token", transport=httpx.MockTransport(handler_graph))

    asuntos_recibidos: list[str | None] = []

    def handler_finanzas(request: httpx.Request) -> httpx.Response:
        asuntos_recibidos.append(_meta_json_desde_multipart(request.content)["asunto"])
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, handler_finanzas)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_error_transitorio is False
    assert resultado.motivo is None
    assert asuntos_recibidos == ["factura 2"]
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.contadores.reenviados == 1
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 11, 0, tzinfo=datetime.UTC)


def test_adjunto_desaparecido_de_gmail_no_detiene_la_pasada_ni_el_siguiente(tmp_path) -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AD -- the identical shape
    # `-AB` fixed for Graph/IMAP, for Gmail's own one call that can still
    # hit the network AFTER a message is already cached and matched:
    # `m1`'s own attachment is gone by the time `obtener_mensaje_completo`
    # fetches its content (`attachments.get` 404s), while `m2`, listed
    # right behind it, is untouched. Before this slice, that 404 raised
    # `GmailErrorTransitorio` -- a `ProveedorErrorTransitorio`
    # `ejecutar_pasada`'s own per-message `try` re-raises rather than
    # isolates -- so the WHOLE pass stopped on `m1` and `m2` was never even
    # attempted.
    def b64url(texto: bytes) -> str:
        return base64.urlsafe_b64encode(texto).decode("ascii").rstrip("=")

    def mensaje_gmail_json(id_: str, *, con_adjunto: bool) -> dict:
        headers = [
            {"name": "From", "value": "notificaciones@banco-ejemplo.com"},
            {"name": "Subject", "value": "factura"},
            {"name": "Message-ID", "value": f"<{id_}@mail.example>"},
        ]
        partes = [
            {"mimeType": "text/plain", "headers": [], "body": {"size": 6, "data": b64url(b"cuerpo")}}
        ]
        if con_adjunto:
            partes.append(
                {
                    "mimeType": "application/pdf",
                    "filename": "factura.pdf",
                    "headers": [{"name": "Content-Disposition", "value": "attachment"}],
                    "body": {"attachmentId": "a1", "size": 123},
                }
            )
        return {
            "id": id_,
            "internalDate": "1772618400000",
            "payload": {"mimeType": "multipart/mixed", "headers": headers, "parts": partes},
        }

    def handler_gmail(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/attachments/a1"):
            return httpx.Response(404, json={"error": {"code": 404, "message": "Not Found"}})
        if request.url.path.endswith("/users/me/messages/m1"):
            return httpx.Response(200, json=mensaje_gmail_json("m1", con_adjunto=True))
        if request.url.path.endswith("/users/me/messages/m2"):
            return httpx.Response(200, json=mensaje_gmail_json("m2", con_adjunto=False))
        return httpx.Response(200, json={"messages": [{"id": "m1"}, {"id": "m2"}]})

    cliente_gmail = GmailClient("token", transport=httpx.MockTransport(handler_gmail))

    ids_recibidos: list[str] = []

    def handler_finanzas(request: httpx.Request) -> httpx.Response:
        ids_recibidos.append(_meta_json_desde_multipart(request.content)["id_externo"])
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, handler_finanzas)

    resultado = ejecutar_pasada(
        proveedor=cliente_gmail,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_error_transitorio is False
    assert resultado.motivo is None
    assert ids_recibidos == ["<m2@mail.example>"]
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.contadores.reenviados == 1


def test_413_o_422_se_omiten_como_defecto_permanente_y_el_cursor_avanza(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_422(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "bad meta"})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_422)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)


def test_reenvio_duplicado_por_el_solape_se_cuenta_como_duplicado(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_200_duplicada(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "e1", "duplicada": True, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_200_duplicada)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.duplicados == 1
    assert resultado.contadores.reenviados == 0
    assert resultado.debe_persistir_cursor


def test_regla_c_con_adjunto_zip_se_reenvia_con_el_adjunto(tmp_path) -> None:
    mensajes = [
        MensajeFalso(
            id="m1",
            remitente="alguien@sin-relacion.com",
            asunto="sin relacion",
            adjuntos=[("factura.zip", b"PK\x03\x04contenido")],
        )
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.adjuntos_descartados == 0
    assert b"factura.zip" in capturado["cuerpo"]


def test_regla_c_con_adjunto_zip_en_linea_se_reenvia_con_el_adjunto(tmp_path) -> None:
    """A bank that marks a real ZIP/XML/PDF attachment `Content-Disposition:
    inline` (Graph's own `isInline`) must not have it silently dropped: that
    exact filename is why rule (c) matched this message in the first place
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G). Through a REAL `GraphClient`,
    not a stub, so this proves the fix end to end -- the attachment that
    made the message match actually reaches Finanzas."""
    mensajes = [
        MensajeFalso(
            id="m1",
            remitente="alguien@sin-relacion.com",
            asunto="sin relacion",
            adjuntos=[("factura.zip", b"PK\x03\x04contenido")],
            indices_adjuntos_en_linea=frozenset({0}),
        )
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.adjuntos_descartados == 0
    assert resultado.contadores.adjuntos_en_linea_incluidos == 1
    assert b"factura.zip" in capturado["cuerpo"]


def test_adjunto_demasiado_grande_se_descarta_sin_descargarlo_y_se_cuenta_por_tamano(tmp_path) -> None:
    """BUZON-ADJUNTO-TAMANO-PREFILTRO-1 end to end, through a REAL
    `GraphClient`: a message whose own attachment metadata already
    reports a size over the cap never reaches the per-attachment GET, the
    message itself still forwards (the body alone is enough), and the
    drop is counted under `adjuntos_descartados_por_tamano`."""
    from duna_buzon.adjuntos import LIMITE_TAMANO_ARCHIVO_BYTES

    grande = b"%PDF-" + b"0" * LIMITE_TAMANO_ARCHIVO_BYTES
    mensajes = [
        MensajeFalso(
            id="m1", remitente="notificaciones@banco-ejemplo.com", adjuntos=[("grande.pdf", grande)]
        )
    ]
    transporte_base = _transporte_graph(mensajes)
    llamadas_adjunto: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            llamadas_adjunto.append(request)
        return transporte_base.handler(request)

    cliente_graph = GraphClient("token", transport=httpx.MockTransport(handler))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert not llamadas_adjunto
    assert resultado.contadores.adjuntos_descartados == 1
    assert resultado.contadores.adjuntos_descartados_por_tamano == 1
    assert resultado.contadores.adjuntos_descartados_por_tipo == 0
    assert resultado.contadores.adjuntos_descartados_por_cantidad == 0
    assert resultado.contadores.adjuntos_descartados_por_cuerpo == 0


def test_adjuntos_descartados_por_razon_se_propagan_desde_empacar(tmp_path) -> None:
    """BUZON-ADJUNTO-DESCARTADO-RAZON-1 -- a type `sniff_tipo_contenido`
    does not recognise and the 10-attachments-per-entry cap each fire on a
    DIFFERENT attachment of the SAME message, through a real `GraphClient`,
    proving `Contadores`' own breakdown is wired from `adjuntos.empacar`
    unchanged."""
    adjuntos = [("misterio.bin", b"no reconocible")] + [
        (f"a{i}.pdf", b"%PDF-" + bytes([i])) for i in range(11)
    ]
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", adjuntos=adjuntos)
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.adjuntos_descartados_por_tipo == 1
    assert resultado.contadores.adjuntos_descartados_por_cantidad == 1
    assert resultado.contadores.adjuntos_descartados_por_tamano == 0
    assert resultado.contadores.adjuntos_descartados_por_cuerpo == 0
    assert resultado.contadores.adjuntos_descartados == 2


def test_finanzas_reporta_adjunto_omitido_en_entrada_reenviada_se_cuenta(tmp_path) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N -- Finanzas' own `201`
    response can report `adjuntos_omitidos > 0` even for an entry it
    otherwise STORED: before this slice, that count was parsed and then
    thrown away, so an email marked `reenviados` could be missing the one
    attachment that made it a receipt with nothing anywhere saying so."""
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_omite_un_adjunto(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 1})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_omite_un_adjunto)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.adjuntos_omitidos_por_finanzas == 1


def test_finanzas_reporta_adjunto_omitido_en_entrada_duplicada_se_cuenta(tmp_path) -> None:
    """Same wire field, on the `200 duplicated` path -- the overlap case
    (`BUZON-DEDUPE-CUENTA-Y-LOCAL-1`) where the SAME physical message
    arrives through two sources and Finanzas answers the second with its
    own dedup-time `adjuntos_omitidos`."""
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_duplicada_con_adjunto_omitido(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "e1", "duplicada": True, "adjuntos_omitidos": 1})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_duplicada_con_adjunto_omitido)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.duplicados == 1
    assert resultado.contadores.adjuntos_omitidos_por_finanzas == 1


def test_finanzas_sin_adjuntos_omitidos_no_se_cuenta_nada(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.adjuntos_omitidos_por_finanzas == 0


def _sufijo_internet_message_id() -> str:
    return "<@mail.example>"  # the template `_transporte_graph` fills with `m.id`


def test_id_externo_en_el_tope_se_reenvia_normalmente(tmp_path) -> None:
    id_mensaje = "m" * (LIMITE_ID_EXTERNO - len(_sufijo_internet_message_id()))
    assert len(f"<{id_mensaje}@mail.example>") == LIMITE_ID_EXTERNO

    mensajes = [MensajeFalso(id=id_mensaje, remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.omitidos_por_413_422 == 0


def test_id_externo_sobre_el_tope_se_omite_antes_de_publicar(tmp_path) -> None:
    id_mensaje = "m" * (LIMITE_ID_EXTERNO - len(_sufijo_internet_message_id()) + 1)
    assert len(f"<{id_mensaje}@mail.example>") == LIMITE_ID_EXTERNO + 1

    mensajes = [MensajeFalso(id=id_mensaje, remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_que_no_debe_recibir_nada(request: httpx.Request) -> httpx.Response:
        raise AssertionError("un id_externo sobre el tope nunca debe publicarse")

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_que_no_debe_recibir_nada)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 0
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)


def _reglas_dominio_grande() -> Reglas:
    return Reglas(
        desde=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        remitentes=("dominio-grande-de-ejemplo.com",),
        palabras=(),
    )


def test_remitente_en_el_tope_se_reenvia_normalmente(tmp_path) -> None:
    dominio = "@dominio-grande-de-ejemplo.com"
    remitente = "a" * (LIMITE_REMITENTE - len(dominio)) + dominio
    assert len(remitente) == LIMITE_REMITENTE

    mensajes = [MensajeFalso(id="m1", remitente=remitente)]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas_dominio_grande(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.omitidos_por_413_422 == 0


def test_remitente_sobre_el_tope_se_omite_antes_de_publicar(tmp_path) -> None:
    dominio = "@dominio-grande-de-ejemplo.com"
    remitente = "a" * (LIMITE_REMITENTE - len(dominio) + 1) + dominio
    assert len(remitente) == LIMITE_REMITENTE + 1

    mensajes = [MensajeFalso(id="m1", remitente=remitente)]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_que_no_debe_recibir_nada(request: httpx.Request) -> httpx.Response:
        raise AssertionError("un remitente sobre el tope nunca debe publicarse")

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_que_no_debe_recibir_nada)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas_dominio_grande(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 0
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)


def test_asunto_en_el_tope_se_envia_sin_truncar(tmp_path) -> None:
    asunto = "a" * LIMITE_ASUNTO
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", asunto=asunto)
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["asunto"] == asunto
    assert len(meta_enviada["asunto"]) == LIMITE_ASUNTO
    # The wire `fuente` is always "correo" -- the channel, never this
    # source's own identity (BUZON-FUENTE-WIRE-CORREO-1).
    assert meta_enviada["fuente"] == "correo"


def test_asunto_sobre_el_tope_se_trunca_y_se_reenvia(tmp_path) -> None:
    asunto = "a" * (LIMITE_ASUNTO + 1)
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", asunto=asunto)
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.omitidos_por_413_422 == 0
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert len(meta_enviada["asunto"]) == LIMITE_ASUNTO
    assert meta_enviada["asunto"] == "a" * LIMITE_ASUNTO


def test_sin_etiqueta_origen_la_peticion_es_igual_a_la_de_hoy(tmp_path) -> None:
    """BUZON-ORIGEN-WIRE-1: with `etiqueta_origen` unset (the default --
    `BUZON_ENVIAR_ORIGEN` off), the request body is byte-identical to the
    one built before this slice."""
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert "origen" not in meta_enviada
    assert set(meta_enviada) == {
        "fuente",
        "id_externo",
        "remitente",
        "asunto",
        "recibido_en",
        "cuerpo_texto",
    }


def test_con_etiqueta_origen_se_envia_como_septimo_campo(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        etiqueta_origen="imap:legal-duna",
    )

    assert resultado.contadores.reenviados == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["origen"] == "imap:legal-duna"
    # The wire `fuente` stays the channel, "correo" -- `origen` is the only
    # field carrying the source's own identity.
    assert meta_enviada["fuente"] == "correo"


def _transporte_graph_con_cuerpo(
    mensaje: MensajeFalso, *, content_type: str, contenido: str
) -> httpx.MockTransport:
    """Like `_transporte_graph`, for exactly one message, but with the
    message body's own `contentType`/`content` set by the caller -- so a
    test can prove what Graph's own `contentType: "text"` (plain, no HTML
    part at all) does to `cuerpo_texto`, which `_transporte_graph`'s own
    hardcoded `<p>cuerpo de {id}</p>` can never exercise."""

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] != "messages":
            return httpx.Response(
                200, json={"body": {"contentType": content_type, "content": contenido}}
            )
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": mensaje.id,
                        "internetMessageId": f"<{mensaje.id}@mail.example>",
                        "from": {"emailAddress": {"address": mensaje.remitente}},
                        "subject": mensaje.asunto,
                        "receivedDateTime": mensaje.recibido_en,
                        "hasAttachments": False,
                    }
                ]
            },
        )

    return httpx.MockTransport(handler)


def test_cuerpo_de_texto_plano_sin_html_se_envia_byte_por_byte(tmp_path) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-S: a genuine plain-text body
    (Graph's own `contentType: "text"`, no HTML part at all) is sent to
    Finanzas as is, never run through `html_a_texto`'s HTML parser --
    which would read a bare `<soporte@banco-ejemplo.com>` as a bogus tag
    and silently drop it and everything after it, exactly the shape of a
    real plain-text bank confirmation's own contact footer. Before this
    slice, EVERY body -- plain text included -- went through `html_a_texto`
    regardless of `MensajeCompleto.es_html`, corrupting this exact case."""
    cuerpo_plano = (
        "Estimado cliente, tu cuenta tuvo un cargo de $150.000. "
        "Contacto: <soporte@banco-ejemplo.com>"
    )
    mensaje = MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")
    cliente_graph = GraphClient(
        "token",
        transport=_transporte_graph_con_cuerpo(mensaje, content_type="text", contenido=cuerpo_plano),
    )

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["cuerpo_texto"] == cuerpo_plano


def test_cuerpo_html_explicito_sigue_pasando_por_html_a_texto(tmp_path) -> None:
    """The companion to the test above: Graph's own `contentType: "html"`
    (an explicit one, not only the implicit default `_transporte_graph`
    already exercises elsewhere in this file) still goes through
    `html_a_texto` exactly as before -- `es_html` only changes behaviour
    for a genuinely plain body, never for a real HTML one."""
    mensaje = MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")
    cliente_graph = GraphClient(
        "token",
        transport=_transporte_graph_con_cuerpo(
            mensaje, content_type="html", contenido="<p>Monto</p><p>$150.000</p>"
        ),
    )

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["cuerpo_texto"] == "Monto $150.000"


def test_cuerpo_html_sobredimensionado_se_cuenta_y_el_mensaje_igual_se_reenvia(
    tmp_path,
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AI, end to end through a REAL
    `GraphClient`: a body over `texto.LIMITE_CARACTERES_ENTRADA` is counted
    under `cuerpos_truncados_por_tamano`, never silently dropped -- the
    message still forwards, with a real (if truncated) prefix of the body
    as `cuerpo_texto`, and `reenviados` still counts it exactly once."""
    from duna_buzon.texto import LIMITE_CARACTERES, LIMITE_CARACTERES_ENTRADA

    mensaje = MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")
    cuerpo_enorme = "<p>" + ("a" * (LIMITE_CARACTERES_ENTRADA + 1_000)) + "</p>"
    cliente_graph = GraphClient(
        "token",
        transport=_transporte_graph_con_cuerpo(
            mensaje, content_type="html", contenido=cuerpo_enorme
        ),
    )

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.cuerpos_truncados_por_tamano == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["cuerpo_texto"] == "a" * LIMITE_CARACTERES


def test_cuerpo_html_normal_no_se_cuenta_como_truncado(tmp_path) -> None:
    """The companion to the test above: an ordinary-sized body (well under
    `texto.LIMITE_CARACTERES_ENTRADA`, exactly as every real bank/employer
    email this connector has ever seen) is untouched by this cap --
    `cuerpos_truncados_por_tamano` stays 0, same as before this slice."""
    mensaje = MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")
    cliente_graph = GraphClient(
        "token",
        transport=_transporte_graph_con_cuerpo(
            mensaje, content_type="html", contenido="<p>Monto</p><p>$150.000</p>"
        ),
    )

    cliente_finanzas = _cliente_finanzas(
        tmp_path,
        lambda request: httpx.Response(
            201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0}
        ),
    )

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.cuerpos_truncados_por_tamano == 0


def test_timeout_de_graph_se_reintenta_y_el_cursor_avanza(tmp_path) -> None:
    """BUZON-GRAPH-TIMEOUT-1: a Graph timeout that resolves on retry never
    reaches `ejecutar_pasada` at all -- the pass finishes normally."""
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    transporte_base = _transporte_graph(mensajes)
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            raise httpx.ReadTimeout("timeout")
        return transporte_base.handler(request)

    cliente_graph = GraphClient(
        "token", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    assert cliente_graph.reintentos_usados == 1


def test_timeout_de_graph_persistente_detiene_la_pasada_sin_persistir_cursor(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    cliente_graph = GraphClient(
        "token", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_error_transitorio
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- a PROVIDER-side transient
    # stop (Graph here) never sets the Finanzas-specific flag -- this
    # source's own problem is with Graph, not Finanzas, so `alerta.py`'s
    # new marker (and its remedy, which names Finanzas) must stay clear.
    assert not resultado.detenida_por_error_transitorio_finanzas
    assert not resultado.debe_persistir_cursor
    assert resultado.motivo == "graph listar error=ReadTimeout"
    assert cliente_graph.reintentos_usados == 2


# ---------------------------------------------------------------------------
# BUZON-GRAPH-502-1 -- 500/502/504 retried like 503, degraded `$top` when
# they persist, cursor semantics unchanged either way.
# ---------------------------------------------------------------------------


def test_502_de_graph_se_reintenta_y_el_cursor_avanza(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    transporte_base = _transporte_graph(mensajes)
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1 and request.url.path.endswith("/me/messages"):
            return httpx.Response(502, text="bad gateway")
        return transporte_base.handler(request)

    cliente_graph = GraphClient(
        "token", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    assert cliente_graph.top_lista_usado == 50


def test_502_persistente_degradado_a_top_10_el_cursor_avanza(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    transporte_base = _transporte_graph(mensajes)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/me/messages") and request.url.params.get("$top") != "10":
            return httpx.Response(502, text="bad gateway")
        return transporte_base.handler(request)

    cliente_graph = GraphClient(
        "token", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    assert cliente_graph.top_lista_usado == 10


def test_502_persistente_en_todo_tamano_detiene_la_pasada_sin_persistir_cursor(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway")

    cliente_graph = GraphClient(
        "token", transport=httpx.MockTransport(handler), dormir=lambda segundos: None
    )
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.detenida_por_error_transitorio
    assert not resultado.detenida_por_error_transitorio_finanzas
    assert not resultado.debe_persistir_cursor
    assert resultado.cursor_final == _CURSOR_INICIAL
    assert resultado.motivo == "graph listar http=502"
    assert cliente_graph.top_lista_usado == 1


def test_carpetas_de_graph_lee_solo_las_configuradas_y_el_cursor_avanza(tmp_path) -> None:
    """`carpetas` set on a Microsoft source: only the named folders are
    read, in the order configured, and every message seen -- across both
    folders -- still advances the cursor and reaches Finanzas exactly once
    each (dedup intact)."""

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments" or segmentos[-1] == "attachments":
            return httpx.Response(200, json={"value": []})
        if segmentos[-1] != "messages":
            return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})
        carpeta = segmentos[-2]
        datos = {
            "inbox": [
                {
                    "id": "m1",
                    "internetMessageId": "<m1@mail.example>",
                    "from": {"emailAddress": {"address": "notificaciones@banco-ejemplo.com"}},
                    "subject": "hola",
                    "receivedDateTime": "2026-03-01T09:00:00Z",
                    "hasAttachments": False,
                }
            ],
            "archive": [
                {
                    "id": "m2",
                    "internetMessageId": "<m2@mail.example>",
                    "from": {"emailAddress": {"address": "notificaciones@banco-ejemplo.com"}},
                    "subject": "hola de nuevo",
                    "receivedDateTime": "2026-03-01T11:00:00Z",
                    "hasAttachments": False,
                }
            ],
        }
        return httpx.Response(200, json={"value": datos[carpeta]})

    cliente_graph = GraphClient(
        "token", transport=httpx.MockTransport(handler), carpetas=("inbox", "archive")
    )
    enviados: list[str] = []

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        enviados.append(_meta_json_desde_multipart(request.read())["id_externo"])
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.vistos == 2
    assert resultado.contadores.reenviados == 2
    assert enviados == ["<m1@mail.example>", "<m2@mail.example>"]  # no duplicate, folder order kept
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 11, 0, tzinfo=datetime.UTC)


def test_asunto_multibyte_sobre_el_tope_se_trunca_sin_romper_caracteres(tmp_path) -> None:
    # "🙂" is one Python character but four UTF-8 bytes -- a byte-based
    # truncation at the cap would split it. Python string slicing never
    # does, since it counts characters.
    asunto = "é" * (LIMITE_ASUNTO - 1) + "🙂🙂"
    assert len(asunto) == LIMITE_ASUNTO + 1
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", asunto=asunto)
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    asunto_enviado = meta_enviada["asunto"]
    assert len(asunto_enviado) == LIMITE_ASUNTO
    assert asunto_enviado == "é" * (LIMITE_ASUNTO - 1) + "🙂"
    asunto_enviado.encode("utf-8")  # no character was split


# ---------------------------------------------------------------------------
# BUZON-GMAIL-MENSAJE-AISLADO-1: a provider with no per-item resume cursor
# of its own (Microsoft, Gmail) that skipped a message this pass must not
# let the purely date-based cursor advance past it.
# ---------------------------------------------------------------------------


@dataclass
class _ProveedorFalsoConOmision:
    """A minimal `Proveedor` whose own `omitidos_por_error_proveedor` is
    set directly by the test, standing in for `GmailClient`/`GraphClient`
    after they skipped a message this pass -- this file's other tests all
    drive a real `GraphClient`, which never skips anything today, so there
    is no way to exercise this path against it without faking the skip."""

    mensajes: list[MensajeResumen]
    omitidos_por_error_proveedor: int = 0

    def listar_mensajes(self, desde: datetime.datetime):
        yield from self.mensajes

    def listar_adjuntos_metadata(self, id_mensaje: str) -> list:
        return []

    def obtener_mensaje_completo(self, id_mensaje: str, metadatos_adjuntos) -> MensajeCompleto:
        return MensajeCompleto(cuerpo_html="", adjuntos=())

    def cerrar(self) -> None:
        pass


def test_omision_de_proveedor_sin_cursor_propio_no_avanza_el_cursor_de_fecha(tmp_path) -> None:
    mensaje = MensajeResumen(
        id="m1",
        internet_message_id="<m1@mail.example>",
        remitente="notificaciones@banco-ejemplo.com",
        asunto="factura",
        recibido_en=datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
        tiene_adjuntos=False,
    )
    proveedor = _ProveedorFalsoConOmision(mensajes=[mensaje], omitidos_por_error_proveedor=1)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=proveedor,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    # The one message THIS pass actually saw was forwarded fine -- without
    # the cap, the cursor would advance to its own `recibido_en`
    # (2026-03-01T10:00), past whatever date the OTHER, skipped message
    # (never learned -- that is exactly what its own failed fetch would
    # have told this provider) might fall on.
    assert resultado.contadores.reenviados == 1
    assert resultado.cursor_final == _CURSOR_INICIAL
    assert resultado.debe_persistir_cursor


def test_sin_omision_de_proveedor_el_cursor_avanza_normalmente(tmp_path) -> None:
    mensaje = MensajeResumen(
        id="m1",
        internet_message_id="<m1@mail.example>",
        remitente="notificaciones@banco-ejemplo.com",
        asunto="factura",
        recibido_en=datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
        tiene_adjuntos=False,
    )
    proveedor = _ProveedorFalsoConOmision(mensajes=[mensaje], omitidos_por_error_proveedor=0)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=proveedor,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F -- `punto_de_control` lets a
# caller (`cli.py`) persist the cursor DURING a pass, not only once it
# returns, so a recovery pass killed or crashed partway through a large
# backlog loses at most the work since the LAST checkpoint.
# ---------------------------------------------------------------------------


def test_punto_de_control_se_llama_tras_cada_mensaje_con_el_cursor_que_devolveria_la_pasada(
    tmp_path,
) -> None:
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-01T10:00:00Z"),
        MensajeFalso(id="m2", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-02T10:00:00Z"),
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    puntos_de_control: list[datetime.datetime] = []

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        punto_de_control=lambda cursor, cursor_proveedor, ids_ventana: puntos_de_control.append(cursor),
    )

    assert puntos_de_control == [
        datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
        datetime.datetime(2026, 3, 2, 10, 0, tzinfo=datetime.UTC),
    ]
    # The LAST checkpoint always matches the value this function itself
    # returns when nothing stopped it early -- never a second, diverging
    # computation.
    assert puntos_de_control[-1] == resultado.cursor_final


def test_punto_de_control_recibe_el_ids_ventana_que_crece_con_cada_mensaje(tmp_path) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-B -- closes `BUZON-RELEE-
    ULTIMO-1`'s own follow-up #1: `punto_de_control`'s third argument is
    the EXACT live `ids_ventana_final` this pass is building, at the
    moment of that checkpoint -- not only the final value once the whole
    pass ends. Before this slice `punto_de_control` took only two
    arguments; this is the one new capability `cli.py` needs to persist
    `cursor.json`'s own `ids_ventana` key at a live checkpoint too."""
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-01T10:00:00Z"),
        MensajeFalso(id="m2", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-02T10:00:00Z"),
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    puntos_de_control: list[dict[str, datetime.datetime]] = []

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        punto_de_control=lambda cursor, cursor_proveedor, ids_ventana: puntos_de_control.append(
            dict(ids_ventana)
        ),
    )

    assert puntos_de_control == [
        {"m1": datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)},
        {
            "m1": datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
            "m2": datetime.datetime(2026, 3, 2, 10, 0, tzinfo=datetime.UTC),
        },
    ]
    # The LAST checkpoint's own `ids_ventana` always matches what this
    # function itself returns when nothing stopped it early -- never a
    # second, diverging computation, the same guarantee the cursor value
    # above already has.
    assert puntos_de_control[-1] == dict(resultado.ids_ventana_final)


def test_punto_de_control_se_congela_tras_una_omision_de_proveedor(tmp_path) -> None:
    """The exact same cap the end-of-pass return already applies
    (`test_omision_de_proveedor_sin_cursor_propio_no_avanza_el_cursor_de_
    fecha` above), now proven to hold at EVERY checkpoint along the way,
    not only at the final return: a checkpoint taken before the provider
    ever reported a skip is the real, safe date; one taken after is capped
    at `cursor_inicial`, exactly like the final value would be."""

    @dataclass
    class _ProveedorFalsoOmiteEntreMensajes:
        mensajes: list[MensajeResumen]
        omitidos_por_error_proveedor: int = 0

        def listar_mensajes(self, desde: datetime.datetime):
            yield self.mensajes[0]
            # Stands in for a provider discovering, between these two
            # messages, that some OTHER row in the same listing could not
            # be parsed at all (BUZON-GMAIL-MENSAJE-AISLADO-1) -- its own
            # date is unknown, so nothing from here on may be checkpointed
            # past `cursor_inicial`.
            self.omitidos_por_error_proveedor = 1
            yield self.mensajes[1]

        def listar_adjuntos_metadata(self, id_mensaje: str) -> list:
            return []

        def obtener_mensaje_completo(self, id_mensaje: str, metadatos_adjuntos) -> MensajeCompleto:
            return MensajeCompleto(cuerpo_html="", adjuntos=())

        def cerrar(self) -> None:
            pass

    m1 = MensajeResumen(
        id="m1",
        internet_message_id="<m1@mail.example>",
        remitente="notificaciones@banco-ejemplo.com",
        asunto="factura",
        recibido_en=datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
        tiene_adjuntos=False,
    )
    m2 = MensajeResumen(
        id="m2",
        internet_message_id="<m2@mail.example>",
        remitente="notificaciones@banco-ejemplo.com",
        asunto="factura",
        recibido_en=datetime.datetime(2026, 3, 2, 10, 0, tzinfo=datetime.UTC),
        tiene_adjuntos=False,
    )
    proveedor = _ProveedorFalsoOmiteEntreMensajes(mensajes=[m1, m2])
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    puntos_de_control: list[datetime.datetime] = []

    resultado = ejecutar_pasada(
        proveedor=proveedor,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        punto_de_control=lambda cursor, cursor_proveedor, ids_ventana: puntos_de_control.append(cursor),
    )

    assert puntos_de_control == [m1.recibido_en, _CURSOR_INICIAL]
    assert resultado.cursor_final == _CURSOR_INICIAL


def test_punto_de_control_se_congela_cuando_el_proveedor_no_confirma_orden_ascendente(tmp_path) -> None:
    """BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1 -- the same cap as the test
    above, now from `orden_fecha_ascendente_confirmado=False`
    (`zoho.py`/`gmail.py`'s own value) rather than a provider-reported
    omission: a provider that is NOT confirmed to yield in non-decreasing
    `recibido_en` order gets its live checkpoint frozen at `cursor_inicial`
    for the WHOLE pass, even though every message it yields is genuinely
    forwarded -- never a provider that leaves this attribute unset
    (`getattr` default `True`), which keeps every existing fake and every
    other provider byte-for-byte unaffected."""

    @dataclass
    class _ProveedorFalsoOrdenNoConfirmado:
        mensajes: list[MensajeResumen]
        omitidos_por_error_proveedor: int = 0
        orden_fecha_ascendente_confirmado: bool = False

        def listar_mensajes(self, desde: datetime.datetime):
            yield from self.mensajes

        def listar_adjuntos_metadata(self, id_mensaje: str) -> list:
            return []

        def obtener_mensaje_completo(self, id_mensaje: str, metadatos_adjuntos) -> MensajeCompleto:
            return MensajeCompleto(cuerpo_html="", adjuntos=())

        def cerrar(self) -> None:
            pass

    m_nuevo = MensajeResumen(
        id="m-nuevo",
        internet_message_id="<m-nuevo@mail.example>",
        remitente="notificaciones@banco-ejemplo.com",
        asunto="factura",
        recibido_en=datetime.datetime(2026, 3, 1, 10, 30, tzinfo=datetime.UTC),
        tiene_adjuntos=False,
    )
    m_viejo = MensajeResumen(
        id="m-viejo",
        internet_message_id="<m-viejo@mail.example>",
        remitente="notificaciones@banco-ejemplo.com",
        asunto="factura",
        recibido_en=datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
        tiene_adjuntos=False,
    )
    proveedor = _ProveedorFalsoOrdenNoConfirmado(mensajes=[m_nuevo, m_viejo])
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    puntos_de_control: list[datetime.datetime] = []

    resultado = ejecutar_pasada(
        proveedor=proveedor,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        punto_de_control=lambda cursor, cursor_proveedor, ids_ventana: puntos_de_control.append(cursor),
    )

    # Both messages were genuinely forwarded (never a rule skip or a
    # provider-reported omission) -- this cap is purely about the UNSAFE
    # yield order, not about anything wrong with either message.
    assert resultado.contadores.reenviados == 2
    assert puntos_de_control == [_CURSOR_INICIAL, _CURSOR_INICIAL]
    # A pass that finishes NORMALLY still persists the true max at the end
    # -- the cap only protects a checkpoint taken mid-pass, never the final
    # return once everything in range has genuinely been seen.
    assert resultado.cursor_final == m_nuevo.recibido_en


def test_punto_de_control_no_se_congela_para_un_proveedor_sin_el_atributo(tmp_path) -> None:
    """The opposite of the test above: a fake that never sets `orden_fecha_
    ascendente_confirmado` at all (every fake and every provider before
    this slice) reads the `getattr` default of `True` and keeps advancing
    its live checkpoint exactly as before -- the new cap is opt-in by
    provider, never a behaviour change for Graph/IMAP or for a test that
    predates this slice."""
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-01T10:00:00Z"),
        MensajeFalso(id="m2", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-02T10:00:00Z"),
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    puntos_de_control: list[datetime.datetime] = []

    ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        punto_de_control=lambda cursor, cursor_proveedor, ids_ventana: puntos_de_control.append(cursor),
    )

    assert puntos_de_control == [
        datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
        datetime.datetime(2026, 3, 2, 10, 0, tzinfo=datetime.UTC),
    ]


def test_zoho_checkpoint_no_pierde_un_mensaje_mas_viejo_tras_un_fallo_transitorio_a_mitad_de_pasada(
    tmp_path,
) -> None:
    """BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1 -- end to end, against a real
    `ZohoMailClient`: Zoho's own confirmed newest-first order
    (`BUZON-ZOHO-SORT-ORDER-CONFIRM-1`) lists the OLDER of two matching
    messages SECOND. Before this slice, a transient Finanzas failure while
    processing it -- after the NEWER one was already forwarded and
    checkpointed -- would leave `cursor.json` pointing 30 minutes past the
    older message, well outside the 10-minute `SOLAPE`; the next pass would
    never scan back far enough to see it again, silently, forever. This
    proves the fix with a real restart: two actual `ejecutar_pasada` calls,
    the second one's `cursor_inicial` set to exactly what the first one
    persisted."""
    from duna_buzon.zoho import ZohoMailClient

    cursor_inicial = datetime.datetime(2026, 3, 1, 9, 0, tzinfo=datetime.UTC)
    recibido_viejo = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    recibido_nuevo = datetime.datetime(2026, 3, 1, 10, 30, tzinfo=datetime.UTC)

    def _envoltura(data: object) -> dict:
        return {"status": {"code": 200, "description": "success"}, "data": data}

    def _fila(id_: str, fecha: datetime.datetime) -> dict:
        return {
            "messageId": id_,
            "folderId": "f1",
            "receivedTime": str(int(fecha.timestamp() * 1000)),
            "subject": "factura",
            "sender": "Banco Ejemplo",
            "fromAddress": "notificaciones@banco-ejemplo.com",
            "hasAttachment": "0",
        }

    def transporte_zoho(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return httpx.Response(200, json=_envoltura([{"accountId": "acc-1"}]))
        if request.url.path.endswith("/messages/view"):
            # The documented, confirmed order: NEWER message listed first.
            return httpx.Response(200, json=_envoltura([_fila("m-nuevo", recibido_nuevo), _fila("m-viejo", recibido_viejo)]))
        if request.url.path.endswith("/content"):
            return httpx.Response(200, json=_envoltura({"content": "<p>factura</p>"}))
        raise AssertionError(f"unexpected Zoho path {request.url.path}")

    cliente_zoho = ZohoMailClient(
        "token-falso", servidor_cuentas="https://accounts.zoho.eu", transport=httpx.MockTransport(transporte_zoho)
    )
    # A real Finanzas is idempotent on `id_externo` -- stands in for its own
    # store here, shared across BOTH simulated passes below, keyed on
    # `recibido_en` (unique per message in this test) read back off the
    # SAME multipart body `_meta_json_desde_multipart` already parses
    # elsewhere in this file. `m-viejo`'s own entry 503s for `_INTENTOS_
    # FINANZAS` calls in a row -- EXHAUSTING `finanzas.py`'s own in-pass
    # retry budget (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R), the genuinely
    # transient failure this test forces, never a single blip the client
    # would already have recovered from on its own -- then succeeds on
    # every call after that, including the SAME entry retried on restart,
    # reporting `duplicada=True` only for a `recibido_en` already stored.
    almacenados: set[str] = set()
    fallos_viejo = {"n": 0}
    _INTENTOS_FINANZAS = 3  # 1 + `finanzas._REINTENTOS_MAXIMOS` (2)

    def finanzas_real_simulada(request: httpx.Request) -> httpx.Response:
        meta = _meta_json_desde_multipart(request.read())
        clave = meta["recibido_en"]
        if clave == recibido_viejo.isoformat() and fallos_viejo["n"] < _INTENTOS_FINANZAS:
            fallos_viejo["n"] += 1
            return httpx.Response(503, text="no file store")
        # `finanzas.py`'s own `enviar_entrada`: 200 means `duplicated`, 201
        # means `forwarded` -- the HTTP STATUS decides, never a body field.
        ya_estaba = clave in almacenados
        almacenados.add(clave)
        codigo = 200 if ya_estaba else 201
        return httpx.Response(codigo, json={"id": "e", "duplicada": ya_estaba, "adjuntos_omitidos": 0})

    cliente_finanzas_1 = _cliente_finanzas(tmp_path, finanzas_real_simulada)
    puntos_de_control: list[datetime.datetime] = []

    resultado_1 = ejecutar_pasada(
        proveedor=cliente_zoho,
        cliente_finanzas=cliente_finanzas_1,
        reglas=_reglas(),
        cursor_inicial=cursor_inicial,
        punto_de_control=lambda cursor, cursor_proveedor, ids_ventana: puntos_de_control.append(cursor),
    )
    cliente_zoho.cerrar()

    assert resultado_1.detenida_por_error_transitorio
    assert resultado_1.contadores.reenviados == 1
    # The fix: the only live checkpoint this pass took (for `m-nuevo`,
    # forwarded BEFORE the transient failure on `m-viejo`) stays frozen at
    # `cursor_inicial` -- never the 30-minutes-later date that would have
    # pushed the next pass's own overlap window past `m-viejo` for good.
    assert puntos_de_control == [cursor_inicial]

    # Restart: a second, real pass from exactly what the first one
    # persisted, against the SAME Finanzas simulator -- `m-viejo` no longer
    # 503s (`fallo_ya_forzado` already flipped), and `m-nuevo` is already in
    # `almacenados` from pass 1.
    cliente_zoho_2 = ZohoMailClient(
        "token-falso", servidor_cuentas="https://accounts.zoho.eu", transport=httpx.MockTransport(transporte_zoho)
    )
    cliente_finanzas_2 = _cliente_finanzas(tmp_path, finanzas_real_simulada)

    resultado_2 = ejecutar_pasada(
        proveedor=cliente_zoho_2,
        cliente_finanzas=cliente_finanzas_2,
        reglas=_reglas(),
        cursor_inicial=puntos_de_control[-1],
    )
    cliente_zoho_2.cerrar()

    # `m-viejo` is reachable and genuinely forwarded; `m-nuevo` is re-scanned
    # by the same overlap mechanism that always re-scans a pass's own start
    # boundary, and Finanzas' own idempotency on `id_externo` reports it as
    # `duplicated`, never a second real forward -- no message forwarded
    # twice, none forwarded never.
    assert resultado_2.contadores.reenviados == 1
    assert resultado_2.contadores.duplicados == 1


def test_gmail_checkpoint_no_pierde_un_mensaje_mas_viejo_tras_un_fallo_transitorio_a_mitad_de_pasada(
    tmp_path,
) -> None:
    """BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1 -- the Gmail twin of the Zoho
    end-to-end restart test above, against a real `GmailClient`. Gmail's own
    listing order was never confirmed either way (`gmail.py`'s own `orden_
    fecha_ascendente_confirmado = False`), so this proves the SAME guarantee
    holds for the worst case this cap exists to cover: a page that happens
    to list the NEWER of two matching messages first. Before `-P`'s own fix,
    a transient Finanzas failure while processing the OLDER one -- after the
    newer one was already forwarded and checkpointed -- would leave
    `cursor.json` pointing past the older message, outside the 10-minute
    `SOLAPE`; the next pass would never scan back far enough to see it
    again, silently, forever. Two actual `ejecutar_pasada` calls, the second
    one's `cursor_inicial` set to exactly what the first one persisted."""

    def b64url(texto: bytes) -> str:
        return base64.urlsafe_b64encode(texto).decode("ascii").rstrip("=")

    cursor_inicial = datetime.datetime(2026, 3, 1, 9, 0, tzinfo=datetime.UTC)
    recibido_viejo = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    recibido_nuevo = datetime.datetime(2026, 3, 1, 10, 30, tzinfo=datetime.UTC)

    def mensaje_gmail_json(id_: str, fecha: datetime.datetime) -> dict:
        headers = [
            {"name": "From", "value": "notificaciones@banco-ejemplo.com"},
            {"name": "Subject", "value": "factura"},
            {"name": "Message-ID", "value": f"<{id_}@mail.example>"},
        ]
        return {
            "id": id_,
            "internalDate": str(int(fecha.timestamp() * 1000)),
            "payload": {
                "mimeType": "text/plain",
                "headers": headers,
                "body": {"size": 6, "data": b64url(b"cuerpo")},
            },
        }

    def transporte_gmail(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users/me/messages/m-nuevo"):
            return httpx.Response(200, json=mensaje_gmail_json("m-nuevo", recibido_nuevo))
        if request.url.path.endswith("/users/me/messages/m-viejo"):
            return httpx.Response(200, json=mensaje_gmail_json("m-viejo", recibido_viejo))
        if request.url.path.endswith("/users/me/messages"):
            # Worst case this cap exists for: the NEWER message listed
            # FIRST, the older one behind it -- never confirmed impossible
            # for Gmail's own `/users/me/messages` search.
            return httpx.Response(200, json={"messages": [{"id": "m-nuevo"}, {"id": "m-viejo"}]})
        raise AssertionError(f"unexpected Gmail path {request.url.path}")

    # A real Finanzas is idempotent on `id_externo` -- stands in for its own
    # store here, shared across BOTH simulated passes below, keyed on
    # `recibido_en` read back off the SAME multipart body, exactly like the
    # Zoho test above. `m-viejo`'s own entry 503s for `_INTENTOS_FINANZAS`
    # calls in a row -- exhausting `finanzas.py`'s own in-pass retry budget
    # -- then succeeds on every call after that, including the SAME entry
    # retried on restart.
    almacenados: set[str] = set()
    fallos_viejo = {"n": 0}
    _INTENTOS_FINANZAS = 3  # 1 + `finanzas._REINTENTOS_MAXIMOS` (2)

    def finanzas_real_simulada(request: httpx.Request) -> httpx.Response:
        meta = _meta_json_desde_multipart(request.read())
        clave = meta["recibido_en"]
        if clave == recibido_viejo.isoformat() and fallos_viejo["n"] < _INTENTOS_FINANZAS:
            fallos_viejo["n"] += 1
            return httpx.Response(503, text="no file store")
        ya_estaba = clave in almacenados
        almacenados.add(clave)
        codigo = 200 if ya_estaba else 201
        return httpx.Response(codigo, json={"id": "e", "duplicada": ya_estaba, "adjuntos_omitidos": 0})

    cliente_gmail_1 = GmailClient("token-falso", transport=httpx.MockTransport(transporte_gmail))
    cliente_finanzas_1 = _cliente_finanzas(tmp_path, finanzas_real_simulada)
    puntos_de_control: list[datetime.datetime] = []

    resultado_1 = ejecutar_pasada(
        proveedor=cliente_gmail_1,
        cliente_finanzas=cliente_finanzas_1,
        reglas=_reglas(),
        cursor_inicial=cursor_inicial,
        punto_de_control=lambda cursor, cursor_proveedor, ids_ventana: puntos_de_control.append(cursor),
    )
    cliente_gmail_1.cerrar()

    assert resultado_1.detenida_por_error_transitorio
    assert resultado_1.contadores.reenviados == 1
    # The fix: the only live checkpoint this pass took (for `m-nuevo`,
    # forwarded BEFORE the transient failure on `m-viejo`) stays frozen at
    # `cursor_inicial` -- never a later date that would have pushed the
    # next pass's own overlap window past `m-viejo` for good.
    assert puntos_de_control == [cursor_inicial]

    # Restart: a second, real pass from exactly what the first one
    # persisted, against a fresh `GmailClient` (so its own per-message cache
    # starts empty, like a real new process) and the same Finanzas
    # simulator -- `m-viejo` no longer 503s, and `m-nuevo` is already in
    # `almacenados` from pass 1.
    cliente_gmail_2 = GmailClient("token-falso", transport=httpx.MockTransport(transporte_gmail))
    cliente_finanzas_2 = _cliente_finanzas(tmp_path, finanzas_real_simulada)

    resultado_2 = ejecutar_pasada(
        proveedor=cliente_gmail_2,
        cliente_finanzas=cliente_finanzas_2,
        reglas=_reglas(),
        cursor_inicial=puntos_de_control[-1],
    )
    cliente_gmail_2.cerrar()

    # `m-viejo` is reachable and genuinely forwarded; `m-nuevo` is
    # re-scanned by the same overlap mechanism that always re-scans a
    # pass's own start boundary, and Finanzas' own idempotency on
    # `id_externo` reports it as `duplicated`, never a second real forward
    # -- no message forwarded twice, none forwarded never.
    assert resultado_2.contadores.reenviados == 1
    assert resultado_2.contadores.duplicados == 1


def test_punto_de_control_conserva_el_progreso_anterior_a_un_fallo_transitorio_de_finanzas(
    tmp_path,
) -> None:
    """The pass itself still reports `debe_persistir_cursor=False` for a
    transient Finanzas stop (`cli.py` never writes the FINAL value for
    one) -- but the message genuinely forwarded BEFORE that stop already
    reached its own checkpoint, which `cli.py` persists immediately
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F). A pass that stops this way
    partway through a large backlog no longer throws away everything it
    already finished."""
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-01T10:00:00Z"),
        MensajeFalso(id="m2", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-02T10:00:00Z"),
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    llamadas = {"n": 0}

    def finanzas_falla_en_la_segunda_entrada(request: httpx.Request) -> httpx.Response:
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})
        return httpx.Response(503, text="no file store")

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_falla_en_la_segunda_entrada)
    puntos_de_control: list[datetime.datetime] = []

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        punto_de_control=lambda cursor, cursor_proveedor, ids_ventana: puntos_de_control.append(cursor),
    )

    assert resultado.detenida_por_error_transitorio
    assert not resultado.debe_persistir_cursor
    assert puntos_de_control == [datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)]


# ---------------------------------------------------------------------------
# BUZON-PASE-LARGO-RECUPERACION-1 -- `progreso` gives an operator reading
# `registros` a pulse during a long recovery pass, whichever threshold
# (message count, elapsed seconds) the pass crosses first since the last
# call -- never on an ordinary short pass.
# ---------------------------------------------------------------------------


def _mensajes_sin_coincidencia(cantidad: int) -> list[MensajeFalso]:
    """Cheap filler for a progress test: no attachment, a sender/subject
    that matches no rule at all, so every one of these is a pure rule-skip
    (no Finanzas call, no attachment fetch) -- `contadores.vistos` still
    increments once per message, exactly like a matched one would."""
    return [
        MensajeFalso(id=f"m{i}", remitente="alguien@sin-relacion.com", asunto="hola")
        for i in range(cantidad)
    ]


def test_progreso_no_se_llama_en_una_pasada_corta(tmp_path) -> None:
    cliente_graph = GraphClient("token", transport=_transporte_graph(_mensajes_sin_coincidencia(5)))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    llamadas: list[int] = []

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        progreso=lambda c: llamadas.append(c.vistos),
    )

    assert resultado.contadores.vistos == 5
    assert llamadas == []


def test_progreso_se_llama_al_cruzar_el_umbral_de_mensajes(tmp_path) -> None:
    """210 matching messages, every one forwarded -- the message-count
    threshold (200) is crossed once, well before any real clock could ever
    cross the time threshold, so this proves that threshold alone, with
    real counts (seen/forwarded/duplicates) in the callback's own
    argument."""
    mensajes = [
        MensajeFalso(id=f"m{i}", remitente="notificaciones@banco-ejemplo.com", asunto="factura")
        for i in range(210)
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    llamadas: list[tuple[int, int, int]] = []

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        progreso=lambda c: llamadas.append((c.vistos, c.reenviados, c.duplicados)),
    )

    assert resultado.contadores.vistos == 210
    assert resultado.contadores.reenviados == 210
    assert llamadas == [(200, 200, 0)]


def test_progreso_se_llama_al_cruzar_el_umbral_de_tiempo(tmp_path) -> None:
    """Far under the message-count threshold (10 messages, not 200) --
    only a fake clock that advances 35 simulated seconds per check can
    cross the 60-second threshold, proving the SECOND half of "whichever
    comes first" independently of the first test's message-count path."""
    cliente_graph = GraphClient(
        "token", transport=_transporte_graph(_mensajes_sin_coincidencia(10))
    )
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    llamadas: list[int] = []

    reloj_estado = {"segundos": 0.0}

    def reloj_falso() -> float:
        reloj_estado["segundos"] += 35.0
        return reloj_estado["segundos"]

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        progreso=lambda c: llamadas.append(c.vistos),
        reloj=reloj_falso,
    )

    assert resultado.contadores.vistos == 10
    assert llamadas == [2, 4, 6, 8, 10]


def test_progreso_nunca_incluye_contenido(tmp_path, capsys) -> None:
    """The callback's own argument is a `Contadores` dataclass -- counts
    only, structurally incapable of carrying a sender, subject, body or
    filename -- but this proves it end to end anyway: every message here
    carries a unique marker in its sender and subject, and the marker never
    reaches anything printed from inside the progress callback."""
    marcador = "MARCADOR-PROGRESO-9d4e21"
    mensajes = [
        MensajeFalso(id=f"m{i}", remitente=f"{marcador}@sin-relacion.com", asunto=f"asunto {marcador}")
        for i in range(205)
    ]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    def _progreso(contadores) -> None:  # type: ignore[no-untyped-def]
        print(f"progreso vistos={contadores.vistos}")

    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        progreso=_progreso,
    )

    assert resultado.contadores.vistos == 205
    salida = capsys.readouterr()
    assert "progreso vistos=200" in salida.out
    assert marcador not in salida.out
    assert marcador not in salida.err


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D -- the structural guarantee: ANY
# exception raised while turning ONE already-listed message's own data into
# a postable entry is skipped and counted, the cursor still advances past
# it (its own date is already known-good), and every OTHER message in this
# same pass -- before and after it -- is unaffected.
# ---------------------------------------------------------------------------


@dataclass
class _ProveedorFalsoQueFallaUnMensaje:
    """A minimal `Proveedor` whose `obtener_mensaje_completo` raises an
    arbitrary, unclassified exception for one specific message id --
    standing in for ANY provider-data parse bug this slice's own census did
    or did not name individually (a future one included): the fix lives in
    `ejecutar_pasada` itself, never in a specific provider, so a generic
    `RuntimeError` here exercises the SAME code path a real one would."""

    mensajes: list[MensajeResumen]
    id_que_falla: str
    excepcion: Exception = field(default_factory=lambda: RuntimeError("dato de proveedor ilegible"))

    def listar_mensajes(self, desde: datetime.datetime):
        yield from self.mensajes

    def listar_adjuntos_metadata(self, id_mensaje: str) -> list:
        return []

    def obtener_mensaje_completo(self, id_mensaje: str, metadatos_adjuntos) -> MensajeCompleto:
        if id_mensaje == self.id_que_falla:
            raise self.excepcion
        return MensajeCompleto(cuerpo_html="", adjuntos=())

    def cerrar(self) -> None:
        pass


def test_mensaje_con_dato_ilegible_se_omite_sin_bloquear_los_demas(tmp_path) -> None:
    # m1 (buena, 10:00) and m2 (dato ilegible, 11:00) both match the rule;
    # m2's own `obtener_mensaje_completo` raises an arbitrary exception no
    # provider-specific isolation names.
    mensajes = [
        MensajeResumen(
            id="m1",
            internet_message_id="<m1@mail.example>",
            remitente="notificaciones@banco-ejemplo.com",
            asunto="factura",
            recibido_en=datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
            tiene_adjuntos=False,
        ),
        MensajeResumen(
            id="m2",
            internet_message_id="<m2@mail.example>",
            remitente="notificaciones@banco-ejemplo.com",
            asunto="factura",
            recibido_en=datetime.datetime(2026, 3, 1, 11, 0, tzinfo=datetime.UTC),
            tiene_adjuntos=False,
        ),
    ]
    proveedor = _ProveedorFalsoQueFallaUnMensaje(mensajes=mensajes, id_que_falla="m2")
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=proveedor,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.vistos == 2
    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.omitidos_por_413_422 == 1
    # The cursor still advances past the unreadable message -- its own date
    # is already known-good (it came from `listar_mensajes`, which already
    # succeeded for it), so this is a deliberate, permanent skip, exactly
    # like a 413/422 one, never a guess.
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 11, 0, tzinfo=datetime.UTC)
    assert resultado.debe_persistir_cursor
    assert not resultado.detenida_por_error_transitorio
    assert not resultado.detenida_por_autenticacion


def test_varios_mensajes_ilegibles_no_se_acumulan_mas_de_lo_real(tmp_path) -> None:
    mensajes = [
        MensajeResumen(
            id=f"m{i}",
            internet_message_id=f"<m{i}@mail.example>",
            remitente="notificaciones@banco-ejemplo.com",
            asunto="factura",
            recibido_en=datetime.datetime(2026, 3, 1, i, 0, tzinfo=datetime.UTC),
            tiene_adjuntos=False,
        )
        for i in range(1, 4)
    ]
    proveedor = _ProveedorFalsoQueFallaUnMensaje(mensajes=mensajes, id_que_falla="m1")
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=proveedor,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.vistos == 3
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.contadores.reenviados == 2
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 3, 0, tzinfo=datetime.UTC)


@pytest.mark.parametrize("excepcion_cls", [ProveedorAutenticacionError, ProveedorErrorTransitorio])
def test_errores_de_proveedor_siguen_deteniendo_la_pasada_sin_ser_absorbidos(
    tmp_path, excepcion_cls
) -> None:
    """The new catch-all inside `ejecutar_pasada`'s per-message `try` must
    NEVER swallow `ProveedorAutenticacionError`/`ProveedorErrorTransitorio`
    -- those still mean the PROVIDER itself is unreachable or
    unauthenticated, not that one message's own data is bad, and must stop
    the whole pass exactly as before this slice."""
    mensajes = [
        MensajeResumen(
            id="m1",
            internet_message_id="<m1@mail.example>",
            remitente="notificaciones@banco-ejemplo.com",
            asunto="factura",
            recibido_en=datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
            tiene_adjuntos=False,
        )
    ]
    proveedor = _ProveedorFalsoQueFallaUnMensaje(
        mensajes=mensajes, id_que_falla="m1", excepcion=excepcion_cls("proveedor caido")
    )
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=proveedor,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )

    assert resultado.contadores.omitidos_por_413_422 == 0
    assert resultado.contadores.reenviados == 0
    assert not resultado.debe_persistir_cursor
    if excepcion_cls is ProveedorAutenticacionError:
        assert resultado.detenida_por_autenticacion
    else:
        assert resultado.detenida_por_error_transitorio


# ---------------------------------------------------------------------------
# BUZON-RELEE-ULTIMO-1 -- the 10-minute overlap (`cursor.SOLAPE`) means
# `desde_con_solape = cursor_inicial - SOLAPE` re-lists any message still
# within 10 minutes of the stored cursor, on EVERY future pass, for as long
# as no newer mail moves the cursor past it -- `graph.py`'s own
# `$filter=receivedDateTime ge ...` (inclusive) never excludes the message
# that IS the cursor itself. Before this slice that reliance was entirely on
# Finanzas answering `duplicated` for the same `id_externo`; these tests
# prove the connector now also skips it ITSELF, locally, before ever
# building a request to send -- `ids_ventana_inicial` is the caller-supplied
# memory of which raw provider ids were already finished as of the start of
# this pass.
# ---------------------------------------------------------------------------


def test_mensaje_ya_en_la_ventana_de_solape_no_se_repostea(tmp_path) -> None:
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]
    cliente_graph = GraphClient("token", transport=_transporte_graph(mensajes))

    def finanzas_que_no_debe_recibir_nada(request: httpx.Request) -> httpx.Response:
        raise AssertionError("un mensaje ya enviado en la ventana de solape nunca debe repostearse")

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_que_no_debe_recibir_nada)

    cursor_inicial = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    resultado = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=cursor_inicial,
        ids_ventana_inicial={"m1": cursor_inicial},
    )

    assert resultado.contadores.vistos == 1
    assert resultado.contadores.reenviados == 0
    # BUZON-YA-ENVIADOS-CONTADOR-1 -- a local skip (never left this process,
    # never answered by Finanzas) is `ya_enviados`, not `duplicados`.
    assert resultado.contadores.ya_enviados == 1
    assert resultado.contadores.duplicados == 0
    assert resultado.debe_persistir_cursor
    assert resultado.cursor_final == cursor_inicial
    assert resultado.ids_ventana_final == {"m1": cursor_inicial}


def test_dos_pasadas_reales_sin_correo_nuevo_la_segunda_no_postea_nada(tmp_path) -> None:
    """The literal symptom (BUZON-RELEE-ULTIMO-1): a quiet mailbox with no
    new mail between two passes must post NOTHING on the second pass, even
    though the overlap query re-lists the same one message both times."""
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]

    cliente_finanzas_1 = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    cliente_graph_1 = GraphClient("token", transport=_transporte_graph(mensajes))
    resultado_1 = ejecutar_pasada(
        proveedor=cliente_graph_1,
        cliente_finanzas=cliente_finanzas_1,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph_1.cerrar()
    assert resultado_1.contadores.reenviados == 1

    def finanzas_que_no_debe_recibir_nada(request: httpx.Request) -> httpx.Response:
        raise AssertionError("una segunda pasada sin correo nuevo no debe postear nada")

    cliente_finanzas_2 = _cliente_finanzas(tmp_path, finanzas_que_no_debe_recibir_nada)
    cliente_graph_2 = GraphClient("token", transport=_transporte_graph(mensajes))
    resultado_2 = ejecutar_pasada(
        proveedor=cliente_graph_2,
        cliente_finanzas=cliente_finanzas_2,
        reglas=_reglas(),
        cursor_inicial=resultado_1.cursor_final,
        ids_ventana_inicial=resultado_1.ids_ventana_final,
    )
    cliente_graph_2.cerrar()

    assert resultado_2.contadores.vistos == 1
    assert resultado_2.contadores.reenviados == 0
    # BUZON-YA-ENVIADOS-CONTADOR-1 -- the literal symptom this slice proves
    # quiet: a local skip, never a real Finanzas duplicate (nothing was ever
    # posted this pass, so `finanzas_que_no_debe_recibir_nada` above never
    # fired, which is itself the proof).
    assert resultado_2.contadores.ya_enviados == 1
    assert resultado_2.contadores.duplicados == 0
    assert resultado_2.cursor_final == resultado_1.cursor_final


def test_empate_de_fecha_ni_se_repite_ni_se_omite(tmp_path) -> None:
    """Two DIFFERENT messages sharing the exact same `recibido_en` as the
    cursor: both must be sent the first time (never folded into one another
    just because they tie), and neither must be silently dropped nor
    reposted the second time around."""
    mensajes = [
        MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-01T10:00:00Z"),
        MensajeFalso(id="m2", remitente="notificaciones@banco-ejemplo.com", recibido_en="2026-03-01T10:00:00Z"),
    ]

    cliente_finanzas_1 = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    cliente_graph_1 = GraphClient("token", transport=_transporte_graph(mensajes))
    resultado_1 = ejecutar_pasada(
        proveedor=cliente_graph_1,
        cliente_finanzas=cliente_finanzas_1,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph_1.cerrar()

    assert resultado_1.contadores.vistos == 2
    assert resultado_1.contadores.reenviados == 2  # neither skipped, nor folded together
    assert set(resultado_1.ids_ventana_final) == {"m1", "m2"}

    def finanzas_que_no_debe_recibir_nada(request: httpx.Request) -> httpx.Response:
        raise AssertionError("un empate ya enviado no debe repostearse en la siguiente pasada")

    cliente_finanzas_2 = _cliente_finanzas(tmp_path, finanzas_que_no_debe_recibir_nada)
    cliente_graph_2 = GraphClient("token", transport=_transporte_graph(mensajes))
    resultado_2 = ejecutar_pasada(
        proveedor=cliente_graph_2,
        cliente_finanzas=cliente_finanzas_2,
        reglas=_reglas(),
        cursor_inicial=resultado_1.cursor_final,
        ids_ventana_inicial=resultado_1.ids_ventana_final,
    )
    cliente_graph_2.cerrar()

    assert resultado_2.contadores.vistos == 2
    assert resultado_2.contadores.reenviados == 0
    # BUZON-YA-ENVIADOS-CONTADOR-1 -- both are local skips, never posted.
    assert resultado_2.contadores.ya_enviados == 2  # neither repeated (posted), nor skipped (uncounted)
    assert resultado_2.contadores.duplicados == 0


def test_un_envio_fallido_se_reintenta_sin_quedar_marcado_como_ya_enviado(tmp_path) -> None:
    """A message a pass could not finish (a transient Finanzas rejection)
    must still be retried on the very next pass -- `debe_persistir_cursor`
    is already `False` here (unchanged), so `cli.py` never persists
    `ids_ventana_final` for THIS pass either, and the retry pass starts with
    the SAME empty memory as before."""
    mensajes = [MensajeFalso(id="m1", remitente="notificaciones@banco-ejemplo.com")]

    def finanzas_503(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "unavailable"})

    cliente_finanzas_1 = _cliente_finanzas(tmp_path, finanzas_503)
    cliente_graph_1 = GraphClient("token", transport=_transporte_graph(mensajes))
    resultado_1 = ejecutar_pasada(
        proveedor=cliente_graph_1,
        cliente_finanzas=cliente_finanzas_1,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph_1.cerrar()

    assert resultado_1.contadores.reenviados == 0
    assert not resultado_1.debe_persistir_cursor  # cli.py never persists ids_ventana_final either

    cliente_finanzas_2 = _cliente_finanzas(tmp_path, _finanzas_siempre_201)
    cliente_graph_2 = GraphClient("token", transport=_transporte_graph(mensajes))
    resultado_2 = ejecutar_pasada(
        proveedor=cliente_graph_2,
        cliente_finanzas=cliente_finanzas_2,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,  # unchanged: never persisted after the failure
        ids_ventana_inicial=None,  # unchanged: never persisted after the failure
    )
    cliente_graph_2.cerrar()

    assert resultado_2.contadores.reenviados == 1
    assert resultado_2.contadores.duplicados == 0
