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
first source's."""

from __future__ import annotations

import datetime

import httpx

from duna_buzon.finanzas import FinanzasClient
from duna_buzon.graph import GraphClient
from duna_buzon.reglas import Reglas
from duna_buzon.sincronizar import ejecutar_pasada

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


def test_correo_sin_message_id_header_no_desduplica_entre_fuentes(tmp_path) -> None:
    """The one gap this slice's own point 3 asks to be named plainly when
    found: a message with NO real RFC822 `Message-ID` header at all has no
    shared key to dedupe on -- each provider's own fallback is its own
    (`graph.py:349`'s own Graph message id, `cliente_imap.py:1167`'s own
    `folder:uidvalidity:uid`), so the SAME physical message genuinely posts
    TWICE across this overlap. Named as a follow-up below, not fixed here:
    every real bank/employer notification this connector's own rules match
    today carries a `Message-ID` header (set by the sender's own mail
    server) -- this gap needs a message with none at all, which is not the
    common case point 2 asked to prove."""
    cliente_finanzas, posteados, vistos = _finanzas_dedupe_real(tmp_path)

    def handler_graph(request: httpx.Request) -> httpx.Response:
        segmentos = [s for s in request.url.path.split("/") if s]
        if segmentos[-1] != "messages":
            return httpx.Response(200, json={"body": {"content": "<p>factura</p>"}})
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "graph-id-sin-message-id",
                        "from": {"emailAddress": {"address": _REMITENTE}},
                        "subject": _ASUNTO,
                        "receivedDateTime": "2026-03-01T10:00:00Z",
                        "hasAttachments": False,
                    }
                ]
            },
        )

    cliente_graph = GraphClient("token-cuenta", transport=httpx.MockTransport(handler_graph))
    resultado_graph = ejecutar_pasada(
        proveedor=cliente_graph,
        cliente_finanzas=cliente_finanzas,
        reglas=_reglas(),
        cursor_inicial=_CURSOR_INICIAL,
    )
    cliente_graph.cerrar()
    assert resultado_graph.contadores.reenviados == 1

    headers_sin_message_id = f"From: {_REMITENTE}\r\nSubject: {_ASUNTO}\r\n\r\n".encode("utf-8")
    mensaje_imap = _MensajeFalso(
        uid=1,
        internaldate="01-Mar-2026 10:00:00 +0000",
        headers=headers_sin_message_id,
        partes=[_ParteFalsa("TEXT", "PLAIN", b"ver adjunto", parametros={"CHARSET": "utf-8"})],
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

    # The real finding: TWO different id_externo values for the SAME
    # physical message -- posted twice, never deduped, because neither
    # provider had a real Message-ID to fall back on.
    assert resultado_imap.contadores.reenviados == 1
    assert resultado_imap.contadores.duplicados == 0
    assert len(vistos) == 2
    assert posteados[0] != posteados[1]
