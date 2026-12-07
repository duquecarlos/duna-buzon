"""The Cuenta Duna client. Two calls, both HTTP Basic client auth (the
`buzon` client's own id/secret):

- `listar_fuentes` -- ONE pull per sync run of this person's own CONNECTED
  mailbox sources: `GET /servicio/fuentes/{sub}`, per
  `CUENTA-API-FUENTES-CONECTADAS-1` (`duna-cuenta-api`'s own
  `src/duna_cuenta/web/fuentes.py`, `domain/fuentes_conectadas.py:fuente_a_wire`,
  `web/servicio.py`, restated verbatim in this slice's build instructions).
  Returns, for every ACTIVE source, a fresh, short-lived provider access
  token -- NEVER the refresh token, and this client never writes it anywhere:
  `CuentaClient.listar_fuentes` returns it in memory only, for the one
  `sincronizar` pass that pulled it (`cli.py`'s own job to never persist it).
  A Zoho row also carries `servidor_cuentas`/`dominio_api`
  (`CUENTA-FUENTES-ZOHO-UNO-CLIC-1`, additive; `BUZON-ZOHO-REST-1` reads
  them) -- `null` for every Google/Microsoft row, always.

- `enviar_estado` -- ONE push per sync pass of the FULL current set of this
  person's own mailbox sources (local and Cuenta-sourced alike):
  `POST /servicio/buzon/estado/{sub}`, per `BUZON-ESTADO-A-CUENTA-1`
  (`../dev-protocol/contracts/buzon-estado-a-cuenta-v1.md`, restated
  verbatim below). Carries only the fields the contract names -- never a
  subject, a sender, a token, or an unmasked address: the address is
  masked (`enmascarar_direccion`) before it is ever placed in the request
  body.

Also carries two `reenvio`-only calls `reenvio.py` makes per message, never
per pass: `enviar_confirmacion_reenvio` (Gmail's own forwarding-confirmation
code) and `consultar_remitente_reenvio` (BUZON-REENVIO-REMITENTE-1 --
`contracts/reenvio-entrada-v1.md`'s own "who may post" gate). See each
method's own docstring.

A 404 (`cuenta_no_encontrada` -- an unknown or erased `sub`, or a caller
that is not the `buzon` client) or any transport failure is raised as
`CuentaPullError`, carrying only the step (`fuentes`, `estado`,
`confirmacion`, or `remitente`), the HTTP status, or the exception's class
name -- never content, mirroring `graph.GraphError`'s own shape. The caller
(`cli.py`/`reenvio.py`) catches this, logs one count-only line or fails
closed, and keeps every source working exactly as before this slice: a
failed `enviar_estado` call never fails the pass, and a failed `reenvio`
call never posts an unverified message.
"""

from __future__ import annotations

import datetime
import sys
import uuid
from dataclasses import dataclass
from typing import Final, Literal

import httpx

from duna_buzon import registro, temporizadores

RUTA_SERVICIO_FUENTES = "/servicio/fuentes/{sub}"
RUTA_SERVICIO_ESTADO = "/servicio/buzon/estado/{sub}"
# BUZON-VARIAS-PERSONAS-1 -- the SAME base path as `RUTA_SERVICIO_FUENTES`
# above, with no `{sub}` at all: Cuenta Duna's own "every person this
# client (`buzon`) may serve" listing (`CUENTA-API-FUENTES-CONECTADAS-1`),
# paginated at most 100 a page. A client that is not `buzon` gets the SAME
# 404 `cuenta_no_encontrada` `listar_fuentes` already raises
# `CuentaPullError` for.
RUTA_SERVICIO_PERSONAS = "/servicio/fuentes"
# The short-lived, single-use credential this connector posts a buzon-v1
# entry with on behalf of ANY person Cuenta Duna lists, never the long-lived
# `FINANZAS_BUZON_TOKEN` bearer this connector's own configured person keeps
# using unchanged (BUZON-VARIAS-PERSONAS-1). Lives 60 seconds and works
# once -- `finanzas.FinanzasClient.enviar_entrada` asks for a fresh one
# right before every POST attempt, never caches or logs it.
RUTA_SERVICIO_ASERCIONES = "/servicio/aserciones"
AUDIENCIA_FINANZAS_BUZON: Final[str] = "finanzas-buzon"
# BUZON-REENVIO-RECEPTOR-1 -- `contracts/reenvio-entrada-v1.md`'s own
# Gmail-confirmation route, restated verbatim: "POST
# /servicio/fuentes/{sub}/reenvio/confirmacion {codigo, desde}". Scoped by
# `sub`, never by a fuente id -- the contract names it that way because
# "One active address per person" (the same contract) means at most one
# `reenvio` source per `sub` ever needs this. UNVERIFIED against
# CUENTA-API-FUENTE-REENVIO-1's own merged code (a sibling slice, building
# in parallel) -- see this client's own `enviar_confirmacion_reenvio`
# docstring and this slice's own ledger entry for the follow-up.
RUTA_SERVICIO_REENVIO_CONFIRMACION = "/servicio/fuentes/{sub}/reenvio/confirmacion"

# BUZON-REENVIO-REMITENTE-1 -- `contracts/reenvio-entrada-v1.md`'s own "As
# built" section, verbatim from duna-cuenta-api `9b7957c`: "POST
# /servicio/fuentes/{sub}/reenvio/remitente, body {"remitente": str} ->
# {"estado": "confirmado"|"por_confirmar"}" -- the gate the surface this
# slice fixes was never asking. Confirmed directly against
# `src/duna_cuenta/web/servicio.py`'s own `reenvio_remitente_servicio`
# handler and `domain/fuentes_conectadas.py`'s own `registrar_remitente_
# reenvio` in the sibling checkout, not a guess.
RUTA_SERVICIO_REENVIO_REMITENTE = "/servicio/fuentes/{sub}/reenvio/remitente"

# The wire's own `estado` enum, verbatim from the same route.
ESTADO_REMITENTE_CONFIRMADO: Final[str] = "confirmado"
ESTADO_REMITENTE_POR_CONFIRMAR: Final[str] = "por_confirmar"

ProveedorCuenta = Literal["google", "microsoft", "zoho", "reenvio"]

# The wire's own `proveedor` enum (`buzon-estado-a-cuenta-v1.md`) matches
# every value `fuentes.FuenteConfig.proveedor` can hold ("microsoft",
# "imap", "google", "zoho" -- BUZON-ZOHO-REST-1 added the last one). This
# connector emits exactly that value for every source's own heartbeat --
# an `imap` source stays "imap" on the wire, whatever mailbox provider it
# happens to be hosted on, and a Zoho source now genuinely emits "zoho".
ProveedorEstadoWire = Literal["microsoft", "google", "zoho", "imap"]
OrigenEstadoWire = Literal["cuenta", "buzon"]
AlertaEstadoWire = Literal["reingreso_requerido", "error"]

# Public (not module-private) because `cli.py`'s own success log
# (BUZON-CUENTA-PULL-VISIBLE-1) names this exact code -- the wire's only
# success status, never guessed or duplicated as a literal there.
ESTADO_HTTP_OK = 204


class CuentaPullError(Exception):
    """Carries only the step (`paso`: `"fuentes"` or `"estado"`), the HTTP
    status if any, and -- for a transport failure -- the exception's CLASS
    name, never its message. `cli.py` turns this into the one-line,
    count-only log a failed call prints."""

    def __init__(
        self,
        *,
        paso: str = "fuentes",
        http_status: int | None = None,
        clase_excepcion: str | None = None,
    ) -> None:
        self.paso = paso
        self.http_status = http_status
        self.clase_excepcion = clase_excepcion
        super().__init__(self.motivo)

    @property
    def motivo(self) -> str:
        if self.http_status is not None:
            return f"cuenta {self.paso} http={self.http_status}"
        return f"cuenta {self.paso} error={self.clase_excepcion}"


@dataclass(frozen=True)
class FuenteCuenta:
    """One row of `GET /servicio/fuentes/{sub}`'s own `fuentes` array --
    ACTIVE sources only (Cuenta Duna never lists a revoked one), each with
    its own fresh provider token."""

    id: str
    proveedor: ProveedorCuenta
    direccion: str
    # BUZON-REENVIO-RECEPTOR-1 -- a `"reenvio"` row carries NEITHER field:
    # per `contracts/reenvio-entrada-v1.md`, "no refresh token, no scopes",
    # "buzon needs nothing else (no token to refresh)". Defaulted here
    # rather than made `Optional`, so every OTHER provider's parsing
    # (which always carries both, and always will) is unchanged -- only
    # `_fuente_cuenta_desde_json`'s own `.get` falls back for this one case.
    access_token: str = ""
    expira_en_segundos: int = 0
    # BUZON-ZOHO-REST-1 (`CUENTA-FUENTES-ZOHO-UNO-CLIC-1`, additive) --
    # `null` for every Google/Microsoft row, always. For a Zoho row, the
    # exact pair Cuenta Duna stored on it at connection time:
    # `servidor_cuentas` is that mailbox's own OAuth accounts server
    # (Zoho's own `accounts-server`), `dominio_api` is Zoho's own
    # `api_domain`. `zoho.py` derives the Mail API host from
    # `servidor_cuentas` alone -- see its own docstring for why.
    servidor_cuentas: str | None = None
    dominio_api: str | None = None


# BUZON-PERSONAS-RESPUESTA-RARA-1 -- the ONE class name every shape
# failure below raises under, so `CuentaPullError.motivo` never carries
# a real exception's message (which could echo a fragment of the body)
# and every malformed-shape failure reads identically in a log line.
_CLASE_RESPUESTA_INVALIDA: Final[str] = "RespuestaInvalida"


def _cuerpo_objeto_o_falla(respuesta: httpx.Response, *, paso: str) -> dict:
    """A 200 whose body is not JSON at all, or is JSON but not an object
    (a list, a string, `null`...), is a FAILED call -- never a body a
    caller's own `.get(...)` quietly treats as empty. Never echoes the
    body itself in the raised error."""
    try:
        cuerpo = respuesta.json()
    except ValueError as exc:
        raise CuentaPullError(paso=paso, clase_excepcion=_CLASE_RESPUESTA_INVALIDA) from exc
    if not isinstance(cuerpo, dict):
        raise CuentaPullError(paso=paso, clase_excepcion=_CLASE_RESPUESTA_INVALIDA)
    return cuerpo


def _lista_de_objetos_o_falla(cuerpo: dict, clave: str, *, paso: str) -> list[dict]:
    """`cuerpo[clave]` must be present and a JSON array of objects -- a
    missing key, `null`, a scalar, or a row that is not itself an object
    all fail the WHOLE call. An empty list with the key present is left
    untouched: a valid, complete answer, exactly as before this slice."""
    valor = cuerpo.get(clave)
    if not isinstance(valor, list) or any(not isinstance(fila, dict) for fila in valor):
        raise CuentaPullError(paso=paso, clase_excepcion=_CLASE_RESPUESTA_INVALIDA)
    return valor


def _texto_no_vacio_o_falla(valor: object, *, paso: str) -> str:
    """`valor` unchanged when it is a non-empty string; otherwise this
    call's own failure -- missing, `null`, empty, or any other type."""
    if not isinstance(valor, str) or not valor:
        raise CuentaPullError(paso=paso, clase_excepcion=_CLASE_RESPUESTA_INVALIDA)
    return valor


def _fuente_cuenta_desde_json(fila: dict) -> FuenteCuenta:
    return FuenteCuenta(
        id=str(fila["id"]),
        proveedor=fila["proveedor"],
        direccion=str(fila["direccion"]),
        # BUZON-REENVIO-RECEPTOR-1 -- `.get` with the dataclass's own
        # default, never `fila[...]`: a `"reenvio"` row carries neither key
        # at all (see `FuenteCuenta`'s own docstring). Every other provider
        # still always carries both, so this is never exercised for them.
        access_token=str(fila.get("access_token") or ""),
        expira_en_segundos=int(fila.get("expira_en_segundos") or 0),
        servidor_cuentas=fila.get("servidor_cuentas"),
        dominio_api=fila.get("dominio_api"),
    )


@dataclass(frozen=True)
class FuenteEstadoWire:
    """One source's own heartbeat, as `cli.py` builds it for `enviar_estado`
    -- `direccion` is the FULL, unmasked address: `enviar_estado` is the
    only place that ever masks it, right before it goes on the wire, so no
    caller needs to remember to."""

    fuente_id: str
    proveedor: ProveedorEstadoWire
    direccion: str
    etiqueta: str | None
    origen: OrigenEstadoWire
    ultimo_paso_en: str
    vistos: int
    reenviados: int
    alerta: AlertaEstadoWire | None = None
    # CUENTA-BUZON-FUENTE-ID-ECO-2 -- the exact Cuenta Duna `id` this
    # mailbox was pulled under (`GET /servicio/fuentes/{sub}`), set only
    # for `origen == "cuenta"` (`cli.py`'s own `_estado_wire_para`). `None`
    # for a local source. `enviar_estado` validates this locally before it
    # ever reaches the wire -- a malformed value is sent as `null`, never
    # as itself, because Cuenta would reject the WHOLE heartbeat with a
    # 422 over one bad field.
    fuente_conectada_id: str | None = None


def enmascarar_direccion(direccion: str) -> str:
    """`"carlos@hotmail.com"` -> `"c***@hotmail.com"`, the contract's own
    example (`buzon-estado-a-cuenta-v1.md`): the local part's first
    character, then a fixed mask, then the domain unchanged. An address
    with no `@` (should never happen, but never raises on bad data) masks
    to a bare `"***"`."""
    if "@" not in direccion:
        return "***"
    local, dominio = direccion.split("@", 1)
    primera = local[:1]
    return f"{primera}***@{dominio}"


def _id_fuente_conectada_valido_para_wire(valor: str | None) -> str | None:
    """`valor` unchanged when it is `None` or parses as a uuid; `None`
    otherwise -- `CUENTA-BUZON-FUENTE-ID-ECO-2`'s own local check, so a
    malformed `fuente_conectada_id` never reaches Cuenta, which would
    reject the whole heartbeat with a 422 over this one field."""
    if valor is None:
        return None
    try:
        uuid.UUID(valor)
    except (ValueError, AttributeError, TypeError):
        return None
    return valor


def _fuente_estado_a_wire(fuente: FuenteEstadoWire) -> dict[str, object]:
    """Exactly the ten fields `buzon-estado-a-cuenta-v1.md` names -- never
    a subject, a sender, a token, or the unmasked address."""
    return {
        "fuente_id": fuente.fuente_id,
        "proveedor": fuente.proveedor,
        "direccion_enmascarada": enmascarar_direccion(fuente.direccion),
        "etiqueta": fuente.etiqueta,
        "origen": fuente.origen,
        "ultimo_paso_en": fuente.ultimo_paso_en,
        "vistos": fuente.vistos,
        "reenviados": fuente.reenviados,
        "alerta": fuente.alerta,
        "fuente_conectada_id": _id_fuente_conectada_valido_para_wire(fuente.fuente_conectada_id),
    }


@dataclass(frozen=True)
class PaginaPersonas:
    """One page of `GET /servicio/fuentes`'s own listing -- every person's
    `sub`, never anything else about them (invariant 2: no email, no name).
    `siguiente` is the cursor for the next page, `None` on the last one."""

    personas: tuple[str, ...]
    siguiente: str | None


class CuentaClient:
    def __init__(
        self,
        *,
        url_base: str,
        client_id: str,
        client_secret: str,
        # BUZON-VARIAS-PERSONAS-1 -- `None` for the shared client this
        # connector builds to list every person and pull/post on their
        # behalf (`cli._construir_cliente_cuenta_multi`): every method
        # below that acts on ONE person takes that person's own `sub` as a
        # call-time argument instead. The configured person's own client
        # (`cli._construir_cliente_cuenta`) keeps passing a real `sub` here,
        # unchanged, and every method's own `sub` parameter then defaults
        # to it -- today's single-person callers never pass `sub` at all.
        sub: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._sub = sub
        self._cliente = httpx.Client(
            base_url=url_base,
            transport=transport,
            auth=(client_id, client_secret),
            timeout=temporizadores.TIMEOUT_HTTPX,
        )

    def cerrar(self) -> None:
        self._cliente.close()

    def _sub_efectivo(self, sub: str | None) -> str:
        sub_efectivo = sub if sub is not None else self._sub
        assert sub_efectivo is not None, "CuentaClient built with sub=None needs a call-time sub"
        return sub_efectivo

    def listar_fuentes(self, *, sub: str | None = None) -> list[FuenteCuenta]:
        try:
            respuesta = self._cliente.get(RUTA_SERVICIO_FUENTES.format(sub=self._sub_efectivo(sub)))
        except httpx.TransportError as exc:
            raise CuentaPullError(clase_excepcion=type(exc).__name__) from exc
        if respuesta.status_code != 200:
            raise CuentaPullError(http_status=respuesta.status_code)
        # BUZON-PERSONAS-RESPUESTA-RARA-1 -- a 200 whose body does not
        # have this shape is this call's own failure, never a `.get`
        # default that marks every other source inactive underneath it.
        cuerpo = _cuerpo_objeto_o_falla(respuesta, paso="fuentes")
        filas = _lista_de_objetos_o_falla(cuerpo, "fuentes", paso="fuentes")
        try:
            return [_fuente_cuenta_desde_json(fila) for fila in filas]
        except (KeyError, TypeError, ValueError) as exc:
            # One bad row fails the WHOLE call -- a partial list must
            # never decide who is switched off.
            raise CuentaPullError(paso="fuentes", clase_excepcion=_CLASE_RESPUESTA_INVALIDA) from exc

    def listar_personas(self, *, desde: str | None = None) -> PaginaPersonas:
        """BUZON-VARIAS-PERSONAS-1 -- `GET /servicio/fuentes` (no `{sub}`
        at all, unlike `listar_fuentes` above): every person this client
        (`buzon`) may serve, at most 100 a page. The caller
        (`cli._listar_personas_cuenta`) follows `siguiente` until it comes
        back `None`, and treats a repeated cursor or more than 1,000 pages
        as a FAILED list, never an infinite loop."""
        parametros = {"desde": desde} if desde else None
        try:
            respuesta = self._cliente.get(RUTA_SERVICIO_PERSONAS, params=parametros)
        except httpx.TransportError as exc:
            raise CuentaPullError(paso="personas", clase_excepcion=type(exc).__name__) from exc
        if respuesta.status_code != 200:
            raise CuentaPullError(paso="personas", http_status=respuesta.status_code)
        # BUZON-PERSONAS-RESPUESTA-RARA-1 -- same shape failure as
        # `listar_fuentes` above: a malformed body never reads as "nobody
        # left", which would inactivate every source this pass.
        cuerpo = _cuerpo_objeto_o_falla(respuesta, paso="personas")
        filas = _lista_de_objetos_o_falla(cuerpo, "personas", paso="personas")
        personas = tuple(
            _texto_no_vacio_o_falla(fila.get("sub"), paso="personas") for fila in filas
        )
        siguiente = cuerpo.get("siguiente")
        if siguiente is not None:
            siguiente = _texto_no_vacio_o_falla(siguiente, paso="personas")
        return PaginaPersonas(personas=personas, siguiente=siguiente)

    def crear_asercion(self, *, sub: str) -> str:
        """BUZON-VARIAS-PERSONAS-1 -- `POST /servicio/aserciones`: a
        short-lived (60 seconds), single-use JWT this connector sends to
        Finanzas as `X-Duna-Asercion` instead of its own bearer token, when
        posting on behalf of a person other than the one configured by
        `BUZON_CUENTA_SUB`. Never cached, stored or logged -- the caller
        (`finanzas.FinanzasClient.enviar_entrada`) asks for a fresh one
        right before every POST attempt, including in-pass retries.

        Raises `CuentaPullError(paso="aserciones", ...)` on anything but a
        200, or a transport failure -- the caller classifies `http_status`
        (403 `sin_acceso`, 404 `persona_no_encontrada` -- this one person's
        own Finanzas access; 401, 422 `audiencia_no_permitida` -- Cuenta
        refusing this CLIENT; anything else, including a transport failure
        -- transient) rather than this client guessing what each one means
        for the pass."""
        try:
            respuesta = self._cliente.post(
                RUTA_SERVICIO_ASERCIONES, json={"sub": sub, "audiencia": AUDIENCIA_FINANZAS_BUZON}
            )
        except httpx.TransportError as exc:
            raise CuentaPullError(paso="aserciones", clase_excepcion=type(exc).__name__) from exc
        if respuesta.status_code != 200:
            raise CuentaPullError(paso="aserciones", http_status=respuesta.status_code)
        # BUZON-PERSONAS-RESPUESTA-RARA-1 -- a malformed `asercion` is
        # transient for the one source that attempted this (email kept,
        # cursor not moved), never a crash that skips the pass's own
        # cleanup and heartbeat.
        cuerpo = _cuerpo_objeto_o_falla(respuesta, paso="aserciones")
        return _texto_no_vacio_o_falla(cuerpo.get("asercion"), paso="aserciones")

    def enviar_estado(
        self, fuentes: list[FuenteEstadoWire], *, enviado_en: datetime.datetime, sub: str | None = None
    ) -> None:
        """`POST /servicio/buzon/estado/{sub}` -- one heartbeat carrying
        `fuentes`' FULL current set, per `buzon-estado-a-cuenta-v1.md`.
        Raises `CuentaPullError(paso="estado", ...)` on anything but a 204;
        `cli.py` is the one caller, and it never lets this stop a pass.

        CUENTA-BUZON-FUENTE-ID-ECO-2 -- a `fuente_conectada_id` that fails
        the local uuid check is sent as `null`, counted here and logged in
        one count-only line, never as content: never the id itself, an
        address, or a token."""
        invalidos = sum(
            1
            for f in fuentes
            if f.fuente_conectada_id is not None
            and _id_fuente_conectada_valido_para_wire(f.fuente_conectada_id) is None
        )
        if invalidos:
            print(f"cuenta: fuente_conectada_id invalido omitidos={invalidos}", file=sys.stderr)
        cuerpo = {
            "fuentes": [_fuente_estado_a_wire(f) for f in fuentes],
            "enviado_en": registro.formato_fecha_utc(enviado_en),
        }
        try:
            respuesta = self._cliente.post(
                RUTA_SERVICIO_ESTADO.format(sub=self._sub_efectivo(sub)), json=cuerpo
            )
        except httpx.TransportError as exc:
            raise CuentaPullError(paso="estado", clase_excepcion=type(exc).__name__) from exc
        if respuesta.status_code != ESTADO_HTTP_OK:
            raise CuentaPullError(paso="estado", http_status=respuesta.status_code)

    def enviar_confirmacion_reenvio(self, *, codigo: str, desde: str, sub: str | None = None) -> None:
        """BUZON-REENVIO-RECEPTOR-1 -- `RUTA_SERVICIO_REENVIO_CONFIRMACION`
        above, restated verbatim from `contracts/reenvio-entrada-v1.md`.
        `codigo` is the confirmation code `reenvio.py` extracted from
        Gmail's own forwarding-confirmation email; `desde` is the
        `reenvio` source's own token (never a credential, never message
        content beyond the code itself, which Gmail already put in a
        message addressed to this connector's own forwarding inbox).

        Raises `CuentaPullError(paso="confirmacion", ...)` on anything but
        a 204 or a transport failure -- `reenvio.py` is the one caller, and
        it never lets this stop a pass: a failure here leaves the
        triggering object in `pendientes/`, retried next pass, exactly like
        every other Cuenta Duna call this connector makes.

        UNVERIFIED against CUENTA-API-FUENTE-REENVIO-1's own merged route
        (a sibling slice, building in parallel) -- the success status this
        checks for (204, mirroring `enviar_estado`'s own) is this slice's
        best-effort guess at that route's own contract, not a confirmed
        fact; see this slice's own ledger entry for the follow-up to
        re-check once that slice merges."""
        try:
            respuesta = self._cliente.post(
                RUTA_SERVICIO_REENVIO_CONFIRMACION.format(sub=self._sub_efectivo(sub)),
                json={"codigo": codigo, "desde": desde},
            )
        except httpx.TransportError as exc:
            raise CuentaPullError(paso="confirmacion", clase_excepcion=type(exc).__name__) from exc
        if respuesta.status_code != ESTADO_HTTP_OK:
            raise CuentaPullError(paso="confirmacion", http_status=respuesta.status_code)

    def consultar_remitente_reenvio(self, *, remitente: str, sub: str | None = None) -> str:
        """BUZON-REENVIO-REMITENTE-1 -- `RUTA_SERVICIO_REENVIO_REMITENTE`
        above, the gate `contracts/reenvio-entrada-v1.md` names as
        "who may post": `remitente` is the message's own FORWARDING
        mailbox (`reenvio.extraer_remitente_reenvio`), never the bank
        inside it, which `reglas.coincide` already matched before this is
        ever called. Returns `ESTADO_REMITENTE_CONFIRMADO` (this forwarding
        mailbox is the one already on file, or the first ever seen for this
        address) or `ESTADO_REMITENTE_POR_CONFIRMAR` (a different one --
        `reenvio.py` must hold the message rather than post it).

        Raises `CuentaPullError(paso="remitente", ...)` on a transport
        failure, anything but a 200, or a 200 whose `estado` is neither of
        the two the wire names -- `reenvio.py` is the one caller, and it
        fails this CLOSED (nothing posted, the object stays in
        `pendientes/` for the next pass to retry), never open."""
        try:
            respuesta = self._cliente.post(
                RUTA_SERVICIO_REENVIO_REMITENTE.format(sub=self._sub_efectivo(sub)),
                json={"remitente": remitente},
            )
        except httpx.TransportError as exc:
            raise CuentaPullError(paso="remitente", clase_excepcion=type(exc).__name__) from exc
        if respuesta.status_code != 200:
            raise CuentaPullError(paso="remitente", http_status=respuesta.status_code)
        # BUZON-PERSONAS-RESPUESTA-RARA-1 -- a body that is not JSON, or
        # not a JSON object, must keep failing this gate CLOSED exactly
        # like an unrecognised `estado` already does, never raise past
        # `CuentaPullError` uncaught.
        cuerpo = _cuerpo_objeto_o_falla(respuesta, paso="remitente")
        estado = cuerpo.get("estado")
        if estado not in (ESTADO_REMITENTE_CONFIRMADO, ESTADO_REMITENTE_POR_CONFIRMAR):
            raise CuentaPullError(paso="remitente", http_status=respuesta.status_code)
        return estado
