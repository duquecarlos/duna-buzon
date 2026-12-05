"""The Gmail API provider -- read-only, for a source Carlos connected
through Cuenta Duna's own OAuth (`CUENTA-API-FUENTES-CONECTADAS-1`), never
signed into directly by this connector: the access token this client uses
is pulled fresh every pass from Cuenta Duna (`cuenta.py`) and never written
to disk by anything in this module.

NEVER CHANGE THE MAILBOX: this module's only HTTP calls are
`self._cliente.get(...)` -- no `modify`, `trash`, `delete`, `send` or
`batchModify` call exists anywhere in this class, so there is no method
here that COULD move, label, delete or send anything.

`users.messages.list` returns only ids -- Gmail's `format=metadata` cannot
tell this client whether a message has an attachment at all (it returns
headers only, no `payload.parts`), so this client fetches each candidate
message ONCE, in full (`format=full`), and caches the parsed MIME structure
for the rest of the pass. `listar_adjuntos_metadata`/
`obtener_mensaje_completo` reuse that cache instead of re-fetching the
message -- attachment CONTENT is still its own call per attachment
(`users.messages.attachments.get`), fetched only once a message has
already matched a rule, mirroring Graph's own split between metadata and
content.

Gmail's `after:` search operator is not documented to a precision finer
than a day, so this client queries one day EARLIER than `desde` and then
filters exactly in Python (`recibido_en < desde` skipped) -- the identical
discipline `cliente_imap.py`'s own SINCE-date fallback already uses for the
same reason. There is no provider-defined resume cursor here, unlike
IMAP's UID: a Gmail message id is not an incrementing integer, so there is
no cheap "resume from the last one" primitive to build one from -- this
provider, like the Microsoft one, relies entirely on the existing datetime
cursor plus Finanzas' own idempotency on `id_externo` to absorb a
re-scanned overlap window.

BUZON-GMAIL-MENSAJE-AISLADO-1: one message's own `format=full` fetch, or
this module's own parse of what came back (`_mensaje_resumen_desde_json`,
`_particionar_payload`), no longer kills `listar_mensajes` outright --
mirroring `cliente_imap.py`'s identical fix for the same shape of gap
(BUZON-IMAP-MENSAJE-AISLADO-1). Before this slice, EITHER raised straight
out of this generator, UNCAUGHT, which `sincronizar.py`'s own single
try/except turns into a whole-pass stop -- and since this provider has NO
per-item resume primitive of its own (unlike IMAP's UID: a Gmail message id
is not an incrementing integer), the datetime cursor is the ONLY thing a
future pass can resume from, and that message's own date is never even
learned (the failed fetch is exactly what would have told us). Now each is
caught, skipped and counted (`omitidos_por_error_proveedor`, read by
`cli.py` the same way `GraphClient.reintentos_usados`/`ClienteImap.
omitidos_por_error_proveedor` already are) -- every OTHER message in the
SAME page, and every later page, still gets listed and forwarded in the
SAME pass. Never `GmailAutenticacionError` (401): that still propagates and
stops the whole source exactly as before this slice, since a dead token
invalidates every further call this pass would make, not just one message's
own fetch.

BUZON-SILENCIO-INFO-GMAIL-GRAPH-1: `medir_marca_buzon` is a SEPARATE,
dedicated per-pass call -- never issued from `listar_mensajes` itself, so
that generator's own exact request shape is untouched. `cli.py` calls it
once per pass, right after `ejecutar_pasada` returns, purely to feed its
own existing `_proveedor_sin_cambios` comparison (BUZON-SILENCIO-SIN-
CORREO-NUEVO-1) through the SAME `carpetas_uidnext` attribute IMAP's own
per-folder UIDNEXT already populates: `users.getProfile`'s own
`historyId`, which moves on ANY mailbox change, under one sentinel key
since this provider has no folder concept at all. Its own failure never
stops the pass, counted in `self.marca_buzon_fallo` for one count-only
log line.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J: `_get` now retries a transport
failure or one of `_CODIGOS_REINTENTABLES` (429/500/502/503/504, imported
from `graph.py` -- the exact set `GraphClient` already treats as transient)
at most twice, with the same backoff (`_ESPERAS_BASE_SEGUNDOS`, 1s then 4s)
and the same `Retry-After` honouring (`_espera_retry_after`), mirroring
`GraphClient._get` exactly. Before this slice, ANY non-200/401 status --
including a `userRateLimitExceeded` 429 or a `403` quota error, both of
which Gmail's own API docs name as the retriable class -- raised
`GmailErrorTransitorio` on the very first attempt, ending the whole pass for
a single transient throttle that Graph's own in-pass retry might have ridden
out. `self.reintentos_usados` counts retries the same way `GraphClient`'s
own counter already does, read by `cli.py` through the same `getattr(...,
0)` fallback -- no `cli.py` change needed. 401 and every other 4xx are still
never retried: those are either a real auth failure or a defect this
connector should stop on immediately, not paper over.

BUZON-GMAIL-ADJUNTO-SIN-ID-1: the Gmail API's own `MessagePartBody`
contract (`users.messages.get`, `format=full`) states it plainly --
`attachmentId` is present ONLY when the content must be fetched
separately; "when not present, the entire content ... is contained in
the `data` field" -- so a SMALL attachment (Gmail's own threshold, not
this client's) comes back with its bytes already embedded in the SAME
`format=full` fetch `listar_mensajes` already made, no `attachmentId` at
all. Before this slice, `obtener_mensaje_completo` only ever tried the
`attachmentId` path (`if metadato.es_en_linea or not metadato.id:
continue` silently dropped any non-inline attachment with no id, which
`listar_adjuntos_metadata` reported as `id=""`) -- a real financial
attachment small enough to be embedded was silently lost, forwarded as a
message with one fewer attachment than it actually carried, with no
error and no count anywhere this connector's own invariant 2 permits
logging. `_particionar_payload` now decodes `body.data` for EVERY leaf
that carries it, body or attachment alike (`_ParteGmail.datos`, renamed
from the body-only `datos_cuerpo`); `_mensaje_completo_crudo` gives every
attachment leaf that has NO real `attachmentId` a synthetic one
(`_prefijo_id_en_linea`, keyed by its own position in that one message's
leaf list, so two such attachments in the same message never collide) so
`listar_adjuntos_metadata` never again reports an empty id for it.
`obtener_mensaje_completo` then uses whichever bytes it already has in
hand (`hoja.datos`) instead of an `attachments.get` call that would 404
anyway -- there is no id to fetch with -- and only reaches the network
for an attachment Gmail genuinely did not embed.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AD: `attachments.get`'s own 404 --
the one Gmail call keyed to a message already listed that can still hit
the network AFTER `_mensaje_completo_crudo`'s cache for that message was
already consulted, since an attachment's own content is fetched only once
a rule has matched -- no longer raises `GmailErrorTransitorio` (the whole-
pass-stopping type `sincronizar.py`'s own per-message `try` deliberately
re-raises). `GmailMensajeAusenteError` instead, mirroring Graph's and
IMAP's identical fix for the same shape of gap
(BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AB): the account's own owner
deleted or moved that one message (or Gmail dropped just that attachment)
between the listing and this call, isolated to that ONE message by the
existing generic `except Exception` instead of stopping every other
message still queued in the same pass.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import email.errors
import email.header
import email.utils
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from duna_buzon import temporizadores
from duna_buzon.adjuntos import LIMITE_TAMANO_ARCHIVO_BYTES
from duna_buzon.graph import (
    AdjuntoDescargado,
    AdjuntoMetadata,
    MensajeCompleto,
    MensajeResumen,
    _CODIGOS_REINTENTABLES,
    _ESPERAS_BASE_SEGUNDOS,
    _REINTENTOS_MAXIMOS,
    _espera_retry_after,
)
from duna_buzon.proveedor_errores import ProveedorAutenticacionError, ProveedorErrorTransitorio
from duna_buzon.reglas import nombre_parece_adjunto_financiero

URL_BASE = "https://gmail.googleapis.com/gmail/v1"
_TAMANO_PAGINA = 100
_HOLGURA_BUSQUEDA = datetime.timedelta(days=1)

_TIPOS_CUERPO = frozenset({"text/plain", "text/html"})


class GmailError(Exception):
    """Base for every failure this client raises. Carries only the step
    (`listar`/`mensaje`/`adjunto`), the HTTP status if any, and -- for a
    transport failure -- the exception's CLASS name, never its message."""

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
            return f"gmail {self.paso} http={self.http_status}"
        return f"gmail {self.paso} error={self.clase_excepcion}"


class GmailAutenticacionError(GmailError, ProveedorAutenticacionError):
    """Gmail answered 401 -- the pulled access token is no longer good
    (expired mid-pass, or revoked). The pass stops; the next run pulls a
    fresh token from Cuenta Duna."""


class GmailErrorTransitorio(GmailError, ProveedorErrorTransitorio):
    """Any other failed Gmail call: a non-200/401 status, or a connection
    failure. Treated as transient -- the pass stops, the next scheduled run
    retries."""


class GmailMensajeAusenteError(GmailError):
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AD -- Gmail answered 404 to
    the one call this client makes that is keyed to a message already
    listed but no longer cached: `users.messages.attachments.get` (`paso=
    "adjunto"`), issued by `obtener_mensaje_completo`'s own per-attachment
    loop AFTER `_mensaje_completo_crudo`'s cache for that message has
    already been consulted. The message `listar_mensajes` already yielded,
    or one of its attachments, is simply GONE by now -- moved, archived or
    deleted by the account's own owner between that listing and this later
    call, the identical shape `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AB`
    already fixed for Graph (`GraphMensajeAusenteError`) and IMAP
    (`ClienteImapMensajeAusenteError`). Deliberately NOT a
    `ProveedorErrorTransitorio`, unlike `GmailErrorTransitorio`: before this
    slice, this exact 404 raised THAT type instead, which `sincronizar.
    ejecutar_pasada`'s own per-message `try` explicitly re-raises rather
    than isolates (it exists for a genuine, possibly-recurring protocol
    problem) -- so one email Carlos happened to read, move or delete on his
    phone while a scheduled pass was reading the SAME mailbox stopped the
    WHOLE pass right there, every later message in that run left
    unprocessed until the next 10-minute timer. Never raised for `paso=
    "mensaje"`: that fetch is always served from `_mensaje_completo_crudo`'s
    own cache once a message has been yielded (the cache entry is only
    evicted after `sincronizar.py` finishes using it), so a live 404 on that
    step can only happen during `listar_mensajes`'s own FIRST fetch, already
    isolated there by `_ERRORES_DE_CONTENIDO_AISLABLES` -- never `"listar"`
    or `"marca_buzon"` either, both mailbox-wide, where a 404 is a real
    configuration problem, not "one message is gone"."""


# Raised by one message's own `format=full` fetch (`GmailErrorTransitorio`,
# never `GmailAutenticacionError`: a 401 means the token is dead for every
# further call this pass, not a problem with that one message) or by this
# module's own parse of what came back (`_mensaje_resumen_desde_json`,
# `_particionar_payload`) or the stdlib `email` header decoder
# (`_decodificar_asunto`). `listar_mensajes` catches exactly this tuple to
# skip ONE message rather than let it kill every other one in the same page
# and every later page (BUZON-GMAIL-MENSAJE-AISLADO-1) -- the same
# isolation `cliente_imap.py`'s own `_ERRORES_DE_CONTENIDO_AISLABLES`
# already gives IMAP (BUZON-IMAP-MENSAJE-AISLADO-1).
#
# `OverflowError`/`OSError` -- BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D --
# `_mensaje_resumen_desde_json`'s own `datetime.fromtimestamp(int(
# mensaje_json["internalDate"]) / 1000, ...)` raises one of these two for a
# NUMERIC but out-of-range `internalDate` (confirmed: `fromtimestamp` on a
# too-large or too-small value raises `OverflowError` or, depending on the
# exact magnitude, `OSError`, never `ValueError`), so a bare-numeric but
# corrupt timestamp slipped past the `ValueError` this tuple already caught
# for a NON-numeric one (`test_internal_date_invalida_se_omite_y_no_bloquea_
# el_resto`, pinned to a non-numeric string) and crashed this generator,
# uncaught, exactly like every other gap this slice's own census closes.
_ERRORES_DE_CONTENIDO_AISLABLES: tuple[type[Exception], ...] = (
    GmailErrorTransitorio,
    ValueError,
    IndexError,
    LookupError,
    UnicodeError,
    OverflowError,
    OSError,
    email.errors.MessageError,
)

# BUZON-SILENCIO-INFO-GMAIL-GRAPH-1 -- the sentinel key `medir_marca_buzon`
# stores its one mailbox-wide marker under: Gmail has no folder concept of
# its own, so there is only ever this one entry in `self.carpetas_uidnext`.
_CLAVE_MARCA_BUZON = "_buzon"

# BUZON-GMAIL-ADJUNTO-SIN-ID-1 -- the synthetic `id_adjunto` given to an
# attachment leaf whose own `body` carries no `attachmentId` at all (Gmail
# embedded its bytes directly in `data` instead, per the API's own
# contract -- see this module's own docstring). Never a real Gmail
# `attachmentId`'s own shape, so it can never collide with one; distinct
# per leaf by its own position in that message's flat leaf list, so two
# such attachments in the same message are never conflated.
_PREFIJO_ID_EN_LINEA = "gmail-adjunto-en-linea:"


def _decodificar_base64url(valor: str | None) -> bytes:
    if not valor:
        return b""
    relleno = "=" * (-len(valor) % 4)
    try:
        return base64.urlsafe_b64decode(valor + relleno)
    except (binascii.Error, ValueError):
        return b""


def _decodificar_asunto(valor: str | None) -> str | None:
    if valor is None:
        return None
    trozos: list[str] = []
    for texto, codificacion in email.header.decode_header(valor):
        if isinstance(texto, bytes):
            trozos.append(texto.decode(codificacion or "ascii", errors="replace"))
        else:
            trozos.append(texto)
    return "".join(trozos)


def _encabezado(headers: Sequence[dict[str, Any]], nombre: str) -> str | None:
    nombre_cf = nombre.casefold()
    for h in headers:
        if str(h.get("name", "")).casefold() == nombre_cf:
            valor = h.get("value")
            return str(valor) if valor is not None else None
    return None


def _es_en_linea(headers: Sequence[dict[str, Any]] | None) -> bool:
    disposicion = _encabezado(headers or [], "Content-Disposition") or ""
    return disposicion.strip().lower().startswith("inline")


@dataclass(frozen=True)
class _ParteGmail:
    """One leaf MIME part of a Gmail message's `payload`, numbered by
    nothing (Gmail addresses attachment content by `attachmentId`, not by
    position) -- an attachment candidate (non-empty `filename`) or a body
    candidate (`text/plain`/`text/html`, no `filename`), never both."""

    id_adjunto: str | None
    nombre: str | None
    tipo_mime: str
    tamano: int
    es_en_linea: bool
    es_cuerpo_candidato: bool
    # This leaf's own `body.data`, decoded, whenever Gmail embedded it
    # directly -- true for every body candidate, and (BUZON-GMAIL-ADJUNTO-
    # SIN-ID-1) for an attachment small enough that Gmail skipped
    # `attachmentId` entirely. `None` for an attachment Gmail did NOT
    # embed (the normal, larger case -- fetched separately via its own
    # `attachmentId`).
    datos: bytes | None


def _particionar_payload(payload: dict) -> list[_ParteGmail]:
    """Walks one Gmail `payload` (a MessagePart) into its leaf parts -- a
    multipart's own `parts` are walked recursively; a part with no `parts`
    at all is a leaf."""
    hijos = payload.get("parts")
    if hijos:
        hojas: list[_ParteGmail] = []
        for hijo in hijos:
            hojas.extend(_particionar_payload(hijo))
        return hojas

    tipo_mime = payload.get("mimeType") or ""
    nombre = payload.get("filename") or None
    cuerpo = payload.get("body") or {}
    tamano = int(cuerpo.get("size") or 0)
    es_adjunto = bool(nombre)
    es_cuerpo_candidato = not es_adjunto and tipo_mime in _TIPOS_CUERPO
    datos_base64 = cuerpo.get("data")

    return [
        _ParteGmail(
            id_adjunto=cuerpo.get("attachmentId"),
            nombre=nombre,
            tipo_mime=tipo_mime,
            tamano=tamano,
            es_en_linea=_es_en_linea(payload.get("headers")),
            es_cuerpo_candidato=es_cuerpo_candidato,
            datos=_decodificar_base64url(datos_base64) if datos_base64 else None,
        )
    ]


def _mensaje_resumen_desde_json(mensaje_json: dict, hojas: Sequence[_ParteGmail]) -> MensajeResumen:
    headers = (mensaje_json.get("payload") or {}).get("headers") or []
    remitente = email.utils.parseaddr(_encabezado(headers, "From") or "")[1]
    asunto = _decodificar_asunto(_encabezado(headers, "Subject"))
    message_id = _encabezado(headers, "Message-ID") or _encabezado(headers, "Message-Id")
    message_id_real = message_id.strip() if message_id else None
    recibido_en = datetime.datetime.fromtimestamp(
        int(mensaje_json["internalDate"]) / 1000, tz=datetime.UTC
    )
    return MensajeResumen(
        id=mensaje_json["id"],
        internet_message_id=message_id_real or mensaje_json["id"],
        remitente=remitente,
        asunto=asunto,
        recibido_en=recibido_en,
        tiene_adjuntos=any(hoja.nombre for hoja in hojas),
        es_identidad_de_contenido=not message_id_real,
    )


class GmailClient:
    def __init__(
        self,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self._cliente = httpx.Client(
            base_url=URL_BASE,
            transport=transport,
            headers={"Authorization": f"Bearer {token}"},
            timeout=temporizadores.TIMEOUT_HTTPX,
        )
        self._dormir = dormir
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J -- total retries this
        # client has performed across every call so far this pass, for
        # `estado.json` the same way `GraphClient.reintentos_usados`
        # already is (`cli.py`'s own `getattr(proveedor, ..., 0)`).
        self.reintentos_usados = 0
        # Only ever holds the message `listar_mensajes` is CURRENTLY
        # yielding (plus, briefly, the next one it is about to fetch) --
        # `listar_mensajes` itself evicts each entry the moment it moves on
        # to the next message (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B).
        # Never a cache of the whole pass: this message's own `format=full`
        # body can carry an embedded attachment's full bytes (BUZON-GMAIL-
        # ADJUNTO-SIN-ID-1), and a first sync of a mailbox with thousands of
        # messages holding every one of them in memory at once, for the
        # whole pass, is exactly the unbounded growth this bounds away.
        self._cache: dict[str, tuple[dict, list[_ParteGmail]]] = {}
        # Public, read the same way `ClienteImap.omitidos_por_error_
        # proveedor` already is (`cli.py`'s own `getattr(proveedor, ...,
        # 0)`): one message this client could not fetch or make sense of
        # and skipped rather than let block every other message this pass
        # (BUZON-GMAIL-MENSAJE-AISLADO-1).
        self.omitidos_por_error_proveedor: int = 0
        # Public, read the same way (`cli.py`'s own `getattr(proveedor, ...,
        # [])`) -- the STABLE Gmail message id of every message counted
        # above, in the same order (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO).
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
        # BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1 -- read by `sincronizar.
        # ejecutar_pasada` the same `getattr` way as `omitidos_por_error_
        # proveedor` above. `False` because this client's own `listar_
        # mensajes` (the `/users/me/messages` search below) never requests
        # or confirms any particular order -- unlike `graph.py`'s own
        # explicit `$orderby=receivedDateTime asc` -- so it cannot be
        # trusted to yield in the non-decreasing order a live, mid-pass
        # checkpoint needs to be safe.
        self.orden_fecha_ascendente_confirmado = False

    def cerrar(self) -> None:
        self._cliente.close()

    def _get(
        self, url: str, *, paso: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J -- mirrors
        # `GraphClient._get` exactly: a transport failure or one of
        # `_CODIGOS_REINTENTABLES` (429/500/502/503/504) is retried, in-pass,
        # at most `_REINTENTOS_MAXIMOS` times, honouring the response's own
        # `Retry-After` when present. Every other status (401, every other
        # 4xx) still fails on the first attempt.
        intento = 0
        while True:
            try:
                respuesta = self._cliente.get(url, params=params)
            except httpx.TransportError as exc:
                if intento >= _REINTENTOS_MAXIMOS:
                    raise GmailErrorTransitorio(paso, clase_excepcion=type(exc).__name__) from exc
                self._dormir(_ESPERAS_BASE_SEGUNDOS[intento])
                self.reintentos_usados += 1
                intento += 1
                continue

            if respuesta.status_code in _CODIGOS_REINTENTABLES and intento < _REINTENTOS_MAXIMOS:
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
            raise GmailAutenticacionError(paso, http_status=401)
        if respuesta.status_code == 404 and paso == "adjunto":
            # The command reached Gmail fine; there is simply nothing left
            # at this attachment id -- never a protocol problem (see
            # `GmailMensajeAusenteError`'s own docstring).
            raise GmailMensajeAusenteError(paso, http_status=404)
        raise GmailErrorTransitorio(paso, http_status=respuesta.status_code)

    def _mensaje_completo_crudo(self, id_mensaje: str) -> tuple[dict, list[_ParteGmail]]:
        if id_mensaje in self._cache:
            return self._cache[id_mensaje]
        respuesta = self._get(
            f"/users/me/messages/{id_mensaje}", params={"format": "full"}, paso="mensaje"
        )
        self._exigir_ok(respuesta, paso="mensaje")
        mensaje_json = respuesta.json()
        hojas_crudas = _particionar_payload(mensaje_json.get("payload") or {})
        # BUZON-GMAIL-ADJUNTO-SIN-ID-1 -- an attachment leaf with no real
        # `attachmentId` (Gmail embedded its bytes in `data` instead, per
        # the API's own contract) gets a synthetic one here, keyed by its
        # own position in THIS message's leaf list, so `listar_adjuntos_
        # metadata` never reports it as `id=""` (which `obtener_mensaje_
        # completo` would otherwise silently drop) and `obtener_mensaje_
        # completo` can find the SAME leaf again to reuse its bytes rather
        # than issue an `attachments.get` call that has no id to fetch
        # with. A body-candidate leaf, or a genuine attachment Gmail DID
        # give a real `attachmentId`, is returned unchanged.
        hojas = [
            hoja
            if not hoja.nombre or hoja.id_adjunto
            else _ParteGmail(
                id_adjunto=f"{_PREFIJO_ID_EN_LINEA}{i}",
                nombre=hoja.nombre,
                tipo_mime=hoja.tipo_mime,
                tamano=hoja.tamano,
                es_en_linea=hoja.es_en_linea,
                es_cuerpo_candidato=hoja.es_cuerpo_candidato,
                datos=hoja.datos,
            )
            for i, hoja in enumerate(hojas_crudas)
        ]
        resultado = (mensaje_json, hojas)
        self._cache[id_mensaje] = resultado
        return resultado

    def listar_mensajes(self, desde: datetime.datetime) -> Iterator[MensajeResumen]:
        desde_utc = desde.astimezone(datetime.UTC) if desde.tzinfo else desde.replace(tzinfo=datetime.UTC)
        consulta_desde = desde_utc - _HOLGURA_BUSQUEDA
        consulta = f"after:{int(consulta_desde.timestamp())}"
        parametros: dict[str, Any] | None = {"q": consulta, "maxResults": _TAMANO_PAGINA}
        url = "/users/me/messages"
        while True:
            respuesta = self._get(url, params=parametros, paso="listar")
            self._exigir_ok(respuesta, paso="listar")
            cuerpo = respuesta.json()
            for fila in cuerpo.get("messages") or []:
                id_mensaje = fila["id"]
                try:
                    mensaje_json, hojas = self._mensaje_completo_crudo(id_mensaje)
                    resumen = _mensaje_resumen_desde_json(mensaje_json, hojas)
                except _ERRORES_DE_CONTENIDO_AISLABLES:
                    # This ONE message's own fetch, or its own content,
                    # could not be made sense of -- deterministic (a bad
                    # header, a date field this parser cannot read) or
                    # transient (a dropped connection on just this call),
                    # and would otherwise repeat forever on every future
                    # pass since there is no per-item resume cursor for
                    # this provider to skip past it with. Skipped and
                    # counted instead of killing every other message in
                    # this page and every later page
                    # (BUZON-GMAIL-MENSAJE-AISLADO-1): the next pass's own
                    # `after:` search still names this same day again
                    # (the datetime cursor is never advanced past an
                    # unlearned date -- see `sincronizar.py`), so it is
                    # retried, and re-skipped if still broken, harmlessly.
                    # Identified by Gmail's own message id -- the one thing
                    # that survived even a failed fetch, since `fila["id"]`
                    # comes from the LIST page, never the fetch that just
                    # failed (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO).
                    self.omitidos_por_error_proveedor += 1
                    self.mensajes_aislados.append(id_mensaje)
                    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B -- a message
                    # whose RESUMEN parse failed (not its fetch) still left
                    # an entry in `_mensaje_completo_crudo`'s own cache;
                    # evict it the same way every other exit from this loop
                    # does, below, or it would never be freed at all.
                    self._cache.pop(id_mensaje, None)
                    continue
                if resumen.recibido_en < desde_utc:
                    # Only the day-granularity `after:` fallback can ever
                    # return something earlier than `desde` -- filtered out
                    # exactly, never skipped a day early.
                    self._cache.pop(id_mensaje, None)
                    continue
                yield resumen
                # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B -- `sincronizar.
                # ejecutar_pasada`'s own per-message loop always finishes
                # every use of THIS message (rule check, `listar_adjuntos_
                # metadata`, `obtener_mensaje_completo`, the Finanzas POST)
                # before asking this generator for the next one, so by the
                # time control returns here the cached full `format=full`
                # body -- and any attachment bytes Gmail embedded in it,
                # per BUZON-GMAIL-ADJUNTO-SIN-ID-1 -- is never read again.
                # Without this, a first sync of a mailbox with thousands of
                # messages would hold every one of them in memory for the
                # WHOLE pass, never freed until the pass ends.
                self._cache.pop(id_mensaje, None)
            siguiente = cuerpo.get("nextPageToken")
            if not siguiente:
                return
            parametros = {"q": consulta, "maxResults": _TAMANO_PAGINA, "pageToken": siguiente}

    def medir_marca_buzon(self) -> None:
        """BUZON-SILENCIO-INFO-GMAIL-GRAPH-1 -- one extra, dedicated GET,
        called ONCE per pass by `cli.py` (never from `listar_mensajes`
        itself, so that generator's own exact request shape is untouched):
        `users.getProfile`'s own `historyId`, a value that moves on ANY
        mailbox change (new mail included) -- the cheapest per-pass "did
        anything change at all" signal this provider exposes. Stored under
        `_CLAVE_MARCA_BUZON` in `self.carpetas_uidnext` -- the SAME
        attribute, and the SAME `cli.py`/`alerta.py` comparison, IMAP's own
        per-folder UIDNEXT already feeds (BUZON-SILENCIO-SIN-CORREO-
        NUEVO-1): unchanged across the whole silence window means nothing
        new ever reached this mailbox at all. Its own failure (any status,
        a missing/malformed `historyId`, a transport error) never stops
        the pass: cleared to `{}`, read by `_proveedor_sin_cambios` as
        "could not measure" (the same fallback an included IMAP folder
        whose own `EXAMINE` failed already gets), never a guess that
        nothing changed, and counted in `self.marca_buzon_fallo` for one
        count-only log line."""
        try:
            respuesta = self._get("/users/me/profile", paso="marca_buzon")
            self._exigir_ok(respuesta, paso="marca_buzon")
            history_id = respuesta.json()["historyId"]
            self.carpetas_uidnext = {_CLAVE_MARCA_BUZON: str(history_id)}
        except (GmailError, LookupError, ValueError, TypeError):
            self.carpetas_uidnext = {}
            self.marca_buzon_fallo = 1

    def listar_adjuntos_metadata(self, id_mensaje: str) -> list[AdjuntoMetadata]:
        _, hojas = self._mensaje_completo_crudo(id_mensaje)
        return [
            AdjuntoMetadata(
                id=hoja.id_adjunto or "",
                nombre=hoja.nombre or "",
                tamano=hoja.tamano,
                es_en_linea=hoja.es_en_linea,
                # No OData type annotation over the Gmail API -- repurposed
                # exactly like `cliente_imap.py` already does, to carry the
                # part's own MIME type instead. Nothing outside this
                # module's own `obtener_mensaje_completo` reads this field
                # for a Gmail-built `AdjuntoMetadata`.
                tipo_odata=hoja.tipo_mime,
                es_mensaje_anidado=hoja.tipo_mime.casefold() == "message/rfc822",
            )
            for hoja in hojas
            if hoja.nombre
        ]

    def obtener_mensaje_completo(
        self, id_mensaje: str, metadatos_adjuntos: Sequence[AdjuntoMetadata]
    ) -> MensajeCompleto:
        _, hojas = self._mensaje_completo_crudo(id_mensaje)
        candidatos_cuerpo = [h for h in hojas if h.es_cuerpo_candidato]
        elegido = next((h for h in candidatos_cuerpo if h.tipo_mime == "text/html"), None) or (
            candidatos_cuerpo[0] if candidatos_cuerpo else None
        )
        cuerpo_html = (elegido.datos or b"").decode("utf-8", errors="replace") if elegido else ""
        # `elegido` is the chosen body leaf's OWN MIME type -- `text/html`
        # preferred, `text/plain` only when there is no HTML leaf at all
        # (see `elegido`'s own selection above). `MensajeCompleto.es_html`'s
        # own docstring names the one reader this feeds.
        es_html = elegido.tipo_mime == "text/html" if elegido is not None else True

        # BUZON-GMAIL-ADJUNTO-SIN-ID-1 -- keyed by `id_adjunto`, real or
        # the synthetic one `_mensaje_completo_crudo` already gave an
        # attachment Gmail embedded directly, so either kind resolves back
        # to the SAME leaf `listar_adjuntos_metadata` built `metadato.id`
        # from.
        hojas_por_id = {hoja.id_adjunto: hoja for hoja in hojas if hoja.nombre and hoja.id_adjunto}

        adjuntos: list[AdjuntoDescargado] = []
        en_linea_incluidos = 0
        descartados_por_tamano = 0
        for metadato in metadatos_adjuntos:
            # An INLINE attachment (Gmail's own `Content-Disposition`
            # header, `_es_en_linea`) is almost always a decorative image
            # referenced from the HTML body -- but UNLESS its own name
            # looks PDF/XML/ZIP-shaped (`reglas.nombre_parece_adjunto_
            # financiero`), in which case it is fetched and counted
            # separately (`adjuntos_en_linea_incluidos`) instead of
            # silently dropped (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G):
            # that same name is exactly what made `reglas.coincide` match
            # this message in the first place.
            if metadato.es_en_linea and not nombre_parece_adjunto_financiero(metadato.nombre):
                continue
            if not metadato.id:
                continue
            # BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- `listar_adjuntos_
            # metadata` already read this attachment's own declared size
            # off the SAME `format=full` fetch; a file already known to be
            # over `empacar`'s own cap is skipped before the dedicated
            # `attachments.get` call below, never fetched only to be
            # dropped moments later by `adjuntos.empacar`.
            if metadato.tamano > LIMITE_TAMANO_ARCHIVO_BYTES:
                descartados_por_tamano += 1
                continue
            hoja = hojas_por_id.get(metadato.id)
            if hoja is not None and hoja.datos is not None:
                # Already in hand from the SAME `format=full` fetch that
                # built this metadata -- Gmail never gave this attachment
                # a real `attachmentId` to fetch with (a 404 waiting to
                # happen), it embedded the bytes directly instead.
                adjuntos.append(AdjuntoDescargado(nombre=metadato.nombre or "adjunto", contenido=hoja.datos))
            else:
                respuesta = self._get(
                    f"/users/me/messages/{id_mensaje}/attachments/{metadato.id}", paso="adjunto"
                )
                self._exigir_ok(respuesta, paso="adjunto")
                datos = respuesta.json().get("data")
                adjuntos.append(
                    AdjuntoDescargado(
                        nombre=metadato.nombre or "adjunto", contenido=_decodificar_base64url(datos)
                    )
                )
            if metadato.es_en_linea:
                en_linea_incluidos += 1

        return MensajeCompleto(
            cuerpo_html=cuerpo_html,
            adjuntos=tuple(adjuntos),
            adjuntos_en_linea_incluidos=en_linea_incluidos,
            es_html=es_html,
            adjuntos_descartados_por_tamano=descartados_por_tamano,
        )

    def obtener_adjunto_crudo(self, id_mensaje: str, metadato: AdjuntoMetadata) -> bytes | None:
        """BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- raw bytes of ONE
        leaf, for a nested `message/rfc822` forward (`metadato.
        es_mensaje_anidado`) ONLY. A MIME `message/rfc822` part's own body
        IS, by definition (RFC 2046 S5.2.1), the complete encapsulated
        RFC822 message -- so whichever way Gmail hands this leaf's bytes
        back (`body.data` already embedded, BUZON-GMAIL-ADJUNTO-SIN-ID-1,
        or a dedicated `attachments.get` call when it did not), those bytes
        are already the raw nested message `reenvio.extraer_origen` reads,
        with no provider-specific structural parse needed here at all.
        Reuses `_mensaje_completo_crudo`'s own cache -- no extra fetch of
        the outer message. Never raises on a transient failure: `None`
        instead (a 401 still raises `GmailAutenticacionError` unchanged,
        since a dead token stops every other call this pass would make
        too)."""
        try:
            _, hojas = self._mensaje_completo_crudo(id_mensaje)
        except GmailErrorTransitorio:
            return None
        hoja = next((h for h in hojas if h.id_adjunto == metadato.id), None)
        if hoja is None:
            return None
        if hoja.datos is not None:
            return hoja.datos
        if not metadato.id or metadato.id.startswith(_PREFIJO_ID_EN_LINEA):
            # A synthetic id this module itself minted for a leaf Gmail
            # embedded with no real `attachmentId` (BUZON-GMAIL-ADJUNTO-
            # SIN-ID-1) -- `hoja.datos is not None` above already covers
            # that case; reaching here with this prefix means the data was
            # unexpectedly absent, never a real Gmail attachment to fetch.
            return None
        try:
            respuesta = self._get(
                f"/users/me/messages/{id_mensaje}/attachments/{metadato.id}", paso="adjunto"
            )
            self._exigir_ok(respuesta, paso="adjunto")
        except (GmailErrorTransitorio, GmailMensajeAusenteError):
            return None
        return _decodificar_base64url(respuesta.json().get("data"))
