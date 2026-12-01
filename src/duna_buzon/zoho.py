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
scheme, never a bearer token).

**The Mail API host is regional**, derived from this source's own
`servidor_cuentas` -- the accounts server Cuenta Duna stored on this
mailbox's row at connection time (Zoho's own `accounts-server`, e.g.
`https://accounts.zoho.eu`) -- NEVER a guessed default host and NEVER
`dominio_api`: `_host_correo_desde_servidor_cuentas` swaps that server's
own `accounts.zoho.<tld>` host for `mail.zoho.<tld>`
(`https://accounts.zoho.eu` -> `https://mail.zoho.eu`). `dominio_api`
(Zoho's own `api_domain`) is parsed and stored on `FuenteConfig`
(`fuentes.py`) but NOT used here -- per `ORCH-CARLOS-DELEGATES-TIER-1-1`'s
own build instructions, if Zoho's Mail API turns out to answer on
`dominio_api` instead (`www.zohoapis.<tld>/mail/...`), that is a FOLLOW-UP
to correct Cuenta's own docs, never a silent host switch here. A source
whose `servidor_cuentas` is `None` (Cuenta Duna has not yet learned a data
centre for it) is never handed to this client at all -- `cli.py`'s own
`_pull_fuentes_cuenta` flags that case for reconnection before a
`ZohoMailClient` is ever constructed for it (`proveedor.py`).

Zoho Mail's own account id (`GET /api/accounts`) is pulled once, lazily,
and cached for the rest of this client's own lifetime -- every other call
needs it in its own path.

`GET /api/accounts/{accountId}/messages/view` lists messages
(`messageId`, `folderId`, `receivedTime`, `subject`, `sender`,
`hasAttachment`) already carrying `hasAttachment` on the row itself -- no
Gmail-style per-message fetch is needed just to learn that, unlike
`gmail.py`. This client's own paging reads `start`/`limit`
(`_TAMANO_PAGINA`), one page at a time, and does NOT assume any particular
sort order from the API (undocumented at the level this slice could
verify) -- rather than stop early on the first row that looks old enough,
it pages to EXHAUSTION (a page shorter than `limit`) every pass and
filters by `receivedTime >= desde` in Python, mirroring the discipline
`gmail.py`'s own day-granularity fallback already uses for the same
reason (never trust an unconfirmed ordering), at the cost of a full
mailbox scan every pass -- a correctness-first choice while this provider
has no live mailbox to measure a real sort order against; see this
slice's own STOP report for the follow-up this invites.

There is no provider-defined resume cursor here, exactly like `gmail.py`
and `graph.py`: a Zoho `messageId` is not an incrementing integer, so
there is no cheap "resume from the last one" primitive to build one from
-- this provider relies entirely on the existing datetime cursor plus
Finanzas' own idempotency on `id_externo` to absorb a re-scanned overlap
window. `messages/view`'s own rows carry no RFC 822 `Message-ID` header at
all (unlike IMAP/Gmail/Graph), so `internet_message_id` falls back to
Zoho's own `messageId` -- the SAME fallback Gmail's own
`_mensaje_resumen_desde_json` already uses when a message carries no
`Message-ID` header.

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
"""

from __future__ import annotations

import datetime
import email.utils
from collections.abc import Iterator, Sequence
from typing import Any

import httpx

from duna_buzon import temporizadores
from duna_buzon.graph import AdjuntoDescargado, AdjuntoMetadata, MensajeCompleto, MensajeResumen
from duna_buzon.proveedor_errores import ProveedorAutenticacionError, ProveedorErrorTransitorio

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
_ERRORES_DE_FILA_AISLABLES: tuple[type[Exception], ...] = (LookupError, ValueError, TypeError)


def _mensaje_resumen_desde_fila(fila: dict) -> MensajeResumen:
    message_id = str(fila["messageId"])
    remitente = email.utils.parseaddr(str(fila.get("sender") or ""))[1]
    recibido_en = datetime.datetime.fromtimestamp(
        int(fila["receivedTime"]) / 1000, tz=datetime.UTC
    )
    return MensajeResumen(
        id=message_id,
        # `messages/view` carries no RFC 822 `Message-ID` header -- see
        # this module's own docstring.
        internet_message_id=message_id,
        remitente=remitente,
        asunto=fila.get("subject"),
        recibido_en=recibido_en,
        tiene_adjuntos=bool(fila.get("hasAttachment")),
    )


class ZohoMailClient:
    def __init__(
        self, token: str, *, servidor_cuentas: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._cliente = httpx.Client(
            base_url=_host_correo_desde_servidor_cuentas(servidor_cuentas),
            transport=transport,
            headers={"Authorization": f"Zoho-oauthtoken {token}"},
            timeout=temporizadores.TIMEOUT_HTTPX,
        )
        self._account_id: str | None = None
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

    def cerrar(self) -> None:
        self._cliente.close()

    def _get(
        self, url: str, *, paso: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        try:
            return self._cliente.get(url, params=params)
        except httpx.TransportError as exc:
            raise ZohoErrorTransitorio(paso, clase_excepcion=type(exc).__name__) from exc

    @staticmethod
    def _exigir_ok(respuesta: httpx.Response, *, paso: str) -> None:
        if respuesta.status_code == 200:
            return
        if respuesta.status_code == 401:
            raise ZohoAutenticacionError(paso, http_status=401)
        raise ZohoErrorTransitorio(paso, http_status=respuesta.status_code)

    def _obtener_account_id(self) -> str:
        if self._account_id is None:
            respuesta = self._get("/api/accounts", paso="cuentas")
            self._exigir_ok(respuesta, paso="cuentas")
            cuentas = respuesta.json().get("data") or []
            if not cuentas:
                raise ZohoErrorTransitorio("cuentas", clase_excepcion="SinCuentas")
            self._account_id = str(cuentas[0]["accountId"])
        return self._account_id

    def listar_mensajes(self, desde: datetime.datetime) -> Iterator[MensajeResumen]:
        desde_utc = desde.astimezone(datetime.UTC) if desde.tzinfo else desde.replace(tzinfo=datetime.UTC)
        account_id = self._obtener_account_id()
        inicio = 1
        while True:
            respuesta = self._get(
                f"/api/accounts/{account_id}/messages/view",
                params={"start": str(inicio), "limit": str(_TAMANO_PAGINA)},
                paso="listar",
            )
            self._exigir_ok(respuesta, paso="listar")
            filas = respuesta.json().get("data") or []
            for fila in filas:
                try:
                    resumen = _mensaje_resumen_desde_fila(fila)
                    carpeta_id = str(fila["folderId"])
                except _ERRORES_DE_FILA_AISLABLES:
                    self.omitidos_por_error_proveedor += 1
                    continue
                self._carpeta_por_mensaje[resumen.id] = carpeta_id
                if resumen.recibido_en < desde_utc:
                    continue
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
        self._exigir_ok(respuesta, paso="adjuntos")
        filas = respuesta.json().get("data") or []
        return [
            AdjuntoMetadata(
                id=str(fila.get("attachmentId") or ""),
                nombre=fila.get("attachmentName") or "",
                tamano=int(fila.get("attachmentSize") or 0),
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
        self._exigir_ok(respuesta, paso="mensaje")
        cuerpo_html = (respuesta.json().get("data") or {}).get("content") or ""

        adjuntos: list[AdjuntoDescargado] = []
        for metadato in metadatos_adjuntos:
            if metadato.es_en_linea or not metadato.id:
                continue
            respuesta_adjunto = self._get(
                f"/api/accounts/{account_id}/folders/{carpeta_id}/messages/{id_mensaje}"
                f"/attachments/{metadato.id}",
                paso="adjunto",
            )
            self._exigir_ok(respuesta_adjunto, paso="adjunto")
            adjuntos.append(
                AdjuntoDescargado(
                    nombre=metadato.nombre or "adjunto", contenido=respuesta_adjunto.content
                )
            )

        return MensajeCompleto(cuerpo_html=cuerpo_html, adjuntos=tuple(adjuntos))
