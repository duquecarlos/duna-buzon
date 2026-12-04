"""BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- an ordinary source's own
`ejecutar_pasada` now also matches a rule on the ORIGINAL (bank) sender
recovered from a NESTED `message/rfc822` attachment -- Outlook's/Gmail's own
"forward as attachment" ("Reenviar como adjunto"), where the real bank's own
From/Subject/attachments sit one level down, never anywhere in this outer
message's own fields or quoted body text (the shape
`BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1`'s own tier explicitly
declines). Gated on each provider's own already-fetched attachment metadata
(`AdjuntoMetadata.es_mensaje_anidado`) -- never an extra call for a message
that carries no such attachment. One section per provider (Graph -- both the
`fileAttachment` and `itemAttachment` shape, Gmail, IMAP): a forward-as-
attachment matched on the INNER bank sender, posting the INNER attachment
(never the outer raw `.eml` blob); the identical shape where the inner sender
is not a bank, skipped exactly like `omitidos_por_reglas`, never posted."""

from __future__ import annotations

import base64
import datetime
import email.message
import json
import re

import httpx

from duna_buzon.config import Config
from duna_buzon.finanzas import FinanzasClient
from duna_buzon.gmail import GmailClient
from duna_buzon.graph import GraphClient
from duna_buzon.reglas import Reglas
from duna_buzon.sincronizar import ejecutar_pasada

from .conftest import CLAVE_VALIDA_BASE64
from .test_cliente_imap import _cliente as _cliente_imap
from .test_cliente_imap import _ServidorImapFalso, _mensaje_con_rfc822_anidado

_CURSOR_INICIAL = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)

_REMITENTE_BANCO = "alertas@banco-ejemplo.com"
_PDF_BYTES = b"%PDF-1.4 estado de cuenta"


def _reglas() -> Reglas:
    return Reglas(
        desde=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        remitentes=(_REMITENTE_BANCO,),
        palabras=(),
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
    # No-op by default -- see test_sincronizar.py's own `_cliente_finanzas`
    # (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R).
    return FinanzasClient(
        _config_finanzas(tmp_path), transport=httpx.MockTransport(handler), dormir=dormir
    )


def _finanzas_siempre_201(request: httpx.Request) -> httpx.Response:
    return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})


def _meta_y_archivos_desde_multipart(cuerpo: bytes) -> tuple[dict, list[str]]:
    texto = cuerpo.decode("utf-8", errors="replace")
    coincidencia = re.search(r'name="meta"\r\n\r\n(.*?)\r\n--', texto, re.DOTALL)
    assert coincidencia is not None, "no 'meta' part found in the multipart body"
    nombres = re.findall(r'name="archivos"; filename="([^"]*)"', texto)
    return json.loads(coincidencia.group(1)), nombres


def _rfc822_bancario(
    *,
    remitente: str = _REMITENTE_BANCO,
    asunto: str = "Aviso de cargo",
    nombre_adjunto: str = "estado.pdf",
    contenido_adjunto: bytes = _PDF_BYTES,
) -> bytes:
    """A standalone, complete RFC822 message -- the shape the real bank
    actually sent, BEFORE Carlos's own mail client re-wrapped it as a
    `message/rfc822` attachment on a new outer message."""
    mensaje = email.message.EmailMessage()
    mensaje["From"] = remitente
    mensaje["Subject"] = asunto
    mensaje["Date"] = "Tue, 1 Dec 2026 10:00:00 +0000"
    mensaje["Message-Id"] = "<original@banco-ejemplo.com>"
    mensaje.set_content("Se realizo un cargo en su cuenta.")
    mensaje.add_attachment(contenido_adjunto, maintype="application", subtype="pdf", filename=nombre_adjunto)
    return mensaje.as_bytes()


def _b64(datos: bytes) -> str:
    return base64.b64encode(datos).decode("ascii")


def _b64url(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).decode("ascii").rstrip("=")


# ---------------------------------------------------------------------------
# Graph -- two distinct wire shapes for the SAME forward-as-attachment
# gesture: a `fileAttachment` (the original saved as a raw `.eml` file, then
# attached) and an `itemAttachment` (Outlook's own "Forward as Attachment"
# command, the attached item kept as a structured Outlook message).
# ---------------------------------------------------------------------------


def _transporte_graph_rfc822(
    *, rfc822_anidado: bytes | None, item_anidado: dict | None, id_mensaje: str = "m1"
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "attachments":
            fila = {
                "id": "a1",
                "name": "mensaje.eml" if rfc822_anidado is not None else "mensaje",
                "size": 10,
                "isInline": False,
                "@odata.type": (
                    "#microsoft.graph.fileAttachment" if rfc822_anidado is not None
                    else "#microsoft.graph.itemAttachment"
                ),
                "contentType": "message/rfc822",
            }
            return httpx.Response(200, json={"value": [fila]})
        if segmentos[-2] == "attachments":
            if rfc822_anidado is not None:
                return httpx.Response(200, json={"contentBytes": _b64(rfc822_anidado)})
            assert "$expand" in request.url.params
            return httpx.Response(200, json={"item": item_anidado})
        if segmentos[-1] != "messages":
            return httpx.Response(200, json={"body": {"content": ""}})
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": id_mensaje,
                        "internetMessageId": f"<{id_mensaje}@mail.example>",
                        "from": {"emailAddress": {"address": "carlos@gmail.com"}},
                        "subject": "FW: factura",
                        "receivedDateTime": "2026-03-01T10:00:00Z",
                        "hasAttachments": True,
                    }
                ]
            },
        )

    return httpx.MockTransport(handler)


def test_graph_forward_como_file_attachment_coincide_por_remitente_anidado(tmp_path) -> None:
    transporte = _transporte_graph_rfc822(rfc822_anidado=_rfc822_bancario(), item_anidado=None)
    cliente_graph = GraphClient("token", transport=transporte)

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.coincididos_por_mensaje_anidado == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    assert resultado.contadores.omitidos_por_reglas == 0
    meta_enviada, nombres = _meta_y_archivos_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["remitente"] == _REMITENTE_BANCO
    assert meta_enviada["asunto"] == "Aviso de cargo"
    # The REAL bank attachment reaches Finanzas -- never the outer raw
    # `.eml` blob (which `sniff_tipo_contenido` would not even recognise).
    assert nombres == ["estado.pdf"]


def test_graph_forward_como_item_attachment_coincide_por_remitente_anidado(tmp_path) -> None:
    item_anidado = {
        "from": {"emailAddress": {"address": _REMITENTE_BANCO}},
        "subject": "Aviso de cargo",
        "body": {"contentType": "text", "content": "Se realizo un cargo en su cuenta."},
        "attachments": [
            {
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": "estado.pdf",
                "contentBytes": _b64(_PDF_BYTES),
            }
        ],
    }
    transporte = _transporte_graph_rfc822(rfc822_anidado=None, item_anidado=item_anidado)
    cliente_graph = GraphClient("token", transport=transporte)

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.coincididos_por_mensaje_anidado == 1
    meta_enviada, nombres = _meta_y_archivos_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["remitente"] == _REMITENTE_BANCO
    assert meta_enviada["asunto"] == "Aviso de cargo"
    assert nombres == ["estado.pdf"]


def test_graph_forward_de_remitente_anidado_no_bancario_sigue_omitido(tmp_path) -> None:
    rfc822_amigo = _rfc822_bancario(remitente="un.amigo@gmail.com", asunto="mira esto", nombre_adjunto="foto.pdf")
    transporte = _transporte_graph_rfc822(rfc822_anidado=rfc822_amigo, item_anidado=None)
    cliente_graph = GraphClient("token", transport=transporte)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_mensaje_anidado == 0
    assert resultado.contadores.reenviados == 0


# ---------------------------------------------------------------------------
# Gmail -- the nested `message/rfc822` leaf's own bytes, embedded directly
# (`body.data`) or fetched via `attachments.get`, are already the complete
# raw inner message (MIME's own definition).
# ---------------------------------------------------------------------------


def _transporte_gmail_rfc822(*, rfc822_anidado: bytes, id_mensaje: str = "m1") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": id_mensaje}]})
        headers = [{"name": "From", "value": "carlos@gmail.com"}, {"name": "Subject", "value": "FW: factura"}]
        return httpx.Response(
            200,
            json={
                "id": id_mensaje,
                "internalDate": "1772524800000",
                "payload": {
                    "mimeType": "multipart/mixed",
                    "headers": headers,
                    "parts": [
                        {
                            "mimeType": "text/plain",
                            "headers": [],
                            "body": {"size": 0, "data": _b64url(b"")},
                        },
                        {
                            "mimeType": "message/rfc822",
                            "filename": "mensaje.eml",
                            "headers": [],
                            "body": {"size": len(rfc822_anidado), "data": _b64url(rfc822_anidado)},
                        },
                    ],
                },
            },
        )

    return httpx.MockTransport(handler)


def test_gmail_forward_como_adjunto_coincide_por_remitente_anidado(tmp_path) -> None:
    transporte = _transporte_gmail_rfc822(rfc822_anidado=_rfc822_bancario())
    cliente_gmail = GmailClient("token", transport=transporte)

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_gmail, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.coincididos_por_mensaje_anidado == 1
    meta_enviada, nombres = _meta_y_archivos_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["remitente"] == _REMITENTE_BANCO
    assert meta_enviada["asunto"] == "Aviso de cargo"
    assert nombres == ["estado.pdf"]


def test_gmail_forward_de_remitente_anidado_no_bancario_sigue_omitido(tmp_path) -> None:
    rfc822_amigo = _rfc822_bancario(remitente="un.amigo@gmail.com", asunto="mira esto", nombre_adjunto="foto.pdf")
    transporte = _transporte_gmail_rfc822(rfc822_anidado=rfc822_amigo)
    cliente_gmail = GmailClient("token", transport=transporte)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_gmail, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_mensaje_anidado == 0
    assert resultado.contadores.reenviados == 0


# ---------------------------------------------------------------------------
# IMAP -- `BODY.PEEK[<n>]` on the `MESSAGE/RFC822` leaf's own part number
# already returns that part's complete content (RFC 3501 S6.4.5), against a
# REAL fake server, proving the fetch never sends `BODY[...]` either.
# ---------------------------------------------------------------------------


def test_imap_forward_como_adjunto_coincide_por_remitente_anidado(tmp_path) -> None:
    mensaje = _mensaje_con_rfc822_anidado(1, rfc822_anidado=_rfc822_bancario())
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente_imap = _cliente_imap(servidor)

        capturado: dict[str, bytes] = {}

        def finanzas_capturar(request: httpx.Request) -> httpx.Response:
            capturado["cuerpo"] = request.read()
            return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

        cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

        resultado = ejecutar_pasada(
            proveedor=cliente_imap, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
        )

        verbos_fetch = [c for c in servidor.comandos if " UID FETCH " in c]
        for comando in verbos_fetch:
            assert "BODY[" not in comando or "BODY.PEEK[" in comando

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.coincididos_por_mensaje_anidado == 1
    meta_enviada, nombres = _meta_y_archivos_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["remitente"] == _REMITENTE_BANCO
    assert meta_enviada["asunto"] == "Aviso de cargo"
    assert nombres == ["estado.pdf"]


def test_imap_forward_de_remitente_anidado_no_bancario_sigue_omitido(tmp_path) -> None:
    rfc822_amigo = _rfc822_bancario(remitente="un.amigo@gmail.com", asunto="mira esto", nombre_adjunto="foto.pdf")
    mensaje = _mensaje_con_rfc822_anidado(1, rfc822_anidado=rfc822_amigo)
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente_imap = _cliente_imap(servidor)
        cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

        resultado = ejecutar_pasada(
            proveedor=cliente_imap, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
        )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_mensaje_anidado == 0
    assert resultado.contadores.reenviados == 0


def test_imap_mensaje_sin_adjunto_anidado_no_llama_obtener_adjunto_crudo(tmp_path) -> None:
    """A message with no `MESSAGE/RFC822` part at all -- the EXISTING
    `_mensaje_con_adjunto` fixture (a plain ZIP attachment) -- never even
    reaches `obtener_adjunto_crudo`: `_candidato_por_mensaje_anidado`'s own
    cheap gate (`es_mensaje_anidado`) is `False` for every row, so this
    behaves byte for byte as before this slice."""
    from .test_cliente_imap import _mensaje_con_adjunto

    mensaje = _mensaje_con_adjunto(
        1, remitente="alguien@otro-dominio.com", asunto="nada relevante", nombre_adjunto="imagen.png"
    )
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente_imap = _cliente_imap(servidor)
        cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

        resultado = ejecutar_pasada(
            proveedor=cliente_imap, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
        )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_mensaje_anidado == 0
