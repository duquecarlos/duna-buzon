"""The Microsoft Graph client. NEVER CHANGE THE MAILBOX: this module's ONLY
HTTP calls are `self._cliente.get(...)` -- no `post`, `patch`, or `delete`
exists anywhere in this class, so there is no method here that COULD move,
flag, mark-read or send anything. `tests/test_graph_get_only.py` proves it
from the outside, with a transport that fails the test on any non-GET
request.

`/me/messages` (never `/me/mailFolders/inbox/messages`) reaches every
folder in the mailbox, since Carlos's own inbox rules move messages out of
the Inbox before this connector ever sees them -- UNLESS this source's own
`carpetas` setting narrows it (see below).

BUZON-GRAPH-TIMEOUT-1: every call carries `temporizadores.TIMEOUT_HTTPX`
(never httpx's own 5-second default), and `_get` retries the TRANSIENT
class only -- a transport failure (timeout, connection reset, ...) or one
of `_CODIGOS_REINTENTABLES` -- at most twice, with backoff
`_ESPERAS_BASE_SEGUNDOS` (1s, then 4s), capped at `_ESPERA_MAXIMA_SEGUNDOS`
and overridden by the response's own `Retry-After` when one is present.
Every other status (401, every other 4xx) still fails on the first
attempt, exactly as before this slice. A pass that exhausts both retries
stops exactly like today: cursor unchanged, stop reason recorded, service
exits non-zero -- `_get` still only ever raises `GraphAutenticacionError`/
`GraphErrorTransitorio`, never anything new.

BUZON-GRAPH-502-1: `_CODIGOS_REINTENTABLES` now also carries 500, 502 and
504 -- the production stop this slice fixes (`parada=graph listar
http=502`) showed that a consumer Outlook.com mailbox answers `/me/
messages` with the whole Graph 5xx "transient" class, not only 503, once
the query is expensive enough (every folder, `$top=50`). Treated exactly
like 503: same retry budget, same backoff, same `Retry-After` honouring.

When the LIST call keeps failing with one of those codes even after its
retry budget is spent, `_listar_pagina` degrades the PAGE SIZE before
giving up: one single further attempt (no backoff sleep -- this is an
escalation, not the same transient retry) at `$top=10`, then one more at
`$top=1`, each only tried if the page's current size is still larger than
it. `top_lista_usado` carries whichever `$top` was last in use -- the one
that finally got a page through, or, if every size still failed, the
smallest one tried -- for `cli.py` to put in `estado.json` next to the
stop reason. The cursor and dedup semantics never change: a degraded page
still asks for the exact same `$filter`/`$orderby`, just fewer rows per
response, so the same messages come back in the same order, only spread
over more pages.

`carpetas` (mirroring `cliente_imap.py`'s own IMAP-only setting, extended
here to this provider -- BUZON-GRAPH-502-1), when given, narrows this
provider to reading ONLY those folders, one at a time in the order
configured, via `/me/mailFolders/{carpeta}/messages` instead of `/me/
messages` -- `carpeta` is whatever Graph itself accepts there: a
well-known folder name (`inbox`, `archive`, ...) or a folder id. Each
folder's own listing keeps every bit of today's shape (same `$filter`/
`$orderby`/`$select`/`$top`, same pagination, same retry/degrade
handling) -- this only changes WHERE the request points. `None` (the
default, and every source before this slice) means today's behaviour
exactly: `/me/messages`, reaching every folder in one call, byte for byte
the same request this client has always sent.

BUZON-CARPETAS-MICROSOFT-CLI-1: `listar_carpetas` is a separate, read-only
operator helper (`cli.py`'s `carpetas-graph <id>`) -- every top-level mail
folder's display name, id, and well-known name where one applies -- so an
operator can pick the right `carpetas` entry above without guessing. Never
called from `listar_mensajes`'s own sync path.

BUZON-GMAIL-MENSAJE-AISLADO-1 censused this client for the same per-message
isolation gap IMAP (BUZON-IMAP-MENSAJE-AISLADO-1) and Gmail
(BUZON-GMAIL-MENSAJE-AISLADO-1) both had. This client's own listing
(`_listar_mensajes_de`) makes NO separate network call per message at all
-- every summary field comes straight off the SAME page's own JSON body
(`_mensaje_resumen_desde_json`), unlike IMAP's `_fetch_uno` or Gmail's
`_mensaje_completo_crudo`, each a dedicated per-message call this client
has no equivalent of. So there is no "one message's own TRANSIENT fetch
fails while its neighbours succeed" gap here to isolate: a LIST page
either parses as a whole or it does not, and that already stops the pass
today, unchanged -- isolating within a single successfully-parsed page
would mean catching a failure that cannot occur.

What this census DID find: `_mensaje_resumen_desde_json` reads several
required fields (`fila["id"]`, `fila["receivedDateTime"]`) straight off
one row with no fallback, so a single malformed row -- the SAME shape of
content-level gap IMAP's BODYSTRUCTURE/INTERNALDATE parse already had --
would raise straight out of this generator, uncaught, and (since this
provider has no per-item resume cursor any more than Gmail does) repeat
identically on every future pass while every OTHER row in the same page,
and every later page, is lost with it. THAT part of the same gap is
isolated exactly like IMAP's and Gmail's own content-level cases: caught,
skipped and counted (`omitidos_por_error_proveedor`), never a connection-
or page-level failure, which still propagates and stops the whole pass.

BUZON-SILENCIO-INFO-GMAIL-GRAPH-1: `medir_marca_buzon` is a SEPARATE,
dedicated per-pass call -- never issued from `listar_mensajes` itself, so
that generator's own exact request shape (several tests pin it byte for
byte) is untouched. `cli.py` calls it once per pass, right after
`ejecutar_pasada` returns, purely to feed its own existing
`_proveedor_sin_cambios` comparison (BUZON-SILENCIO-SIN-CORREO-NUEVO-1)
through the SAME `carpetas_uidnext` attribute IMAP's own per-folder
UIDNEXT already populates -- one `$top=1&$orderby=receivedDateTime desc`
GET against the WHOLE mailbox (never scoped by `self._carpetas`: a single
cheap signal, the same one request regardless of how this source is
configured), under one sentinel key since this provider has no per-folder
watermark of its own. Its own failure (any status, a malformed body, a
transport error) never stops the pass: cleared to `{}`, the exact shape
`cli.py` already reads as "could not measure" when every included IMAP
folder's own `EXAMINE` failed -- the alert's louder, honest default,
never a guess that nothing changed -- and counted in `self.marca_buzon_
fallo`, read by `cli.py` the same way every other optional counter
already is, for one count-only log line.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import email.message
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

import httpx

from duna_buzon import temporizadores
from duna_buzon.adjuntos import LIMITE_TAMANO_ARCHIVO_BYTES
from duna_buzon.proveedor_errores import ProveedorAutenticacionError, ProveedorErrorTransitorio
from duna_buzon.reglas import nombre_parece_adjunto_financiero

URL_BASE = "https://graph.microsoft.com/v1.0"
_TIPO_ODATA_ADJUNTO_ARCHIVO = "#microsoft.graph.fileAttachment"

_CAMPOS_RESUMEN = "id,internetMessageId,from,subject,receivedDateTime,hasAttachments"
_TAMANO_PAGINA = "50"
_TOP_INICIAL = 50

# BUZON-CARPETAS-MICROSOFT-CLI-1 -- the well-known folder names `carpetas-
# graph` probes for, one GET per name, since Graph's own `mailFolder`
# resource carries no field naming a folder's well-known name; this is the
# same small set `deploy/host/README.md` already documents as valid
# `carpetas` entries for a `proveedor: "microsoft"` source. A mailbox that
# lacks one (a 404) simply never appears in the probed map -- not an error.
_CARPETAS_BIEN_CONOCIDAS: tuple[str, ...] = (
    "inbox",
    "archive",
    "sentitems",
    "drafts",
    "deleteditems",
    "junkemail",
    "outbox",
)

# BUZON-CARPETAS-CONTEO-NO-LEIDAS-1 -- the one well-known name above whose
# probe also asks for `totalItemCount`, so `carpetas-graph` can tell the
# operator how much mail sits in Junk Email overall. BUZON-CARPETAS-CONTEO-
# NO-LEIDAS-GRAPH-7-DIAS-1 adds the actual Microsoft twin of the IMAP
# report's own Junk/Spam 7-day ARRIVAL count (`listar_carpetas`'s own
# `desde_7_dias`) -- `totalItemCount` alone was a running total, never
# comparable to it.
_CARPETA_JUNK = "junkemail"

# BUZON-GRAPH-502-1 -- the page-size ladder a persistently failing LIST page
# degrades through, smallest last, before giving up: `$top=10`, then
# `$top=1`. Each step is tried only if the page's current size is still
# bigger than it (so a page already at 10 only ever tries 1, never 10
# again).
_TOPES_DEGRADADOS: tuple[int, ...] = (10, 1)

# BUZON-GRAPH-TIMEOUT-1 (429/503), extended by BUZON-GRAPH-502-1 (500/502/
# 504) -- retried, in-pass: a transport failure, or one of these status
# codes, every one of which Graph itself documents or is observed in
# production to mean "back off and try again" (429 throttling, 503
# momentarily unavailable, 500/502/504 the rest of Graph's own transient
# 5xx class, seen in production against a large consumer mailbox). Every
# other status (401, every other 4xx) is never retried -- those are either
# a real auth failure or a defect this connector should stop on
# immediately, not paper over with a retry.
_CODIGOS_REINTENTABLES = frozenset({429, 500, 502, 503, 504})
_REINTENTOS_MAXIMOS = 2
_ESPERAS_BASE_SEGUNDOS: tuple[float, ...] = (1.0, 4.0)
_ESPERA_MAXIMA_SEGUNDOS = 30.0


def _espera_retry_after(respuesta: httpx.Response) -> float | None:
    """The response's own `Retry-After`, in seconds, capped at
    `_ESPERA_MAXIMA_SEGUNDOS` -- `None` when the header is absent or not a
    plain integer (Graph never sends the HTTP-date form on a 429/503, so
    this never needs to parse one)."""
    valor = respuesta.headers.get("Retry-After")
    if valor is None:
        return None
    try:
        segundos = float(valor)
    except ValueError:
        return None
    return min(segundos, _ESPERA_MAXIMA_SEGUNDOS)


class GraphError(Exception):
    """Base for every failure this client raises. Carries only the step
    (`listar`/`adjuntos`/`mensaje`), the HTTP status if any, and -- for a
    transport failure -- the exception's CLASS name, never its message: a
    sincronizar.py caller turns this into the stop reason it logs."""

    def __init__(
        self, paso: str, *, http_status: int | None = None, clase_excepcion: str | None = None
    ) -> None:
        self.paso = paso
        self.http_status = http_status
        self.clase_excepcion = clase_excepcion
        super().__init__(self.motivo)

    @property
    def motivo(self) -> str:
        if self.http_status is not None:
            return f"graph {self.paso} http={self.http_status}"
        return f"graph {self.paso} error={self.clase_excepcion}"


class GraphAutenticacionError(GraphError, ProveedorAutenticacionError):
    """Graph answered 401 -- the access token is no longer good."""


class GraphErrorTransitorio(GraphError, ProveedorErrorTransitorio):
    """Any other failed Graph call: a non-200/401 status, or a connection
    failure. Treated as transient -- the pass stops, the cursor does not
    advance past it, the next timer run tries again."""


class GraphMensajeAusenteError(GraphError):
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AB -- Graph answered 404 to a
    call keyed by a SPECIFIC message or attachment id (`paso` one of
    `"mensaje"`/`"adjuntos"`/`"adjunto"`, never the mailbox-wide `"listar"`/
    `"carpetas"`/`"marca_buzon"`): the message `listar_mensajes` already
    listed is simply GONE by now -- moved, archived or deleted by the
    account's own owner, between that listing and whichever later call
    `sincronizar.ejecutar_pasada` makes to actually fetch its content or
    attachments. Deliberately NOT a `ProveedorErrorTransitorio`, unlike
    `GraphErrorTransitorio`: before this slice, this exact 404 raised THAT
    type instead, which `ejecutar_pasada`'s own per-message `try`
    explicitly re-raises rather than isolates (it exists for a genuine,
    possibly-recurring protocol problem) -- so one email Carlos happened to
    read, move or delete on his phone while a scheduled pass was reading
    the SAME mailbox stopped the WHOLE pass right there, every later
    message in that run left unprocessed until the next 10-minute timer.
    A vanished message is neither transient (retrying changes nothing) nor
    a reason to stop the source -- it is this ONE message's own content no
    longer there, the same shape `sincronizar.py`'s generic per-message
    `except Exception` already isolates for any other provider-specific
    content problem."""


# Exactly the `paso` values `_exigir_ok` sees for a call keyed by one
# specific message or attachment id -- never `"listar"` (a collection
# query: a 404 there is a real mailbox/folder problem, not "one message is
# gone") and never `"carpetas"`/`"marca_buzon"` either.
_PASOS_MENSAJE_ESPECIFICOS = frozenset({"mensaje", "adjuntos", "adjunto"})


# Raised by `_mensaje_resumen_desde_json` against one row this client
# cannot make sense of -- a required field missing (`KeyError`, a
# `LookupError`), or present but not in the shape expected (`ValueError`
# from `_parsear_fecha`, `AttributeError` if `from`/`emailAddress` is not
# the object this client assumes). Never a connection- or page-level
# failure (those raise `GraphError`, not caught here, so still propagate
# and stop the whole pass exactly as before this slice). `_listar_mensajes_
# de` catches exactly this tuple to skip ONE row rather than let it kill
# every other row in the same page and every later page
# (BUZON-GMAIL-MENSAJE-AISLADO-1's own census of this client).
_ERRORES_DE_FILA_AISLABLES: tuple[type[Exception], ...] = (
    LookupError,
    ValueError,
    AttributeError,
)

# BUZON-SILENCIO-INFO-GMAIL-GRAPH-1 -- the sentinel key `medir_marca_buzon`
# stores its one mailbox-wide marker under: this provider has no per-folder
# watermark of its own (unlike IMAP's real folder names), so there is only
# ever this one entry in `self.carpetas_uidnext`.
_CLAVE_MARCA_BUZON = "_buzon"


@dataclass(frozen=True)
class MensajeResumen:
    id: str
    internet_message_id: str
    remitente: str
    asunto: str | None
    recibido_en: datetime.datetime
    tiene_adjuntos: bool
    # An opaque, provider-defined resume token -- Microsoft never sets one
    # (the datetime cursor `sincronizar.py` already tracks is precise
    # enough for it); the IMAP provider (`cliente_imap.py`) sets
    # `"<uidvalidity>:<uid>"` so a later pass can resume by UID instead of
    # re-scanning a whole day of mail.
    cursor_proveedor: str | None = None
    # BUZON-DEDUPE-SIN-MESSAGE-ID-1 -- `True` only when THIS message carried
    # no real RFC822 `Message-ID` header, so `internet_message_id` above is
    # this provider's own row id/UID (never shared across a different
    # provider reading the same mailbox). `sincronizar.ejecutar_pasada`
    # reads this flag to replace it, for `id_externo` only, with
    # `identidad.identidad_de_contenido`'s content-derived hash instead --
    # the SAME value whichever provider reads this exact message. `False`
    # (the default, and every caller/test before this slice) means
    # `internet_message_id` is already the real header and is used
    # unchanged, exactly as before.
    es_identidad_de_contenido: bool = False


@dataclass(frozen=True)
class AdjuntoMetadata:
    id: str
    nombre: str
    tamano: int
    es_en_linea: bool
    tipo_odata: str
    # BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- whether this attachment
    # IS a nested `message/rfc822` entity: Outlook's/Gmail's own "forward
    # as attachment", which carries the real bank's own From/Subject/
    # attachments one level down, never on this outer message's own
    # fields. `sincronizar._candidato_por_mensaje_anidado` is the only
    # reader -- it is the gate that decides whether `obtener_adjunto_crudo`
    # is ever called for this attachment at all, so a message with no such
    # part pays nothing extra, exactly as before this slice. `False` for
    # every attachment of every provider before this slice, and for every
    # ordinary file/inline attachment after it.
    es_mensaje_anidado: bool = False


@dataclass(frozen=True)
class AdjuntoDescargado:
    nombre: str
    contenido: bytes


@dataclass(frozen=True)
class CarpetaGraph:
    nombre: str
    id: str
    bien_conocida: str | None
    # BUZON-CARPETAS-CONTEO-NO-LEIDAS-1 -- the Junk Email folder's own
    # `totalItemCount`, read off the SAME probe GET `listar_carpetas`
    # already issues for it, never an extra call. `None` for every other
    # row, and for Junk Email itself when this mailbox has none.
    total_junk: int | None = None
    # BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1 -- the Microsoft twin
    # of the IMAP report's own Junk/Spam `ultimos_7_dias`: how many
    # messages this folder actually RECEIVED in the last 7 days, never a
    # running total. `None` for every row but Junk Email, and for Junk
    # Email itself when `listar_carpetas`'s own caller passed no
    # `desde_7_dias` at all (every call before this slice). Mutually
    # exclusive with `ultimos_7_dias_error` below -- never both set.
    ultimos_7_dias: int | None = None
    # The count's own failure (a transient Graph error on the extra GET
    # this costs) -- `total_junk`/`mensajes`/`uidnext` stay good either
    # way, since this is a second, independent call. `None` when the count
    # was not attempted at all, or succeeded.
    ultimos_7_dias_error: str | None = None


@dataclass(frozen=True)
class MensajeCompleto:
    cuerpo_html: str
    adjuntos: tuple[AdjuntoDescargado, ...]
    # Non-inline attachments that are not `fileAttachment` (an
    # `itemAttachment` or `referenceAttachment`) -- `contentBytes` only
    # exists on `fileAttachment`, so these are never fetched, only counted.
    adjuntos_descartados: int = 0
    # An INLINE attachment fetched anyway because its own name looks
    # PDF/XML/ZIP-shaped (`reglas.nombre_parece_adjunto_financiero`) --
    # see this module's own `obtener_mensaje_completo` and
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G.
    adjuntos_en_linea_incluidos: int = 0
    # BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1 -- whether `cuerpo_html`
    # is actually HTML (the default, and every provider/caller before this
    # slice, which always treated it as such) or already plain text (a
    # genuine `text/plain` leaf IMAP/Gmail chose, carried verbatim, never
    # itself converted). `sincronizar._candidato_por_remitente_original`
    # reads it the same way `sincronizar.ejecutar_pasada`'s own MAIN path
    # does too, as of BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-S: real HTML
    # goes through `texto.html_a_texto`/`html_a_texto_con_saltos`'s
    # tag-aware conversion, already-plain text is used as is (truncated to
    # the wire's own cap) -- running a genuinely plain body through an
    # HTML parser would read a bank's own `<address@banco.com>` as a
    # bogus tag and silently drop it. Before that slice, the MAIN path
    # (what is actually posted to Finanzas as `cuerpo_texto`) never read
    # this field at all and ran every plain-text body through the HTML
    # parser regardless -- the same bogus-tag gap this docstring already
    # named for the quoted-block reader above, left open there too.
    es_html: bool = True
    # BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- how many attachments this
    # provider skipped WITHOUT fetching their own bytes, because their own
    # metadata already reported a size over `adjuntos.
    # LIMITE_TAMANO_ARCHIVO_BYTES` -- the same cap `adjuntos.empacar` would
    # have applied anyway, just paid for in bandwidth and memory first. A
    # SEPARATE count from `adjuntos_descartados` above (that one is never
    # about size), and from `sincronizar`'s own `adjuntos_descartados_por_
    # tamano` (that one folds this field together with `adjuntos.
    # ResultadoEmpaque.descartados_por_tamano` -- the same reason, caught
    # at two different points).
    adjuntos_descartados_por_tamano: int = 0


def _top_de(url: str, parametros: dict[str, str] | None) -> int:
    """The `$top` a page's own request is currently using -- read from the
    `parametros` dict for a fresh request, or parsed off `url`'s own query
    string for a `@odata.nextLink` continuation (which already bakes its
    `$top` into the URL). `_TOP_INICIAL` only as a last-resort fallback,
    which a request this client built itself never actually needs."""
    if parametros is not None and "$top" in parametros:
        return int(parametros["$top"])
    valor = httpx.URL(url).params.get("$top")
    return int(valor) if valor is not None else _TOP_INICIAL


def _con_top(
    url: str, parametros: dict[str, str] | None, top_nuevo: int
) -> tuple[str, dict[str, str] | None]:
    """The same request, with `$top` replaced by `top_nuevo` -- every other
    part of the query (`$filter`, `$orderby`, `$select`, or a nextLink's own
    skip token) untouched."""
    if parametros is not None:
        nuevos = dict(parametros)
        nuevos["$top"] = str(top_nuevo)
        return url, nuevos
    return str(httpx.URL(url).copy_set_param("$top", str(top_nuevo))), None


def _formato_fecha_filtro(momento: datetime.datetime) -> str:
    momento_utc = (
        momento.astimezone(datetime.UTC) if momento.tzinfo else momento.replace(tzinfo=datetime.UTC)
    )
    return momento_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parsear_fecha(valor: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(valor.replace("Z", "+00:00"))


def _mensaje_resumen_desde_json(fila: dict) -> MensajeResumen:
    remitente_obj = (fila.get("from") or {}).get("emailAddress") or {}
    message_id_real = fila.get("internetMessageId")
    return MensajeResumen(
        id=fila["id"],
        internet_message_id=message_id_real or fila["id"],
        remitente=remitente_obj.get("address") or "",
        asunto=fila.get("subject"),
        recibido_en=_parsear_fecha(fila["receivedDateTime"]),
        tiene_adjuntos=bool(fila.get("hasAttachments")),
        es_identidad_de_contenido=not message_id_real,
    )


def _mensaje_item_a_rfc822(item: dict) -> bytes | None:
    """BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- one `itemAttachment`'s
    own expanded `item` (a Graph message resource, read via `$expand=
    microsoft.graph.itemAttachment/item($expand=attachments)`) turned into
    a SYNTHETIC raw RFC822 message, so `reenvio.extraer_origen` -- the
    SAME stdlib parser every other reader's own nested-message path already
    uses -- can read it uniformly, rather than a second, Graph-only parser
    for structured JSON. `None` when `item` carries no usable `from`
    address at all (nothing this caller could match a rule against
    anyway)."""
    remitente = ((item.get("from") or {}).get("emailAddress") or {}).get("address") or ""
    if not remitente:
        return None
    sintetico = email.message.EmailMessage()
    sintetico["From"] = remitente
    asunto = item.get("subject")
    if asunto is not None:
        sintetico["Subject"] = asunto
    cuerpo_body = item.get("body") or {}
    subtipo = "plain" if cuerpo_body.get("contentType") == "text" else "html"
    sintetico.set_content(cuerpo_body.get("content") or "", subtype=subtipo)
    for adjunto in item.get("attachments") or []:
        if adjunto.get("@odata.type") != _TIPO_ODATA_ADJUNTO_ARCHIVO:
            continue
        contenido_b64 = adjunto.get("contentBytes")
        if not contenido_b64:
            continue
        try:
            datos = base64.b64decode(contenido_b64)
        except (binascii.Error, ValueError):
            continue
        sintetico.add_attachment(
            datos, maintype="application", subtype="octet-stream", filename=adjunto.get("name") or "adjunto"
        )
    return sintetico.as_bytes()


class GraphClient:
    def __init__(
        self,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        dormir: Callable[[float], None] = time.sleep,
        carpetas: Sequence[str] | None = None,
    ) -> None:
        self._cliente = httpx.Client(
            base_url=URL_BASE,
            transport=transport,
            headers={"Authorization": f"Bearer {token}"},
            timeout=temporizadores.TIMEOUT_HTTPX,
        )
        self._dormir = dormir
        self._carpetas = tuple(carpetas) if carpetas is not None else None
        # BUZON-GRAPH-TIMEOUT-1 -- total retries this client has performed
        # across every call so far this pass, for `estado.json` (`cli.py`
        # reads this once the pass ends, via `getattr(..., 0)` so a
        # provider with no such counter, e.g. IMAP or Gmail, reports 0).
        self.reintentos_usados = 0
        # BUZON-GRAPH-502-1 -- the `$top` last in use for the LIST call,
        # for `estado.json` the same way (`getattr(..., None)`, omitted for
        # a provider with no such concept).
        self.top_lista_usado = _TOP_INICIAL
        # Public, read the same way `ClienteImap.omitidos_por_error_
        # proveedor`/`GmailClient.omitidos_por_error_proveedor` already
        # are (`cli.py`'s own `getattr(proveedor, ..., 0)`): one row this
        # client could not make sense of and skipped rather than let block
        # every other row in the same page (BUZON-GMAIL-MENSAJE-AISLADO-1's
        # own census of this client).
        self.omitidos_por_error_proveedor: int = 0
        # Public, read the same way (`cli.py`'s own `getattr(proveedor, ...,
        # [])`) -- the STABLE Graph message id of every row counted above
        # that still had one (`fila.get("id")`, BUZON-SIGUIENTE-SEGUIMIENTO-
        # 2026-12-04-AO), in the same order; a row malformed enough to be
        # missing even that contributes to the count above but nothing here.
        self.mensajes_aislados: list[str] = []
        # Public, read the same way `ClienteImap.carpetas_uidnext` already
        # is (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1) -- `medir_marca_buzon`'s
        # own one-entry snapshot, under `_CLAVE_MARCA_BUZON`, or `{}` when
        # it could not measure this pass. Empty (never absent) from the
        # start, exactly like `ClienteImap`'s own default, so a caller that
        # never calls `medir_marca_buzon` at all (every test of this
        # client's own listing) reads it as "nothing measured", the same
        # fallback a provider with no such concept at all already gets.
        self.carpetas_uidnext: dict[str, str] = {}
        # Public, the same way -- 1 when `medir_marca_buzon`'s own call
        # failed this pass (any status, a malformed body, a transport
        # error), 0 otherwise. A count, never content, for `cli.py`'s own
        # count-only log line.
        self.marca_buzon_fallo: int = 0

    def cerrar(self) -> None:
        self._cliente.close()

    def _get(
        self,
        url: str,
        *,
        paso: str,
        params: dict[str, str] | None = None,
        reintentos_maximos: int = _REINTENTOS_MAXIMOS,
    ) -> httpx.Response:
        intento = 0
        while True:
            try:
                respuesta = self._cliente.get(url, params=params)
            except httpx.TransportError as exc:
                if intento >= reintentos_maximos:
                    raise GraphErrorTransitorio(paso, clase_excepcion=type(exc).__name__) from exc
                self._dormir(_ESPERAS_BASE_SEGUNDOS[intento])
                self.reintentos_usados += 1
                intento += 1
                continue

            if respuesta.status_code in _CODIGOS_REINTENTABLES and intento < reintentos_maximos:
                espera = _espera_retry_after(respuesta)
                if espera is None:
                    espera = _ESPERAS_BASE_SEGUNDOS[intento]
                self._dormir(espera)
                self.reintentos_usados += 1
                intento += 1
                continue

            return respuesta

    @staticmethod
    def _exigir_ok(respuesta: httpx.Response, *, paso: str) -> None:
        if respuesta.status_code == 200:
            return
        if respuesta.status_code == 401:
            raise GraphAutenticacionError(paso, http_status=401)
        if respuesta.status_code == 404 and paso in _PASOS_MENSAJE_ESPECIFICOS:
            # The command reached Graph fine; there is simply nothing left
            # at this id -- never a protocol problem (BUZON-SIGUIENTE-
            # SEGUIMIENTO-2026-12-04-AB, see `GraphMensajeAusenteError`'s
            # own docstring).
            raise GraphMensajeAusenteError(paso, http_status=404)
        raise GraphErrorTransitorio(paso, http_status=respuesta.status_code)

    def _listar_pagina(
        self, url: str, parametros: dict[str, str] | None, *, paso: str
    ) -> httpx.Response:
        """One LIST page, with the `$top`-degrade escalation
        (BUZON-GRAPH-502-1): if the page still answers with one of
        `_CODIGOS_REINTENTABLES` after `_get`'s own retry budget is spent,
        try it again, ONCE per step (no backoff sleep -- this is a
        separate escalation, not the same transient retry), at each size in
        `_TOPES_DEGRADADOS` smaller than the page's current one, stopping
        at the first that gets back anything else (success or a genuine
        non-transient failure). `self.top_lista_usado` always ends up
        naming whichever `$top` that last attempt used."""
        top_actual = _top_de(url, parametros)
        self.top_lista_usado = top_actual
        respuesta = self._get(url, params=parametros, paso=paso)
        if respuesta.status_code not in _CODIGOS_REINTENTABLES:
            return respuesta

        topes_restantes = [t for t in _TOPES_DEGRADADOS if t < top_actual]
        for indice, top_nuevo in enumerate(topes_restantes):
            url_degradada, parametros_degradados = _con_top(url, parametros, top_nuevo)
            self.top_lista_usado = top_nuevo
            es_el_ultimo = indice == len(topes_restantes) - 1
            try:
                respuesta = self._get(
                    url_degradada, params=parametros_degradados, paso=paso, reintentos_maximos=0
                )
            except GraphErrorTransitorio:
                if es_el_ultimo:
                    raise
                continue
            if respuesta.status_code not in _CODIGOS_REINTENTABLES:
                return respuesta
        return respuesta

    def _listar_mensajes_de(
        self, desde: datetime.datetime, carpeta: str | None
    ) -> Iterator[MensajeResumen]:
        parametros: dict[str, str] | None = {
            "$filter": f"receivedDateTime ge {_formato_fecha_filtro(desde)}",
            "$orderby": "receivedDateTime asc",
            "$select": _CAMPOS_RESUMEN,
            "$top": _TAMANO_PAGINA,
        }
        url = f"/me/mailFolders/{carpeta}/messages" if carpeta is not None else "/me/messages"
        while True:
            respuesta = self._listar_pagina(url, parametros, paso="listar")
            self._exigir_ok(respuesta, paso="listar")
            cuerpo = respuesta.json()
            for fila in cuerpo.get("value", []):
                try:
                    resumen = _mensaje_resumen_desde_json(fila)
                except _ERRORES_DE_FILA_AISLABLES:
                    # This ONE row could not be made sense of -- skipped
                    # and counted instead of killing every other row in
                    # this page and every later page
                    # (BUZON-GMAIL-MENSAJE-AISLADO-1's own census of this
                    # client): the next pass's own `$filter` still names
                    # the same `receivedDateTime` lower bound (the
                    # datetime cursor is never advanced past an unlearned
                    # date -- see `sincronizar.py`), so it is retried, and
                    # re-skipped if still malformed, harmlessly.
                    self.omitidos_por_error_proveedor += 1
                    id_fila = fila.get("id") if isinstance(fila, dict) else None
                    if isinstance(id_fila, str) and id_fila:
                        self.mensajes_aislados.append(id_fila)
                    continue
                yield resumen
            siguiente = cuerpo.get("@odata.nextLink")
            if not siguiente:
                return
            url = siguiente
            parametros = None  # the nextLink already carries its own query

    def listar_mensajes(self, desde: datetime.datetime) -> Iterator[MensajeResumen]:
        """Ascending order, `receivedDateTime` filtered from `desde` (the
        caller applies the 10-minute overlap before calling this), following
        `@odata.nextLink` to exhaustion. Every folder in one call (`/me/
        messages`) unless `self._carpetas` narrows this source to specific
        ones -- in which case each named folder is read in full, in the
        order configured, via its own `/me/mailFolders/{carpeta}/messages`."""
        carpetas = self._carpetas if self._carpetas is not None else (None,)
        for carpeta in carpetas:
            yield from self._listar_mensajes_de(desde, carpeta)

    def medir_marca_buzon(self) -> None:
        """BUZON-SILENCIO-INFO-GMAIL-GRAPH-1 -- one extra, dedicated GET,
        called ONCE per pass by `cli.py` (never from `listar_mensajes`
        itself, so that generator's own exact request shape, pinned byte
        for byte by several tests, is untouched): the mailbox's own single
        newest message (`$top=1&$orderby=receivedDateTime desc`), against
        the WHOLE mailbox regardless of `self._carpetas` -- the cheapest
        per-pass "did anything change at all" signal this provider
        exposes. Snapshotted as `receivedDateTime` plus the message's own
        `id` (so two messages a second apart never collide), stored under
        `_CLAVE_MARCA_BUZON` in `self.carpetas_uidnext` -- the SAME
        attribute, and the SAME `cli.py`/`alerta.py` comparison, IMAP's own
        per-folder UIDNEXT already feeds (BUZON-SILENCIO-SIN-CORREO-
        NUEVO-1): unchanged across the whole silence window means nothing
        new ever reached this mailbox at all. An empty mailbox (no message
        at all) still gets a stable, empty-string marker rather than no
        marker -- "nothing has ever arrived" is itself unchanging. Its own
        failure (any status, a malformed body, a transport error) never
        stops the pass: cleared to `{}`, read by `_proveedor_sin_cambios`
        as "could not measure" (the same fallback an included IMAP folder
        whose own `EXAMINE` failed already gets), never a guess that
        nothing changed, and counted in `self.marca_buzon_fallo` for one
        count-only log line."""
        try:
            respuesta = self._get(
                "/me/messages",
                params={
                    "$top": "1",
                    "$orderby": "receivedDateTime desc",
                    "$select": "id,receivedDateTime",
                },
                paso="marca_buzon",
                reintentos_maximos=0,
            )
            self._exigir_ok(respuesta, paso="marca_buzon")
            filas = respuesta.json().get("value") or []
            if not filas:
                self.carpetas_uidnext = {_CLAVE_MARCA_BUZON: ""}
                return
            fila = filas[0]
            self.carpetas_uidnext = {
                _CLAVE_MARCA_BUZON: f"{fila['receivedDateTime']}|{fila['id']}"
            }
        except (GraphError, LookupError, ValueError, TypeError):
            self.carpetas_uidnext = {}
            self.marca_buzon_fallo = 1

    def _contar_mensajes_desde(self, id_carpeta: str, desde: datetime.datetime) -> int:
        """`BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1` -- counts-only,
        for `listar_carpetas`'s own Junk Email probe: every message in
        `id_carpeta` with a `receivedDateTime` at or after `desde`,
        paginating through every page this folder has, never stopping at
        the first. Reuses the EXACT request shape `_listar_mensajes_de`
        already proves against a real mailbox (`$filter=receivedDateTime
        ge ...`, `$select`, `@odata.nextLink` pagination) -- never a new,
        unconfirmed `$count` query this repository has no live Graph
        account to verify against. `$select=id` only: this is a count, it
        never reads a message's own content."""
        parametros: dict[str, str] | None = {
            "$filter": f"receivedDateTime ge {_formato_fecha_filtro(desde)}",
            "$select": "id",
            "$top": _TAMANO_PAGINA,
        }
        url = f"/me/mailFolders/{id_carpeta}/messages"
        total = 0
        while True:
            respuesta = self._get(url, params=parametros, paso="carpetas")
            self._exigir_ok(respuesta, paso="carpetas")
            cuerpo = respuesta.json()
            total += len(cuerpo.get("value") or [])
            siguiente = cuerpo.get("@odata.nextLink")
            if not siguiente:
                return total
            url = siguiente
            parametros = None  # the nextLink already carries its own query

    def listar_carpetas(self, *, desde_7_dias: datetime.datetime | None = None) -> list[CarpetaGraph]:
        """Read-only, for the `carpetas-graph` operator command
        (`BUZON-CARPETAS-MICROSOFT-CLI-1`): every TOP-LEVEL mail folder
        this mailbox has -- display name, id, and the well-known name
        (`inbox`, `archive`, ...) when this folder's id matches one of
        `_CARPETAS_BIEN_CONOCIDAS`'s own lookup, `None` otherwise -- so
        the operator can choose the right `carpetas` entry for
        `fijar-carpetas` without guessing. One `/me/mailFolders` LIST
        call, plus one `/me/mailFolders/{nombre}` GET per well-known
        name this client probes -- every one of them a GET, like every
        other call this client makes. The Junk Email probe
        (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`) also asks for
        `totalItemCount` on that SAME GET -- no extra call -- carried on
        its own row as `CarpetaGraph.total_junk`, `None` for every other
        row and for Junk Email itself when this mailbox has none.

        `desde_7_dias`, when given, also counts how many of Junk Email's
        own messages actually arrived at or after it
        (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1`,
        `_contar_mensajes_desde`, one EXTRA paginated GET, unlike
        `total_junk` above) -- carried as `CarpetaGraph.ultimos_7_dias`,
        the Microsoft twin of the IMAP report's own Junk/Spam 7-day
        count. `None` (the default, and every call before this slice)
        skips that extra call entirely -- today's behaviour, byte for
        byte. The count's own failure never drops this row or any other
        field on it: `ultimos_7_dias_error` carries the reason instead,
        the same split `cliente_imap.diagnosticar_carpeta_no_leida`
        already gives its own `ultimos_7_dias_error`."""
        respuesta = self._get(
            "/me/mailFolders", params={"$top": "250", "$select": "displayName,id"}, paso="carpetas"
        )
        self._exigir_ok(respuesta, paso="carpetas")
        filas = respuesta.json().get("value", [])

        id_a_bien_conocida: dict[str, str] = {}
        total_junk: int | None = None
        ultimos_7_dias: int | None = None
        ultimos_7_dias_error: str | None = None
        for nombre_bk in _CARPETAS_BIEN_CONOCIDAS:
            select = "id,totalItemCount" if nombre_bk == _CARPETA_JUNK else "id"
            respuesta_bk = self._get(
                f"/me/mailFolders/{nombre_bk}", params={"$select": select}, paso="carpetas"
            )
            if respuesta_bk.status_code == 200:
                cuerpo_bk = respuesta_bk.json()
                id_a_bien_conocida[cuerpo_bk["id"]] = nombre_bk
                if nombre_bk == _CARPETA_JUNK:
                    total_junk = cuerpo_bk.get("totalItemCount")
                    if desde_7_dias is not None:
                        try:
                            ultimos_7_dias = self._contar_mensajes_desde(
                                cuerpo_bk["id"], desde_7_dias
                            )
                        except GraphError as exc:
                            ultimos_7_dias_error = exc.motivo

        return sorted(
            (
                CarpetaGraph(
                    nombre=fila.get("displayName") or "",
                    id=fila["id"],
                    bien_conocida=id_a_bien_conocida.get(fila["id"]),
                    total_junk=(
                        total_junk if id_a_bien_conocida.get(fila["id"]) == _CARPETA_JUNK else None
                    ),
                    ultimos_7_dias=(
                        ultimos_7_dias
                        if id_a_bien_conocida.get(fila["id"]) == _CARPETA_JUNK
                        else None
                    ),
                    ultimos_7_dias_error=(
                        ultimos_7_dias_error
                        if id_a_bien_conocida.get(fila["id"]) == _CARPETA_JUNK
                        else None
                    ),
                )
                for fila in filas
            ),
            key=lambda carpeta: carpeta.nombre,
        )

    def listar_adjuntos_metadata(self, id_mensaje: str) -> list[AdjuntoMetadata]:
        """Metadata only -- names, sizes and which kind of attachment each
        one is, never `contentBytes` -- so a message that turns out not to
        match a rule is never read past this. `@odata.type` comes back on
        every row as Graph's own type annotation without being named in
        `$select` -- it cannot be, since `$select` only names declared
        properties and `@odata.type` is not one."""
        respuesta = self._get(
            f"/me/messages/{id_mensaje}/attachments",
            # `contentType` (BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1) is
            # the base `attachment` resource's own documented MIME-type
            # field -- populated for a `fileAttachment` (the file's real
            # type) and, Graph's own documented behaviour, for an
            # `itemAttachment` whose underlying item is a message
            # (`"message/rfc822"`), never guessed from `@odata.type` alone.
            params={"$select": "name,size,isInline,contentType"},
            paso="adjuntos",
        )
        self._exigir_ok(respuesta, paso="adjuntos")
        cuerpo = respuesta.json()
        return [
            AdjuntoMetadata(
                id=fila.get("id", ""),
                nombre=fila.get("name") or "",
                tamano=fila.get("size", 0),
                es_en_linea=bool(fila.get("isInline")),
                tipo_odata=fila.get("@odata.type") or "",
                es_mensaje_anidado=(fila.get("contentType") or "").casefold() == "message/rfc822",
            )
            for fila in cuerpo.get("value", [])
        ]

    def obtener_mensaje_completo(
        self, id_mensaje: str, metadatos_adjuntos: Sequence[AdjuntoMetadata]
    ) -> MensajeCompleto:
        """The body, plus every non-inline `fileAttachment`'s bytes fetched
        one at a time -- called ONLY once a message is already known to
        match a rule. `metadatos_adjuntos` is the list the caller already
        pulled via `listar_adjuntos_metadata`; this never lists attachments
        again. `contentBytes` exists only on the derived `fileAttachment`
        type, not on the base `attachment` type Graph's attachment list
        returns -- selecting it in a `$select`/`$expand` over that base
        collection is what produced the 400 this replaces. An
        `itemAttachment` or `referenceAttachment` has no `contentBytes` at
        all, so it is skipped and counted, never fetched.

        An INLINE attachment is skipped too -- UNLESS its own name looks
        PDF/XML/ZIP-shaped (`reglas.nombre_parece_adjunto_financiero`,
        BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G). `isInline` is Graph's own
        signal for "referenced from the HTML body" (a signature, a logo),
        never a signal about WHAT the attachment is -- a sender that marks
        a real statement that way too had it dropped silently before this
        slice, uncounted, even though that same name is exactly what made
        `reglas.coincide` match the message in the first place
        (`sincronizar.py`'s own `nombres_adjuntos` already includes every
        attachment, inline or not). Counted separately
        (`adjuntos_en_linea_incluidos`), never folded into `descartados`
        below, since this attachment is INCLUDED, not dropped."""
        respuesta = self._get(f"/me/messages/{id_mensaje}", params={"$select": "body"}, paso="mensaje")
        self._exigir_ok(respuesta, paso="mensaje")
        cuerpo = respuesta.json()
        cuerpo_body = cuerpo.get("body") or {}
        cuerpo_html = cuerpo_body.get("content") or ""
        # Graph's own two documented values are "html" (the default a
        # message with no explicit format stored still answers) and "text"
        # -- read off the SAME `$select=body` response, never an extra
        # call. `MensajeCompleto.es_html`'s own docstring names the one
        # reader this feeds.
        es_html = cuerpo_body.get("contentType") != "text"

        adjuntos: list[AdjuntoDescargado] = []
        descartados = 0
        descartados_por_tamano = 0
        en_linea_incluidos = 0
        for metadato in metadatos_adjuntos:
            es_en_linea_financiero = False
            if metadato.es_en_linea:
                if not nombre_parece_adjunto_financiero(metadato.nombre):
                    continue
                es_en_linea_financiero = True
            if metadato.tipo_odata != _TIPO_ODATA_ADJUNTO_ARCHIVO:
                descartados += 1
                continue
            # BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- Graph's own attachment
            # LIST already reported this file's size (`listar_adjuntos_
            # metadata`'s own `$select` includes it); a file already known
            # to be over `empacar`'s own cap is skipped BEFORE the
            # per-attachment GET below, never fetched only to be dropped
            # moments later by `adjuntos.empacar`.
            if metadato.tamano > LIMITE_TAMANO_ARCHIVO_BYTES:
                descartados_por_tamano += 1
                continue
            respuesta_adjunto = self._get(
                f"/me/messages/{id_mensaje}/attachments/{metadato.id}", paso="adjunto"
            )
            self._exigir_ok(respuesta_adjunto, paso="adjunto")
            cuerpo_adjunto = respuesta_adjunto.json()
            contenido_b64 = cuerpo_adjunto.get("contentBytes")
            if not contenido_b64:
                continue
            # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-B -- `contentBytes` is
            # Graph's own string, never validated by this client before this
            # slice: a value that is not valid base64 (truncated, corrupted
            # in transit, a future Graph response shape this client has not
            # seen) raised `binascii.Error` straight out of this function,
            # uncaught by `sincronizar.ejecutar_pasada`'s own try/except
            # (`ProveedorAutenticacionError`/`ProveedorErrorTransitorio`
            # only) and by `comando_sincronizar`'s own per-source loop (no
            # try/except at all) -- crashing not just this source's pass but
            # every OTHER source still left in that same run, and repeating
            # identically on every future pass since nothing ever counts or
            # skips the message. Skipped and counted like any other
            # attachment this client already declines to include, instead:
            # the body and every other attachment are still worth sending.
            try:
                contenido = base64.b64decode(contenido_b64)
            except (binascii.Error, ValueError):
                descartados += 1
                continue
            adjuntos.append(
                AdjuntoDescargado(nombre=metadato.nombre or "adjunto", contenido=contenido)
            )
            if es_en_linea_financiero:
                en_linea_incluidos += 1
        return MensajeCompleto(
            cuerpo_html=cuerpo_html,
            adjuntos=tuple(adjuntos),
            adjuntos_descartados=descartados,
            adjuntos_en_linea_incluidos=en_linea_incluidos,
            es_html=es_html,
            adjuntos_descartados_por_tamano=descartados_por_tamano,
        )

    def obtener_adjunto_crudo(self, id_mensaje: str, metadato: AdjuntoMetadata) -> bytes | None:
        """BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- raw RFC822 bytes of
        ONE attachment, for a nested `message/rfc822` forward
        (`metadato.es_mensaje_anidado`) ONLY -- never called for an
        ordinary attachment, which `obtener_mensaje_completo` already
        fetches its own way. `None` whenever this attachment's own bytes
        cannot be recovered at all -- never raises on a transient failure
        (a 401 still raises `GraphAutenticacionError` unchanged, since a
        dead token stops every other call this pass would make too, not
        just this one) -- so the caller treats an unconfirmed edge of this
        shape exactly like "no such shape here", never a whole-pass stop
        over one unverified Graph detail.

        A `fileAttachment` (a real `.eml` FILE attached, e.g. "save as
        .eml then attach") already has `contentBytes` -- those raw bytes
        ARE the complete nested RFC822 message, headers included (MIME's
        own definition of a `message/rfc822` entity's body), fetched the
        identical way `obtener_mensaje_completo` fetches any other file
        attachment's bytes.

        An `itemAttachment` (Outlook's own "Forward as Attachment": the
        attached item stored as a structured Outlook message, not a raw
        file) has no `contentBytes` at all. Graph's own documented way to
        read a message ITEM attachment's fields is `$expand=microsoft.
        graph.itemAttachment/item`, nested one level further
        (`$expand=attachments`) for the attached message's OWN attachments
        -- UNCONFIRMED against a real mailbox, see this slice's own ledger
        entry. `_mensaje_item_a_rfc822` turns that structured JSON into a
        synthetic raw message so the SAME stdlib extraction every other
        reader's nested-message path uses is reused here too."""
        try:
            if metadato.tipo_odata == _TIPO_ODATA_ADJUNTO_ARCHIVO:
                respuesta = self._get(
                    f"/me/messages/{id_mensaje}/attachments/{metadato.id}", paso="adjunto"
                )
                self._exigir_ok(respuesta, paso="adjunto")
                contenido_b64 = respuesta.json().get("contentBytes")
                if not contenido_b64:
                    return None
                return base64.b64decode(contenido_b64)

            respuesta = self._get(
                f"/me/messages/{id_mensaje}/attachments/{metadato.id}",
                params={"$expand": "microsoft.graph.itemAttachment/item($expand=attachments)"},
                paso="adjunto",
            )
            self._exigir_ok(respuesta, paso="adjunto")
            item = respuesta.json().get("item") or {}
            return _mensaje_item_a_rfc822(item)
        except (GraphErrorTransitorio, GraphMensajeAusenteError):
            return None
        except (binascii.Error, ValueError, TypeError, AttributeError, LookupError):
            # The response was not the shape this method assumes (an
            # unexpected JSON structure, a malformed `contentBytes`) --
            # exactly the same "treat it like no shape here" fallback as a
            # transient HTTP failure above, never a crash over one
            # unverified Graph detail.
            return None
