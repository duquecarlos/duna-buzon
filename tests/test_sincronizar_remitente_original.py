"""BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1 -- an ordinary source's own
`ejecutar_pasada` now also matches a rule on a forwarded message's ORIGINAL
(bank) sender, recovered from its body via `reenvio.extraer_origen` (reused
unchanged), gated by `reenvio.asunto_parece_reenviado` so a message that is
plainly not a forward never pays for the extra body fetch at all. One
section per provider (Graph, Gmail, IMAP) -- the four fixtures `touches`
asked for: a forwarded bank email matched by the bank rule; a non-forward
unchanged (no extra fetch at all); a forward of a non-bank email still
skipped; a malformed forward skipped and counted, never a crash.

BUZON-ZOHO-REMITENTE-ORIGINAL-1 -- the Zoho section below proves what was
only ever a documented gap in test coverage, never a code gap:
`ZohoMailClient` already satisfies `proveedor.Proveedor` structurally (`GET
.../content` is its own `obtener_mensaje_completo`), so `sincronizar.
_candidato_por_remitente_original` -- the SAME generic function, never a
second parser -- already runs for a Zoho source exactly as it does for
Graph/Gmail/IMAP; this was simply never exercised against a real
`ZohoMailClient` before this slice (`BUZON-REMITENTE-ORIGINAL-FUENTES-
ORDINARIAS-1`'s own ledger entry, "Open follow-ups" #2). The one tier that
genuinely does NOT apply to Zoho is the nested `message/rfc822` "forward as
attachment" shape (`_candidato_por_mensaje_anidado`): `ZohoMailClient` has no
`obtener_adjunto_crudo` method at all (Zoho's own `attachmentinfo` rows carry
no content-type field to even recognise the shape from), so that tier's own
`getattr(proveedor, "obtener_adjunto_crudo", None)` is `None` for Zoho and it
declines immediately, every time -- never attempted, never a crash; the
quoted-body-block tier below is the one Zoho actually gets.
"""

from __future__ import annotations

import base64
import datetime
import json
import re

import httpx

from duna_buzon.config import Config
from duna_buzon.finanzas import FinanzasClient
from duna_buzon.gmail import GmailClient
from duna_buzon.graph import GraphClient
from duna_buzon.reglas import Reglas
from duna_buzon.sincronizar import ejecutar_pasada
from duna_buzon.zoho import ZohoMailClient

from .conftest import CLAVE_VALIDA_BASE64
from .test_cliente_imap import _cliente as _cliente_imap
from .test_cliente_imap import _mensaje_simple, _ServidorImapFalso

_CURSOR_INICIAL = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)

# The same quoted-block shape `reenvio.py`'s own tests already use
# (`_correo_reenviado_con_bloque_citado`), as HTML -- a manually-forwarded
# message's own real shape for a provider whose body always comes back as
# HTML (Graph): the angle brackets around the address are HTML-escaped,
# exactly as a real mail client would send them, and `<br>` stands in for
# the real line breaks `html_a_texto_con_saltos` turns back into `\n`.
_BLOQUE_CITADO_HTML = (
    "Fijate esto<br>---------- Forwarded message ---------<br>"
    "From: Banco Ejemplo &lt;{remitente_original}&gt;<br>"
    "Date: Tue, 1 Dec 2026 10:00:00 +0000<br>"
    "Subject: {asunto_original}<br>"
    "To: carlos@gmail.com<br><br>"
    "Se realizo un cargo."
)

# The identical block, as plain text -- IMAP's/Gmail's own text/plain leaf,
# no HTML involved at all.
_BLOQUE_CITADO_TEXTO = (
    "Fijate esto\n---------- Forwarded message ---------\n"
    "From: Banco Ejemplo <{remitente_original}>\n"
    "Date: Tue, 1 Dec 2026 10:00:00 +0000\n"
    "Subject: {asunto_original}\n"
    "To: carlos@gmail.com\n\n"
    "Se realizo un cargo."
)

_REMITENTE_BANCO = "alertas@banco-ejemplo.com"
_REMITENTE_OTRO_BANCO = "notificaciones@otro-banco.com"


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


def _meta_json_desde_multipart(cuerpo: bytes) -> dict:
    coincidencia = re.search(r'name="meta"\r\n\r\n(.*?)\r\n--', cuerpo.decode("utf-8"), re.DOTALL)
    assert coincidencia is not None, "no 'meta' part found in the multipart body"
    return json.loads(coincidencia.group(1))


# ---------------------------------------------------------------------------
# Graph -- body always comes back as HTML; the quoted block uses `<br>`.
# ---------------------------------------------------------------------------


def _transporte_graph_reenvio(
    *, remitente_exterior: str, asunto_exterior: str, cuerpo_html: str, id_mensaje: str = "m1"
) -> httpx.MockTransport:
    llamadas_de_cuerpo: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "attachments" or segmentos[-2] == "attachments":
            return httpx.Response(200, json={"value": []})
        if segmentos[-1] != "messages":
            llamadas_de_cuerpo.append(str(request.url))
            return httpx.Response(200, json={"body": {"content": cuerpo_html}})
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": id_mensaje,
                        "internetMessageId": f"<{id_mensaje}@mail.example>",
                        "from": {"emailAddress": {"address": remitente_exterior}},
                        "subject": asunto_exterior,
                        "receivedDateTime": "2026-03-01T10:00:00Z",
                        "hasAttachments": False,
                    }
                ]
            },
        )

    transporte = httpx.MockTransport(handler)
    transporte.llamadas_de_cuerpo = llamadas_de_cuerpo  # type: ignore[attr-defined]
    return transporte


def test_graph_reenvio_manual_coincide_por_remitente_original(tmp_path) -> None:
    cuerpo = _BLOQUE_CITADO_HTML.format(remitente_original=_REMITENTE_BANCO, asunto_original="Aviso de cargo")
    transporte = _transporte_graph_reenvio(
        remitente_exterior="carlos@gmail.com", asunto_exterior="Fwd: Aviso de cargo", cuerpo_html=cuerpo
    )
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
    assert resultado.contadores.coincididos_por_remitente_original == 1
    assert resultado.contadores.omitidos_por_reglas == 0
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["remitente"] == _REMITENTE_BANCO
    assert meta_enviada["asunto"] == "Aviso de cargo"


def test_graph_mensaje_no_reenviado_se_omite_sin_leer_el_cuerpo(tmp_path) -> None:
    """A message whose subject carries no forward prefix at all behaves
    byte for byte as before this slice: no body fetch, same
    `omitidos_por_reglas` outcome -- the existing
    `test_mensaje_sin_coincidencia_se_omite_sin_leer_cuerpo_ni_adjuntos`
    (test_sincronizar.py) already pins this; this is the same guarantee
    phrased for this slice's own fixtures."""
    transporte = _transporte_graph_reenvio(
        remitente_exterior="alguien@otro-dominio.com", asunto_exterior="nada relevante", cuerpo_html="<p>nunca leido</p>"
    )
    cliente_graph = GraphClient("token", transport=transporte)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    assert resultado.contadores.reenviados == 0
    assert not transporte.llamadas_de_cuerpo  # type: ignore[attr-defined]


def test_graph_reenvio_de_remitente_no_bancario_sigue_omitido(tmp_path) -> None:
    """The subject looks forwarded (so the body IS fetched, once), but the
    ORIGINAL sender inside it is not one any rule names either -- still a
    plain `omitidos_por_reglas` skip, never posted."""
    cuerpo = _BLOQUE_CITADO_HTML.format(remitente_original="un.amigo@gmail.com", asunto_original="mira esto")
    transporte = _transporte_graph_reenvio(
        remitente_exterior="carlos@gmail.com", asunto_exterior="Fwd: mira esto", cuerpo_html=cuerpo
    )
    cliente_graph = GraphClient("token", transport=transporte)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    assert resultado.contadores.reenviados == 0
    assert transporte.llamadas_de_cuerpo  # type: ignore[attr-defined] -- the body WAS fetched once


def test_graph_asunto_reenviado_malformado_se_omite_contado_sin_bloquear_la_pasada(tmp_path) -> None:
    """A forward-looking subject that carries an embedded CR/LF (a
    corrupted or injected header value no real client should send, but
    this connector must survive) makes the synthetic message this slice
    builds raise `ValueError` at header-assignment time -- caught by
    `ejecutar_pasada`'s own existing generic `except Exception:`, counted
    exactly like any other message this pass could not turn into a
    postable entry (`omitidos_por_413_422`), cursor still advanced, and
    the OTHER message in the same pass is unaffected."""
    asunto_malformado = "Fwd: evil\r\nX-Injected: true"

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] == "attachments" or segmentos[-2] == "attachments":
            return httpx.Response(200, json={"value": []})
        if segmentos[-1] != "messages":
            return httpx.Response(200, json={"body": {"content": "<p>cuerpo</p>"}})
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "malo",
                        "internetMessageId": "<malo@mail.example>",
                        "from": {"emailAddress": {"address": "carlos@gmail.com"}},
                        "subject": asunto_malformado,
                        "receivedDateTime": "2026-03-01T09:00:00Z",
                        "hasAttachments": False,
                    },
                    {
                        "id": "bueno",
                        "internetMessageId": "<bueno@mail.example>",
                        "from": {"emailAddress": {"address": _REMITENTE_BANCO}},
                        "subject": "factura",
                        "receivedDateTime": "2026-03-01T11:00:00Z",
                        "hasAttachments": False,
                    },
                ]
            },
        )

    cliente_graph = GraphClient("token", transport=httpx.MockTransport(handler))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_graph, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.vistos == 2
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.contadores.reenviados == 1
    assert not resultado.detenida_por_error_transitorio
    assert not resultado.detenida_por_autenticacion
    assert resultado.cursor_final == datetime.datetime(2026, 3, 1, 11, 0, tzinfo=datetime.UTC)


# ---------------------------------------------------------------------------
# Gmail -- `listar_mensajes` already fetches `format=full` for every
# candidate message, so the body-only re-check costs this provider nothing
# extra at all: it reuses the SAME cached payload.
# ---------------------------------------------------------------------------


def _b64url(texto: bytes) -> str:
    return base64.urlsafe_b64encode(texto).decode("ascii").rstrip("=")


def _transporte_gmail_reenvio(
    *, remitente_exterior: str, asunto_exterior: str, cuerpo_texto: str, id_mensaje: str = "m1"
) -> tuple[httpx.MockTransport, list[str]]:
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(str(request.url))
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": id_mensaje}]})
        headers = [{"name": "From", "value": remitente_exterior}, {"name": "Subject", "value": asunto_exterior}]
        return httpx.Response(
            200,
            json={
                "id": id_mensaje,
                "internalDate": "1772524800000",
                "payload": {
                    "mimeType": "text/plain",
                    "headers": headers,
                    "body": {"size": len(cuerpo_texto), "data": _b64url(cuerpo_texto.encode("utf-8"))},
                },
            },
        )

    return httpx.MockTransport(handler), llamadas


def test_gmail_reenvio_manual_coincide_por_remitente_original(tmp_path) -> None:
    cuerpo = _BLOQUE_CITADO_TEXTO.format(remitente_original=_REMITENTE_BANCO, asunto_original="Aviso de cargo")
    transporte, _llamadas = _transporte_gmail_reenvio(
        remitente_exterior="carlos@gmail.com", asunto_exterior="Fwd: Aviso de cargo", cuerpo_texto=cuerpo
    )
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
    assert resultado.contadores.coincididos_por_remitente_original == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["remitente"] == _REMITENTE_BANCO
    assert meta_enviada["asunto"] == "Aviso de cargo"


def test_gmail_mensaje_no_reenviado_se_omite_sin_llamadas_extra(tmp_path) -> None:
    transporte, llamadas = _transporte_gmail_reenvio(
        remitente_exterior="alguien@otro-dominio.com", asunto_exterior="nada relevante", cuerpo_texto="hola"
    )
    cliente_gmail = GmailClient("token", transport=transporte)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_gmail, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    # One list call, one `format=full` fetch -- the SAME two calls Gmail's
    # own listing already makes for every candidate regardless of this
    # slice (`gmail.py`'s own docstring): the forward recheck is a cache
    # hit, zero extra network cost for this provider.
    assert len(llamadas) == 2


def test_gmail_reenvio_de_remitente_no_bancario_sigue_omitido(tmp_path) -> None:
    cuerpo = _BLOQUE_CITADO_TEXTO.format(remitente_original="un.amigo@gmail.com", asunto_original="mira esto")
    transporte, _llamadas = _transporte_gmail_reenvio(
        remitente_exterior="carlos@gmail.com", asunto_exterior="Fwd: mira esto", cuerpo_texto=cuerpo
    )
    cliente_gmail = GmailClient("token", transport=transporte)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_gmail, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    assert resultado.contadores.reenviados == 0


# ---------------------------------------------------------------------------
# IMAP -- a real fake server (`_ServidorImapFalso`), proving the body-only
# re-check still never sends `BODY[...]` (only `BODY.PEEK[...]`) and never
# fetches an attachment for this check.
# ---------------------------------------------------------------------------


def test_imap_reenvio_manual_coincide_por_remitente_original(tmp_path) -> None:
    cuerpo = _BLOQUE_CITADO_TEXTO.format(remitente_original=_REMITENTE_BANCO, asunto_original="Aviso de cargo")
    mensaje = _mensaje_simple(
        1, remitente="carlos@gmail.com", asunto="Fwd: Aviso de cargo", cuerpo=cuerpo.encode("utf-8")
    )
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente_imap = _cliente_imap(servidor)
        cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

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
    assert resultado.contadores.coincididos_por_remitente_original == 1
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["remitente"] == _REMITENTE_BANCO
    assert meta_enviada["asunto"] == "Aviso de cargo"


def test_imap_mensaje_no_reenviado_se_omite_sin_fetch_de_cuerpo_extra(tmp_path) -> None:
    mensaje = _mensaje_simple(1, remitente="alguien@otro-dominio.com", asunto="nada relevante", cuerpo=b"hola")
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente_imap = _cliente_imap(servidor)
        cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

        resultado = ejecutar_pasada(
            proveedor=cliente_imap, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
        )

        comandos_fetch_contenido = [
            c for c in servidor.comandos if " UID FETCH " in c and "BODY.PEEK[1]" in c
        ]

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    # Only the ONE combined FETCH `listar_mensajes` itself always sends
    # (headers + BODYSTRUCTURE) -- never a second, separate content fetch
    # for a message that is plainly not a forward.
    assert not comandos_fetch_contenido


def test_imap_mensaje_reenviado_pero_no_bancario_no_fetch_de_adjuntos(tmp_path) -> None:
    """The subject looks forwarded (so the body IS fetched once, via
    `BODY.PEEK[...]`, never `BODY[...]`), the recovered original sender
    does not match any rule either, and -- point 3 of this slice's own
    spec -- no attachment is ever fetched for this check: a message with
    `tiene_adjuntos` would still be skipped with its attachment CONTENT
    never read, only its name already known from the combined FETCH
    `listar_mensajes` itself sent."""
    cuerpo = _BLOQUE_CITADO_TEXTO.format(remitente_original="un.amigo@gmail.com", asunto_original="mira esto")
    mensaje = _mensaje_simple(1, remitente="carlos@gmail.com", asunto="Fwd: mira esto", cuerpo=cuerpo.encode("utf-8"))
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente_imap = _cliente_imap(servidor)
        cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

        resultado = ejecutar_pasada(
            proveedor=cliente_imap, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
        )

        verbos_fetch = [c for c in servidor.comandos if " UID FETCH " in c]
        for comando in verbos_fetch:
            assert "BODY[" not in comando or "BODY.PEEK[" in comando

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    assert resultado.contadores.reenviados == 0


def test_gmail_asunto_reenviado_malformado_se_omite_contado_sin_bloquear_la_pasada(tmp_path) -> None:
    """A forward-looking subject carrying an embedded CR/LF -- a
    corrupted or injected header value, never one a real IMAP wire could
    deliver intact (BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1's own
    ledger entry names why this scenario is Graph/Gmail-only: both carry
    the subject as a plain JSON string, which preserves raw `\\r\\n`
    byte for byte, unlike an RFC 822 header line) -- makes the synthetic
    message this slice builds raise `ValueError` at header-assignment
    time, caught by `ejecutar_pasada`'s own existing generic `except
    Exception:`, counted exactly like any other message this pass could
    not turn into a postable entry (`omitidos_por_413_422`), cursor still
    advanced, and the OTHER message in the same pass unaffected."""
    asunto_malformado = "Fwd: evil\r\nX-Injected: true"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "malo"}, {"id": "bueno"}]})
        id_mensaje = request.url.path.rsplit("/", 1)[-1]
        if id_mensaje == "malo":
            headers = [{"name": "From", "value": "carlos@gmail.com"}, {"name": "Subject", "value": asunto_malformado}]
            fecha = "1772524800000"
        else:
            headers = [{"name": "From", "value": _REMITENTE_BANCO}, {"name": "Subject", "value": "factura"}]
            fecha = "1772528400000"
        return httpx.Response(
            200,
            json={
                "id": id_mensaje,
                "internalDate": fecha,
                "payload": {
                    "mimeType": "text/plain",
                    "headers": headers,
                    "body": {"size": 5, "data": _b64url(b"hola")},
                },
            },
        )

    cliente_gmail = GmailClient("token", transport=httpx.MockTransport(handler))
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_gmail, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.vistos == 2
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.contadores.reenviados == 1
    assert not resultado.detenida_por_error_transitorio
    assert not resultado.detenida_por_autenticacion


# ---------------------------------------------------------------------------
# Zoho -- REST, not IMAP. Body always comes back as HTML (`zoho.py`'s own
# `MensajeCompleto.es_html` default), same shape as Graph's own section
# above, so the quoted block below reuses `_BLOQUE_CITADO_HTML`.
# ---------------------------------------------------------------------------

_ZOHO_ACCOUNT_ID = "acc-1"


def _zoho_envoltura(data: object, *, codigo: int = 200) -> dict:
    return {"status": {"code": codigo, "description": "success"}, "data": data}


def _epoch_ms(momento: datetime.datetime) -> str:
    return str(int(momento.timestamp() * 1000))


def _transporte_zoho_reenvio(
    *, remitente_exterior: str, asunto_exterior: str, cuerpo_html: str, id_mensaje: str = "m1"
) -> tuple[httpx.MockTransport, list[str]]:
    llamadas_de_cuerpo: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/accounts":
            return httpx.Response(200, json=_zoho_envoltura([{"accountId": _ZOHO_ACCOUNT_ID}]))
        if path.endswith("/messages/view"):
            return httpx.Response(
                200,
                json=_zoho_envoltura(
                    [
                        {
                            "messageId": id_mensaje,
                            "folderId": "f1",
                            "receivedTime": _epoch_ms(datetime.datetime(2026, 3, 1, 10, tzinfo=datetime.UTC)),
                            "subject": asunto_exterior,
                            "sender": "Quien sea",
                            "fromAddress": remitente_exterior,
                            "hasAttachment": "0",
                        }
                    ]
                ),
            )
        if path.endswith("/attachmentinfo"):
            return httpx.Response(200, json=_zoho_envoltura([]))
        llamadas_de_cuerpo.append(str(request.url))
        return httpx.Response(200, json=_zoho_envoltura({"content": cuerpo_html}))

    return httpx.MockTransport(handler), llamadas_de_cuerpo


def test_zoho_reenvio_manual_coincide_por_remitente_original(tmp_path) -> None:
    cuerpo = _BLOQUE_CITADO_HTML.format(remitente_original=_REMITENTE_BANCO, asunto_original="Aviso de cargo")
    transporte, _llamadas = _transporte_zoho_reenvio(
        remitente_exterior="carlos@gmail.com", asunto_exterior="Fwd: Aviso de cargo", cuerpo_html=cuerpo
    )
    cliente_zoho = ZohoMailClient("token", servidor_cuentas="https://accounts.zoho.eu", transport=transporte)

    capturado: dict[str, bytes] = {}

    def finanzas_capturar(request: httpx.Request) -> httpx.Response:
        capturado["cuerpo"] = request.read()
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente_finanzas = _cliente_finanzas(tmp_path, finanzas_capturar)

    resultado = ejecutar_pasada(
        proveedor=cliente_zoho, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.coincididos_por_remitente_original == 1
    assert resultado.contadores.omitidos_por_reglas == 0
    meta_enviada = _meta_json_desde_multipart(capturado["cuerpo"])
    assert meta_enviada["remitente"] == _REMITENTE_BANCO
    assert meta_enviada["asunto"] == "Aviso de cargo"


def test_zoho_mensaje_no_reenviado_se_omite_sin_leer_el_cuerpo(tmp_path) -> None:
    """Same guarantee as `test_graph_mensaje_no_reenviado_se_omite_sin_leer_el_cuerpo`:
    a subject with no forward prefix never reaches `/content` at all."""
    transporte, llamadas_de_cuerpo = _transporte_zoho_reenvio(
        remitente_exterior="alguien@otro-dominio.com", asunto_exterior="nada relevante", cuerpo_html="<p>nunca leido</p>"
    )
    cliente_zoho = ZohoMailClient("token", servidor_cuentas="https://accounts.zoho.eu", transport=transporte)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_zoho, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    assert resultado.contadores.reenviados == 0
    assert not llamadas_de_cuerpo


def test_zoho_reenvio_de_remitente_no_bancario_sigue_omitido(tmp_path) -> None:
    """The subject looks forwarded (the body IS fetched, once), but the
    ORIGINAL sender inside it matches no rule either -- the same fallback
    every other reader already gets: a plain `omitidos_por_reglas` skip,
    never posted, never a crash."""
    cuerpo = _BLOQUE_CITADO_HTML.format(remitente_original="un.amigo@gmail.com", asunto_original="mira esto")
    transporte, llamadas_de_cuerpo = _transporte_zoho_reenvio(
        remitente_exterior="carlos@gmail.com", asunto_exterior="Fwd: mira esto", cuerpo_html=cuerpo
    )
    cliente_zoho = ZohoMailClient("token", servidor_cuentas="https://accounts.zoho.eu", transport=transporte)
    cliente_finanzas = _cliente_finanzas(tmp_path, _finanzas_siempre_201)

    resultado = ejecutar_pasada(
        proveedor=cliente_zoho, cliente_finanzas=cliente_finanzas, reglas=_reglas(), cursor_inicial=_CURSOR_INICIAL
    )

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.coincididos_por_remitente_original == 0
    assert resultado.contadores.reenviados == 0
    assert llamadas_de_cuerpo  # the body WAS fetched once
