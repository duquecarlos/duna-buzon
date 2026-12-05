"""The Zoho Mail REST API provider -- read-only, for a source Carlos
connected through Cuenta Duna's own one-click Zoho flow
(`CUENTA-FUENTES-ZOHO-UNO-CLIC-1`), never signed into directly by this
connector: the access token this client uses is pulled fresh every pass
from Cuenta Duna (`cuenta.py`) and never written to disk by anything in
this module -- exactly like `gmail.py`'s own GmailClient.

REST, not IMAP, because the token Cuenta hands over is scoped
`ZohoMail.accounts.READ ZohoMail.messages.READ`
(`duna-cuenta-api`'s own `fuentes_conectadas.py:65`), which is the REST
API's own grant, never IMAP's.

NEVER CHANGE THE MAILBOX: this module's only HTTP calls are
`self._cliente.get(...)` -- no `post`, `patch`, or `delete` exists
anywhere in this class, so there is no method here that COULD move,
delete, flag, mark-read or send anything.

Auth header is `Authorization: Zoho-oauthtoken <access_token>` (Zoho's own
scheme, never a bearer token -- confirmed by Zoho Mail's own REST docs,
`using-oauth-2`, zoho.com/mail/help/api, read 2026-11-30).

Every response envelope is `{"status": {"code": ..., "description": ...},
"data": ...}` -- `data` an array for `/accounts` and `messages/view`, an
object for `.../content` and `.../attachmentinfo`; a failure looks like
`{"status": {"code": 400, "description": "Invalid Input"}, "data":
{"moreInfo": "..."}}` -- confirmed by the same docs (`get-all-users-
accounts`, `get-emails-list`, `get-email-content`, `get-attach-info`),
never merely assumed. `_exigir_ok` checks the HTTP status AND this
envelope's own `status.code`, because Zoho can answer HTTP 200 with a
failing envelope. The raw attachment BYTES endpoint
(`.../attachments/{id}`) carries no such envelope, so it is checked at
the HTTP level alone (`_exigir_http_ok`), never parsed as JSON.

`sender` is a DISPLAY NAME, never an address (Zoho's own sample: `"sender":
"rebecca"`); the address is `fromAddress` (`"rebecca@zylker.com"`). Some
address-shaped fields (Zoho's own sample shows this for `toAddress`) come
HTML-entity encoded, so every address field this client reads is passed
through `html.unescape` before `email.utils.parseaddr` -- cheap and
harmless even on a field that turns out not to be encoded.
`hasAttachment` is the STRING `"0"`/`"1"`, not a real boolean (`bool("0")`
is `True` in Python, so a naive `bool(...)` would mark every message as
having an attachment).

**The Mail API host is regional**, derived from this source's own
`servidor_cuentas` -- the accounts server Cuenta Duna stored on this
mailbox's row at connection time (Zoho's own `accounts-server`, e.g.
`https://accounts.zoho.eu`) -- NEVER a guessed default host and NEVER
`dominio_api`: `_host_correo_desde_servidor_cuentas` swaps that server's
own `accounts.zoho.<tld>` host for `mail.zoho.<tld>`
(`https://accounts.zoho.eu` -> `https://mail.zoho.eu`). Zoho's own REST
docs (zoho.com/mail/help/api, read 2026-11-30) show every sample host as
`https://mail.zoho.com` and never show Mail answering on
`www.zohoapis.<tld>` -- that form appears only as the OAuth token's own
`api_domain` -- so this derivation is the CONFIRMED default, not a guess.
`dominio_api` (Zoho's own `api_domain`) is parsed and stored on
`FuenteConfig` (`fuentes.py`) but NOT used here: whether a specific data
centre's Mail API ever answers on `dominio_api` instead stays a live-check
item (no docs page settles it either way) -- a FOLLOW-UP for the first
live Zoho source, never a silent host switch here. A source
whose `servidor_cuentas` is `None` (Cuenta Duna has not yet learned a data
centre for it) is never handed to this client at all -- `cli.py`'s own
`_pull_fuentes_cuenta` flags that case for reconnection before a
`ZohoMailClient` is ever constructed for it (`proveedor.py`).

Zoho Mail's own account id (`GET /api/accounts`) is pulled once, lazily,
and cached for the rest of this client's own lifetime -- every other call
needs it in its own path.

`GET /api/accounts/{accountId}/messages/view` lists messages
(`messageId`, `folderId`, `receivedTime`, `subject`, `sender`,
`fromAddress`, `hasAttachment`) already carrying `hasAttachment` on the
row itself -- no Gmail-style per-message fetch is needed just to learn
that, unlike `gmail.py`. Zoho's own docs (`get-emails-list`,
zoho.com/mail/help/api, read 2026-11-30) DOCUMENT `messages/view`'s
parameters, among them `sortBy` (`"date"` | `"messageId"` | `"size"`,
default `"date"`) and `sortorder` (a boolean, `true` ascending, `false`
descending -- default `false`, so the DOCUMENTED DEFAULT ORDER IS NEWEST
FIRST). This client requests `sortBy=date&sortorder=false` explicitly
rather than relying on an undocumented default, and because the order is
now confirmed rather than assumed, it STOPS paging at the first row older
than `desde` instead of scanning the whole mailbox every pass
(`BUZON-ZOHO-SORT-ORDER-CONFIRM-1`, closed). The `receivedTime >= desde`
comparison still runs on every row first, as a GUARD against trusting a
single response to be perfectly sorted -- it is what actually decides
when to stop, the explicit `sortorder=false` just makes that decision
correct from the very first older row rather than only after a full scan.

There is no provider-defined resume cursor here, exactly like `gmail.py`
and `graph.py`: a Zoho `messageId` is not an incrementing integer, so
there is no cheap "resume from the last one" primitive to build one from
-- this provider relies entirely on the existing datetime cursor plus
Finanzas' own idempotency on `id_externo` to absorb a re-scanned overlap
window. `messages/view`'s own rows carry no RFC 822 `Message-ID` header at
all (unlike IMAP/Gmail/Graph), so `internet_message_id` falls back to
Zoho's own `messageId`.

BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1: `es_identidad_de_contenido` is now
always `True` for a Zoho row (never conditional on anything in the row,
unlike `graph.py`/`gmail.py`/`cliente_imap.py`, where it is only set for
the rare message missing a header every other message there carries) --
`messages/view` has no RFC822 `Message-Id` field to fall back to in the
first place, confirmed against the same docs page (`get-emails-list`,
zoho.com/mail/help/api, read 2026-11-30) this module already cites, and
re-confirmed here: no network access in this slice to look further, but
nothing in that page, nor in `get-email-content`/`get-attach-info`/
`get-all-users-accounts` (the other three pages this module's own docstring
already cites), nor anywhere else in this repository's own Zoho research
trail, names a headers/original-message endpoint that would carry one. Had
one existed within the existing per-message fetch budget, this slice would
have preferred it over the content hash; absent that confirmation, this
reuses `identidad.identidad_de_contenido` unchanged, the SAME fallback
`graph.py`/`gmail.py`/`cliente_imap.py` already use for their own
header-less rows -- the one `BUZON-DEDUPE-SIN-MESSAGE-ID-1` built, so the
SAME physical message read by Zoho and by any other reader (another
provider on the same mailbox, or a forward) now folds to the SAME
`id_externo`. `sincronizar.ejecutar_pasada`'s own `corte_identidad_
contenido` parameter (`cursor.cargar_corte_identidad_zoho`/`guardar_corte_
identidad_zoho`) is what keeps this change from re-sending a message this
source already forwarded under its OLD `messageId`-based `id_externo`
before this slice -- see `cursor.py`'s own docstring for why that boundary
is fixed once, never derived fresh from a moving cursor.

Each listed row's own `folderId` is cached (`self._carpeta_por_mensaje`,
keyed by `messageId`) because `listar_adjuntos_metadata`/
`obtener_mensaje_completo` need it to build the content/attachment
endpoints' own path (`/folders/{folderId}/messages/{messageId}/...`) --
mirroring `gmail.py`'s own per-message `self._cache`, just for one field
rather than the whole parsed message.

A 401 from any call maps to `ZohoAutenticacionError`, which stops the
pass exactly like `GmailAutenticacionError`/`GraphAutenticacionError` --
the existing reconnect path (`BUZON-ALERTA-AUTH-1`) already reacts to any
`ProveedorAutenticacionError`, with no new wiring needed here.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J: `_get` now retries a transport
failure or one of `_CODIGOS_REINTENTABLES` (429/500/502/503/504, imported
from `graph.py`) at most twice, with the same backoff
(`_ESPERAS_BASE_SEGUNDOS`) and the same `Retry-After` honouring
(`_espera_retry_after`), mirroring `GraphClient._get`/`GmailClient._get`
exactly. Before this slice, ANY non-200/401 HTTP status -- a 429 throttle
included -- raised `ZohoErrorTransitorio` on the very first attempt, ending
the whole pass. This retries at the HTTP level only, in `_get`, before
Zoho's own envelope `status.code` is ever parsed (`_exigir_ok`) -- a 429
never carries Zoho's success envelope, so there is nothing to parse on a
retriable response anyway. `self.reintentos_usados` counts retries the same
way `GraphClient`'s/`GmailClient`'s own counter already does, read by
`cli.py` through the same `getattr(..., 0)` fallback -- no `cli.py` change
needed.

BUZON-ZOHO-ADJUNTO-EN-LINEA-FINANCIERO-1: `obtener_mensaje_completo` had the
identical inline-attachment-always-dropped gap `BUZON-SIGUIENTE-SEGUIMIENTO-
2026-12-04-G` already closed for `graph.py`/`gmail.py`/`cliente_imap.py`,
left open here because Zoho was outside that slice's own fresh lens and
`touches:` test scope -- a bank that marks a real PDF/XML/ZIP statement
`isInline` had it silently dropped, uncounted, even though that same name is
exactly what made `reglas.coincide` match the message in the first place.
Now an inline attachment is skipped UNLESS its own name looks PDF/XML/ZIP-
shaped (`reglas.nombre_parece_adjunto_financiero`), in which case it is
fetched and counted separately (`MensajeCompleto.adjuntos_en_linea_
incluidos`, already read generically by `sincronizar.ejecutar_pasada` for
every provider) instead of folded into a silent drop.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS: Carlos, live, 5 Dec -- duna-zoho's
own `status` read a long `silencio_info`, and nobody could tell whether that
mailbox was genuinely quiet or this connector simply was not seeing its mail,
because `listar_mensajes` calls `messages/view` with NO `folderId` at all.
**What this repository's own code, tests, fixtures and notes say about that
parameter when omitted: NOTHING -- confirmed by reading this module end to
end, `tests/test_zoho.py` end to end, and every docs citation this module
already makes.** No test here ever exercises more than one folder's worth of
rows in a single response; no comment anywhere in this file or in
`DECISIONS.md`/`README.md` names what Zoho's own docs say `messages/view`
returns with `folderId` left out; and this client has never implemented,
tested, or cited a folder-LISTING endpoint of any kind (the only place a
`folderId` is ever learned is PER ROW, from `messages/view`'s own response,
cached in `self._carpeta_por_mensaje`). So whether this call reaches every
folder or only a default one is UNCONFIRMED -- this slice does not guess it
either way, and does not invent a folder-listing endpoint that would be
exactly that guess wearing a GET request.

What IS already reachable, at zero extra cost (no new call, no new field):
every row `listar_mensajes` already fetches this pass already carries its
own `folderId` (used to populate `_carpeta_por_mensaje` already) and its own
`receivedTime` (parsed into `MensajeResumen.recibido_en` already) -- so this
slice tracks, as a free byproduct of the SAME loop, the newest `recibido_en`
seen so far PER DISTINCT `folderId` (`self.carpetas_vistas`), read generically
by `cli.py` (`getattr`, so every other provider -- none of which has this
concept -- is skipped, never guessed) and folded into the pass summary /
`estado` line ONLY when it ever sees MORE than one folder in a single pass:
that is the one thing this data can prove outright (this call does reach
more than a single default folder, at least sometimes), never the reverse --
seeing exactly one folder this pass is NOT proof no other folder is
reachable, only that no OTHER folder happened to hold matching mail this
particular pass, so this never claims otherwise and never raises a false
"all clear."

Separately, `_obtener_account_id` already calls `GET /api/accounts` and
silently keeps only `cuentas[0]`; this slice adds `self.cuentas_totales`,
the real length of that list, read the same generic way and folded into the
same line ONLY when it is more than 1 -- the second half of the live
concern (mail in a second Zoho account on the same mailbox would never
reach this connector at all) is now at least VISIBLE, the first time it is
ever true, rather than silently discarded the way `cuentas[0]` already was
before this slice.

The literal, fuller ask -- enumerate every folder on the account (not only
the ones a pass's own rows happen to mention) and flag one that is neither
read nor excluded yet holds mail newer than the cursor, the way `cliente_
imap.py`'s own `carpetas_configuradas_sin_coincidencia` does for IMAP -- is
NOT built here: it needs a folder-listing capability this client has never
had and this repository has never confirmed exists in any particular shape,
and inventing one now, with no network access and no live Zoho mailbox to
check it against, is exactly the guess the live report asked this slice not
to make. Named as an open follow-up instead (see README.md/DECISIONS.md).
"""

from __future__ import annotations

import datetime
import email.utils
import html
import time
from collections.abc import Callable, Iterator, Sequence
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

_PREFIJO_SERVIDOR_CUENTAS = "accounts.zoho."
_PREFIJO_HOST_CORREO = "mail.zoho."

_TAMANO_PAGINA = 50


class ServidorCuentasInvalidoError(Exception):
    """`servidor_cuentas` is not one of Zoho's own `accounts.zoho.<tld>`
    hosts -- never constructed against a guessed default, so this is a
    hard stop rather than a silent fallback."""


def _host_correo_desde_servidor_cuentas(servidor_cuentas: str) -> str:
    """`"https://accounts.zoho.eu"` -> `"https://mail.zoho.eu"` -- the
    REGIONAL Mail API host this source's own OAuth accounts server names,
    per this module's own docstring. Never a guessed default host."""
    host = httpx.URL(servidor_cuentas).host
    if not host.startswith(_PREFIJO_SERVIDOR_CUENTAS):
        raise ServidorCuentasInvalidoError(
            f"servidor_cuentas {servidor_cuentas!r} does not name a Zoho accounts host"
        )
    tld = host[len(_PREFIJO_SERVIDOR_CUENTAS) :]
    return f"https://{_PREFIJO_HOST_CORREO}{tld}"


class ZohoError(Exception):
    """Base for every failure this client raises. Carries only the step
    (`cuentas`/`listar`/`mensaje`/`adjuntos`/`adjunto`), the HTTP status if
    any, and -- for a transport failure -- the exception's CLASS name,
    never its message."""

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
            return f"zoho {self.paso} http={self.http_status}"
        return f"zoho {self.paso} error={self.clase_excepcion}"


class ZohoAutenticacionError(ZohoError, ProveedorAutenticacionError):
    """Zoho answered 401 -- the pulled access token is no longer good."""


class ZohoErrorTransitorio(ZohoError, ProveedorErrorTransitorio):
    """Any other failed Zoho call: a non-200/401 status, or a connection
    failure. Treated as transient -- the pass stops, the cursor does not
    advance past it, the next scheduled run retries."""


# Raised by `_mensaje_resumen_desde_fila` against one row this client
# cannot make sense of -- a required field missing (`LookupError`) or
# present but not in the shape expected (`ValueError`/`TypeError`). Never a
# connection- or page-level failure (those raise `ZohoError`, not caught
# here, so still propagate and stop the whole pass). `listar_mensajes`
# catches exactly this tuple to skip ONE row rather than let it kill every
# other row in the same page and every later page, mirroring `gmail.py`'s/
# `graph.py`'s own identical isolation.
#
# `OverflowError`/`OSError` -- BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D --
# `_mensaje_resumen_desde_fila`'s own `datetime.fromtimestamp(int(
# fila["receivedTime"]) / 1000, ...)` raises one of these two for a NUMERIC
# but out-of-range `receivedTime` (confirmed: `fromtimestamp` on a too-large
# or too-small value raises `OverflowError` or, depending on the exact
# magnitude, `OSError`, never `ValueError`/`TypeError`) -- the same class of
# gap this slice's own census found and closed for `gmail.py`'s identical
# `internalDate` parse.
_ERRORES_DE_FILA_AISLABLES: tuple[type[Exception], ...] = (
    LookupError,
    ValueError,
    TypeError,
    OverflowError,
    OSError,
)


def _tiene_adjuntos_desde_fila(valor: Any) -> bool:
    """`hasAttachment` is the STRING `"0"`/`"1"` (Zoho's own docs sample),
    never a real boolean -- `bool("0")` is `True` in Python, since any
    non-empty string is truthy."""
    return str(valor) == "1"


def _tamano_entero_desde_fila(valor: Any) -> int:
    """BUZON-ZOHO-ATTACHMENTSIZE-NUMERIC-GUARD-1 -- `attachmentinfo`'s own
    `attachmentSize` is parsed with a bare `int(...)` call before this
    slice; a value that is not a clean integer (Zoho sends something other
    than the numeric-string sample its own docs show, a future API change)
    raised `ValueError` straight out of `listar_adjuntos_metadata`, UNCAUGHT
    by `sincronizar.ejecutar_pasada`'s own try/except (`ProveedorAutenticacion
    Error`/`ProveedorErrorTransitorio` only, same gap `BUZON-SIGUIENTE-
    SEGUIMIENTO-2026-12-03-B` fixed for Graph's `contentBytes`) and by
    `cli.py`'s per-source loop (no try/except around a source's own pass at
    all) -- crashing not just this source's pass but every OTHER source
    still queued behind it in the same run, repeating identically on every
    future pass since nothing ever counts or skips past it. `tamano` is
    carried on `AdjuntoMetadata` purely as information -- no caller in this
    codebase ever reads it to decide anything -- so a value this cannot
    parse falls back to `0` rather than dropping the attachment itself: the
    real bytes are still fetched normally, by `metadato.id`, in a later
    call this field never influences."""
    try:
        return int(valor or 0)
    except (TypeError, ValueError):
        return 0


def _mensaje_resumen_desde_fila(fila: dict) -> MensajeResumen:
    message_id = str(fila["messageId"])
    # `sender` is a DISPLAY NAME, never an address -- the address is
    # `fromAddress`. Decoded through `html.unescape` first because Zoho's
    # own docs show at least one address-shaped field (`toAddress`) coming
    # HTML-entity encoded; harmless on a value that is not.
    remitente = email.utils.parseaddr(html.unescape(str(fila.get("fromAddress") or "")))[1]
    recibido_en = datetime.datetime.fromtimestamp(
        int(fila["receivedTime"]) / 1000, tz=datetime.UTC
    )
    return MensajeResumen(
        id=message_id,
        # `messages/view` carries no RFC 822 `Message-ID` header -- see
        # this module's own docstring. Kept so `sincronizar.ejecutar_pasada`
        # still has the OLD identity to fall back to for a message received
        # before this source's own fixed migration boundary.
        internet_message_id=message_id,
        remitente=remitente,
        asunto=fila.get("subject"),
        recibido_en=recibido_en,
        tiene_adjuntos=_tiene_adjuntos_desde_fila(fila.get("hasAttachment")),
        # BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1 -- ALWAYS `True`, never
        # conditional: see this module's own docstring for why no Zoho row
        # ever carries a real `Message-ID` to fall back to instead.
        es_identidad_de_contenido=True,
    )


class ZohoMailClient:
    def __init__(
        self,
        token: str,
        *,
        servidor_cuentas: str,
        transport: httpx.BaseTransport | None = None,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self._cliente = httpx.Client(
            base_url=_host_correo_desde_servidor_cuentas(servidor_cuentas),
            transport=transport,
            headers={"Authorization": f"Zoho-oauthtoken {token}"},
            timeout=temporizadores.TIMEOUT_HTTPX,
        )
        self._dormir = dormir
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J -- total retries this
        # client has performed across every call so far this pass, for
        # `estado.json` the same way `GraphClient.reintentos_usados`/
        # `GmailClient.reintentos_usados` already is (`cli.py`'s own
        # `getattr(proveedor, ..., 0)`).
        self.reintentos_usados = 0
        self._account_id: str | None = None
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS -- the real length of
        # `GET /api/accounts`' own `data` list, set once by `_obtener_
        # account_id` the first time it is called; `None` until then (never
        # a guessed value), read generically by `cli.py` the same `getattr`
        # way as every other optional counter and surfaced ONLY when it is
        # more than 1 -- see this module's own docstring.
        self.cuentas_totales: int | None = None
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS -- `folderId` ->
        # newest `recibido_en` seen so far THIS pass, across every row
        # `listar_mensajes` actually yields; a free byproduct of the same
        # loop that already learns `folderId` per row for `_carpeta_por_
        # mensaje` below. Read generically by `cli.py` and surfaced in the
        # pass summary ONLY when it holds more than one folder -- see this
        # module's own docstring for exactly what that can and cannot
        # prove.
        self.carpetas_vistas: dict[str, datetime.datetime] = {}
        # `messageId` -> `folderId`, learned from `listar_mensajes`'s own
        # listing -- `listar_adjuntos_metadata`/`obtener_mensaje_completo`
        # need `folderId` to build their own endpoint path and have no
        # other way to learn it (mirroring `gmail.py`'s own per-message
        # cache, just for this one field).
        self._carpeta_por_mensaje: dict[str, str] = {}
        # Public, read the same way `GmailClient.omitidos_por_error_
        # proveedor`/`GraphClient.omitidos_por_error_proveedor` already
        # are (`cli.py`'s own `getattr(proveedor, ..., 0)`): one row this
        # client could not make sense of and skipped rather than let block
        # every other row in the same page.
        self.omitidos_por_error_proveedor: int = 0
        # Public, read the same way (`cli.py`'s own `getattr(proveedor, ...,
        # [])`) -- the STABLE Zoho `messageId` of every row counted above
        # that still had one (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO), in
        # the same order; a row malformed enough to be missing even that
        # contributes to the count above but nothing here.
        self.mensajes_aislados: list[str] = []
        # BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1 -- read by `sincronizar.
        # ejecutar_pasada` the same `getattr` way as the field above.
        # `False` because `listar_mensajes` requests `sortorder=false`,
        # Zoho's own DOCUMENTED, CONFIRMED newest-first order (see this
        # module's own docstring and `BUZON-ZOHO-SORT-ORDER-CONFIRM-1`) --
        # the opposite of the non-decreasing order a live, mid-pass
        # checkpoint needs to be safe.
        self.orden_fecha_ascendente_confirmado = False

    def cerrar(self) -> None:
        self._cliente.close()

    def _get(
        self, url: str, *, paso: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J -- mirrors
        # `GraphClient._get`/`GmailClient._get` exactly: a transport failure
        # or one of `_CODIGOS_REINTENTABLES` (429/500/502/503/504) is
        # retried, in-pass, at most `_REINTENTOS_MAXIMOS` times, honouring
        # the response's own `Retry-After` when present. Every other status
        # (401, every other 4xx -- including a 4xx Zoho's own JSON envelope
        # would otherwise carry, checked only once `_exigir_ok` parses it)
        # still fails on the first attempt.
        intento = 0
        while True:
            try:
                respuesta = self._cliente.get(url, params=params)
            except httpx.TransportError as exc:
                if intento >= _REINTENTOS_MAXIMOS:
                    raise ZohoErrorTransitorio(paso, clase_excepcion=type(exc).__name__) from exc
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
    def _exigir_http_ok(respuesta: httpx.Response, *, paso: str) -> None:
        """HTTP-level check only -- for the one endpoint that answers with
        raw bytes, never Zoho's own `status`/`data` envelope."""
        if respuesta.status_code == 200:
            return
        if respuesta.status_code == 401:
            raise ZohoAutenticacionError(paso, http_status=401)
        raise ZohoErrorTransitorio(paso, http_status=respuesta.status_code)

    @classmethod
    def _exigir_ok(cls, respuesta: httpx.Response, *, paso: str) -> dict:
        """HTTP-level check, then Zoho's own envelope `status.code` --
        confirmed by Zoho's docs to wrap every JSON response, success or
        failure, so an HTTP 200 can still carry a failing envelope."""
        cls._exigir_http_ok(respuesta, paso=paso)
        cuerpo = respuesta.json()
        codigo = (cuerpo.get("status") or {}).get("code")
        if codigo is not None and codigo != 200:
            if codigo == 401:
                raise ZohoAutenticacionError(paso, http_status=401)
            raise ZohoErrorTransitorio(paso, http_status=codigo)
        return cuerpo

    def _obtener_account_id(self) -> str:
        if self._account_id is None:
            respuesta = self._get("/api/accounts", paso="cuentas")
            cuerpo = self._exigir_ok(respuesta, paso="cuentas")
            cuentas = cuerpo.get("data") or []
            if not cuentas:
                raise ZohoErrorTransitorio("cuentas", clase_excepcion="SinCuentas")
            self.cuentas_totales = len(cuentas)
            self._account_id = str(cuentas[0]["accountId"])
        return self._account_id

    def listar_mensajes(self, desde: datetime.datetime) -> Iterator[MensajeResumen]:
        desde_utc = desde.astimezone(datetime.UTC) if desde.tzinfo else desde.replace(tzinfo=datetime.UTC)
        account_id = self._obtener_account_id()
        inicio = 1
        while True:
            respuesta = self._get(
                f"/api/accounts/{account_id}/messages/view",
                params={
                    "start": str(inicio),
                    "limit": str(_TAMANO_PAGINA),
                    "sortBy": "date",
                    "sortorder": "false",
                },
                paso="listar",
            )
            cuerpo = self._exigir_ok(respuesta, paso="listar")
            filas = cuerpo.get("data") or []
            for fila in filas:
                try:
                    resumen = _mensaje_resumen_desde_fila(fila)
                    carpeta_id = str(fila["folderId"])
                except _ERRORES_DE_FILA_AISLABLES:
                    self.omitidos_por_error_proveedor += 1
                    id_fila = fila.get("messageId") if isinstance(fila, dict) else None
                    if id_fila is not None:
                        self.mensajes_aislados.append(str(id_fila))
                    continue
                # `sortorder=false` is DOCUMENTED as newest-first, so the
                # first row older than `desde` means every row after it
                # (this page and every later one) is too -- stop rather
                # than scan the whole mailbox. This same comparison is
                # also the GUARD against trusting that order blindly.
                if resumen.recibido_en < desde_utc:
                    return
                self._carpeta_por_mensaje[resumen.id] = carpeta_id
                # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS -- a free
                # byproduct of this same row: the newest `recibido_en` this
                # pass has seen so far in THIS folder, never a second call.
                visto_antes = self.carpetas_vistas.get(carpeta_id)
                if visto_antes is None or resumen.recibido_en > visto_antes:
                    self.carpetas_vistas[carpeta_id] = resumen.recibido_en
                yield resumen
            if len(filas) < _TAMANO_PAGINA:
                return
            inicio += _TAMANO_PAGINA

    def listar_adjuntos_metadata(self, id_mensaje: str) -> list[AdjuntoMetadata]:
        account_id = self._obtener_account_id()
        carpeta_id = self._carpeta_por_mensaje.get(id_mensaje, "")
        respuesta = self._get(
            f"/api/accounts/{account_id}/folders/{carpeta_id}/messages/{id_mensaje}/attachmentinfo",
            paso="adjuntos",
        )
        cuerpo = self._exigir_ok(respuesta, paso="adjuntos")
        filas = cuerpo.get("data") or []
        return [
            AdjuntoMetadata(
                id=str(fila.get("attachmentId") or ""),
                nombre=fila.get("attachmentName") or "",
                tamano=_tamano_entero_desde_fila(fila.get("attachmentSize")),
                es_en_linea=bool(fila.get("isInline")),
                tipo_odata="",
            )
            for fila in filas
        ]

    def obtener_mensaje_completo(
        self, id_mensaje: str, metadatos_adjuntos: Sequence[AdjuntoMetadata]
    ) -> MensajeCompleto:
        account_id = self._obtener_account_id()
        carpeta_id = self._carpeta_por_mensaje.get(id_mensaje, "")
        respuesta = self._get(
            f"/api/accounts/{account_id}/folders/{carpeta_id}/messages/{id_mensaje}/content",
            paso="mensaje",
        )
        cuerpo = self._exigir_ok(respuesta, paso="mensaje")
        cuerpo_html = (cuerpo.get("data") or {}).get("content") or ""

        adjuntos: list[AdjuntoDescargado] = []
        en_linea_incluidos = 0
        descartados_por_tamano = 0
        for metadato in metadatos_adjuntos:
            # An INLINE attachment (Zoho's own `isInline`) is almost always a
            # decorative image referenced from the HTML body -- but UNLESS its
            # own name looks PDF/XML/ZIP-shaped (`reglas.nombre_parece_
            # adjunto_financiero`), in which case it is fetched and counted
            # separately (`adjuntos_en_linea_incluidos`) instead of silently
            # dropped: that same name is exactly what made `reglas.coincide`
            # match this message in the first place -- the identical gap
            # `graph.py`/`gmail.py`/`cliente_imap.py` already closed
            # (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G), left open here until
            # now (BUZON-ZOHO-ADJUNTO-EN-LINEA-FINANCIERO-1).
            if metadato.es_en_linea and not nombre_parece_adjunto_financiero(metadato.nombre):
                continue
            if not metadato.id:
                continue
            # BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- `listar_adjuntos_metadata`
            # already read `attachmentSize` off Zoho's own `attachmentinfo`
            # listing; a file already known to be over `empacar`'s own cap
            # is skipped before the dedicated `attachments/{id}` GET below,
            # never fetched only to be dropped moments later by `adjuntos.
            # empacar`.
            if metadato.tamano > LIMITE_TAMANO_ARCHIVO_BYTES:
                descartados_por_tamano += 1
                continue
            respuesta_adjunto = self._get(
                f"/api/accounts/{account_id}/folders/{carpeta_id}/messages/{id_mensaje}"
                f"/attachments/{metadato.id}",
                paso="adjunto",
            )
            # Raw attachment bytes -- no `status`/`data` envelope to parse.
            self._exigir_http_ok(respuesta_adjunto, paso="adjunto")
            adjuntos.append(
                AdjuntoDescargado(
                    nombre=metadato.nombre or "adjunto", contenido=respuesta_adjunto.content
                )
            )
            if metadato.es_en_linea:
                en_linea_incluidos += 1

        return MensajeCompleto(
            cuerpo_html=cuerpo_html,
            adjuntos=tuple(adjuntos),
            adjuntos_en_linea_incluidos=en_linea_incluidos,
            adjuntos_descartados_por_tamano=descartados_por_tamano,
        )
