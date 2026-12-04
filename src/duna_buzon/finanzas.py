"""The Finanzas client -- `POST /buzon/entradas`, buzon-v1. THE WIRE IS
FINANZAS' CODE, NOT THIS MODULE: every field name and status code below was
read from `../finanzas/duna-finanzas-api` at `main` `9b9464e`
(`docs/buzon.md`, `src/duna_finanzas/web/buzon/router.py`,
`src/duna_finanzas/web/buzon/schemas.py`), never guessed.

Multipart: a `meta` form part (a JSON string -- `fuente`, `id_externo`,
`remitente`, `asunto`, `recibido_en`, `cuerpo_texto`, and, behind
`Config.enviar_origen` only (`BUZON-ORIGEN-WIRE-1`), `origen` -- no other
key, since `EntradaBuzonMeta.model_config = {"extra": "forbid"}` answers
`422` for one) plus up to 10 `archivos` file parts, `Authorization: Bearer
<FINANZAS_BUZON_TOKEN>`. `httpx.Client` is constructed once, over `base_url`
from `Config.url_finanzas`, already refused non-loopback by `config.py`.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R: before this slice, ONE transient
reply from Finanzas (a transport failure, 408, 429, or any 5xx) stopped the
WHOLE pass immediately -- `graph.py`'s own LIST call already retries that
exact class twice, in-pass, with backoff, before giving up (BUZON-GRAPH-
TIMEOUT-1/502-1), but this POST never did, so a single momentary blip (one
dropped packet, one slow GC pause on Finanzas) threw away the rest of a
source's backlog for this pass, every time, even though the next attempt
would very likely have succeeded. `enviar_entrada` now retries that SAME
transient class, in-pass, with the identical budget and backoff shape
(`_REINTENTOS_MAXIMOS`, `_ESPERAS_BASE_SEGUNDOS`, `_ESPERA_MAXIMA_SEGUNDOS`,
`Retry-After` honoured the same way) -- only after exhausting it does this
still return `estado="retry"` and let `sincronizar.py` stop the pass exactly
as before. Safe to resend byte for byte: `archivos` is already plain
`bytes` (`adjuntos.ArchivoMultipart`), never a stream a first attempt could
exhaust, and a retried POST that Finanzas actually processed the first time
(the response was lost, not the request) comes back `200 duplicated` --
Finanzas' own `id_externo` dedup, already relied on for the cuenta/local
overlap (README, "Re-forwarding mail already sent") -- never a second
stored entry. 401, 413 and 422 are never retried, and neither is any other
permanent rejection: those are a real auth failure or a defect worth
stopping on immediately, not a condition a resend could fix.
"""

from __future__ import annotations

import datetime
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

import httpx

from duna_buzon import temporizadores
from duna_buzon.adjuntos import ArchivoMultipart, construir_partes_multipart
from duna_buzon.config import Config
from duna_buzon.limites import FuenteWire

RUTA_ENTRADAS = "/buzon/entradas"

Estado = Literal[
    "forwarded", "duplicated", "unauthorized", "retry", "rejected", "rechazo_permanente"
]

# 401, 413 and 422 are handled on their own; every other 4xx is a permanent
# rejection (`rechazo_permanente`), never retried. 408 and 429 stay transient,
# alongside every 5xx and a transport failure.
_ESTADOS_4XX_TRANSITORIOS = frozenset({408, 429})

# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R -- the same retry budget and
# backoff shape `graph.py` already uses for its own transient class
# (`_REINTENTOS_MAXIMOS`, `_ESPERAS_BASE_SEGUNDOS`, `_ESPERA_MAXIMA_
# SEGUNDOS`), kept as this module's own constants rather than imported --
# every provider in this codebase already owns its own copy of this shape
# (`gmail.py`, `zoho.py`, `cliente_imap.py`), never a shared one.
_REINTENTOS_MAXIMOS = 2
_ESPERAS_BASE_SEGUNDOS: tuple[float, ...] = (1.0, 4.0)
_ESPERA_MAXIMA_SEGUNDOS = 30.0


def _es_transitorio(status_code: int) -> bool:
    """Exactly the status set that falls through to `estado="retry"` below
    -- 408/429, or any 5xx. Kept as one predicate so the retry loop and the
    final classification can never drift apart."""
    return status_code in _ESTADOS_4XX_TRANSITORIOS or 500 <= status_code < 600


def _espera_retry_after(respuesta: httpx.Response) -> float | None:
    """The response's own `Retry-After`, in seconds, capped at
    `_ESPERA_MAXIMA_SEGUNDOS` -- `None` when the header is absent or not a
    plain integer (mirrors `graph.py`'s own `_espera_retry_after`)."""
    valor = respuesta.headers.get("Retry-After")
    if valor is None:
        return None
    try:
        segundos = float(valor)
    except ValueError:
        return None
    return min(segundos, _ESPERA_MAXIMA_SEGUNDOS)


@dataclass(frozen=True)
class ResultadoEnvio:
    estado: Estado
    id_entrada: str | None = None
    adjuntos_omitidos: int | None = None
    codigo_http: int | None = None
    clase_excepcion: str | None = None


@dataclass(frozen=True)
class MetaEntrada:
    """The `meta` form part's own fields -- these six keys, in
    `EntradaBuzonMeta`'s own names, plus the optional seventh (`origen`);
    no other key, or the wire answers `422`.

    `fuente` is the CHANNEL, not a source's own identity: always
    `"correo"` (`limites.FUENTE_CORREO`) for every mail source, Microsoft or
    IMAP alike. `BUZON-FUENTES-ESQUEMA-1` briefly sent `"<proveedor>:<id>"`
    here instead, which Finanzas' own `Literal["correo", "sms",
    "notificacion"]` (`limites.FuenteWire`, mirrored from
    `src/duna_finanzas/web/buzon/schemas.py:37`) would answer `422` to on
    every entry -- fixed by `BUZON-FUENTE-WIRE-CORREO-1`.

    `origen` IS `fuentes.FuenteConfig.etiqueta_registro` -- a source's own
    identity -- sent on the wire only when the caller passes it
    (`BUZON-ORIGEN-WIRE-1`, behind `Config.enviar_origen`). `None` (the
    default, and every caller before this slice) omits the key entirely,
    rather than sending it as JSON `null`: `EntradaBuzonMeta`'s
    `extra="forbid"` answers `422` to an unknown key regardless of its
    value, and before Finanzas Release 37 deploys `origen` is an unknown
    key."""

    fuente: FuenteWire
    id_externo: str
    remitente: str
    asunto: str | None
    recibido_en: datetime.datetime
    cuerpo_texto: str | None
    origen: str | None = None

    def como_json(self) -> str:
        datos: dict[str, object] = {
            "fuente": self.fuente,
            "id_externo": self.id_externo,
            "remitente": self.remitente,
            "asunto": self.asunto,
            "recibido_en": self.recibido_en.isoformat(),
            "cuerpo_texto": self.cuerpo_texto,
        }
        if self.origen is not None:
            datos["origen"] = self.origen
        return json.dumps(datos)


class FinanzasClient:
    def __init__(
        self,
        config: Config,
        *,
        transport: httpx.BaseTransport | None = None,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token = config.finanzas_token
        self._cliente = httpx.Client(
            base_url=config.url_finanzas, transport=transport, timeout=temporizadores.TIMEOUT_HTTPX
        )
        self._dormir = dormir
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R -- total in-pass retries
        # this client has performed so far, across every entry it has sent.
        # Not currently surfaced in `estado`/`historial.jsonl` (those read a
        # SOURCE's own `reintentos`, via `getattr(proveedor, ...)`, while one
        # `FinanzasClient` is shared across every active source for the
        # whole pass -- folding this count into that per-source field would
        # misattribute it); kept here mainly so a test can prove a retry
        # actually happened, not only that the final classification held.
        self.reintentos_usados = 0

    def cerrar(self) -> None:
        self._cliente.close()

    def enviar_entrada(
        self, meta: MetaEntrada, archivos: Sequence[ArchivoMultipart]
    ) -> ResultadoEnvio:
        partes = construir_partes_multipart(archivos)
        intento = 0
        while True:
            try:
                respuesta = self._cliente.post(
                    RUTA_ENTRADAS,
                    data={"meta": meta.como_json()},
                    files=partes,
                    headers={"Authorization": f"Bearer {self._token}"},
                )
            except httpx.TransportError as exc:
                if intento >= _REINTENTOS_MAXIMOS:
                    return ResultadoEnvio(estado="retry", clase_excepcion=type(exc).__name__)
                self._dormir(_ESPERAS_BASE_SEGUNDOS[intento])
                self.reintentos_usados += 1
                intento += 1
                continue

            if _es_transitorio(respuesta.status_code) and intento < _REINTENTOS_MAXIMOS:
                espera = _espera_retry_after(respuesta)
                if espera is None:
                    espera = _ESPERAS_BASE_SEGUNDOS[intento]
                self._dormir(espera)
                self.reintentos_usados += 1
                intento += 1
                continue
            break

        if respuesta.status_code in (200, 201):
            cuerpo = respuesta.json()
            return ResultadoEnvio(
                estado="duplicated" if respuesta.status_code == 200 else "forwarded",
                id_entrada=cuerpo["id"],
                adjuntos_omitidos=cuerpo["adjuntos_omitidos"],
                codigo_http=respuesta.status_code,
            )
        if respuesta.status_code == 401:
            return ResultadoEnvio(estado="unauthorized", codigo_http=401)
        if respuesta.status_code in (413, 422):
            return ResultadoEnvio(estado="rejected", codigo_http=respuesta.status_code)
        if (
            400 <= respuesta.status_code < 500
            and respuesta.status_code not in _ESTADOS_4XX_TRANSITORIOS
        ):
            # Any other 4xx (400, 403, 404, 405, ...): Finanzas rejected the
            # request outright, not a transient condition -- never retried.
            return ResultadoEnvio(estado="rechazo_permanente", codigo_http=respuesta.status_code)
        # 408, 429, 503, any other 5xx: a transient server condition -- the
        # next timer run retries, cursor unmoved.
        return ResultadoEnvio(estado="retry", codigo_http=respuesta.status_code)
