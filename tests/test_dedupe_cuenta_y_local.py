"""BUZON-DEDUPE-CUENTA-Y-LOCAL-1 -- proves end to end that ONE real mailbox
reachable TWICE at once (a `cuenta-<id>` source pulling it through Microsoft
Graph, and a local source reading the SAME mailbox over IMAP -- the overlap
`CUENTA-UI-FUENTE-BUZON-DETENIDA-ACCION-1`'s "Conectalo tu desde aqui" can
now create) still posts the SAME real message to Finanzas exactly ONCE, with
its attachment filed exactly once, and that the SECOND source's own cursor
still advances past it.

Never a new mechanism: `graph.py`/`cliente_imap.py` already derive
`internet_message_id` from the message's own real RFC822 `Message-ID`
header (`graph.py:349`, `cliente_imap.py:679`), never from the source's own
id or provider name, and `sincronizar.ejecutar_pasada` sends it unchanged as
the wire's `id_externo` (`sincronizar.py:283`, `:295`) -- the ONE field
Finanzas dedupes on (`finanzas.py`'s own module docstring; `cursor.py`'s own
docstring: "Finanzas is idempotent on id_externo"). `cli.comando_sincronizar`
shares a SINGLE `FinanzasClient` (`cli.py:1270`) across every active source
in one pass, so both sources in this test hit the exact same fake backend,
the same way they would hit the exact same real Finanzas.

Each source's own cursor (`fuentes.directorio_fuente`, one `cursor.json`
per source id) is independent, so "the second source's cursor still
advances" is checked on ITS OWN `ResultadoPasada`, never inferred from the
first source's.

BUZON-DEDUPE-SIN-MESSAGE-ID-1 extends this file with the one real gap the
tests above do not cover: a message with NO real RFC822 `Message-ID`
header at all. Before that slice, each provider's own fallback was its
own row id/UID (`graph.py`'s own Graph message id, `cliente_imap.py`'s own
`folder:uidvalidity:uid`), so the SAME physical message posted TWICE
across this overlap. `graph.py`/`gmail.py`/`cliente_imap.py` now set
`MensajeResumen.es_identidad_de_contenido` whenever THEIR OWN row carried
no such header, and `sincronizar.ejecutar_pasada` reads that flag to
replace `id_externo`, for that message only, with `identidad.identidad_de_
contenido`'s hash of the From address, the received date/time, the
Subject and the attachment (name, size) pairs -- a value every provider
reading the SAME physical message derives identically, never from which
source or provider read it."""

from __future__ import annotations

import base64
import datetime

import httpx

from duna_buzon.finanzas import FinanzasClient
from duna_buzon.graph import GraphClient
from duna_buzon.identidad import PREFIJO as _PREFIJO_IDENTIDAD_CONTENIDO
from duna_buzon.reglas import Reglas
from duna_buzon.sincronizar import ejecutar_pasada
from duna_buzon.zoho import ZohoMailClient

from .conftest import CLAVE_VALIDA_BASE64
from .test_cliente_imap import _MensajeFalso, _ParteFalsa, _ServidorImapFalso, _cliente
from .test_sincronizar import MensajeFalso, _config_finanzas, _meta_json_desde_multipart, _transporte_graph

_MESSAGE_ID_REAL = "<overlap-real-msg@mail.example>"
_REMITENTE = "notificaciones@banco-ejemplo.com"
_ASUNTO = "tu factura de marzo"
_NOMBRE_ADJUNTO = "factura.pdf"
_CONTENIDO_ADJUNTO = b"%PDF-1.4 contenido real de la factura"

_CURSOR_INICIAL = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)


def _reglas() -> Reglas:
    return Reglas(
        desde=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        remitentes=(_REMITENTE,),
        palabras=("factura",),
    )


def _mensaje_imap_con_message_id_y_adjunto(uid: int) -> _MensajeFalso:
    """Same shape as `test_cliente_imap._mensaje_con_adjunto`, but with a
    caller-chosen `Message-Id` header -- that helper has no such
    parameter, since nothing before this slice needed to force a specific
    cross-provider value."""
    headers = (
        f"From: {_REMITENTE}\r\nSubject: {_ASUNTO}\r\nMessage-Id: {_MESSAGE_ID_REAL}\r\n\r\n"
    ).encode("utf-8")
    return _MensajeFalso(
        uid=uid,
        internaldate="01-Mar-2026 10:00:00 +0000",
        headers=headers,
        partes=[
            _ParteFalsa("TEXT", "PLAIN", b"ver adjunto", parametros={"CHARSET": "utf-8"}),
            _ParteFalsa(
                "APPLICATION",
                "PDF",
                _CONTENIDO_ADJUNTO,
                parametros={"NAME": _NOMBRE_ADJUNTO},
                disposicion=("ATTACHMENT", {"FILENAME": _NOMBRE_ADJUNTO}),
                codificacion="BASE64",
            ),
        ],
    )


def _cliente_graph_cuenta() -> GraphClient:
    """The SAME real mailbox, reached through Microsoft Graph (the path a
    `cuenta-<id>` source, `origen="cuenta"`, pulls through). `_transporte_
    graph` derives its own `internetMessageId` as `f"<{id}@mail.example>"`
    (`tests/test_sincronizar.py`'s own helper) -- `id="overlap-real-msg"`
    below makes that read back as `_MESSAGE_ID_REAL` exactly, standing in
    for Graph's own real behaviour: `internetMessageId` mirrors the
    message's real RFC822 `Message-ID` header verbatim (`graph.py:349`),
    the SAME header IMAP's `_mensaje_imap_con_message_id_y_adjunto` sets
    directly."""
    mensajes = [
        MensajeFalso(
            id="overlap-real-msg",
            remitente=_REMITENTE,
            asunto=_ASUNTO,
            recibido_en="2026-03-01T10:00:00Z",
            adjuntos=[(_NOMBRE_ADJUNTO, _CONTENIDO_ADJUNTO)],
        )
    ]
    return GraphClient("token-cuenta", transport=_transporte_graph(mensajes))


def _finanzas_dedupe_real(tmp_path) -> tuple[FinanzasClient, list[str], dict[str, str]]:
    """Fakes Finanzas' own documented behaviour: idempotent on `id_externo`
    alone, never on which source posted it (there is no source identity
    anywhere on the wire -- `finanzas.MetaEntrada`'s own fields). The first
    POST for a given `id_externo` gets 201; every later one gets 200 with
    the SAME stored entry id, `adjuntos_omitidos` reflecting that the file
    sent along was already on file."""
    vistos: dict[str, str] = {}
    posteados: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        cuerpo = request.read()
        meta = _meta_json_desde_multipart(cuerpo)
        id_externo = meta["id_externo"]
        posteados.append(id_externo)
        if id_externo in vistos:
            return httpx.Response(
                200, json={"id": vistos[id_externo], "adjuntos_omitidos": 1}
            )
        entrada_id = f"entrada-{len(vistos) + 1}"
        vistos[id_externo] = entrada_id
        return httpx.Response(201, json={"id": entrada_id, "adjuntos_omitidos": 0})

    config = _config_finanzas(tmp_path)
    cliente = FinanzasClient(config, transport=httpx.MockTransport(handler))
    return cliente, posteados, vistos


def test_mismo_correo_via_imap_local_primero_y_luego_graph_cuenta_se_posta_una_vez(tmp_path) -> None:
    cliente_finanzas, posteados, vistos = _finanzas_dedupe_real(tmp_path)

    # Source 1: the LOCAL source, reading the mailbox over IMAP directly
    # (exactly like today's `hotmail-carlos`, or any `imap`/`origen="local"`
    # source).
    with _ServidorImapFalso([_mensaje_imap_con_message_id_y_adjunto(1)]) as servidor:
        cliente_imap = _cliente(servidor)
        resultado_imap = ejecutar_pasada(
            proveedor=cliente_imap,
            cliente_finanzas=cliente_finanzas,
            reglas=_reglas(),
            cursor_inicial=_CURSOR_INICIAL,
        )
        cliente_imap.cerrar()

    assert resultado_imap.contadores.vistos == 1
    assert resultado_imap.contadores.reenviados == 1
    assert resultado_imap.contadores.duplicados == 0
    assert resultado_imap.debe_persistir_cursor
    assert resultado_imap.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)

    # Source 2: the SAME real mailbox, now ALSO reachable as a
    # `cuenta-<id>` source through Microsoft Graph.
    cliente_graph = _cliente_graph_cuenta()
    resultado_graph = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph.cerrar()

    # The real-world fact this slice set out to prove: the SAME message's
    # own RFC822 Message-ID survives both read paths unchanged.
    assert posteados == [_MESSAGE_ID_REAL, _MESSAGE_ID_REAL]
    assert len(vistos) == 1  # Finanzas only ever stored ONE entry for it

    assert resultado_graph.contadores.vistos == 1
    assert resultado_graph.contadores.reenviados == 0
    assert resultado_graph.contadores.duplicados == 1  # posted, but Finanzas answered 200
    # The SECOND source's own cursor still advances past the message it saw,
    # even though it was a duplicate -- never left stuck re-reading it.
    assert resultado_graph.debe_persistir_cursor
    assert resultado_graph.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)


def test_mismo_correo_via_graph_cuenta_primero_y_luego_imap_local_se_posta_una_vez(tmp_path) -> None:
    """The same overlap, in the OTHER order -- the spec's own "in either
    order" requirement. Whichever source's pass runs first gets the real
    201; the other always gets Finanzas' own 200 `duplicated`."""
    cliente_finanzas, posteados, vistos = _finanzas_dedupe_real(tmp_path)

    cliente_graph = _cliente_graph_cuenta()
    resultado_graph = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph.cerrar()

    assert resultado_graph.contadores.reenviados == 1
    assert resultado_graph.contadores.duplicados == 0

    with _ServidorImapFalso([_mensaje_imap_con_message_id_y_adjunto(1)]) as servidor:
        cliente_imap = _cliente(servidor)
        resultado_imap = ejecutar_pasada(
            proveedor=cliente_imap,
            cliente_finanzas=cliente_finanzas,
            reglas=_reglas(),
            cursor_inicial=_CURSOR_INICIAL,
        )
        cliente_imap.cerrar()

    assert posteados == [_MESSAGE_ID_REAL, _MESSAGE_ID_REAL]
    assert len(vistos) == 1

    assert resultado_imap.contadores.reenviados == 0
    assert resultado_imap.contadores.duplicados == 1
    assert resultado_imap.debe_persistir_cursor
    assert resultado_imap.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)


def test_message_id_del_mismo_correo_es_identico_via_graph_e_imap(tmp_path) -> None:
    """Isolates the claim the two tests above both rely on: Graph's own
    `internetMessageId` and IMAP's own raw `Message-Id` header, read for
    the exact SAME real message, produce the exact same `MensajeResumen.
    internet_message_id` string -- the shared dedupe key, never derived
    from which source or provider read it."""
    cliente_graph = _cliente_graph_cuenta()
    (mensaje_graph,) = list(cliente_graph.listar_mensajes(_CURSOR_INICIAL))
    cliente_graph.cerrar()

    with _ServidorImapFalso([_mensaje_imap_con_message_id_y_adjunto(1)]) as servidor:
        cliente_imap = _cliente(servidor)
        (mensaje_imap,) = list(cliente_imap.listar_mensajes(_CURSOR_INICIAL))
        cliente_imap.cerrar()

    assert mensaje_imap.internet_message_id == _MESSAGE_ID_REAL
    assert mensaje_graph.internet_message_id == mensaje_imap.internet_message_id


def _transporte_graph_sin_message_id(
    *,
    id_mensaje: str,
    remitente: str,
    asunto: str,
    recibido_en: str,
    adjuntos: list[tuple[str, bytes]],
) -> httpx.MockTransport:
    """Mirrors `test_sincronizar._transporte_graph`, except the list row
    carries NO `internetMessageId` field at all -- the real shape Graph
    returns for a message that arrived with no RFC822 `Message-ID` header,
    exactly the case `graph.py`'s own `es_identidad_de_contenido` flag
    exists to catch. `adjuntos` (name, content) pairs are served the same
    way `test_sincronizar._transporte_graph` already does, so a matched
    message's attachment bytes are fetched and posted exactly like any
    other."""

    def handler(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-2] == "attachments":
            indice = int(segmentos[-1].rsplit("-", 1)[-1])
            _, contenido = adjuntos[indice]
            return httpx.Response(
                200, json={"contentBytes": base64.b64encode(contenido).decode("ascii")}
            )
        if segmentos[-1] == "attachments":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": f"{id_mensaje}-{i}",
                            "name": nombre,
                            "size": len(contenido),
                            "isInline": False,
                            "@odata.type": "#microsoft.graph.fileAttachment",
                        }
                        for i, (nombre, contenido) in enumerate(adjuntos)
                    ]
                },
            )
        if segmentos[-1] != "messages":
            return httpx.Response(200, json={"body": {"content": "<p>factura</p>"}})
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": id_mensaje,
                        "from": {"emailAddress": {"address": remitente}},
                        "subject": asunto,
                        "receivedDateTime": recibido_en,
                        "hasAttachments": bool(adjuntos),
                    }
                ]
            },
        )

    return httpx.MockTransport(handler)


def _mensaje_imap_sin_message_id(
    uid: int, *, adjuntos: list[tuple[str, bytes]] | None = None
) -> _MensajeFalso:
    headers = f"From: {_REMITENTE}\r\nSubject: {_ASUNTO}\r\n\r\n".encode("utf-8")
    partes = [_ParteFalsa("TEXT", "PLAIN", b"ver adjunto", parametros={"CHARSET": "utf-8"})]
    for nombre, contenido in adjuntos or []:
        partes.append(
            _ParteFalsa(
                "APPLICATION",
                "PDF",
                contenido,
                parametros={"NAME": nombre},
                disposicion=("ATTACHMENT", {"FILENAME": nombre}),
                codificacion="BASE64",
            )
        )
    return _MensajeFalso(
        uid=uid, internaldate="01-Mar-2026 10:00:00 +0000", headers=headers, partes=partes
    )


def test_correo_sin_message_id_header_ahora_desduplica_entre_fuentes_por_contenido(
    tmp_path,
) -> None:
    """BUZON-DEDUPE-SIN-MESSAGE-ID-1's own fix: a message with NO real
    RFC822 `Message-ID` header at all used to post TWICE across this
    overlap, since each provider's own fallback was its own row id/UID
    (`graph-id-sin-message-id` here vs. IMAP's own `uidvalidity:uid`). Now
    both sides derive the SAME `identidad.identidad_de_contenido` hash from
    the From address, received date/time and Subject they both see
    identically, so Finanzas' own `id_externo` dedupe catches it exactly
    like the real-`Message-ID` tests above."""
    cliente_finanzas, posteados, vistos = _finanzas_dedupe_real(tmp_path)

    cliente_graph = GraphClient(
        "token-cuenta",
        transport=_transporte_graph_sin_message_id(
            id_mensaje="graph-id-sin-message-id",
            remitente=_REMITENTE,
            asunto=_ASUNTO,
            recibido_en="2026-03-01T10:00:00Z",
            adjuntos=[],
        ),
    )
    resultado_graph = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph.cerrar()
    assert resultado_graph.contadores.reenviados == 1
    assert resultado_graph.contadores.duplicados == 0

    with _ServidorImapFalso([_mensaje_imap_sin_message_id(1)]) as servidor:
        cliente_imap = _cliente(servidor)
        resultado_imap = ejecutar_pasada(
            proveedor=cliente_imap,
            cliente_finanzas=cliente_finanzas,
            reglas=_reglas(),
            cursor_inicial=_CURSOR_INICIAL,
        )
        cliente_imap.cerrar()

    # The fix: the SAME content-derived id_externo on both sides -- posted
    # once, Finanzas stores one entry, the second source gets its own
    # cursor advanced on a duplicate, never stuck re-reading it.
    assert posteados[0] == posteados[1]
    assert posteados[0].startswith(_PREFIJO_IDENTIDAD_CONTENIDO)
    assert len(vistos) == 1
    assert resultado_imap.contadores.reenviados == 0
    assert resultado_imap.contadores.duplicados == 1
    assert resultado_imap.debe_persistir_cursor
    assert resultado_imap.cursor_final == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)


def test_correo_sin_message_id_con_mismo_adjunto_tambien_desduplica(tmp_path) -> None:
    """The same fix, now with a real attachment on both sides -- proves
    the hash's attachment (name, size) ingredient does not itself stand in
    the way of deduping the SAME real message: identical name and bytes on
    both sides still fold to the SAME hash."""
    cliente_finanzas, posteados, vistos = _finanzas_dedupe_real(tmp_path)

    cliente_graph = GraphClient(
        "token-cuenta",
        transport=_transporte_graph_sin_message_id(
            id_mensaje="graph-id-sin-message-id-adj",
            remitente=_REMITENTE,
            asunto=_ASUNTO,
            recibido_en="2026-03-01T10:00:00Z",
            adjuntos=[(_NOMBRE_ADJUNTO, _CONTENIDO_ADJUNTO)],
        ),
    )
    resultado_graph = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph.cerrar()
    assert resultado_graph.contadores.reenviados == 1

    mensaje_imap = _mensaje_imap_sin_message_id(1, adjuntos=[(_NOMBRE_ADJUNTO, _CONTENIDO_ADJUNTO)])
    with _ServidorImapFalso([mensaje_imap]) as servidor:
        cliente_imap = _cliente(servidor)
        resultado_imap = ejecutar_pasada(
            proveedor=cliente_imap,
            cliente_finanzas=cliente_finanzas,
            reglas=_reglas(),
            cursor_inicial=_CURSOR_INICIAL,
        )
        cliente_imap.cerrar()

    assert posteados[0] == posteados[1]
    assert len(vistos) == 1
    assert resultado_imap.contadores.reenviados == 0
    assert resultado_imap.contadores.duplicados == 1


def test_correo_sin_message_id_con_adjunto_distinto_no_desduplica(tmp_path) -> None:
    """The guard against a FALSE dedupe: two genuinely different
    header-less messages that happen to share the same From, received
    date/time and Subject (plausible for a daily digest, or two charges
    the same minute) but carry a DIFFERENT attachment must NOT collapse
    into one -- proving the attachment (name, size) pair is actually part
    of the hash, not decoration."""
    cliente_finanzas, posteados, vistos = _finanzas_dedupe_real(tmp_path)

    cliente_graph = GraphClient(
        "token-cuenta",
        transport=_transporte_graph_sin_message_id(
            id_mensaje="graph-id-sin-message-id-a",
            remitente=_REMITENTE,
            asunto=_ASUNTO,
            recibido_en="2026-03-01T10:00:00Z",
            adjuntos=[(_NOMBRE_ADJUNTO, _CONTENIDO_ADJUNTO)],
        ),
    )
    resultado_graph = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph.cerrar()
    assert resultado_graph.contadores.reenviados == 1

    mensaje_imap = _mensaje_imap_sin_message_id(
        1, adjuntos=[("otra-factura.pdf", b"%PDF-1.4 contenido completamente distinto")]
    )
    with _ServidorImapFalso([mensaje_imap]) as servidor:
        cliente_imap = _cliente(servidor)
        resultado_imap = ejecutar_pasada(
            proveedor=cliente_imap,
            cliente_finanzas=cliente_finanzas,
            reglas=_reglas(),
            cursor_inicial=_CURSOR_INICIAL,
        )
        cliente_imap.cerrar()

    # Two genuinely different messages -- two real posts, never deduped.
    assert posteados[0] != posteados[1]
    assert len(vistos) == 2
    assert resultado_imap.contadores.reenviados == 1
    assert resultado_imap.contadores.duplicados == 0


# ---------------------------------------------------------------------------
# BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1 extends this file with Zoho's own
# version of the same gap: `messages/view` never carries a real RFC822
# `Message-ID` for ANY message (zoho.py's own module docstring), not just a
# rare header-less one, so Zoho's `MensajeResumen.es_identidad_de_contenido`
# is now always `True`. That alone would make Zoho fold onto the SAME
# content hash another reader of the same mailbox (or a forward) already
# derives -- proven below -- but it would ALSO re-send, under a brand-new
# `id_externo`, a message this source had already forwarded under its OLD
# `messageId`-based one before this slice existed. `corte_identidad_
# contenido` (`sincronizar.ejecutar_pasada`'s own new parameter, wired by
# `cli.py` through `cursor.cargar_corte_identidad_zoho`/`guardar_corte_
# identidad_zoho`) is what keeps a message received before that FIXED
# boundary on its old identity forever, proven below too.
# ---------------------------------------------------------------------------


def _fila_zoho(
    *, message_id: str, remitente: str, asunto: str, recibido_en: datetime.datetime
) -> dict:
    return {
        "messageId": message_id,
        "folderId": "f1",
        "receivedTime": str(int(recibido_en.timestamp() * 1000)),
        "subject": asunto,
        "sender": "Alguien",
        "fromAddress": remitente,
        "hasAttachment": "0",
    }


def _transporte_zoho(filas: list[dict]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/accounts":
            return httpx.Response(
                200,
                json={
                    "status": {"code": 200, "description": "success"},
                    "data": [{"accountId": "acc-1"}],
                },
            )
        if request.url.path.endswith("/messages/view"):
            return httpx.Response(
                200, json={"status": {"code": 200, "description": "success"}, "data": filas}
            )
        if request.url.path.endswith("/content"):
            return httpx.Response(
                200,
                json={
                    "status": {"code": 200, "description": "success"},
                    "data": {"content": "<p>factura</p>"},
                },
            )
        raise AssertionError(f"unexpected Zoho path in this test: {request.url.path}")

    return httpx.MockTransport(handler)


def _cliente_zoho(filas: list[dict]) -> ZohoMailClient:
    return ZohoMailClient(
        "token-zoho", servidor_cuentas="https://accounts.zoho.eu", transport=_transporte_zoho(filas)
    )


def test_zoho_y_graph_del_mismo_correo_producen_la_misma_identidad_de_contenido(
    tmp_path,
) -> None:
    """The same physical message, read once through Zoho (no real `Message-
    ID` at all) and once through Graph's own header-less path, folds to ONE
    `id_externo` -- Finanzas' own idempotency catches it exactly like the
    Graph/IMAP case above, now across a THIRD reader."""
    cliente_finanzas, posteados, vistos = _finanzas_dedupe_real(tmp_path)

    recibido_en = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    cliente_zoho = _cliente_zoho(
        [_fila_zoho(message_id="zoho-id-1", remitente=_REMITENTE, asunto=_ASUNTO, recibido_en=recibido_en)]
    )
    resultado_zoho = ejecutar_pasada(
        proveedor=cliente_zoho,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_zoho.cerrar()
    assert resultado_zoho.contadores.reenviados == 1

    cliente_graph = GraphClient(
        "token-cuenta",
        transport=_transporte_graph_sin_message_id(
            id_mensaje="graph-id-sin-message-id-zoho",
            remitente=_REMITENTE,
            asunto=_ASUNTO,
            recibido_en="2026-03-01T10:00:00Z",
            adjuntos=[],
        ),
    )
    resultado_graph = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph.cerrar()

    assert posteados[0] == posteados[1]
    assert posteados[0].startswith(_PREFIJO_IDENTIDAD_CONTENIDO)
    assert len(vistos) == 1
    assert resultado_graph.contadores.reenviados == 0
    assert resultado_graph.contadores.duplicados == 1


def test_mensaje_zoho_ya_enviado_bajo_la_identidad_vieja_no_se_reenvia(tmp_path) -> None:
    """The migration guard's own core claim: a message received BEFORE this
    source's fixed `corte_identidad_contenido` boundary keeps computing
    `id_externo` from Zoho's own `messageId` -- the identity it was ALREADY
    forwarded under, before this slice existed -- on the pass that re-scans
    it under the new code, not just the one that first sent it. Switching
    it to the content hash instead would make Finanzas see a second,
    different `id_externo` for a message it already has on file -- a real
    duplicate.

    `enviar_entrada` is called directly, with `id_externo="zoho-id-viejo"`,
    to stand in for that FIRST send: the pre-slice code this repository no
    longer has (`es_identidad_de_contenido` was unconditionally `False` for
    Zoho before this slice -- there is nothing left in `zoho.py` to run that
    would still reproduce it)."""
    from duna_buzon.finanzas import MetaEntrada
    from duna_buzon.limites import FUENTE_CORREO

    cliente_finanzas, posteados, vistos = _finanzas_dedupe_real(tmp_path)

    recibido_en = datetime.datetime(2026, 3, 1, 9, 55, tzinfo=datetime.UTC)
    corte = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)  # fixed AFTER this message

    # Stands in for this source's own pre-slice send, under its OLD
    # `messageId`-based `id_externo` -- already on file at Finanzas.
    resultado_historico = cliente_finanzas.enviar_entrada(
        MetaEntrada(
            fuente=FUENTE_CORREO,
            id_externo="zoho-id-viejo",
            remitente=_REMITENTE,
            asunto=_ASUNTO,
            recibido_en=recibido_en,
            cuerpo_texto="factura",
        ),
        [],
    )
    assert resultado_historico.estado == "forwarded"
    assert posteados == ["zoho-id-viejo"]

    # The new code's own first pass for this source, boundary fixed AFTER
    # this message's own recibido_en -- the ordinary 10-minute overlap
    # re-scanning it. Must compute the SAME old id_externo, never the
    # content hash, so Finanzas sees a duplicate, never a second entry.
    fila = _fila_zoho(message_id="zoho-id-viejo", remitente=_REMITENTE, asunto=_ASUNTO, recibido_en=recibido_en)
    cliente_zoho = _cliente_zoho([fila])
    resultado = ejecutar_pasada(
        proveedor=cliente_zoho,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        corte_identidad_contenido=corte,
    )
    cliente_zoho.cerrar()

    assert posteados == ["zoho-id-viejo", "zoho-id-viejo"]
    assert not posteados[1].startswith(_PREFIJO_IDENTIDAD_CONTENIDO)
    assert len(vistos) == 1
    assert resultado.contadores.reenviados == 0
    assert resultado.contadores.duplicados == 1


def test_mensaje_zoho_recibido_tras_el_corte_usa_identidad_de_contenido(tmp_path) -> None:
    """The other side of the same boundary: a message received AT OR AFTER
    `corte_identidad_contenido` could never have been forwarded under the
    old identity in the first place (the boundary is fixed to this
    source's own `cursor_inicial` the first time this code runs, so
    anything from then on is new), so it safely gets the new content hash
    -- the boundary narrows the OLD-identity exception to exactly the
    messages that need it, rather than freezing Zoho on the old identity
    forever."""
    cliente_finanzas, posteados, _vistos = _finanzas_dedupe_real(tmp_path)

    corte = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    recibido_en = corte + datetime.timedelta(minutes=5)
    fila = _fila_zoho(message_id="zoho-id-nuevo", remitente=_REMITENTE, asunto=_ASUNTO, recibido_en=recibido_en)

    cliente_zoho = _cliente_zoho([fila])
    resultado = ejecutar_pasada(
        proveedor=cliente_zoho,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
        corte_identidad_contenido=corte,
    )
    cliente_zoho.cerrar()

    assert resultado.contadores.reenviados == 1
    assert posteados[0].startswith(_PREFIJO_IDENTIDAD_CONTENIDO)
    assert posteados[0] != "zoho-id-nuevo"
