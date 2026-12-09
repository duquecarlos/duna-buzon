"""The four commands -- `entrar`, `sincronizar`, `estado`, `fuentes` -- wired
to one `Config` and iterating `fuentes.py`'s own per-source layout.
`__main__.py` is the thin argument-parsing shell around this module.

`sincronizar` ALSO pulls every source Carlos connected through Cuenta Duna
(`_pull_fuentes_cuenta`, `BUZON-FUENTES-PULL-1`) before running the pass:
one `GET /servicio/fuentes/{sub}` against `cuenta.py`'s `CuentaClient`,
refreshing each returned source's `fuente.json` (never its credential --
Cuenta sources have none on disk) and marking any Cuenta-origin source no
longer returned as inactive. A failed or unconfigured pull is not an
error: it is logged in one count-only line and every LOCAL source still
runs exactly as before this slice.

`sincronizar` ALSO pushes, at the very END of the pass, one heartbeat per
owner sub to Cuenta Duna (`_enviar_estado_a_cuenta`, `BUZON-ESTADO-A-
CUENTA-1`): `POST /servicio/buzon/estado/{sub}` carrying the FULL current
set of this person's own sources, so Cuenta can show every mailbox that
reaches the person's books, with where it is connected. Off by default
(`Config.enviar_estado_cuenta`, `BUZON_ENVIAR_ESTADO_CUENTA`) until
Cuenta's own receiver is live; a failed or unconfigured push is, like the
pull above, never an error for the pass.

A SUCCESSFUL pull or push now also prints one count-only line of its own
(`BUZON-CUENTA-PULL-VISIBLE-1`) -- `cuenta: pull ok fuentes=<n>
inactivadas=<m>` / `cuenta: estado enviado fuentes=<n> http=<code>` --
never a URL, a sub, an email, a token or a source address, and persists the
same facts with their timestamp into `cuenta_estado.json` (directly under
`config.directorio_datos`, never per-source). `comando_estado` reads that
file back, so `duna-deploy-buzon status` (which already runs `python -m
duna_buzon estado`) can finally tell "linked and working" from "never
called", without any change to the entry script itself.

The mail-silence alert (BUZON-ALERTA-SILENCIO-1) is itself split in two
(BUZON-SILENCIO-SIN-CORREO-NUEVO-1), through `_entrada_silencio`: when
every read folder's own UIDNEXT has stayed exactly what it was at the
start of the silent window, the provider itself has nothing new, and
`estado`/`alertas` print an INFO line rather than an ALERTA -- a low-
volume mailbox going quiet for a few days is not a fault to chase. The
ALERTA stays, with its own remedy, whenever the provider DID move (or its
own folder data could not be measured at all) while Buzon forwarded
nothing: that is still exactly the "reglas excluding everything" or
"account stopped receiving mail" case this alert exists to catch. Gmail
and Graph get this SAME split (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1), through
the SAME comparison, fed by their own dedicated per-pass marker call
(`medir_marca_buzon`, called above, right after `ejecutar_pasada`) rather
than a free byproduct of `listar_mensajes` the way IMAP's UIDNEXT is.

`comando_sincronizar`'s own `for fuente in activas:` loop now has a per-source
boundary of its own (`BUZON-CLI-PER-SOURCE-CATCHALL-1`, closing
`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D`'s own follow-up 2): any exception
neither `_ejecutar_una_fuente` nor `_ejecutar_una_fuente_reenvio` already
catches -- rules loading, a cursor read, a token-cache read, building the
provider, or anything else outside `ejecutar_pasada`'s own per-message loop
(BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D) -- is recorded as THAT source's own
failed pass (one `estado.json` line, one `historial.jsonl` entry,
`leyo_buzon=False`, the exception's own CLASS name, never its message:
`parada=error inesperado=<ClassName>`) and the loop moves to the next source,
exactly like every other stop reason already does. `KeyboardInterrupt`/
`SystemExit` are `BaseException`, never `Exception`, so they still stop the
whole run unchanged. `_estado_wire_para` reads this same shape too: a source
whose most recent retained pass stopped this new way reports the contract's
OTHER alerta member (`alerta="error"`, `cuenta.AlertaEstadoWire`,
`cuenta.py:92`) on the Cuenta heartbeat -- nothing in this connector had ever
sent that value before. The pass's own exit code needed no change at the
time: `comando_sincronizar` then returned `1` whenever any source's own
`motivo` was not `None`, and this new stop reason was exactly that, so
`duna-buzon.timer`/alerting on the host already noticed. BUZON-ESTADO-
UNIDAD-HONESTA-1 later narrowed that rule -- `comando_sincronizar`'s own
docstring and the module's bottom section describe the rule as it stands
now -- but an `error inesperado=...` stop is still never one of the two
kinds that rule treats as already alerted, so it still exits 1, unchanged.

A source stopped on a PERMANENT Finanzas rejection (400/403/404/405) gets
its own visibility the same way (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A`):
before this slice, `estado`'s own `parada=finanzas enviar http=...` line and
the matching stderr line were the ONLY place this ever showed -- `alertas
--json` (what Main's hub check actually reads) and the Cuenta heartbeat both
stayed silent, because this never looks like an auth failure (no credential
is involved) and never looks like a quiet mailbox either (the source keeps
"seeing" the one stuck message every pass, since the cursor is frozen on it,
so `ultimo_visto_en` keeps moving and the silence alert never fires). Yet a
permanent rejection never heals on its own: the cursor (or, for `reenvio`,
the object in `pendientes/`) never advances past it, so every message or
object queued behind it is blocked, forever, with no automated signal
reaching Carlos at all unless he reads the raw journal by hand. `historial.
RegistroPasada.rechazo_permanente`, persisted directly by `_agregar_
historial`'s own caller from `ResultadoPasada`/`ResultadoPasadaReenvio`'s own
`detenida_por_rechazo_permanente` (the same "persist the fact at the one
place that knows" convention `leyo_buzon` already set), now drives
`_entrada_rechazo_permanente`: a new `estado` ALERTA line, a new `"tipo":
"rechazo_permanente"` entry in `alertas --json`, and -- reusing the
contract's already-agreed `alerta="error"` value, never a new wire member --
the Cuenta heartbeat too. Deliberately no time threshold, unlike the auth or
silence alerts: a permanent rejection is already final the moment it
happens, not merely at risk of becoming one.

A message a provider ISOLATES -- its own FETCH or parse failing
deterministically, never reaching Finanzas at all -- gets a visibility of
its own too (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG`): before this
slice, `omitidos_por_error_proveedor` was printed in `estado`'s own line
and folded into `historial.jsonl`'s `omitidos` total, and nowhere else --
the SAME message is retried, and re-skipped, on every later pass forever
(the cursor can never advance past one that keeps failing), yet nothing
ever escalated, however many passes that ran for. `alerta.py`'s new
`aislados.json` now counts CONSECUTIVE passes where this source's own
`omitidos_por_error_proveedor` was nonzero, written every pass by
`_ejecutar_una_fuente` (`0` the moment a pass has none -- "a success
clears the count"); `UMBRAL_AISLADOS_CONSECUTIVOS` or more drives a new
`estado` ALERTA line, a new `"tipo": "mensaje_aislado"` entry in `alertas
--json`, and -- reusing the SAME already-agreed `alerta="error"` value
`rechazo_permanente` above already sends, never a new wire member -- the
Cuenta heartbeat too. The message itself keeps being retried exactly as
before; this only makes the fact that it is stuck visible to a person.

A source that keeps hitting the SAME Finanzas-specific transient failure
also gets a visibility of its own now (`BUZON-SIGUIENTE-SEGUIMIENTO-
2026-12-04-AH`, mirroring the isolated-message alert just above it): before
this slice, `finanzas.FinanzasClient.enviar_entrada` already retried a
transport failure, a 408, a 429 or any 5xx in-pass (`BUZON-SIGUIENTE-
SEGUIMIENTO-2026-12-04-R`), but once THAT budget was exhausted the pass
simply stopped (`estado` printed `finanzas enviar http=...`/`finanzas
enviar error=...`, the same line a permanent rejection also prints) with no
escalation anywhere else -- a source whose every pass keeps losing to the
SAME transient condition, forever, read identically to one that hit it
once and then recovered. `sincronizar.ResultadoPasada`/`reenvio.
ResultadoPasadaReenvio` now carry a SEPARATE flag,
`detenida_por_error_transitorio_finanzas` -- a subset of the existing
`detenida_por_error_transitorio`, `True` only for THIS specific cause,
never for a provider-side `ProveedorErrorTransitorio`, an R2 problem, or
Cuenta Duna being unreachable while confirming a `reenvio` sender, each of
which already stops the pass the same way for a reason a Finanzas-side
remedy would not fix. `alerta.py`'s new `finanzas_transitorio.json` counts
CONSECUTIVE passes this flag was set, written every pass by both
`_ejecutar_una_fuente` and `_ejecutar_una_fuente_reenvio` (`0` the moment a
pass does not stop this way -- the same "a success, or an unrelated stop,
both clear the count" rule `aislados.json` already set);
`UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS` or more drives a new `estado`
ALERTA line, a new `"tipo": "finanzas_transitorio"` entry in `alertas
--json`, and -- reusing the SAME already-agreed `alerta="error"` value,
never a new wire member, for an ordinary source only (a `reenvio` source
has no heartbeat row at all, unchanged) -- the Cuenta heartbeat too. Carlos
now has a signal that points at FINANZAS, not at the mailbox or at Buzon
itself, when this is what is actually stuck.

`aislados.json` above had a real bug (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-
AO`): it counted CONSECUTIVE passes with at least one isolated message,
whichever message that was each time, so a source whose isolated message
changed every pass (five different malformed rows on five different passes,
never the same one twice) read EXACTLY like one truly wedged retrying and
re-skipping the SAME message forever -- and once a source crossed the
threshold, a DIFFERENT message newly failing kept the alert alive even after
the ORIGINAL message had long since recovered. `alerta.py`'s new `mensajes_
aislados.json` tracks the streak per the provider's own STABLE message id
instead (`alerta.py`'s own docstring has the exact shape); `_ejecutar_una_
fuente` now writes `aislados.json` as the MAXIMUM of those per-message
streaks, so every existing reader (`estado`, `alertas --json`, the Cuenta
heartbeat) keeps the same threshold and the same wire value, now measuring
the right thing. `alertas --json`'s own `"tipo": "mensaje_aislado"` entry
gained one new field, `mensajes`, naming which id(s) are actually the ones
past the threshold -- every existing field is untouched.
"""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from duna_buzon import alerta as modulo_alerta
from duna_buzon import auth, credencial_imap, cripto
from duna_buzon import bloqueo as modulo_bloqueo
from duna_buzon import cursor as modulo_cursor
from duna_buzon import fuentes as modulo_fuentes
from duna_buzon import historial as modulo_historial
from duna_buzon import registro
from duna_buzon.cliente_imap import ClienteImap, ClienteImapError, ClienteImapErrorTransitorio
from duna_buzon.config import Config
from duna_buzon.cuenta import ESTADO_HTTP_OK, CuentaClient, CuentaPullError, FuenteEstadoWire
from duna_buzon.finanzas import FinanzasClient
from duna_buzon.fuentes import FuenteConfig, FuenteInvalidaError
from duna_buzon.graph import GraphClient, GraphError
from duna_buzon.limites import LIMITE_ORIGEN
from duna_buzon.proveedor import construir_proveedor
from duna_buzon.r2 import R2Client, R2Error
from duna_buzon.reenvio import (
    DIAS_RETENCION_REVOCADO,
    ResultadoPasadaReenvio,
    ejecutar_pasada_reenvio,
    eliminar_pendientes_revocado,
)
from duna_buzon.reglas import Reglas, ReglasInvalidasError, cargar_reglas, parsear_reglas, reglas_aceptar_todo
from duna_buzon.sincronizar import Contadores, ejecutar_pasada

NOMBRE_ARCHIVO_REGLAS = "reglas.json"
NOMBRE_ARCHIVO_ESTADO = "estado.json"

# BUZON-CUENTA-PULL-VISIBLE-1 -- one file, directly under
# `config.directorio_datos` (never per-source: the pull and the heartbeat
# are each ONE call per pass, covering every source at once), holding only
# the two keys `_actualizar_cuenta_estado` ever writes -- a timestamp and
# plain counts, never a URL, a sub, an email or a token. `duna-deploy-buzon
# status` already runs `python -m duna_buzon estado`, so `comando_estado`
# reading this file is enough to make it visible there too; no change to
# the entry script itself.
NOMBRE_ARCHIVO_CUENTA_ESTADO = "cuenta_estado.json"

# `estado`'s own default when `--pasadas` is not given -- enough to see a
# trend without flooding a normal terminal; `--pasadas N` widens this, up to
# `historial.CAPACIDAD`.
PASADAS_PREDETERMINADAS = 5

# BUZON-ORIGEN-WIRE-1 -- a manual (`agregar-fuente`) source id longer than
# this is refused at add time, well under `limites.LIMITE_ORIGEN` (64) once
# combined with its provider prefix ("imap:"), so `etiqueta_registro` never
# needs the >64 fallback below for a source this connector itself created.
LIMITE_ID_FUENTE_AGREGAR = 48

# BUZON-CURSOR-REBOBINAR-CLI-1 -- `rebobinar-cursor` refuses a date more
# than this many days before now: a named constant, never a magic number.
LIMITE_REBOBINAR_DIAS = 90

# BUZON-CLI-PER-SOURCE-CATCHALL-1 -- the stop-reason prefix `comando_
# sincronizar`'s own per-source boundary writes for an exception neither
# `_ejecutar_una_fuente` nor `_ejecutar_una_fuente_reenvio` already caught.
# Never added to `_PREFIJOS_PASADA_SIN_LECTURA` below (that list is closed,
# read-only) -- `leyo_buzon=False` is set directly at this prefix's one call
# site instead, so that legacy fallback never needs to learn this new shape.
PREFIJO_ERROR_INESPERADO = "error inesperado="

# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG -- a message a provider
# isolates (`omitidos_por_error_proveedor`) is retried, and re-skipped, on
# every later pass with no escalation at all until this many CONSECUTIVE
# passes in a row have each isolated at least one message
# (`alerta.cargar_aislados_consecutivos`). Named, not a magic number: one
# pass is very plausibly a one-off blip (a message that arrived mid-FETCH,
# a transient server hiccup this provider's own retry already absorbs
# elsewhere); three in a row is long past that and means a human needs to
# look, not more automatic retries -- the same reasoning `alerta_auth_
# horas`/`alerta_silencio_horas` already apply to their own alerts, as a
# count of passes instead of hours since this condition has no natural
# clock of its own (a source can run every few minutes or once a day).
UMBRAL_AISLADOS_CONSECUTIVOS = 3

# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO -- the shared identity used for an
# isolated message a provider counted (`omitidos_por_error_proveedor`) but gave
# no id of its own for (none does, today -- `getattr(proveedor, "mensajes_
# aislados", [])`'s own default protects a future one). Never hashed (see
# `_huella_mensaje_aislado` below): it carries no provider identity at all, so
# there is nothing in it invariant 2 could ever apply to.
_ID_AISLADO_SIN_IDENTIDAD = "_sin_identidad"

# BUZON-VARIAS-PERSONAS-1 -- `_listar_personas_cuenta`'s own ceiling on
# `GET /servicio/fuentes`'s own pagination: a repeated `siguiente` or more
# pages than this is a FAILED list (never trusted enough to inactivate
# anyone), never an infinite loop.
LIMITE_PAGINAS_PERSONAS = 1000


def _huella_mensaje_aislado(id_bruto: str) -> str:
    """A provider's own raw message id (a Gmail/Graph/Zoho message id, or
    `ClienteImap`'s own `<carpeta>:<uidvalidity>:<uid>`) never crosses this
    boundary as-is -- invariant 2 (`CLAUDE.md`) forbids printing or logging a
    Graph message id, or any provider's own equivalent, ANYWHERE in this
    codebase, and `alertas --json`'s own `mensajes` field (`_entrada_mensaje_
    aislado` below) prints exactly the identity this function returns. A
    SHA-256 digest is a stable identity for the SAME message across passes --
    the one thing this slice's own tracking needs -- while revealing nothing
    about the message itself and, unlike the raw id, giving nobody a key they
    could use to fetch the real message back from the provider's own API.
    `identidad.py`'s own `identidad_de_contenido` already set this exact
    convention (a full, untruncated SHA-256 hex digest) for a different
    purpose (Finanzas dedupe); this reuses it rather than inventing a second
    one."""
    return hashlib.sha256(id_bruto.encode("utf-8")).hexdigest()

# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- the same reasoning as
# `UMBRAL_AISLADOS_CONSECUTIVOS` above, applied to a source whose pass
# stops on the SAME Finanzas-specific transient condition
# (`detenida_por_error_transitorio_finanzas`) pass after pass: one is very
# plausibly a one-off blip Finanzas' own in-pass retry already very nearly
# absorbed (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R`); this many in a row
# means Finanzas itself, not this mailbox, needs a human to look.
UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS = 3

# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP -- Carlos's own business runs on
# Bogota time, not UTC's; Colombia has used a fixed UTC-05:00 offset with no
# DST since 1993, so a plain `timezone` (never `zoneinfo`, which needs a
# `tzdata` package this project does not otherwise depend on) is exact and
# needs no external time-zone database on any host this runs on, including
# this one. `total_diario.json`'s own `fecha` is keyed by this, below.
ZONA_NEGOCIO = datetime.timezone(datetime.timedelta(hours=-5), name="America/Bogota")


def _ahora() -> datetime.datetime:
    """BUZON-GRAPH-TIMEOUT-1 -- the one clock read this module does, so a
    test can pin it with `monkeypatch.setattr(cli, "_ahora", ...)`."""
    return datetime.datetime.now(datetime.UTC)


def _fecha_negocio(momento: datetime.datetime) -> str:
    """`momento` (an aware UTC datetime, same as every `_ahora()` this
    module reads) as a calendar date in `ZONA_NEGOCIO` -- never UTC's own
    date, which from 19:00 Bogota time onward already reads as tomorrow
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP). The one date `total_diario.
    json` is keyed by."""
    return momento.astimezone(ZONA_NEGOCIO).date().isoformat()


def _comando_entrar_host(id_fuente: str) -> str:
    """The one command a person can actually TYPE on the host to re-run
    `entrar` for one source -- `BUZON-ENTRAR-FUENTE-1`'s own reachable
    form, never python's own `entrar --fuente <id>`. Every remedy that
    asks someone to sign a source in again builds its text from this, so
    the two can never drift apart (BUZON-REMEDIO-COMANDO-HOST-1)."""
    return f"sudo -n /usr/local/sbin/duna-deploy-buzon entrar {id_fuente}"


def _remedio_credencial(fuente: FuenteConfig) -> str:
    """How to reconnect ONE source whose credential has died
    (BUZON-ALERTA-AUTH-1) -- never a token, password or address, only the
    next command to run or where to go. `origen="cuenta"` has no `entrar`
    step here at all: Cuenta Duna owns that reconnect. For a `local`
    source, the command named is `_comando_entrar_host`'s own host form
    (BUZON-REMEDIO-COMANDO-HOST-1), alongside a short why: the sign-in
    expired (microsoft) or the password changed (imap)."""
    if fuente.origen == "cuenta":
        return "reconecte en Cuenta Duna"
    comando = _comando_entrar_host(fuente.id)
    if fuente.proveedor == "microsoft":
        return f"el inicio de sesion expiro: ejecute '{comando}' para firmar"
    assert fuente.proveedor == "imap"
    return f"la contrasena cambio: genere una nueva contrasena de aplicacion, luego ejecute '{comando}'"


def _estado_alerta(
    config: Config, fuente: FuenteConfig, ahora: datetime.datetime
) -> tuple[datetime.datetime, int] | None:
    """`(desde, horas)` when this source's own `auth_fallando_desde` has
    passed `config.alerta_auth_horas`, `None` otherwise -- no marker at
    all, or one still under the threshold. Shared by `estado`, `alertas`
    and `sincronizar`'s own journal line, so all three agree on exactly
    what counts as in alerta."""
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    desde = modulo_alerta.cargar_auth_fallando_desde(directorio)
    if desde is None:
        return None
    transcurrido = ahora - desde
    if transcurrido < datetime.timedelta(hours=config.alerta_auth_horas):
        return None
    horas = int(transcurrido // datetime.timedelta(hours=1))
    return desde, horas


def _estado_silencio(
    config: Config, fuente: FuenteConfig, ahora: datetime.datetime
) -> tuple[datetime.datetime, int] | None:
    """`(desde, horas)` when this source has gone quiet longer than
    `config.alerta_silencio_horas`, `None` otherwise. `desde` is this
    source's own `ultimo_visto_en` (BUZON-ALERTA-SILENCIO-1) when it has
    ever once seen mail; for a source that NEVER has, this falls back to
    `primera_pasada_en` (BUZON-CARPETAS-CONTEO-1) -- the first pass this
    connector ever attempted for it -- so a mailbox that has produced
    nothing from the very start still raises past the threshold instead of
    staying invisible forever. `None` only when this source has never even
    attempted a single pass yet, or one still under the threshold."""
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    desde = modulo_alerta.cargar_ultimo_visto_en(directorio)
    if desde is None:
        desde = modulo_alerta.cargar_primera_pasada_en(directorio)
    if desde is None:
        return None
    transcurrido = ahora - desde
    if transcurrido < datetime.timedelta(hours=config.alerta_silencio_horas):
        return None
    horas = int(transcurrido // datetime.timedelta(hours=1))
    return desde, horas


def _proveedor_sin_cambios(directorio_fuente: str) -> bool:
    """Whether this source's own marker map has the exact same value(s)
    now as it did at the start of the current silence window (BUZON-
    SILENCIO-SIN-CORREO-NUEVO-1) -- `True` only when both maps exist and
    are equal: same folders, same UIDNEXTs for IMAP; one unchanged sentinel
    entry for Gmail/Graph (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1) -- either way,
    nothing new has reached the provider at all. `False` whenever either
    map is missing (no pass has recorded one yet, or that pass's own
    marker call failed) or the maps differ (the provider moved, a folder
    was added or removed, or anything else this comparison cannot vouch
    for) -- "could not measure" and "the provider moved" both fall back to
    today's ALERTA, never to "nothing to check"."""
    base = modulo_alerta.cargar_carpetas_base(directorio_fuente)
    actual = modulo_alerta.cargar_carpetas_actual(directorio_fuente)
    if base is None or actual is None:
        return False
    return base == actual


def _entrada_silencio(
    config: Config, fuente: FuenteConfig, ahora: datetime.datetime
) -> dict[str, object] | None:
    """The one shared silence entry `estado` and `alertas --json` both
    build from (BUZON-SILENCIO-SIN-CORREO-NUEVO-1) -- `None` when this
    source is not past its own silence threshold, otherwise a dict whose
    `tipo` carries the split:
      - `"silencio_info"`: every read folder's own UIDNEXT is unchanged
        since the window started -- nothing new ever reached the
        provider, so there is nothing in Buzon's own reach to check;
        `remedio` is `None`.
      - `"silencio"`: the provider moved (or its own folder data could not
        be measured) while Buzon forwarded nothing -- today's alert, with
        its own remedy."""
    en_silencio = _estado_silencio(config, fuente, ahora)
    if en_silencio is None:
        return None
    desde, horas = en_silencio
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    if _proveedor_sin_cambios(directorio):
        return {
            "fuente": fuente.id,
            "tipo": "silencio_info",
            "desde": registro.formato_fecha_utc(desde),
            "horas": horas,
            "remedio": None,
        }
    return {
        "fuente": fuente.id,
        "tipo": "silencio",
        "desde": registro.formato_fecha_utc(desde),
        "horas": horas,
        "remedio": _remedio_silencio(fuente),
    }


def _remedio_silencio(fuente: FuenteConfig) -> str:
    """Never a token, password or address -- only what to go check: the
    mailbox itself (still receiving mail at all?) and this source's own
    rules (not excluding everything that arrives)."""
    return (
        f"revise la fuente {fuente.id!r}: confirme que la cuenta sigue recibiendo correo "
        "y que sus reglas no estan excluyendolo todo"
    )


def _remedio_rechazo_permanente(fuente: FuenteConfig, motivo: str | None) -> str:
    """Never a token, address or message content -- only the stop reason
    (`motivo`) already in this connector's own content-free vocabulary
    (`sincronizar.py`'s own `_motivo_finanzas`), and what to go check: a
    permanent rejection does not resolve itself by retrying -- the cursor
    (or, for `reenvio`, the object) never advances past it, so the SAME
    item keeps failing until the request it describes, or Finanzas' own
    handling of it, changes."""
    detalle = motivo or "finanzas enviar http=?"
    return (
        f"Finanzas rechazo de forma permanente un mensaje de la fuente {fuente.id!r} "
        f"({detalle}): el cursor no avanza, por lo que cada pasada reintenta ese MISMO "
        "mensaje y bloquea todo lo que llego despues en esta fuente -- revise por que "
        "Finanzas lo rechazo; esto no se resuelve solo con mas reintentos"
    )


def _entrada_rechazo_permanente(config: Config, fuente: FuenteConfig) -> dict[str, object] | None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A -- `None` unless this
    source's MOST RECENT retained pass stopped on a permanent Finanzas
    rejection (`historial.RegistroPasada.rechazo_permanente`, set directly by
    `_agregar_historial`'s own caller from `sincronizar.ResultadoPasada.
    detenida_por_rechazo_permanente` / `reenvio.ResultadoPasadaReenvio.
    detenida_por_rechazo_permanente`). Deliberately NO time threshold, unlike
    `_estado_alerta`/`_entrada_silencio`: those wait out a possible one-off
    blip that might clear on the very next pass on its own, but a permanent
    rejection is already final the moment it happens -- the cursor (or
    object) never advances, so the very first occurrence already means every
    later message or object in this source is blocked, not merely at risk of
    being. Shared by `estado` and `alertas --json`, so both always agree,
    the same convention `_entrada_silencio` already set."""
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    registros, _ = modulo_historial.leer_historial(directorio)
    if not registros or not registros[-1].rechazo_permanente:
        return None
    ultimo = registros[-1]
    return {
        "fuente": fuente.id,
        "tipo": "rechazo_permanente",
        "desde": ultimo.finalizado_en,
        "remedio": _remedio_rechazo_permanente(fuente, ultimo.errors),
    }


def _remedio_mensaje_aislado(fuente: FuenteConfig) -> str:
    """Never a token, address or message content -- only what to go
    check: unlike a permanent Finanzas rejection, this message never even
    reached Finanzas -- the provider itself could not make sense of it
    (a malformed FETCH, an unparseable row), so there is nothing on the
    Finanzas side to revise; the mailbox itself is where to look."""
    return (
        f"la fuente {fuente.id!r} viene reintentando el mismo mensaje aislado durante "
        f"{UMBRAL_AISLADOS_CONSECUTIVOS} o mas pasadas seguidas sin avanzar -- revise esa "
        "fuente directamente (el proveedor no logra interpretar ese mensaje); Buzon lo "
        "sigue reintentando solo, sin perder ni duplicar lo demas"
    )


def _entrada_mensaje_aislado(config: Config, fuente: FuenteConfig) -> dict[str, object] | None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG -- `None` unless this
    source's own `alerta.cargar_aislados_consecutivos` has reached
    `UMBRAL_AISLADOS_CONSECUTIVOS`: that many passes IN A ROW where this
    source's provider isolated at least one message
    (`omitidos_por_error_proveedor > 0`), set by `_ejecutar_una_fuente`
    every pass. Unlike `_entrada_rechazo_permanente`, this never stops the
    pass or Finanzas from seeing every OTHER message -- it only means the
    SAME isolated message keeps getting retried and re-skipped with no one
    told. Shared by `estado` and `alertas --json`, the same convention
    `_entrada_silencio`/`_entrada_rechazo_permanente` already set."""
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    consecutivas = modulo_alerta.cargar_aislados_consecutivos(directorio)
    if consecutivas < UMBRAL_AISLADOS_CONSECUTIVOS:
        return None
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO -- every existing field above
    # is untouched, so nothing that already reads `alertas --json` breaks;
    # `mensajes` is new, naming WHICH message HASH(es) (`_huella_mensaje_
    # aislado`, never the raw provider id -- invariant 2) are the one(s)
    # actually past the threshold (there can be more than one at once, each
    # on its own streak) -- never a sender, subject or body, the same hash
    # `mensajes_aislados.json` itself stores.
    mensajes_en_el_umbral = sorted(
        id_
        for id_, racha in modulo_alerta.cargar_mensajes_aislados(directorio).items()
        if racha >= UMBRAL_AISLADOS_CONSECUTIVOS
    )
    return {
        "fuente": fuente.id,
        "tipo": "mensaje_aislado",
        "pasadas_consecutivas": consecutivas,
        "mensajes": mensajes_en_el_umbral,
        "remedio": _remedio_mensaje_aislado(fuente),
    }


def _remedio_finanzas_transitorio(fuente: FuenteConfig) -> str:
    """Never a token, address or message content -- only what to go check:
    unlike a permanent rejection or an isolated message, neither this
    mailbox nor its own rules are implicated here -- Finanzas itself is
    the one side `enviar_entrada` keeps getting a transient (408/429/5xx,
    or a connection failure) reply from, pass after pass, even after its
    own in-pass retries."""
    return (
        f"la fuente {fuente.id!r} viene topando con el MISMO error transitorio de Finanzas "
        f"durante {UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS} o mas pasadas seguidas, incluso "
        "despues de los reintentos dentro de cada pasada -- revise Finanzas (no esta fuente ni "
        "su proveedor); el cursor no avanza, por lo que nada de esta fuente se pierde mientras "
        "tanto"
    )


def _entrada_finanzas_transitorio(config: Config, fuente: FuenteConfig) -> dict[str, object] | None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- `None` unless this
    source's own `alerta.cargar_finanzas_transitorio_consecutivas` has
    reached `UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS`: that many passes IN
    A ROW where this source's own pass stopped specifically on Finanzas
    returning `estado="retry"` (`detenida_por_error_transitorio_finanzas`,
    set by `_ejecutar_una_fuente`/`_ejecutar_una_fuente_reenvio` every
    pass). Unlike `_entrada_rechazo_permanente`, a transient stop CAN heal
    on its own on a later pass -- the threshold is what tells a one-off
    blip apart from Finanzas being genuinely stuck, the same reasoning
    `_entrada_mensaje_aislado` already applies to its own condition. Shared
    by `estado` and `alertas --json`, the same convention every other
    `_entrada_*` helper here already set."""
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    consecutivas = modulo_alerta.cargar_finanzas_transitorio_consecutivas(directorio)
    if consecutivas < UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS:
        return None
    return {
        "fuente": fuente.id,
        "tipo": "finanzas_transitorio",
        "pasadas_consecutivas": consecutivas,
        "remedio": _remedio_finanzas_transitorio(fuente),
    }


def _ruta_cuenta_estado(config: Config) -> Path:
    return Path(config.directorio_datos) / NOMBRE_ARCHIVO_CUENTA_ESTADO


def _leer_cuenta_estado(config: Config) -> dict[str, object]:
    """`{}` when the file does not exist yet (Cuenta never configured, or
    configured but never once pulled/pushed successfully) or cannot be
    parsed -- never raises: this is a status read, not a critical path."""
    ruta = _ruta_cuenta_estado(config)
    if not ruta.is_file():
        return {}
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return datos if isinstance(datos, dict) else {}


def _actualizar_cuenta_estado(config: Config, clave: str, valor: dict[str, object]) -> None:
    """Read-modify-write of exactly one top-level key (`"ultimo_pull"` or
    `"ultimo_estado"`) -- the pull and the push happen at different points
    of the same pass (or only one of them, when the other failed or is
    unconfigured), so each must leave the other's last recorded success
    untouched."""
    datos = _leer_cuenta_estado(config)
    datos[clave] = valor
    ruta = _ruta_cuenta_estado(config)
    cripto.asegurar_directorio_datos(ruta.parent)
    cripto.escribir_archivo_sensible(ruta, json.dumps(datos).encode("utf-8"))


def _imprimir_estado_cuenta(config: Config) -> None:
    """The `estado` command's own read of `_actualizar_cuenta_estado`'s
    file -- so `duna-deploy-buzon status` (which already runs `python -m
    duna_buzon estado`) shows the last successful Cuenta pull and
    heartbeat, with their own timestamp. Prints nothing at all when the
    file does not exist (BUZON-CUENTA-PULL-VISIBLE-1: an unconfigured or
    never-yet-successful deployment shows nothing new)."""
    datos = _leer_cuenta_estado(config)
    pull = datos.get("ultimo_pull")
    if isinstance(pull, dict):
        print(
            f"cuenta: ultimo pull en={pull.get('en')} fuentes={pull.get('fuentes')} "
            f"inactivadas={pull.get('inactivadas')}"
        )
    estado = datos.get("ultimo_estado")
    if isinstance(estado, dict):
        print(
            f"cuenta: ultimo estado en={estado.get('en')} fuentes={estado.get('fuentes')} "
            f"http={estado.get('http')}"
        )


def _formatear_modo_octal(modo: int | None) -> str:
    return f"{modo:04o}" if modo is not None else "-"


def _imprimir_permisos_fuente(fuente: FuenteConfig, directorio: str) -> None:
    """BUZON-ESTADO-UNIDAD-HONESTA-1 -- one `estado` line per source
    confirming read-only on the host without a hand `stat`: this source's
    own directory mode and owner, and how many files under it are NOT at
    0600 -- a count, never a path or which file (invariant 2). `modo`/
    `propietario` print as `-` on Windows, where POSIX mode bits are
    meaningless (`cripto.info_permisos_fuente`'s own seam), never a mailbox
    address beyond the source id already printed."""
    info = cripto.info_permisos_fuente(Path(directorio))
    print(
        f"fuente={fuente.id} permisos directorio={_formatear_modo_octal(info.modo)} "
        f"propietario={info.propietario or '-'} archivos_no_0600={info.archivos_no_0600}"
    )


def _migrar_si_necesario(config: Config) -> None:
    modulo_fuentes.migrar_fuente_unica_si_necesario(config.directorio_datos, config.clave_cifrado)


def _reparar_permisos_si_necesario(config: Config) -> None:
    """BUZON-PERMISOS-EXISTENTES-1 -- run at the start of every `sincronizar`
    pass and also by `estado` (which `deploy`'s own health check already
    runs as `duna`, `cli.py`'s own module docstring / `deploy/host/
    duna-deploy-buzon`'s `_chequear_salud`), so a directory or file left
    loose by a write that predates this discipline -- or by anything
    outside this program's own writers -- gets tightened without a
    separate hand step. Prints a count-only line ONLY when something was
    actually tightened (never on an already-repaired tree, invariant 2:
    counts, never a path)."""
    resultado = cripto.reparar_permisos_datos(Path(config.directorio_datos))
    if resultado.directorios or resultado.archivos:
        print(f"permisos: directorios={resultado.directorios} archivos={resultado.archivos}")
    if resultado.fallos:
        print(f"permisos: fallos={resultado.fallos}", file=sys.stderr)


def _construir_cliente_cuenta(config: Config) -> CuentaClient:
    """The one shared construction every Cuenta Duna call this module
    makes uses -- the pull, the heartbeat, and (BUZON-REENVIO-RECEPTOR-1)
    a `reenvio` source's own Gmail-confirmation post. `config.cuenta_
    configurada` must already be `True`; every caller checks that first."""
    assert config.cuenta_url is not None
    assert config.cuenta_client_id is not None
    assert config.cuenta_client_secret is not None
    assert config.cuenta_sub is not None
    return CuentaClient(
        url_base=config.cuenta_url,
        client_id=config.cuenta_client_id,
        client_secret=config.cuenta_client_secret,
        sub=config.cuenta_sub,
    )


def _construir_cliente_cuenta_multi(config: Config) -> CuentaClient:
    """BUZON-VARIAS-PERSONAS-1 -- the ONE shared client every call this
    connector makes on behalf of a person OTHER than the one configured by
    `BUZON_CUENTA_SUB` uses: listing every person, pulling each one's own
    sources, minting a per-attempt Finanzas assertion, and (for a
    `reenvio` source) the Gmail confirmation and the "who may post" gate --
    each one taking that person's own `sub` as a call-time argument
    (`cuenta.CuentaClient`'s own `sub` override) instead of baking one in
    at construction. `config.varias_personas` must already be `True`;
    the one caller (`_ejecutar_varias_personas`) checks that first."""
    assert config.cuenta_url is not None
    assert config.cuenta_client_id is not None
    assert config.cuenta_client_secret is not None
    return CuentaClient(
        url_base=config.cuenta_url,
        client_id=config.cuenta_client_id,
        client_secret=config.cuenta_client_secret,
    )


def _construir_cliente_r2(config: Config) -> R2Client:
    """BUZON-REENVIO-RECEPTOR-1 -- `config.reenvio_r2_configurado` must
    already be `True`; the one caller (`comando_sincronizar`) checks that
    first."""
    assert config.reenvio_r2_endpoint is not None
    assert config.reenvio_r2_bucket is not None
    assert config.reenvio_r2_access_key_id is not None
    assert config.reenvio_r2_secret_access_key is not None
    return R2Client(
        endpoint=config.reenvio_r2_endpoint,
        bucket=config.reenvio_r2_bucket,
        access_key_id=config.reenvio_r2_access_key_id,
        secret_access_key=config.reenvio_r2_secret_access_key,
    )


def _tiene_credencial(directorio_fuente: str) -> bool:
    """Whether a `local`-origen source ever completed `entrar` --
    `credencial.bin` present and non-empty, the same "empty is absent"
    convention `auth.py` and `credencial_imap.py` already use for this
    same file (`BUZON-ESTADO-FUENTE-NUEVA-NUDGE-1`)."""
    ruta = Path(directorio_fuente) / modulo_fuentes.NOMBRE_ARCHIVO_CREDENCIAL
    return ruta.is_file() and ruta.stat().st_size > 0


def comando_validar_reglas() -> int:
    """Validates a `reglas.json` candidate from stdin against this
    program's own loader (`reglas.parsear_reglas`) -- never touches
    `Config` or any secret, by design: BUZON-REGLAS-ENTRADA-1's entry-script
    subcommands (`reglas`, `reglas-ver`) run this, as `duna`, to validate a
    new source's rules without the host script ever sourcing an env file.
    Prints the loader's own error and returns 1 on anything it refuses;
    prints nothing and returns 0 on a valid candidate."""
    texto = sys.stdin.read()
    try:
        parsear_reglas(texto)
    except ReglasInvalidasError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def comando_entrar(config: Config, id_fuente: str | None) -> int:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AK -- holds `bloqueo.py`'s own
    pass-level lock for the whole command, the same lock `comando_sincronizar`
    and `comando_rebobinar_cursor --aplicar` already take: a Microsoft source's
    own `credencial.bin` is a read-modify-write both `auth.entrar` (a fresh
    device-code sign-in here) and `auth.obtener_token` (the silent refresh a
    running `sincronizar` pass already calls once per pass for that source,
    `cli.py:_ejecutar_una_fuente`) can perform concurrently -- each reads the
    SAME serialized MSAL cache, then writes back its own updated copy
    (`auth._guardar_cache_si_cambio`) via `cripto.escribir_archivo_sensible`'s
    crash-safe `os.replace`, which makes each individual write atomic but does
    nothing to order two WRITERS against each other: whichever finishes last
    simply overwrites the other's, exactly the lost-update shape
    `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA`'s own docstring already
    describes for the cursor/historial/estado files. An operator re-authorising
    a source while the timer-triggered pass is still mid-flight on that SAME
    source could therefore have their brand-new sign-in silently discarded by
    the pass's own refresh-and-write landing after it. Refused the same clean,
    non-blocking way `comando_sincronizar` already refuses: the one-line,
    content-free `error:` and `1`, never a wait. An IMAP source's own `entrar`
    (`credencial_imap.entrar`) never races this way -- `credencial_imap.
    obtener_credencial` only ever reads `credencial.bin`, never writes it -- but
    the lock is held unconditionally here anyway, before this command even
    knows which provider the named source is, which keeps this one lock
    covering every source kind the same way `comando_sincronizar`'s own single
    lock already does, rather than branching on provider first."""
    try:
        modulo_bloqueo.adquirir_bloqueo_pasada(config.directorio_datos)
    except modulo_bloqueo.BloqueoActivoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        return _comando_entrar_con_bloqueo(config, id_fuente)
    finally:
        modulo_bloqueo.liberar_bloqueo_pasada(config.directorio_datos)


def _comando_entrar_con_bloqueo(config: Config, id_fuente: str | None) -> int:
    _migrar_si_necesario(config)
    todas = modulo_fuentes.listar_fuentes(config.directorio_datos)

    if id_fuente is None:
        if len(todas) != 1:
            print(
                "error: --fuente is required (more than one source configured, or none yet)",
                file=sys.stderr,
            )
            return 1
        fuente = todas[0]
    else:
        try:
            fuente = next(f for f in todas if f.id == id_fuente)
        except StopIteration:
            print(f"error: no such source: {id_fuente}", file=sys.stderr)
            return 1

    if fuente.origen == "cuenta":
        print(
            f"error: {fuente.id!r} is managed by Cuenta Duna (connect it there, not with entrar)",
            file=sys.stderr,
        )
        return 1

    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))

    if fuente.proveedor == "microsoft":
        try:
            auth.entrar(config, directorio)
        except (auth.FlujoExpiradoError, auth.FlujoRechazadoError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    assert fuente.proveedor == "imap"
    assert fuente.host is not None and fuente.port is not None
    try:
        credencial_imap.entrar(
            config, directorio, host=fuente.host, puerto=fuente.port, usuario=fuente.direccion
        )
    except credencial_imap.VerificacionLoginError as exc:
        print(f"error: imap login failed: {exc}", file=sys.stderr)
        return 1

    if fuente.carpetas:
        error_carpetas = _verificar_carpetas_tras_entrar(config, directorio, fuente)
        if error_carpetas is not None:
            print(error_carpetas, file=sys.stderr)
            return 1
    return 0


def _verificar_carpetas_tras_entrar(config: Config, directorio: str, fuente: FuenteConfig) -> str | None:
    """Right after a successful login, with `fuente.carpetas` set
    (`BUZON-IMAP-CARPETAS-INCLUIDAS-1`), confirms at least one of its
    entries actually matches a folder the server exposes -- a typo'd or
    stale `--carpeta` value otherwise writes cleanly, signs in cleanly,
    and then reads NOTHING, forever, every pass, with no signal until the
    silence alert fires a day later (`BUZON-ALERTA-SILENCIO-1`) naming a
    quiet mailbox, never a bad filter. Returns the error line to print, or
    `None` when at least one entry matched (today's behaviour) or the
    check itself could not run (a transient connection problem right after
    a login that just succeeded -- never turned into an `entrar` failure
    over a secondary, best-effort diagnostic)."""
    assert fuente.host is not None and fuente.port is not None
    try:
        password = credencial_imap.obtener_credencial(config, directorio)
        cliente = ClienteImap(
            host=fuente.host,
            puerto=fuente.port,
            usuario=fuente.direccion,
            password=password,
            carpetas=fuente.carpetas,
        )
        listado = cliente.listar_carpetas_con_estado()
    except (ClienteImapError, credencial_imap.SinCredencialError, cripto.ClaveInvalidaError):
        return None
    if any(incluida for _, _, incluida in listado):
        return None
    return (
        f"error: fuente {fuente.id!r}: carpetas={list(fuente.carpetas or ())} matches no folder "
        f"on the server -- this source will never see any mail. Run 'carpetas {fuente.id}' to "
        f"see the real folder names, then 'fijar-carpetas {fuente.id} --carpeta <nombre>' to fix it."
    )


def _agregar_historial(
    directorio: str,
    contadores: Contadores,
    motivo: str | None,
    finalizado_en: datetime.datetime,
    *,
    leyo_buzon: bool,
    omitidos_por_error_proveedor: int = 0,
    omitidos_por_fecha_proveedor: int = 0,
    rechazo_permanente: bool = False,
    reintentos_finanzas: int = 0,
) -> None:
    """Appends this pass's summary to the source's bounded history
    (`historial.py`), right beside the `estado.json` write that already
    carries the same numbers -- `estado.json` itself is untouched by this
    slice, so every existing reader of it keeps working. `omitidos` merges
    every skip counter (`omitidos_por_reglas`, `omitidos_por_413_422`, and --
    for a provider that has one -- `omitidos_por_error_proveedor`,
    BUZON-IMAP-MENSAJE-AISLADO-1, `omitidos_por_fecha_proveedor`,
    BUZON-IMAP-FECHA-DROP-VISIBLE-1, and -- for a `reenvio` source --
    `omitidos_por_confirmar`, BUZON-REENVIO-REMITENTE-1): the compact table
    is a trend view, not the full breakdown `estado.json` and
    `registro.linea_resumen` still carry for the latest pass.

    `leyo_buzon` (BUZON-ESTADO-REAL-2) is THIS pass's own answer to "did it
    reach the mailbox" -- the caller is the only place that knows, so this
    persists it directly rather than making `_estado_wire_para` infer it
    later from `errors`' own prefix. `True` also overwrites `ultimo_exito.
    json` with this same pass's numbers, so a source whose retained window
    eventually becomes entirely failures still has a true last-success time
    to report.

    `rechazo_permanente` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A) is THIS
    pass's own `detenida_por_rechazo_permanente` -- also persisted directly,
    the same reasoning as `leyo_buzon`: a permanent Finanzas rejection
    (400/403/404/405) never advances the cursor (or, for `reenvio`, never
    moves the object out of `pendientes/`), so the SAME message or object is
    retried, and rejected again, on every future pass -- blocking every
    message or object queued behind it, forever, until something changes.
    This never shows up as an auth failure (no credential is involved) or a
    quiet mailbox (the source keeps "seeing" the stuck item every pass, so
    `ultimo_visto_en` keeps moving and the silence alert never fires) --
    `_entrada_rechazo_permanente` is the one place that reads it back.

    `reintentos_finanzas` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ) is how
    many in-pass retries `FinanzasClient` used posting THIS source's own
    entries this pass -- the caller computes it as a delta of `FinanzasClient.
    reintentos_usados` (taken before and after this source's own pass), since
    one client is shared across every source and its running total would
    otherwise misattribute an earlier source's retries to this one.

    Also folds this pass's own counts into `total_diario.json`
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-H), keyed by `finalizado_en`'s
    own `ZONA_NEGOCIO` (America/Bogota) date, never UTC's
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP) -- unconditionally, success
    or stop alike, the one place every pass of every source already passes
    through."""
    registro_pasada = modulo_historial.RegistroPasada(
        finalizado_en=registro.formato_fecha_utc(finalizado_en),
        vistos=contadores.vistos,
        reenviados=contadores.reenviados,
        duplicados=contadores.duplicados,
        ya_enviados=contadores.ya_enviados,
        omitidos=(
            contadores.omitidos_por_reglas
            + contadores.omitidos_por_413_422
            + contadores.omitidos_por_confirmar
            + omitidos_por_error_proveedor
            + omitidos_por_fecha_proveedor
        ),
        errors=motivo,
        leyo_buzon=leyo_buzon,
        rechazo_permanente=rechazo_permanente,
        reintentos_finanzas=reintentos_finanzas,
    )
    modulo_historial.agregar_pasada(directorio, registro_pasada)
    modulo_historial.acumular_total_diario(directorio, registro_pasada, fecha=_fecha_negocio(finalizado_en))
    if leyo_buzon:
        modulo_historial.guardar_ultimo_exito(
            directorio,
            modulo_historial.UltimoExito(
                finalizado_en=registro_pasada.finalizado_en,
                vistos=registro_pasada.vistos,
                reenviados=registro_pasada.reenviados,
            ),
        )


def _ejecutar_una_fuente(
    config: Config,
    fuente: FuenteConfig,
    cliente_finanzas: FinanzasClient,
    *,
    token_cuenta: str | None = None,
    # BUZON-VARIAS-PERSONAS-1 -- threaded straight through to `ejecutar_
    # pasada`/`cliente_finanzas.enviar_entrada`; `None` (every caller
    # before this slice, and the configured person's own loop, still) keeps
    # the bearer token, unchanged. The return SHAPE here is unchanged too,
    # on purpose -- `_ejecutar_varias_personas` tells the two new estados
    # (`usuario_no_existe`/`cuenta_rechazo_cliente`) apart from an ordinary
    # stop by the `motivo` STRING alone (`sincronizar._motivo_usuario_no_
    # existe`/`_motivo_cuenta_rechazo_cliente`'s own distinct text), so
    # every EXISTING caller and test of this function keeps unpacking the
    # same 4-tuple it always has.
    obtener_asercion: Callable[[], str] | None = None,
) -> tuple[str, str | None, bool, bool]:
    """Runs one source's own pass end to end and returns `(linea, motivo,
    fue_fallo_auth, fue_rechazo_permanente)` -- the summary line this
    source's `estado.json` carries, the stop reason (`None` if it finished
    cleanly), whether THIS pass's own stop was an authentication failure
    (BUZON-ALERTA-AUTH-1; always `False` when `motivo` is `None`), and
    whether it was a permanent Finanzas rejection (BUZON-SIGUIENTE-
    SEGUIMIENTO-2026-12-04-A; also always `False` when `motivo` is `None`).
    `comando_sincronizar`'s own exit code (BUZON-ESTADO-UNIDAD-HONESTA-1)
    reads both: a pass where every stopped source stopped on one of these
    two is not a unit failure, because both are already surfaced to the
    operator elsewhere (`alertas --json`, the Cuenta heartbeat) with their
    own remedy. Never raises for a failure that is this source's own (auth,
    rules, the provider, Finanzas): a source that cannot even sign in is
    reported exactly like one that signs in and then has its pass stopped,
    so one source's trouble never stops another's.

    Also persists `fuentes/<id>/alerta.json` (`alerta.py`): set on the
    FIRST auth failure of an unbroken run, kept while auth keeps failing,
    cleared the moment a pass authenticates again -- a transient error
    (`ProveedorErrorTransitorio`) touches neither.

    `token_cuenta` is the access token `_pull_fuentes_cuenta` already
    pulled for a `origen="cuenta"` source THIS run -- such a source has no
    `credencial.bin` to read, so this never calls `auth`/`credencial_imap`
    for it."""
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    # BUZON-CARPETAS-CONTEO-1 -- set once, on the FIRST pass this source
    # ever attempts, whatever it does next: `_estado_silencio`'s own
    # fallback needs to know when this connector started watching this
    # source even if it never once sees mail afterwards.
    modulo_alerta.marcar_primera_pasada(directorio, _ahora())

    def _detenida(motivo: str) -> tuple[str, str | None, bool, bool]:
        # No provider exists yet at this point (auth/rules both run before
        # `construir_proveedor`), so there were never any Graph retries, nor
        # any Finanzas POST at all, to report -- `reintentos=0`/
        # `reintentos_finanzas=0` are exact, not a placeholder.
        momento = _ahora()
        linea = registro.linea_resumen(
            Contadores(), motivo, finalizado_en=momento, reintentos=0, reintentos_finanzas=0
        )
        cripto.asegurar_directorio_datos(Path(directorio))
        cripto.escribir_archivo_sensible(Path(directorio) / NOMBRE_ARCHIVO_ESTADO, linea.encode("utf-8"))
        _agregar_historial(
            directorio, Contadores(), motivo, momento, leyo_buzon=False, reintentos_finanzas=0
        )
        return linea, motivo, False, False

    try:
        if fuente.origen == "cuenta":
            assert token_cuenta is not None
            token = token_cuenta
        elif fuente.proveedor == "microsoft":
            token = auth.obtener_token(config, directorio)
        else:
            assert fuente.proveedor == "imap"
            token = credencial_imap.obtener_credencial(config, directorio)
    except (auth.SinCuentaError, credencial_imap.SinCredencialError, cripto.ClaveInvalidaError) as exc:
        modulo_alerta.marcar_auth_fallando(directorio, _ahora())
        linea, motivo, _, _ = _detenida(f"auth error={exc}")
        return linea, motivo, True, False

    ruta_reglas = Path(directorio) / NOMBRE_ARCHIVO_REGLAS
    try:
        reglas = cargar_reglas(ruta_reglas)
    except ReglasInvalidasError as exc:
        # A token was obtained this pass -- whatever stops it from here is
        # not a credential problem, so the alert clears.
        modulo_alerta.limpiar_auth_fallando(directorio)
        return _detenida(f"reglas error={exc}")

    cursor_inicial = modulo_cursor.cargar_cursor(directorio, valor_inicial=reglas.desde)
    cursor_proveedor_inicial = modulo_cursor.cargar_cursor_proveedor(directorio)
    # BUZON-RELEE-ULTIMO-1 -- `{}` for a source with no `cursor.json` yet,
    # or one saved by code older than this slice.
    ids_ventana_inicial = modulo_cursor.cargar_ids_ventana(directorio)

    # BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1 -- only a `proveedor == "zoho"`
    # source ever needs this: see `cursor.py`'s own docstring for why a
    # FIXED, one-time boundary (never the moving `cursor_inicial` above) is
    # what keeps switching Zoho onto the content-hash `id_externo` from
    # re-sending a message this source already forwarded under its OLD
    # `messageId`-based one. Written ONCE, the very first pass this code
    # ever runs for this source (`cargar_corte_identidad_zoho` returns
    # `None` exactly then); every later pass only reads what is already on
    # disk, never moves it.
    corte_identidad_contenido: datetime.datetime | None = None
    if fuente.proveedor == "zoho":
        corte_identidad_contenido = modulo_cursor.cargar_corte_identidad_zoho(directorio)
        if corte_identidad_contenido is None:
            corte_identidad_contenido = cursor_inicial
            modulo_cursor.guardar_corte_identidad_zoho(directorio, corte_identidad_contenido)

    etiqueta_origen: str | None = None
    if config.enviar_origen:
        etiqueta = fuente.etiqueta_registro
        if len(etiqueta) <= LIMITE_ORIGEN:
            etiqueta_origen = etiqueta
        else:
            print(
                f"fuente={fuente.id} warning: origen label exceeds {LIMITE_ORIGEN} "
                "characters, sending without origen",
                file=sys.stderr,
            )

    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F -- persists both cursor files
    # the moment `sincronizar.ejecutar_pasada` reports a safe checkpoint,
    # not only once this whole pass finishes: a long recovery pass killed
    # or crashed partway through a large backlog now loses at most the
    # work since the LAST checkpoint, never the whole pass. Monotonic by
    # construction (`ejecutar_pasada`'s own `cursor_final`/`cursor_
    # proveedor_final` never go backwards within one pass), so this never
    # overwrites a later value with an earlier one.
    #
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-B -- closes `BUZON-RELEE-
    # ULTIMO-1`'s own follow-up #1: `ids_ventana` is now part of the SAME
    # live checkpoint, not persisted only at this whole pass's own end
    # (`guardar_cursor`'s own pruning against `cursor` already makes this
    # safe at any point along the way, exactly as it already was at the
    # final write).
    def _punto_de_control(
        cursor: datetime.datetime,
        cursor_proveedor: str | None,
        ids_ventana: Mapping[str, datetime.datetime],
    ) -> None:
        modulo_cursor.guardar_cursor(directorio, cursor, ids_ventana)
        if cursor_proveedor is not None:
            modulo_cursor.guardar_cursor_proveedor(directorio, cursor_proveedor)

    # BUZON-SINCRONIZAR-PROGRESO-OPERADOR-1 -- counts and the source label
    # only, same as every other print this connector makes (invariant 2):
    # never a sender, a subject, a body or an address.
    def _progreso(contadores: Contadores) -> None:
        print(
            f"fuente={fuente.id} progreso vistos={contadores.vistos} "
            f"reenviados={contadores.reenviados} duplicados={contadores.duplicados} "
            f"ya_enviados={contadores.ya_enviados}"
        )

    proveedor = construir_proveedor(fuente, token, cursor_proveedor_inicial=cursor_proveedor_inicial)
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ -- snapshot `cliente_
    # finanzas.reintentos_usados` BEFORE this source's own pass: that client
    # is shared across every source in this run, so only the DELTA across
    # this call is this source's own retries -- the running total itself
    # would fold in whatever an earlier source already used.
    reintentos_finanzas_antes = cliente_finanzas.reintentos_usados
    try:
        resultado = ejecutar_pasada(
            proveedor=proveedor,
            cliente_finanzas=cliente_finanzas,
            reglas=reglas,
            cursor_inicial=cursor_inicial,
            cursor_proveedor_inicial=cursor_proveedor_inicial,
            ids_ventana_inicial=ids_ventana_inicial,
            etiqueta_origen=etiqueta_origen,
            punto_de_control=_punto_de_control,
            progreso=_progreso,
            corte_identidad_contenido=corte_identidad_contenido,
            obtener_asercion=obtener_asercion,
        )
        # BUZON-SILENCIO-INFO-GMAIL-GRAPH-1 -- Gmail/Graph have no folder-
        # watermark byproduct of their own listing call the way IMAP's
        # `carpetas_uidnext` already is (read below, generically, via the
        # SAME `getattr`), so this is their own SEPARATE, dedicated
        # per-pass measurement: a provider that exposes it (`getattr`, so
        # IMAP -- which has no such method -- is skipped, never guessed)
        # gets it called once, while its own `_cliente` is still open,
        # before `proveedor.cerrar()` below.
        medir_marca_buzon = getattr(proveedor, "medir_marca_buzon", None)
        if medir_marca_buzon is not None:
            medir_marca_buzon()
        # BUZON-CARPETAS-RENOMBRADA-TRAS-SYNC-1 -- `_verificar_carpetas_
        # tras_entrar` only ever asked this ONCE, at `entrar` time; a
        # watched IMAP folder renamed or deleted on a LATER pass stayed
        # invisible forever as long as any sibling folder kept seeing mail
        # (the whole-source silence alert resets on ANY folder's own
        # `vistos > 0`). Read here as a free byproduct of the SAME `LIST`
        # `listar_mensajes` already issued this pass (`getattr`, so a
        # provider with no `carpetas` concept at all -- Gmail, Graph,
        # reenvio -- is skipped, never guessed); loud and content-free, it
        # never stops or fails the pass, exactly like `fijar-carpetas`'s own
        # printed remedy at `entrar` time.
        carpetas_configuradas_sin_coincidencia = getattr(
            proveedor, "carpetas_configuradas_sin_coincidencia", None
        )
        if carpetas_configuradas_sin_coincidencia is not None:
            faltantes = carpetas_configuradas_sin_coincidencia()
            if faltantes:
                print(
                    f"fuente={fuente.id} warning: carpetas={list(faltantes)} no longer match an "
                    "included folder on the server -- renamed, deleted, or now carrying an "
                    "excluded flag -- mail filed there will never be read. Run "
                    f"'carpetas {fuente.id}' to see the real folder names and their flags, then "
                    f"'fijar-carpetas {fuente.id} --carpeta <nombre>' to fix it.",
                    file=sys.stderr,
                )
    finally:
        proveedor.cerrar()

    if resultado.detenida_por_autenticacion:
        modulo_alerta.marcar_auth_fallando(directorio, _ahora())
    elif not resultado.detenida_por_error_transitorio:
        # Clean, duplicated/omitted, or a permanent Finanzas rejection --
        # none of those is a credential problem, and a token was obtained
        # to even reach this point, so the alert clears. A transient
        # error touches neither (BUZON-ALERTA-AUTH-1).
        modulo_alerta.limpiar_auth_fallando(directorio)

    if resultado.debe_persistir_cursor and resultado.cursor_final is not None:
        modulo_cursor.guardar_cursor(directorio, resultado.cursor_final, resultado.ids_ventana_final)
    if resultado.debe_persistir_cursor and resultado.cursor_proveedor_final is not None:
        modulo_cursor.guardar_cursor_proveedor(directorio, resultado.cursor_proveedor_final)

    # `reintentos_usados` started as `GraphClient`'s own counter
    # (BUZON-GRAPH-TIMEOUT-1); `GmailClient`/`ZohoMailClient` gained the
    # identical counter (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J), and now
    # `ClienteImap` has its own too (BUZON-IMAP-REINTENTO-TRANSITORIO-1) --
    # every provider shares the same `getattr(..., 0)` read here, so no
    # change was needed in this function itself.
    reintentos = getattr(proveedor, "reintentos_usados", 0)
    # The delta since the snapshot taken right before `ejecutar_pasada` ran
    # -- this source's own share of `cliente_finanzas.reintentos_usados`,
    # never its running total across every other source already processed
    # this pass (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ).
    reintentos_finanzas = cliente_finanzas.reintentos_usados - reintentos_finanzas_antes
    # `top_lista_usado` is `GraphClient`'s own (BUZON-GRAPH-502-1); every
    # other provider has no such concept, so this omits it for them rather
    # than guessing a number that means nothing there.
    top_usado = getattr(proveedor, "top_lista_usado", None)
    # `omitidos_por_error_proveedor` started as `ClienteImap`'s own counter
    # (BUZON-IMAP-MENSAJE-AISLADO-1: one folder's own `EXAMINE`, or one
    # message's own FETCH/parse, that the provider could not make sense of)
    # and now every provider has one (BUZON-GMAIL-MENSAJE-AISLADO-1):
    # `GmailClient`'s own per-message fetch/parse, and `GraphClient`'s own
    # per-row parse of a malformed LIST page entry -- each skipped rather
    # than let block every other folder, message or row in this source's
    # pass. A provider with no such concept at all would still report 0
    # here via `getattr`'s own default, never a guess, though none does
    # today.
    omitidos_proveedor = getattr(proveedor, "omitidos_por_error_proveedor", 0)
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO -- every id THIS pass's own
    # provider isolated, each HASHED (`_huella_mensaje_aislado`) before it
    # ever reaches `alerta.py` or `alertas --json` -- invariant 2 forbids the
    # raw provider id from ever being printed or logged, so the raw value
    # from `proveedor.mensajes_aislados` lives only in this provider object,
    # in memory, for this one pass, exactly like it already did before this
    # slice (only its own COUNT ever left the provider). A provider that
    # counted an omission with no id of its own (none does, today) falls
    # back to one shared synthetic id, so that omission still accumulates a
    # streak through `marcar_mensajes_aislados` below instead of vanishing
    # from this mechanism entirely.
    ids_aislados_esta_pasada = [
        _huella_mensaje_aislado(id_bruto) for id_bruto in getattr(proveedor, "mensajes_aislados", [])
    ]
    if not ids_aislados_esta_pasada and omitidos_proveedor:
        ids_aislados_esta_pasada = [_ID_AISLADO_SIN_IDENTIDAD]
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG/-AO -- `aislados_consecutivos`
    # is now the MAXIMUM per-message streak `marcar_mensajes_aislados` just
    # computed, never "did any message fail this pass" (that conflated a
    # source stuck re-skipping the SAME message forever with one whose
    # isolated message changes every pass, which is a very different, far
    # less urgent, condition -- see `alerta.py`'s own docstring). Written
    # unconditionally, every pass, so a marker from an old failing streak
    # never lingers once the streak actually ends; every existing reader of
    # `cargar_aislados_consecutivos` (`alertas --json`, `estado`, the Cuenta
    # heartbeat) keeps working unchanged, now measuring the right thing.
    rachas_mensajes_aislados = modulo_alerta.marcar_mensajes_aislados(directorio, ids_aislados_esta_pasada)
    aislados_consecutivos = max(rachas_mensajes_aislados.values(), default=0)
    modulo_alerta.marcar_aislados_consecutivos(directorio, aislados_consecutivos)
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- one more consecutive
    # pass stopped on the SAME Finanzas-specific transient condition, or
    # back to zero the moment a pass does not (a clean pass, or a stop for
    # any OTHER reason) -- written unconditionally, every pass, the same
    # convention `aislados_consecutivos` above already set.
    finanzas_transitorio_consecutivas = (
        modulo_alerta.cargar_finanzas_transitorio_consecutivas(directorio) + 1
        if resultado.detenida_por_error_transitorio_finanzas
        else 0
    )
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(directorio, finanzas_transitorio_consecutivas)
    # `omitidos_por_fecha_proveedor` is `ClienteImap`'s own counter
    # (BUZON-IMAP-FECHA-DROP-VISIBLE-1): a message its own date-bounded
    # SINCE fallback deliberately skipped. Microsoft and Gmail have no such
    # concept, so this reports 0 for them -- never a guess.
    omitidos_fecha_proveedor = getattr(proveedor, "omitidos_por_fecha_proveedor", 0)
    # `marca_buzon_fallo` is Gmail's/Graph's own counter
    # (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1): 1 when `medir_marca_buzon`'s own
    # dedicated call failed this pass, 0 otherwise. IMAP has no such
    # method (its own UIDNEXT is a free byproduct, never a separate call
    # that can fail on its own), so this reports 0 for it -- never a
    # guess.
    marca_buzon_fallo = getattr(proveedor, "marca_buzon_fallo", 0)
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS -- `ZohoMailClient.
    # carpetas_vistas`'s own size: how many DISTINCT folders this pass's own
    # rows actually came from. `getattr` default `None` for every other
    # provider (none has this concept), read as `0` so `registro.
    # linea_resumen`'s own "only when > 1" rule never misfires on a `None`.
    carpetas_zoho_vistas = getattr(proveedor, "carpetas_vistas", None)
    zoho_carpetas_vistas = len(carpetas_zoho_vistas) if carpetas_zoho_vistas else 0
    # Same shape, for `ZohoMailClient.cuentas_totales` -- the real length of
    # `GET /api/accounts`' own list, `None` for every other provider.
    zoho_cuentas_totales = getattr(proveedor, "cuentas_totales", None) or 0
    # `carpetas_uidnext` started as `ClienteImap`'s own per-folder map
    # (BUZON-SILENCIO-SIN-CORREO-NUEVO-1), a free byproduct of the
    # `EXAMINE` call `listar_mensajes` already makes. Gmail and Graph now
    # populate the SAME attribute too (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1),
    # via their own `medir_marca_buzon` (called above, before `proveedor.
    # cerrar()`) -- a dedicated call neither has a byproduct of, under one
    # sentinel key since neither has a folder concept of its own. Absent
    # (`None`) only for a provider with no such concept AND no such method
    # at all (none left, today) -- this reports nothing for it rather than
    # guessing, so `_proveedor_sin_cambios` always reads that data as
    # missing and never calls it silently fine.
    carpetas_uidnext = getattr(proveedor, "carpetas_uidnext", None)
    if carpetas_uidnext:
        modulo_alerta.marcar_carpetas_actual(directorio, carpetas_uidnext)
        # The baseline restarts whenever this pass saw mail, or is set
        # once when none has ever existed -- never on every silent pass,
        # exactly like `ultimo_visto_en`/`primera_pasada_en` above.
        if resultado.contadores.vistos > 0 or modulo_alerta.cargar_carpetas_base(directorio) is None:
            modulo_alerta.marcar_carpetas_base(directorio, carpetas_uidnext)
    elif carpetas_uidnext is not None:
        # This source's own provider DOES have the concept (the attribute
        # exists -- every provider, today), yet it came back EMPTY: every
        # included IMAP folder's own `EXAMINE`/`SEARCH` failed this pass
        # (BUZON-IMAP-MENSAJE-AISLADO-1), none is included at all, or (for
        # Gmail/Graph) `medir_marca_buzon`'s own call failed this pass
        # (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1). Leaving an earlier pass's
        # `carpetas_actual.json` in place would let `_proveedor_sin_
        # cambios` compare that STALE map against the frozen baseline and
        # read "nothing new reached the provider" -- a measurement THIS
        # pass never made. Clearing it instead makes the comparison read
        # as "could not measure", which already falls back to today's
        # ALERTA, never to a false "nothing to check".
        modulo_alerta.borrar_carpetas_actual(directorio)
    momento = _ahora()
    if resultado.contadores.vistos > 0:
        # BUZON-ALERTA-SILENCIO-1 -- this source's mailbox had mail THIS
        # pass (whatever happened to it afterwards: forwarded, duplicated,
        # omitted by rules), so the silence marker resets to now. Never
        # gated on the pass finishing cleanly: a source that stopped on a
        # transient Finanzas error after seeing mail is not "silent".
        modulo_alerta.marcar_ultimo_visto(directorio, momento)
    linea = registro.linea_resumen(
        resultado.contadores,
        resultado.motivo,
        finalizado_en=momento,
        reintentos=reintentos,
        top=top_usado,
        omitidos_por_error_proveedor=omitidos_proveedor,
        omitidos_por_fecha_proveedor=omitidos_fecha_proveedor,
        marca_buzon_fallo=marca_buzon_fallo,
        reintentos_finanzas=reintentos_finanzas,
        zoho_carpetas_vistas=zoho_carpetas_vistas,
        zoho_cuentas_totales=zoho_cuentas_totales,
    )
    cripto.asegurar_directorio_datos(Path(directorio))
    cripto.escribir_archivo_sensible(Path(directorio) / NOMBRE_ARCHIVO_ESTADO, linea.encode("utf-8"))
    _agregar_historial(
        directorio,
        resultado.contadores,
        resultado.motivo,
        momento,
        leyo_buzon=True,
        omitidos_por_error_proveedor=omitidos_proveedor,
        omitidos_por_fecha_proveedor=omitidos_fecha_proveedor,
        rechazo_permanente=resultado.detenida_por_rechazo_permanente,
        reintentos_finanzas=reintentos_finanzas,
    )
    return linea, resultado.motivo, resultado.detenida_por_autenticacion, resultado.detenida_por_rechazo_permanente


def _ejecutar_una_fuente_reenvio(
    config: Config,
    fuente: FuenteConfig,
    cliente_finanzas: FinanzasClient,
    cliente_r2: R2Client | None,
    cliente_cuenta: CuentaClient | None,
    *,
    # BUZON-VARIAS-PERSONAS-1 -- `None` (every caller before this slice,
    # and the configured person's own loop, still) keeps today's
    # behaviour exactly: `cliente_cuenta`'s own `sub` (set at
    # construction) and the bearer token. See `_ejecutar_una_fuente`'s own
    # docstring for why the return shape stays a 4-tuple.
    sub_cuenta: str | None = None,
    obtener_asercion: Callable[[], str] | None = None,
    # A `reenvio` source belonging to another person with NO `reglas.json`
    # on disk accepts every email its person forwarded -- the choice to
    # forward it here IS the rule (BUZON-VARIAS-PERSONAS-1, decision 6).
    # `None` (every caller before this slice) keeps today's behaviour
    # exactly: a missing `reglas.json` stops this source with `reglas
    # error=...`, unchanged.
    reglas_predeterminadas: Reglas | None = None,
) -> tuple[str, str | None, bool, bool]:
    """BUZON-REENVIO-RECEPTOR-1's own twin of `_ejecutar_una_fuente` above,
    for a `proveedor == "reenvio"` source -- `reenvio.ejecutar_pasada_
    reenvio` has no credential and no datetime cursor to manage (see that
    module's own docstring), so this is a smaller function: no auth alert
    (there is no credential that can die), no silence-marker tracking (a
    named follow-up, not this slice's own job -- see the ledger). Still
    writes `estado.json`/`historial.jsonl` exactly like every other
    source, so `estado`/`fuentes` keep working unchanged for it. The 4th
    element (BUZON-ESTADO-UNIDAD-HONESTA-1) is this pass's own
    `detenida_por_rechazo_permanente` -- the 3rd is always `False`, since
    this source has no credential to fail auth on."""
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))

    def _detenida(motivo: str) -> tuple[str, str | None, bool, bool]:
        # Stopped before `ejecutar_pasada_reenvio` ever ran (no R2 client, or
        # a rules error), so there was never a Finanzas POST to retry either
        # -- `reintentos_finanzas=0` is exact, not a placeholder.
        momento = _ahora()
        linea = registro.linea_resumen(
            Contadores(), motivo, finalizado_en=momento, reintentos=0, reintentos_finanzas=0
        )
        cripto.asegurar_directorio_datos(Path(directorio))
        cripto.escribir_archivo_sensible(Path(directorio) / NOMBRE_ARCHIVO_ESTADO, linea.encode("utf-8"))
        _agregar_historial(
            directorio, Contadores(), motivo, momento, leyo_buzon=False, reintentos_finanzas=0
        )
        return linea, motivo, False, False

    if cliente_r2 is None:
        return _detenida("r2 error=no_configurado")

    ruta_reglas = Path(directorio) / NOMBRE_ARCHIVO_REGLAS
    try:
        reglas = cargar_reglas(ruta_reglas)
    except ReglasInvalidasError as exc:
        if reglas_predeterminadas is not None and not ruta_reglas.is_file():
            reglas = reglas_predeterminadas
        else:
            return _detenida(f"reglas error={exc}")

    # `fuente.direccion` is the full forwarding address
    # (`<token>@entrada.duna.solutions`); the token is the local part --
    # `reenvio.py` never sees the domain at all.
    token = fuente.direccion.split("@", 1)[0]

    etiqueta_origen: str | None = None
    if config.enviar_origen:
        etiqueta = fuente.etiqueta_registro
        if len(etiqueta) <= LIMITE_ORIGEN:
            etiqueta_origen = etiqueta
        else:
            print(
                f"fuente={fuente.id} warning: origen label exceeds {LIMITE_ORIGEN} "
                "characters, sending without origen",
                file=sys.stderr,
            )

    # BUZON-REENVIO-PROGRESO-OPERADOR-1 -- same shape as `_progreso` above
    # for an ordinary source: counts and the source label only, never an
    # object key or its content (invariant 2).
    def _progreso_reenvio(contadores: Contadores) -> None:
        print(
            f"fuente={fuente.id} progreso vistos={contadores.vistos} "
            f"reenviados={contadores.reenviados} duplicados={contadores.duplicados} "
            f"ya_enviados={contadores.ya_enviados}"
        )

    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ -- same snapshot/delta as
    # `_ejecutar_una_fuente`'s own: `cliente_finanzas` is the SAME shared
    # client, so only this source's own share of its retries is this delta.
    reintentos_finanzas_antes = cliente_finanzas.reintentos_usados
    resultado: ResultadoPasadaReenvio = ejecutar_pasada_reenvio(
        cliente_r2=cliente_r2,
        cliente_finanzas=cliente_finanzas,
        cliente_cuenta=cliente_cuenta,
        reglas=reglas,
        token=token,
        etiqueta_origen=etiqueta_origen,
        progreso=_progreso_reenvio,
        obtener_asercion=obtener_asercion,
        sub_cuenta=sub_cuenta,
    )
    reintentos_finanzas = cliente_finanzas.reintentos_usados - reintentos_finanzas_antes

    momento = _ahora()
    linea = registro.linea_resumen(
        resultado.contadores,
        resultado.motivo,
        finalizado_en=momento,
        reintentos=0,
        reintentos_finanzas=reintentos_finanzas,
    )
    cripto.asegurar_directorio_datos(Path(directorio))
    cripto.escribir_archivo_sensible(Path(directorio) / NOMBRE_ARCHIVO_ESTADO, linea.encode("utf-8"))
    _agregar_historial(
        directorio,
        resultado.contadores,
        resultado.motivo,
        momento,
        leyo_buzon=True,
        rechazo_permanente=resultado.detenida_por_rechazo_permanente,
        reintentos_finanzas=reintentos_finanzas,
    )
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- the SAME per-source
    # marker `_ejecutar_una_fuente` writes above, for a `reenvio` source: it
    # calls the identical `cliente_finanzas.enviar_entrada` and can get
    # stuck on the identical Finanzas-specific transient condition.
    finanzas_transitorio_consecutivas = (
        modulo_alerta.cargar_finanzas_transitorio_consecutivas(directorio) + 1
        if resultado.detenida_por_error_transitorio_finanzas
        else 0
    )
    modulo_alerta.marcar_finanzas_transitorio_consecutivas(directorio, finanzas_transitorio_consecutivas)
    return linea, resultado.motivo, False, resultado.detenida_por_rechazo_permanente


def _pull_fuentes_cuenta(config: Config) -> dict[str, str] | None:
    """One pull of every source Carlos connected through Cuenta Duna
    (`BUZON-FUENTES-PULL-1`). Returns `{id_fuente: access_token}` for every
    source ACTIVE this run, or `None` the moment Cuenta Duna is not
    configured at all or the pull itself failed -- in neither case is this
    an error for the pass as a whole: the caller (`comando_sincronizar`)
    just runs every LOCAL source exactly as if this function did not
    exist.

    On success (even an empty list), this also:
    - writes/refreshes a `fuente.json` for every returned source, keyed by
      `fuentes.id_fuente_cuenta` -- never a `credencial.bin`: the token
      lives only in the dict this function returns, for this one run.
    - marks any PREVIOUSLY-active `origen="cuenta"` source that Cuenta
      Duna no longer returns as inactive, without touching its cursor or
      its rules -- "a revoked source simply stops appearing", per this
      slice's own build instructions, and a later reconnect resumes them
      unchanged.
    """
    if not config.cuenta_configurada:
        return None

    cliente = _construir_cliente_cuenta(config)
    try:
        fuentes_pulladas = cliente.listar_fuentes()
    except CuentaPullError as exc:
        print(f"cuenta: {exc.motivo}", file=sys.stderr)
        return None
    finally:
        cliente.cerrar()

    momento = _ahora()
    tokens: dict[str, str] = {}
    presentes: set[str] = set()
    for pullada in fuentes_pulladas:
        id_fuente = modulo_fuentes.id_fuente_cuenta(pullada.id)
        presentes.add(id_fuente)
        # BUZON-ZOHO-REST-1 -- a Zoho source whose `servidor_cuentas` Cuenta
        # Duna has not learned (`None`) is NEVER read against a guessed
        # host: saved inactive instead, exactly like a source Cuenta Duna
        # no longer returns at all, so the existing `reingreso_requerido`
        # alert (`_estado_wire_para`, below) already covers it and it
        # simply does not run this pass.
        activa = not (pullada.proveedor == "zoho" and pullada.servidor_cuentas is None)
        if activa:
            tokens[id_fuente] = pullada.access_token
            if pullada.proveedor == "reenvio":
                # BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1 -- a reconnect
                # (this source is back) clears any revocation marker from
                # before, so a later revoke-again starts its own 30-day
                # retention fresh rather than resuming a stale countdown.
                modulo_alerta.limpiar_revocada(
                    str(modulo_fuentes.directorio_fuente(config.directorio_datos, id_fuente))
                )
        modulo_fuentes.guardar_fuente(
            config.directorio_datos,
            FuenteConfig(
                id=id_fuente,
                proveedor=pullada.proveedor,
                direccion=pullada.direccion,
                etiqueta=pullada.direccion,
                token_finanzas_ref=config.cuenta_sub,
                activa=activa,
                origen="cuenta",
                id_fuente_conectada=pullada.id,
                servidor_cuentas=pullada.servidor_cuentas,
                dominio_api=pullada.dominio_api,
            ),
        )

    inactivadas = 0
    for existente in modulo_fuentes.listar_fuentes(config.directorio_datos):
        # BUZON-VARIAS-PERSONAS-1 -- scoped to the CONFIGURED person's own
        # sources only (`cuenta_sub_efectiva` falls back to `token_
        # finanzas_ref`, which this very loop has always set to `config.
        # cuenta_sub` -- so every pre-existing owner source still matches).
        # Without this, this pull -- which only ever returns the OWNER's
        # own sources -- would inactivate every OTHER person's own source
        # too, since none of them is ever in `presentes` here.
        if (
            existente.origen == "cuenta"
            and existente.activa
            and existente.id not in presentes
            and modulo_fuentes.cuenta_sub_efectiva(existente) == config.cuenta_sub
        ):
            modulo_fuentes.guardar_fuente(config.directorio_datos, dataclasses.replace(existente, activa=False))
            inactivadas += 1
            if existente.proveedor == "reenvio":
                # BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1 -- the FIRST pass
                # that sees this `reenvio` source revoked starts its own
                # 30-day retention clock, from THIS instant -- never
                # guessed later from a pass that simply still finds it
                # revoked (`marcar_revocada`'s own set-once guard).
                modulo_alerta.marcar_revocada(
                    str(modulo_fuentes.directorio_fuente(config.directorio_datos, existente.id)), momento
                )

    # BUZON-CUENTA-PULL-VISIBLE-1 -- count-only, never a URL, a sub, an
    # email or a token: the one line that tells a successful pull apart
    # from one that never happened. A failed pull already has its own
    # line above (`cuenta: {exc.motivo}`); this is the success twin.
    print(f"cuenta: pull ok fuentes={len(fuentes_pulladas)} inactivadas={inactivadas}")
    _actualizar_cuenta_estado(
        config,
        "ultimo_pull",
        {
            "en": registro.formato_fecha_utc(momento),
            "fuentes": len(fuentes_pulladas),
            "inactivadas": inactivadas,
        },
    )

    return tokens


def _listar_personas_cuenta(config: Config, cliente: CuentaClient) -> list[str] | None:
    """BUZON-VARIAS-PERSONAS-1 -- every person this client (`buzon`) may
    serve, read to the LAST page before anything else runs -- this slice's
    own build instructions: "read every page before acting". A repeated
    cursor or more than `LIMITE_PAGINAS_PERSONAS` pages is a FAILED list,
    `None`, same as any other failed pull -- never trusted enough to
    inactivate anyone or pull anyone's own sources this pass."""
    personas: list[str] = []
    vistas: set[str] = set()
    desde: str | None = None
    paginas = 0
    try:
        while True:
            pagina = cliente.listar_personas(desde=desde)
            personas.extend(pagina.personas)
            if pagina.siguiente is None:
                return personas
            if pagina.siguiente in vistas or paginas >= LIMITE_PAGINAS_PERSONAS:
                print("cuenta: personas error=paginacion_invalida", file=sys.stderr)
                return None
            vistas.add(pagina.siguiente)
            desde = pagina.siguiente
            paginas += 1
    except CuentaPullError as exc:
        print(f"cuenta: {exc.motivo}", file=sys.stderr)
        return None


def _marcar_fuentes_de_persona_inactivas(
    config: Config, fuentes: list[FuenteConfig], momento: datetime.datetime
) -> int:
    """Marks every still-active source in `fuentes` inactive -- cursor,
    rules and credential untouched, exactly like today's single-person
    revocation (`_pull_fuentes_cuenta`'s own inactivation above). A
    `reenvio` source also starts its own 30-day retention clock
    (`BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1`), the SAME marker
    `_limpiar_reenvio_revocados` already reads -- its own next run picks
    up the cleanup, whoever the source belonged to. Returns how many
    sources were actually marked (an already-inactive one is a no-op)."""
    marcadas = 0
    for existente in fuentes:
        if not existente.activa:
            continue
        modulo_fuentes.guardar_fuente(config.directorio_datos, dataclasses.replace(existente, activa=False))
        marcadas += 1
        if existente.proveedor == "reenvio":
            modulo_alerta.marcar_revocada(
                str(modulo_fuentes.directorio_fuente(config.directorio_datos, existente.id)), momento
            )
    return marcadas


# BUZON-VARIAS-PERSONAS-1 -- distinct, greppable prefixes
# `sincronizar._motivo_usuario_no_existe`/`_motivo_cuenta_rechazo_cliente`
# (and `reenvio.py`'s own copies) write into `ResultadoPasada.motivo`/
# `ResultadoPasadaReenvio.motivo` -- the one way `_ejecutar_una_fuente_de_
# persona` below tells these two outcomes apart from an ordinary stop,
# without widening `_ejecutar_una_fuente`'s own return shape (kept exactly
# as it was for every existing caller and test).
_PREFIJO_MOTIVO_USUARIO_NO_EXISTE = "cuenta/finanzas usuario_no_existe"
_PREFIJO_MOTIVO_CUENTA_RECHAZO_CLIENTE = "cuenta rechazo_cliente"


@dataclasses.dataclass(frozen=True)
class _ResultadoFuentePersona:
    """One other person's own source's outcome this pass -- never a unit
    failure by itself except `detuvo_el_resto` (decision 5: Cuenta
    refusing the `buzon` CLIENT itself, not one person's own access)."""

    corrida: bool = False
    sin_reglas: bool = False
    esperando_finanzas: bool = False
    detuvo_el_resto: bool = False


def _ejecutar_una_fuente_de_persona(
    config: Config,
    fuente: FuenteConfig,
    persona_sub: str,
    cliente_finanzas: FinanzasClient,
    cliente_r2: R2Client | None,
    cliente_cuenta_multi: CuentaClient,
    token_proveedor: str,
) -> _ResultadoFuentePersona:
    """Runs ONE other person's own source for this pass -- the SAME
    `_ejecutar_una_fuente`/`_ejecutar_una_fuente_reenvio` every local or
    configured-person source already runs through, with a fresh per-
    attempt Finanzas assertion (`cliente_cuenta_multi.crear_asercion`)
    instead of the bearer token, and `cliente_cuenta_multi`'s own `sub`
    override for the `reenvio`-only Gmail confirmation / "who may post"
    gate (`sub_cuenta=persona_sub`).

    A whole mailbox (google/microsoft/zoho) with NO `reglas.json` is never
    even read (decision 6: no request to the provider, no guessed rules) --
    `sin_reglas=True`. A `reenvio` source with no `reglas.json` accepts
    everything its person forwarded instead (`reglas.reglas_aceptar_todo`):
    forwarding it here IS the choice. A `reglas.json` that exists is
    obeyed exactly like any other source's; a malformed one is an error
    exactly like today, never "accept everything"."""
    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    ruta_reglas = Path(directorio) / NOMBRE_ARCHIVO_REGLAS

    if fuente.proveedor != "reenvio" and not ruta_reglas.is_file():
        return _ResultadoFuentePersona(sin_reglas=True)

    def obtener_asercion() -> str:
        return cliente_cuenta_multi.crear_asercion(sub=persona_sub)

    try:
        if fuente.proveedor == "reenvio":
            reglas_predeterminadas = None if ruta_reglas.is_file() else reglas_aceptar_todo()
            linea, motivo, _, _ = _ejecutar_una_fuente_reenvio(
                config,
                fuente,
                cliente_finanzas,
                cliente_r2,
                cliente_cuenta_multi,
                sub_cuenta=persona_sub,
                obtener_asercion=obtener_asercion,
                reglas_predeterminadas=reglas_predeterminadas,
            )
        else:
            linea, motivo, _, _ = _ejecutar_una_fuente(
                config,
                fuente,
                cliente_finanzas,
                token_cuenta=token_proveedor,
                obtener_asercion=obtener_asercion,
            )
    except Exception as exc:
        # BUZON-CLI-PER-SOURCE-CATCHALL-1's own twin for this path -- one
        # other person's own broken source must never stop this pass, let
        # alone every OTHER person's.
        linea, motivo = _fallo_inesperado_fuente(directorio, exc)

    print(f"fuente={fuente.id} {linea}")
    if motivo is None:
        return _ResultadoFuentePersona(corrida=True)

    print(f"fuente={fuente.id} parada: {motivo}", file=sys.stderr)
    if motivo.startswith(_PREFIJO_MOTIVO_CUENTA_RECHAZO_CLIENTE):
        return _ResultadoFuentePersona(corrida=True, detuvo_el_resto=True)
    if motivo.startswith(_PREFIJO_MOTIVO_USUARIO_NO_EXISTE):
        return _ResultadoFuentePersona(corrida=True, esperando_finanzas=True)
    return _ResultadoFuentePersona(corrida=True)


def _ejecutar_varias_personas(
    config: Config,
    cliente_finanzas: FinanzasClient,
    cliente_r2: R2Client | None,
    momento: datetime.datetime,
) -> bool:
    """BUZON-VARIAS-PERSONAS-1 -- everyone Cuenta Duna lists OTHER than the
    configured person (`BUZON_CUENTA_SUB`, already served by `_pull_
    fuentes_cuenta`/the ordinary per-source loop above, which runs FIRST
    and is entirely untouched by this function -- decision 2: "they run
    first" and "are excluded from the new path even when Cuenta lists
    them"). A no-op, printing nothing at all, unless `config.varias_
    personas` is on.

    Returns whether this path hit a condition that must fail THIS pass's
    own unit (decision 5: Cuenta refusing the `buzon` client itself, 401 or
    422 `audiencia_no_permitida`, while signing) -- never for an ordinary
    per-source stop, which is already visible exactly like a local/owner
    source's own stop (printed, logged in `historial.jsonl`)."""
    if not config.varias_personas:
        return False

    cliente_multi = _construir_cliente_cuenta_multi(config)
    try:
        personas = _listar_personas_cuenta(config, cliente_multi)
        if personas is None:
            return False
        # Decision 2 -- the configured person is served by the EXISTING,
        # unchanged path above; never served twice.
        personas = [sub for sub in personas if sub != config.cuenta_sub]

        todas_las_fuentes = modulo_fuentes.listar_fuentes(config.directorio_datos)
        fuentes_por_sub: dict[str, list[FuenteConfig]] = {}
        for f in todas_las_fuentes:
            sub = modulo_fuentes.cuenta_sub_efectiva(f)
            if sub is not None and sub != config.cuenta_sub:
                fuentes_por_sub.setdefault(sub, []).append(f)

        # Decision 4 -- a person missing from a COMPLETE list is treated
        # like today's revoked source: inactive. Scoped to exactly that
        # person's own sources, never anyone else's.
        inactivadas = 0
        for sub_ausente in sorted(set(fuentes_por_sub) - set(personas)):
            inactivadas += _marcar_fuentes_de_persona_inactivas(
                config, fuentes_por_sub[sub_ausente], momento
            )

        fallo_pull = 0
        fuentes_corridas = 0
        sin_reglas = 0
        esperando_finanzas = 0
        conflictos = 0
        algun_fallo_unitario = False

        for persona_sub in personas:
            try:
                pulladas = cliente_multi.listar_fuentes(sub=persona_sub)
            except CuentaPullError as exc:
                # Decision 4 -- one person's failed pull touches only that
                # person: her sources do not run and stay exactly as they
                # are, and nothing is marked inactive. Never her own `sub`.
                print(f"cuenta: persona pull {exc.motivo}", file=sys.stderr)
                fallo_pull += 1
                continue

            presentes: set[str] = set()
            fuentes_a_correr: list[tuple[FuenteConfig, str]] = []
            for pullada in pulladas:
                id_fuente = modulo_fuentes.id_fuente_cuenta(pullada.id)
                presentes.add(id_fuente)
                try:
                    existente = modulo_fuentes.cargar_fuente(config.directorio_datos, id_fuente)
                except FuenteInvalidaError:
                    existente = None
                if existente is not None:
                    sub_existente = modulo_fuentes.cuenta_sub_efectiva(existente)
                    if sub_existente is not None and sub_existente != persona_sub:
                        # Decision 3 -- a source never changes person.
                        conflictos += 1
                        continue

                activa = not (pullada.proveedor == "zoho" and pullada.servidor_cuentas is None)
                if activa and pullada.proveedor == "reenvio":
                    modulo_alerta.limpiar_revocada(
                        str(modulo_fuentes.directorio_fuente(config.directorio_datos, id_fuente))
                    )
                nueva_fuente = FuenteConfig(
                    id=id_fuente,
                    proveedor=pullada.proveedor,
                    direccion=pullada.direccion,
                    etiqueta=pullada.direccion,
                    token_finanzas_ref=persona_sub,
                    activa=activa,
                    origen="cuenta",
                    id_fuente_conectada=pullada.id,
                    servidor_cuentas=pullada.servidor_cuentas,
                    dominio_api=pullada.dominio_api,
                    cuenta_sub=persona_sub,
                )
                modulo_fuentes.guardar_fuente(config.directorio_datos, nueva_fuente)
                if activa:
                    fuentes_a_correr.append((nueva_fuente, pullada.access_token))

            # Removed-from-THIS-person sources only -- decision 4's own
            # test instruction: "today's loop would switch off everybody
            # else's sources: pin that with a test."
            for existente in fuentes_por_sub.get(persona_sub, []):
                if existente.activa and existente.id not in presentes:
                    inactivadas += _marcar_fuentes_de_persona_inactivas(config, [existente], momento)

            for fuente, token_proveedor in fuentes_a_correr:
                resultado = _ejecutar_una_fuente_de_persona(
                    config, fuente, persona_sub, cliente_finanzas, cliente_r2, cliente_multi, token_proveedor
                )
                if resultado.sin_reglas:
                    sin_reglas += 1
                    continue
                if resultado.corrida:
                    fuentes_corridas += 1
                if resultado.esperando_finanzas:
                    esperando_finanzas += 1
                if resultado.detuvo_el_resto:
                    algun_fallo_unitario = True
                    break
            if algun_fallo_unitario:
                break

        # Decision 8 -- one count-only line per pass, never a sub, an
        # email or a token.
        print(
            f"personas: listados={len(personas)} fallo_pull={fallo_pull} "
            f"fuentes_corridas={fuentes_corridas} sin_reglas={sin_reglas} "
            f"esperando_finanzas={esperando_finanzas} inactivadas={inactivadas} "
            f"conflictos={conflictos}"
        )
        return algun_fallo_unitario
    finally:
        cliente_multi.cerrar()


def _limpiar_reenvio_revocados(
    config: Config, cliente_r2: R2Client | None, fuentes: list[FuenteConfig], momento: datetime.datetime
) -> None:
    """BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1 -- every INACTIVE `reenvio`
    source's own `pendientes/<token>/` backlog in R2 is kept, unread, for
    `reenvio.DIAS_RETENCION_REVOCADO` days after ITS OWN revocation (so a
    mistaken revocation can still be undone with nothing lost in between),
    then deleted by the next ordinary pass -- never by this source's own
    pass, since a revoked source is never iterated by `comando_sincronizar`
    at all (`fuentes_activas`'s own filter already excludes it).

    `fuentes` is every source this install has, active or not (`cli.py`'s
    own caller already has the full list in hand, from before it filtered
    down to `activas`) -- this function does its own filtering, down to
    `proveedor == "reenvio" and not activa`, so it is never called with
    the wrong set by construction. `cliente_r2 is None` (R2 not configured
    at all) is a silent no-op: nothing to clean up if nothing can ever be
    read.

    A source whose own `alerta.cargar_revocada_desde` is still `None` --
    revoked before this marker existed, or whose write never happened for
    any other reason -- records ITS OWN revocation as starting NOW rather
    than being deleted on the very first pass that notices the marker
    absent; never a guess about when it actually happened. Never touches
    a source still `activa` -- the filter above, not a second check.

    Prints one line per object actually deleted (count-only, invariant 2
    -- never the object's own key) and, only when at least one object was
    actually deleted this pass (never for a revoked source still within
    its own retention window, which would print "eliminados=0" on every
    single pass for no reason), one summary line naming how many objects
    were deleted across how many revoked sources -- the "count in the
    summary" this follow-up's own ruling asked for. An `R2Error` on one
    source's own listing or delete is reported on its own line and never
    stops this function from checking every OTHER revoked source."""
    if cliente_r2 is None:
        return
    eliminados_total = 0
    fuentes_revisadas = 0
    for fuente in fuentes:
        if fuente.proveedor != "reenvio" or fuente.activa:
            continue
        fuentes_revisadas += 1
        directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
        desde = modulo_alerta.cargar_revocada_desde(directorio)
        if desde is None:
            modulo_alerta.marcar_revocada(directorio, momento)
            continue
        if momento - desde < datetime.timedelta(days=DIAS_RETENCION_REVOCADO):
            continue
        token = fuente.direccion.split("@", 1)[0]
        try:
            eliminados_total += eliminar_pendientes_revocado(
                cliente_r2,
                token,
                cada_eliminacion=lambda id_fuente=fuente.id: print(
                    f"fuente={id_fuente} revocado limpieza eliminado"
                ),
            )
        except R2Error as exc:
            print(f"fuente={fuente.id} r2 limpieza error={exc}", file=sys.stderr)
            continue
    if eliminados_total:
        print(f"reenvio: limpieza revocados eliminados={eliminados_total} fuentes_revisadas={fuentes_revisadas}")


# BUZON-ESTADO-REAL-1 -- the three stop reasons `_agregar_historial` ever
# records for a pass that stopped BEFORE it ever reached `listar_mensajes`
# (microsoft/imap/google) or the R2 `pendientes/<token>/` listing (reenvio):
# an auth failure raised before a provider is even built (`_ejecutar_una_
# fuente`'s own first `except`), a `reglas.json` that failed to parse
# (either runner's own `reglas error=...` bail-out), or -- `reenvio` only --
# no R2 client configured at all. Every OTHER `errors` value, including
# `None` (a clean pass), means this pass DID reach the mailbox, whatever
# happened to the mail it found afterwards (a mid-pass auth failure, a
# transient Finanzas error, a permanent rejection).
#
# BUZON-ESTADO-REAL-2 -- every pass written by THIS connector from here on
# carries `RegistroPasada.leyo_buzon` directly (set at the one place that
# actually knows, `_agregar_historial`'s own caller), so `_leyo_buzon` below
# reads that first and never needs this list extended for a future stop
# reason. This prefix match survives ONLY as the fallback for a line written
# BEFORE this slice (`leyo_buzon is None`) -- read-only, never rewritten, and
# never extended again: a stop reason added after this slice is a `leyo_
# buzon` value set at the call site, not a new prefix here.
_PREFIJOS_PASADA_SIN_LECTURA = (
    "auth error=",
    "reglas error=",
    "r2 error=no_configurado",
)


def _leyo_buzon(pasada: modulo_historial.RegistroPasada) -> bool:
    """Whether `pasada` actually reached this source's own mailbox (or, for
    `reenvio`, its own R2 bucket). The persisted `leyo_buzon` is authoritative
    whenever it is present; only a legacy line that predates it (`leyo_buzon
    is None`) falls back to the closed, hand-maintained prefix list in
    `_PREFIJOS_PASADA_SIN_LECTURA` above."""
    if pasada.leyo_buzon is not None:
        return pasada.leyo_buzon
    return pasada.errors is None or not pasada.errors.startswith(_PREFIJOS_PASADA_SIN_LECTURA)


def _estado_wire_para(config: Config, fuente: FuenteConfig) -> FuenteEstadoWire | None:
    """This source's own heartbeat row for `enviar_estado`, or `None` only
    when there is NOTHING true at all to report: no pass of this source's
    own has ever reached the mailbox (`_leyo_buzon`), there is no earlier
    success persisted outside `historial.jsonl`'s own bound either
    (`historial.cargar_ultimo_exito`, BUZON-ESTADO-REAL-2), and it is not
    currently failing on auth. Even then it joins the next heartbeat the
    moment a pass of its own reaches the mailbox, or starts failing on
    auth, again.

    `ultimo_paso_en`/`vistos`/`reenviados` come from, in order:

    1. The LATEST pass still retained in `historial.jsonl` that reached the
       mailbox (BUZON-ESTADO-REAL-1, fixing the false "ultimo paso hoy" a
       purely auth-failing source used to show) -- this run's own fresh
       numbers for a source that just ran and reached it, or an earlier
       run's for one that did not reach it again this time.
    2. `historial.cargar_ultimo_exito` (BUZON-ESTADO-REAL-2) when (1) found
       none in the retained window -- a source whose last TRUE success fell
       off the 20-pass cap keeps reporting it, however long the failing
       streak since has run; closes BUZON-ESTADO-REAL-1-2 (Carlos's own
       `hotmail-carlos`, failing every retained pass since 3 Dec ~17:20Z,
       used to simply vanish here).
    3. `alerta.cargar_auth_fallando_desde` (BUZON-ESTADO-REAL-2) when NEITHER
       (1) nor (2) exists at all -- a source that has NEVER once succeeded
       but is failing on auth right now is still sent, WITH the alert, never
       dropped: `cuenta.FuenteEstadoWire.ultimo_paso_en` is a REQUIRED wire
       field (`str`, never `| None` -- `buzon-estado-a-cuenta-v1.md`'s own
       contract gives no nullable form to fall back to, restated verbatim in
       `cuenta.py`'s own module docstring), so this sends the one real,
       non-fabricated instant this connector can name for a source with no
       success ever recorded: the moment its CURRENT unbroken run of auth
       failures began, with `vistos`/`reenviados` both `0` -- true, not a
       fabricated zero, since nothing has ever been read.

    When none of the three exists, there is genuinely nothing true to send
    (never synced, and not currently auth-failing either) -- `None`, same as
    before this slice; never fabricated as zero, which would read as
    "checked, found nothing" rather than "did not check".

    `alerta="reingreso_requerido"` for exactly the two reconnect-needed
    cases this connector already tracks: an `origen="cuenta"` source Cuenta
    Duna no longer returns (`activa=False`), or ANY source (local or
    Cuenta-sourced) whose own auth is failing RIGHT NOW
    (`alerta.cargar_auth_fallando_desde` -- set the moment a pass fails on
    auth, cleared the moment one authenticates again). Unlike `estado`/
    `alertas`' own operator-facing ALERTA, this reads that marker with NO
    hour threshold at all (BUZON-ESTADO-REAL-1): `BUZON_ALERTA_AUTH_HORAS`
    is a noise control for the operator's own console, never a reason to
    tell the person on Cuenta's screen their mail is flowing when it is
    not.

    `alerta="error"` (`BUZON-CLI-PER-SOURCE-CATCHALL-1`) for four cases this
    connector can now attribute to a single source, checked in this order:
    its MOST RECENT retained pass stopped on a permanent Finanzas rejection
    (`registros[-1].rechazo_permanente`, BUZON-SIGUIENTE-SEGUIMIENTO-
    2026-12-04-A -- the cursor never advances past it, so it never self-
    heals); `UMBRAL_AISLADOS_CONSECUTIVOS` or more consecutive passes each
    isolating at least one message (`alerta.cargar_aislados_consecutivos`,
    BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG -- the SAME message retried
    and re-skipped every pass, while every other message in this source
    still flows); `UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS` or more
    consecutive passes each stopping on the SAME Finanzas-specific transient
    condition (`alerta.cargar_finanzas_transitorio_consecutivas`,
    BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- Finanzas itself, not this
    mailbox, is what needs attention); or it stopped on something
    `comando_sincronizar`'s own per-source boundary caught
    (`_fallo_inesperado_fuente` -- rules
    loading, a cursor read, a token-cache read, building the provider...),
    never an auth problem (checked first, above, and never both at once by
    construction: that boundary only fires for an exception neither
    `_ejecutar_una_fuente` nor `_ejecutar_una_fuente_reenvio` already turned
    into an auth marker). This is the contract's OTHER `alerta` member
    (`cuenta.AlertaEstadoWire`, `cuenta.py:92`) -- named by the contract but,
    before `BUZON-CLI-PER-SOURCE-CATCHALL-1`, never actually sent. `None`
    otherwise -- a `reglas error=...`/`r2 error=no_configurado` stop, or no
    stop at all, is not something this connector attributes to a single
    source either.

    `fuente_conectada_id` (`CUENTA-BUZON-FUENTE-ID-ECO-2`) is the Cuenta
    Duna id Cuenta itself sent for this mailbox, echoed back so Cuenta can
    link this heartbeat row to the `fuente_conectada` it already knows
    about -- `None` for a local source, via `fuentes.id_fuente_conectada_
    efectiva`, which also recovers it for a `fuente.json` written before
    this slice."""
    # BUZON-REENVIO-RECEPTOR-1 -- `"reenvio"` is not a value `buzon-estado-
    # a-cuenta-v1.md`'s own `proveedor` enum (`cuenta.ProveedorEstadoWire`)
    # accepts yet; sending it would be exactly the kind of cross-repo wire
    # change this slice's own build instructions said to avoid. Left out of
    # the heartbeat entirely until a follow-up slice extends that contract
    # -- never guessed at here.
    if fuente.proveedor == "reenvio":
        return None

    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    registros, _ = modulo_historial.leer_historial(directorio)
    ultimo_exitoso = next((pasada for pasada in reversed(registros) if _leyo_buzon(pasada)), None)

    alerta: str | None = None
    if fuente.origen == "cuenta" and not fuente.activa:
        alerta = "reingreso_requerido"
    elif modulo_alerta.cargar_auth_fallando_desde(directorio) is not None:
        alerta = "reingreso_requerido"
    elif registros and registros[-1].rechazo_permanente:
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A -- a permanent Finanzas
        # rejection never advances this source's own cursor, so the SAME
        # message is retried, and rejected again, forever: the contract's
        # OTHER `alerta` member (`"error"`, `cuenta.AlertaEstadoWire`) is the
        # right one here too, the same value `BUZON-CLI-PER-SOURCE-
        # CATCHALL-1` already sends for an unexpected per-source exception --
        # this is a DIFFERENT condition reaching the SAME already-agreed wire
        # value, never a new one. `leyo_buzon` is `True` for this pass (the
        # mailbox WAS reached), so the existing `PREFIJO_ERROR_INESPERADO`
        # check below never also fires for it.
        alerta = "error"
    elif modulo_alerta.cargar_aislados_consecutivos(directorio) >= UMBRAL_AISLADOS_CONSECUTIVOS:
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG -- a third already-
        # agreed path to the SAME `alerta="error"` wire value: this source
        # keeps retrying and re-skipping one isolated message, pass after
        # pass, with every OTHER message still flowing normally (unlike
        # `rechazo_permanente`, nothing here is blocked behind it).
        alerta = "error"
    elif (
        modulo_alerta.cargar_finanzas_transitorio_consecutivas(directorio)
        >= UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS
    ):
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- a fourth already-
        # agreed path to the SAME `alerta="error"` wire value: this source
        # keeps hitting the SAME Finanzas-specific transient condition,
        # pass after pass, even after its own in-pass retries.
        alerta = "error"
    elif (
        registros
        and not _leyo_buzon(registros[-1])
        and (registros[-1].errors or "").startswith(PREFIJO_ERROR_INESPERADO)
    ):
        alerta = "error"

    if ultimo_exitoso is not None:
        ultimo_paso_en = ultimo_exitoso.finalizado_en
        vistos = ultimo_exitoso.vistos
        reenviados = ultimo_exitoso.reenviados
    else:
        persistido = modulo_historial.cargar_ultimo_exito(directorio)
        if persistido is not None:
            ultimo_paso_en = persistido.finalizado_en
            vistos = persistido.vistos
            reenviados = persistido.reenviados
        else:
            auth_fallando_desde = modulo_alerta.cargar_auth_fallando_desde(directorio)
            if auth_fallando_desde is None:
                return None
            ultimo_paso_en = registro.formato_fecha_utc(auth_fallando_desde)
            vistos = 0
            reenviados = 0

    return FuenteEstadoWire(
        fuente_id=fuente.id,
        proveedor=fuente.proveedor,
        direccion=fuente.direccion,
        etiqueta=fuente.etiqueta or None,
        origen="cuenta" if fuente.origen == "cuenta" else "buzon",
        ultimo_paso_en=ultimo_paso_en,
        vistos=vistos,
        reenviados=reenviados,
        alerta=alerta,
        # CUENTA-BUZON-FUENTE-ID-ECO-2 -- `id_fuente_conectada_efectiva`
        # already returns `None` for a local source, so this is correct
        # unconditionally, not just "only for origen == cuenta".
        fuente_conectada_id=modulo_fuentes.id_fuente_conectada_efectiva(fuente),
    )


def _enviar_estado_a_cuenta(config: Config) -> None:
    """`BUZON-ESTADO-A-CUENTA-1` -- the push side of
    `../dev-protocol/contracts/buzon-estado-a-cuenta-v1.md`. A no-op unless
    BOTH `config.enviar_estado_cuenta` (the off-by-default switch) and
    `config.cuenta_configurada` (there is a `sub` and a credential to push
    with) hold. The CONFIGURED person's own heartbeat -- every local
    source plus the owner's own Cuenta-pulled ones -- is unchanged from
    before this slice: one push, under `config.cuenta_sub`.

    BUZON-VARIAS-PERSONAS-1, decision 7 -- with `config.varias_personas`
    on, every OTHER person gets her OWN heartbeat too, carrying ONLY her
    own sources (never the configured person's, never another person's --
    a heartbeat that carried a stranger's mailbox would show them someone
    else's mail). One failed heartbeat never stops the next person's.

    Never fails the pass: a `CuentaPullError` (bad credential, Cuenta Duna
    down, an unknown `sub`) is caught here and logged as one count-only
    line, exactly like `_pull_fuentes_cuenta`'s own failure path."""
    if not config.enviar_estado_cuenta or not config.cuenta_configurada:
        return

    ahora = _ahora()
    todas = modulo_fuentes.listar_fuentes(config.directorio_datos)

    def _pertenece_al_propietario(fuente: FuenteConfig) -> bool:
        if fuente.origen != "cuenta":
            return True  # a local source belongs to the configured person
        return modulo_fuentes.cuenta_sub_efectiva(fuente) == config.cuenta_sub

    fuentes_wire = [
        wire
        for fuente in todas
        if _pertenece_al_propietario(fuente) and (wire := _estado_wire_para(config, fuente)) is not None
    ]

    cliente = _construir_cliente_cuenta(config)
    try:
        cliente.enviar_estado(fuentes_wire, enviado_en=ahora)
    except CuentaPullError as exc:
        print(f"cuenta: {exc.motivo}", file=sys.stderr)
    else:
        # BUZON-CUENTA-PULL-VISIBLE-1 -- count-only, never a URL, a sub, an
        # email or a token: the success twin of the failure line above.
        # `enviar_estado` only ever returns (never raises) on
        # `cuenta.ESTADO_HTTP_OK`, so that is the one code a success line
        # can ever report.
        print(f"cuenta: estado enviado fuentes={len(fuentes_wire)} http={ESTADO_HTTP_OK}")
        _actualizar_cuenta_estado(
            config,
            "ultimo_estado",
            {
                "en": registro.formato_fecha_utc(ahora),
                "fuentes": len(fuentes_wire),
                "http": ESTADO_HTTP_OK,
            },
        )
    finally:
        cliente.cerrar()

    if not config.varias_personas:
        return

    otras_por_sub: dict[str, list[FuenteConfig]] = {}
    for fuente in todas:
        if _pertenece_al_propietario(fuente):
            continue
        sub = modulo_fuentes.cuenta_sub_efectiva(fuente)
        if sub is not None:
            otras_por_sub.setdefault(sub, []).append(fuente)
    if not otras_por_sub:
        return

    cliente_multi = _construir_cliente_cuenta_multi(config)
    try:
        for sub_persona in sorted(otras_por_sub):
            fuentes_wire_persona = [
                wire
                for fuente in otras_por_sub[sub_persona]
                if (wire := _estado_wire_para(config, fuente)) is not None
            ]
            try:
                cliente_multi.enviar_estado(fuentes_wire_persona, enviado_en=ahora, sub=sub_persona)
            except CuentaPullError as exc:
                print(f"cuenta: {exc.motivo}", file=sys.stderr)
            else:
                print(f"cuenta: estado enviado fuentes={len(fuentes_wire_persona)} http={ESTADO_HTTP_OK}")
    finally:
        cliente_multi.cerrar()


def _fallo_inesperado_fuente(directorio: str, exc: Exception) -> tuple[str, str]:
    """BUZON-CLI-PER-SOURCE-CATCHALL-1 -- the one place `comando_sincronizar`'s
    own per-source boundary turns an exception neither `_ejecutar_una_fuente`
    nor `_ejecutar_una_fuente_reenvio` already caught (rules loading, a
    cursor read, a token-cache read, building the provider, or anything
    else outside `ejecutar_pasada`'s own per-message loop,
    BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D) into exactly the same shape
    every other stop reason already gets: one `estado.json` line, one
    `historial.jsonl` entry with `leyo_buzon=False`, and the exception's own
    CLASS name -- never its message, which could carry an address or any
    other piece of this pass's own data. Returns `(linea, motivo)` so the
    caller prints and logs them exactly like every other source's own
    stop."""
    motivo = f"{PREFIJO_ERROR_INESPERADO}{type(exc).__name__}"
    momento = _ahora()
    # This catchall only ever fires OUTSIDE `ejecutar_pasada`'s own
    # per-message loop (see this function's own docstring), so there was
    # never a Finanzas POST to retry either -- `reintentos_finanzas=0` is
    # exact, not a placeholder.
    linea = registro.linea_resumen(
        Contadores(), motivo, finalizado_en=momento, reintentos=0, reintentos_finanzas=0
    )
    cripto.asegurar_directorio_datos(Path(directorio))
    cripto.escribir_archivo_sensible(Path(directorio) / NOMBRE_ARCHIVO_ESTADO, linea.encode("utf-8"))
    _agregar_historial(
        directorio, Contadores(), motivo, momento, leyo_buzon=False, reintentos_finanzas=0
    )
    return linea, motivo


def comando_sincronizar(config: Config) -> int:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA -- holds `bloqueo.py`'s own
    pass-level lock for the ENTIRE pass below (`_comando_sincronizar_pasada`),
    so a second invocation of this same command -- an operator running it by
    hand while the timer-triggered one is still active, or two manual runs
    at once -- never interleaves its own reads and writes of a source's
    cursor/historial/estado with the first one's. Prints the same kind of
    one-line, content-free `error:` this command already prints for "no
    active sources" and returns 1, rather than raising, the moment another
    live process already holds it; never blocks waiting for it to clear."""
    try:
        modulo_bloqueo.adquirir_bloqueo_pasada(config.directorio_datos)
    except modulo_bloqueo.BloqueoActivoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        return _comando_sincronizar_pasada(config)
    finally:
        modulo_bloqueo.liberar_bloqueo_pasada(config.directorio_datos)


def _comando_sincronizar_pasada(config: Config) -> int:
    _migrar_si_necesario(config)
    _reparar_permisos_si_necesario(config)
    tokens_cuenta = _pull_fuentes_cuenta(config)

    todas_las_fuentes = modulo_fuentes.listar_fuentes(config.directorio_datos)
    activas = [f for f in todas_las_fuentes if f.activa]
    # BUZON-VARIAS-PERSONAS-1, decision 8 -- with the switch on, an empty
    # `activas` here only means "nobody local, and not the configured
    # person either" -- another person's own sources may still be waiting
    # to be pulled for the very first time this pass. The early "no active
    # sources" exit below is for the switch-off world only; with it on,
    # this falls through into the ordinary body (whose own `for fuente in
    # activas:` loop below is then simply a no-op) so `_ejecutar_varias_
    # personas` still gets to run -- a pass with no active LOCAL source but
    # a successful personas list is normal: exit 0, revoked cleanup
    # included.
    if not activas and not config.varias_personas:
        # BUZON-SINCRONIZAR-SIN-ACTIVAS-BLOQUEA-LIMPIEZA-1 -- a revoked
        # `reenvio` source's own retention cleanup (`_limpiar_reenvio_
        # revocados`, BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1) must still run
        # on a pass with no active source at all: the early return below
        # used to skip straight past it, so an install whose only source
        # was ever a now-revoked `reenvio` one never reached the 30-day
        # cleanup and its R2 backlog stayed forever -- the exact thing that
        # follow-up was built to end.
        hay_reenvio_revocado = any(f.proveedor == "reenvio" and not f.activa for f in todas_las_fuentes)
        cliente_r2_limpieza = (
            _construir_cliente_r2(config) if hay_reenvio_revocado and config.reenvio_r2_configurado else None
        )
        try:
            _limpiar_reenvio_revocados(config, cliente_r2_limpieza, todas_las_fuentes, _ahora())
        finally:
            if cliente_r2_limpieza is not None:
                cliente_r2_limpieza.cerrar()
        print("error: no active sources configured", file=sys.stderr)
        return 1

    cliente_finanzas = FinanzasClient(config)
    # BUZON-REENVIO-RECEPTOR-1 -- built ONCE for the whole pass, when at
    # least one `reenvio` source is actually active, exactly like
    # `cliente_finanzas` above; `None` when not configured at all, which
    # `_ejecutar_una_fuente_reenvio` turns into that source's own clear,
    # non-crashing stop reason. Also built for a REVOKED `reenvio` source
    # with no active one at all (BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1),
    # so its own retention countdown and eventual cleanup never wait on an
    # active `reenvio` source existing.
    hay_fuente_reenvio = any(f.proveedor == "reenvio" for f in activas)
    hay_reenvio_revocado = any(f.proveedor == "reenvio" and not f.activa for f in todas_las_fuentes)
    # BUZON-VARIAS-PERSONAS-1 -- with the switch on, another person's own
    # `reenvio` source might be pulled for the FIRST time this very pass,
    # so `activas`/`todas_las_fuentes` above (captured before any pull has
    # ever run for them) can never rule that out in advance -- built
    # whenever R2 is configured at all, same as a known `reenvio` source
    # would already force.
    cliente_r2 = (
        _construir_cliente_r2(config)
        if (hay_fuente_reenvio or hay_reenvio_revocado or config.varias_personas)
        and config.reenvio_r2_configurado
        else None
    )
    cliente_cuenta_reenvio = (
        _construir_cliente_cuenta(config) if hay_fuente_reenvio and config.cuenta_configurada else None
    )
    # BUZON-ESTADO-UNIDAD-HONESTA-1 -- tracks only a failure the operator
    # does NOT already have a remedy for through `alertas --json`/the
    # Cuenta heartbeat (an auth stop that needs `entrar`, or a permanent
    # Finanzas rejection, both read straight off each source's own 4th/3rd
    # return value below, never re-derived). A pass where every stopped
    # source stopped on one of those two is reported exactly like today
    # (printed, logged, alerted) but is NOT a unit failure: `exit 0`. Any
    # OTHER stop -- an unexpected exception, a transient Finanzas/network
    # error, a `reglas.json`/R2-config bug -- still sets this and the pass
    # still exits 1, exactly as before this slice.
    algun_fallo_no_alertado = False
    try:
        for fuente in activas:
            try:
                if fuente.origen == "cuenta":
                    token_cuenta = (tokens_cuenta or {}).get(fuente.id)
                    if token_cuenta is None:
                        # The pull failed, was not configured, or this
                        # source simply was not in THIS pull's result -- it
                        # does not run this pass, and that is not a failure
                        # of the pass: its cursor is untouched, ready for
                        # the next pull.
                        continue
                    if fuente.proveedor == "reenvio":
                        linea, motivo, fue_fallo_auth, fue_rechazo_permanente = _ejecutar_una_fuente_reenvio(
                            config, fuente, cliente_finanzas, cliente_r2, cliente_cuenta_reenvio
                        )
                    else:
                        linea, motivo, fue_fallo_auth, fue_rechazo_permanente = _ejecutar_una_fuente(
                            config, fuente, cliente_finanzas, token_cuenta=token_cuenta
                        )
                else:
                    linea, motivo, fue_fallo_auth, fue_rechazo_permanente = _ejecutar_una_fuente(
                        config, fuente, cliente_finanzas
                    )
            except Exception as exc:
                # BUZON-CLI-PER-SOURCE-CATCHALL-1 -- anything neither
                # `_ejecutar_una_fuente` nor `_ejecutar_una_fuente_reenvio`
                # already turned into this source's own clean stop (rules
                # loading, a cursor read, a token-cache read, building the
                # provider...) still must not stop every OTHER source --
                # `KeyboardInterrupt`/`SystemExit` are `BaseException`, not
                # `Exception`, so they still propagate and stop the run.
                # Never one of the two alerted stops (BUZON-ESTADO-UNIDAD-
                # HONESTA-1): an unexpected exception is exactly the "a
                # bug" case that must keep the unit's own exit code 1.
                directorio_fallo = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
                linea, motivo = _fallo_inesperado_fuente(directorio_fallo, exc)
                fue_fallo_auth = False
                fue_rechazo_permanente = False
            print(f"fuente={fuente.id} {linea}")
            if motivo is not None:
                parada = f"fuente={fuente.id} parada: {motivo}"
                if fue_fallo_auth:
                    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-V -- the FIRST
                    # pass that stops on auth already names the next step,
                    # not only once `alerta=si` joins it `BUZON_ALERTA_AUTH_
                    # HORAS` later: an operator reading ONLY the journal
                    # (never `estado`/`alertas --json`) used to see a bare
                    # cause code for up to a full day with nothing telling
                    # them what to run. `_remedio_credencial` is the SAME
                    # canned text `estado`/`alertas --json` already print
                    # for this exact source (`BUZON-REMEDIO-COMANDO-HOST-1`),
                    # never a new one, so the three can never drift apart.
                    parada += f" remedio={_remedio_credencial(fuente)}"
                    if _estado_alerta(config, fuente, _ahora()) is not None:
                        parada += " alerta=si"
                print(parada, file=sys.stderr)
                if not (fue_fallo_auth or fue_rechazo_permanente):
                    algun_fallo_no_alertado = True

        # BUZON-VARIAS-PERSONAS-1 -- runs AFTER the configured person's and
        # every local source's own loop above, decision 2's "they run
        # first"; a no-op, printing nothing, with the switch off. Re-reads
        # `fuentes/` for the cleanup call below so a source this run just
        # inactivated (the configured person's, or another person's) is
        # already reflected there, exactly like `_pull_fuentes_cuenta`'s
        # own inactivation already is by the time this point is reached.
        if _ejecutar_varias_personas(config, cliente_finanzas, cliente_r2, _ahora()):
            algun_fallo_no_alertado = True
        todas_las_fuentes = modulo_fuentes.listar_fuentes(config.directorio_datos)
        _limpiar_reenvio_revocados(config, cliente_r2, todas_las_fuentes, _ahora())
    finally:
        cliente_finanzas.cerrar()
        if cliente_r2 is not None:
            cliente_r2.cerrar()
        if cliente_cuenta_reenvio is not None:
            cliente_cuenta_reenvio.cerrar()

    _enviar_estado_a_cuenta(config)
    return 1 if algun_fallo_no_alertado else 0


def _imprimir_total_diario(id_fuente: str, directorio: str, ahora: datetime.datetime) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-H -- this source's own running
    total since midnight in `ZONA_NEGOCIO` (America/Bogota, never UTC --
    BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP), from `total_diario.json`,
    which survives `historial.jsonl`'s own 20-pass (roughly 3-hour, at the
    timer's 10-minute cadence) window. Printed only when the file's own
    `fecha` matches TODAY's, by `ahora`'s own clock: a source stuck for days
    shows a stale date there (correctly -- see `historial`'s own module
    docstring), and repeating a day-old total labelled as "today" would
    mislead rather than help, so this stays silent and lets the
    ALERTA/silence line above explain why there is nothing to add up
    today."""
    total = modulo_historial.cargar_total_diario(directorio)
    if total is None or total.fecha != _fecha_negocio(ahora):
        return
    print(
        f"fuente={id_fuente} hoy({total.fecha}) vistos={total.vistos} reenviados={total.reenviados} "
        f"duplicados={total.duplicados} ya_enviados={total.ya_enviados} omitidos={total.omitidos} "
        f"pasadas={total.pasadas}"
    )


def _imprimir_historial(id_fuente: str, directorio: str, limite: int) -> None:
    """A compact table of PREVIOUS passes -- the line just printed above
    this (from `estado.json`) already shows the latest one, so this drops
    that same entry (`historial`'s own last line) and shows up to `limite`
    of the ones before it, most recent first. A corrupt line is skipped and
    noted once, by count -- never raised, and never shown as a row."""
    registros, descartadas = modulo_historial.leer_historial(directorio)
    if descartadas:
        print(
            f"fuente={id_fuente} historial: {descartadas} linea(s) descartada(s) (formato invalido)",
            file=sys.stderr,
        )
    previas = registros[:-1] if registros else []
    if not previas or limite <= 0:
        return
    for pasada in reversed(previas[-limite:]):
        errors_txt = pasada.errors if pasada.errors is not None else "-"
        # Only shown when that past pass actually retried a Finanzas POST --
        # same "only shown when nonzero" rule `registro.linea_resumen` already
        # follows for this field (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ),
        # so a row with nothing to report there stays exactly as it was.
        reintentos_finanzas_txt = (
            f" reintentos_finanzas={pasada.reintentos_finanzas}" if pasada.reintentos_finanzas else ""
        )
        print(
            f"fuente={id_fuente} historial finalizado_en={pasada.finalizado_en} "
            f"vistos={pasada.vistos} reenviados={pasada.reenviados} duplicados={pasada.duplicados} "
            f"ya_enviados={pasada.ya_enviados} omitidos={pasada.omitidos} "
            f"errors={errors_txt}{reintentos_finanzas_txt}"
        )


def comando_estado(config: Config, *, pasadas: int | None = None) -> int:
    _migrar_si_necesario(config)
    _reparar_permisos_si_necesario(config)
    _imprimir_estado_cuenta(config)
    todas = modulo_fuentes.listar_fuentes(config.directorio_datos)
    if not todas:
        print("cursor=none")
        return 0

    limite_pasadas = (
        min(pasadas, modulo_historial.CAPACIDAD) if pasadas is not None else PASADAS_PREDETERMINADAS
    )

    algun_fallo = False
    for fuente in todas:
        directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))

        if not auth.cache_cargable(config, directorio):
            print(
                f"fuente={fuente.id} error: the credential could not be decrypted "
                "under the configured key",
                file=sys.stderr,
            )
            algun_fallo = True
            continue

        ruta_cursor = Path(directorio) / modulo_cursor.NOMBRE_ARCHIVO
        if ruta_cursor.is_file():
            datos = json.loads(ruta_cursor.read_text(encoding="utf-8"))
            print(f"fuente={fuente.id} cursor={datos['cursor']}")
        else:
            print(f"fuente={fuente.id} cursor=none")
            # BUZON-ESTADO-FUENTE-NUEVA-NUDGE-1 -- no cursor yet means
            # either "never completed entrar" or "signed in but never
            # synced"; `origen="cuenta"` has no entrar step at all, so it
            # is always the second. Each gets its own next command.
            if fuente.origen == "local" and not _tiene_credencial(directorio):
                print(f"fuente={fuente.id} siguiente: ejecute 'entrar --fuente {fuente.id}' para firmar")
            else:
                print(f"fuente={fuente.id} siguiente: ejecute 'sincronizar' para la primera pasada")

        ruta_estado = Path(directorio) / NOMBRE_ARCHIVO_ESTADO
        if ruta_estado.is_file():
            print(f"fuente={fuente.id} {ruta_estado.read_text(encoding='utf-8').strip()}")

        _imprimir_total_diario(fuente.id, directorio, _ahora())

        _imprimir_permisos_fuente(fuente, directorio)

        en_alerta = _estado_alerta(config, fuente, _ahora())
        if en_alerta is not None:
            desde, horas = en_alerta
            print(
                f"fuente={fuente.id} ALERTA credencial caida desde "
                f"{registro.formato_fecha_utc(desde)} ({horas} h) -- "
                f"reconectar: {_remedio_credencial(fuente)}"
            )
        else:
            # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A -- checked next,
            # same priority as the auth alert above (a stuck source is not
            # "silent": it keeps seeing the one stuck item every pass, so
            # the silence check below would never catch it on its own).
            entrada_rechazo = _entrada_rechazo_permanente(config, fuente)
            if entrada_rechazo is not None:
                print(
                    f"fuente={fuente.id} ALERTA rechazo permanente desde "
                    f"{entrada_rechazo['desde']} -- {entrada_rechazo['remedio']}"
                )
                entrada_aislado = None
            else:
                # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG -- checked next,
                # same priority as the rechazo check above: a source stuck
                # retrying one isolated message is not "silent" either
                # (every OTHER message keeps flowing, so `ultimo_visto_en`
                # keeps moving and the silence check below would never
                # catch it on its own).
                entrada_aislado = _entrada_mensaje_aislado(config, fuente)
            if entrada_aislado is not None:
                print(
                    f"fuente={fuente.id} ALERTA mensaje aislado durante "
                    f"{entrada_aislado['pasadas_consecutivas']} pasadas seguidas -- "
                    f"{entrada_aislado['remedio']}"
                )
                entrada_finanzas_transitorio = None
            elif entrada_rechazo is None:
                # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- checked next,
                # same priority as the two checks above: a source stuck on
                # the SAME Finanzas-specific transient condition is not
                # "silent" either (it keeps seeing mail; it just cannot post
                # it, so `ultimo_visto_en` keeps moving).
                entrada_finanzas_transitorio = _entrada_finanzas_transitorio(config, fuente)
            else:
                entrada_finanzas_transitorio = None
            if entrada_finanzas_transitorio is not None:
                print(
                    f"fuente={fuente.id} ALERTA Finanzas transitorio durante "
                    f"{entrada_finanzas_transitorio['pasadas_consecutivas']} pasadas seguidas -- "
                    f"{entrada_finanzas_transitorio['remedio']}"
                )
            elif entrada_rechazo is None and entrada_aislado is None:
                # BUZON-ESTADO-ALERTA-SILENCIO-1 -- `comando_alertas` has shown
                # a silence alert since BUZON-IMAP-FECHA-DROP-Y-SILENCIO-1, but
                # `estado` (what `duna-deploy-buzon status` actually runs) never
                # printed its twin: a source gone quiet read exactly like one
                # that is fine, right here, where Carlos and Main actually look.
                # Checked only when there is no auth alert already, same
                # priority `comando_alertas` already gives the two (an auth
                # failure already explains the silence).
                # BUZON-SILENCIO-SIN-CORREO-NUEVO-1 -- split in two: the
                # provider itself having nothing new is not something to
                # revise, so it never prints as "ALERTA".
                entrada_silencio = _entrada_silencio(config, fuente, _ahora())
                if entrada_silencio is not None:
                    if entrada_silencio["tipo"] == "silencio_info":
                        print(
                            f"fuente={fuente.id} sin correo nuevo en el proveedor desde "
                            f"{entrada_silencio['desde']} ({entrada_silencio['horas']} h): "
                            "nada que revisar en Buzon"
                        )
                    else:
                        print(
                            f"fuente={fuente.id} ALERTA silencio desde "
                            f"{entrada_silencio['desde']} ({entrada_silencio['horas']} h) -- "
                            f"{entrada_silencio['remedio']}"
                        )

        _imprimir_historial(fuente.id, directorio, limite_pasadas)

    return 1 if algun_fallo else 0


def comando_alertas(config: Config) -> int:
    """Machine-readable: every source currently past its own auth-failure
    threshold (BUZON-ALERTA-AUTH-1), OR -- when it is not already an auth
    alert -- stopped on a permanent Finanzas rejection
    (`"tipo": "rechazo_permanente"`, BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A,
    no threshold: see `_entrada_rechazo_permanente`), OR -- when neither of
    those explains it -- stuck retrying and re-skipping the same provider-
    isolated message for `UMBRAL_AISLADOS_CONSECUTIVOS` or more passes in a
    row (`"tipo": "mensaje_aislado"`, BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-
    AG: see `_entrada_mensaje_aislado`), OR -- when none of those explains it
    -- hitting the SAME Finanzas-specific transient condition for
    `UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS` or more passes in a row
    (`"tipo": "finanzas_transitorio"`, BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-
    AH: see `_entrada_finanzas_transitorio`), OR -- when none of those
    explains it either -- past its own mail-silence threshold
    (BUZON-ALERTA-SILENCIO-1), as a JSON list -- `[]` when none. A silence
    entry's own `tipo` (BUZON-SILENCIO-SIN-CORREO-NUEVO-1) is
    `"silencio_info"` when the provider itself has nothing new (no action
    needed) or `"silencio"` when it moved while Buzon forwarded nothing --
    `_entrada_silencio` is the one place that decides, shared with
    `estado`'s own printed line, so both always agree. Read-only, exits 0
    either way: Main's own session-start hub check reads this through
    `duna-deploy-buzon alertas` to relay a dead credential, a source stuck
    on a permanent rejection, or a genuinely gone-quiet source to the desk,
    never a token, password or address beyond the source's own id."""
    _migrar_si_necesario(config)
    todas = modulo_fuentes.listar_fuentes(config.directorio_datos)
    ahora = _ahora()
    alertas: list[dict[str, object]] = []
    for fuente in todas:
        en_alerta = _estado_alerta(config, fuente, ahora)
        if en_alerta is not None:
            desde, horas = en_alerta
            alertas.append(
                {
                    "fuente": fuente.id,
                    "tipo": "auth",
                    "desde": registro.formato_fecha_utc(desde),
                    "horas": horas,
                    "remedio": _remedio_credencial(fuente),
                }
            )
            continue
        entrada_rechazo = _entrada_rechazo_permanente(config, fuente)
        if entrada_rechazo is not None:
            alertas.append(entrada_rechazo)
            continue
        entrada_aislado = _entrada_mensaje_aislado(config, fuente)
        if entrada_aislado is not None:
            alertas.append(entrada_aislado)
            continue
        entrada_finanzas_transitorio = _entrada_finanzas_transitorio(config, fuente)
        if entrada_finanzas_transitorio is not None:
            alertas.append(entrada_finanzas_transitorio)
            continue
        entrada_silencio = _entrada_silencio(config, fuente, ahora)
        if entrada_silencio is None:
            continue
        alertas.append(entrada_silencio)
    print(json.dumps(alertas))
    return 0


def comando_fuentes(config: Config) -> int:
    _migrar_si_necesario(config)
    todas, errores = modulo_fuentes.listar_fuentes_con_errores(config.directorio_datos)
    if not todas and not errores:
        print("no sources configured")
        return 0

    for fuente in todas:
        estado_txt = "activa" if fuente.activa else "inactiva"
        print(
            f"{fuente.id} proveedor={fuente.proveedor} direccion={fuente.direccion} "
            f"etiqueta={fuente.etiqueta} estado={estado_txt}"
        )
    for error in errores:
        print(f"fuente={error.id} error: {error.motivo}", file=sys.stderr)
    return 1 if errores else 0


def comando_agregar_fuente(
    config: Config,
    *,
    proveedor: str,
    id_fuente: str,
    direccion: str,
    host: str,
    puerto: int,
    token_finanzas: str,
    etiqueta: str | None,
    carpetas: list[str] | None = None,
) -> int:
    """Writes a new `fuente.json` -- never signs in. `entrar --fuente
    <id>` is the next, separate step (build instructions for
    `BUZON-FUENTE-IMAP-1`)."""
    if proveedor != "imap":
        print(f"error: agregar-fuente does not support provider {proveedor!r} yet", file=sys.stderr)
        return 1

    if len(id_fuente) > LIMITE_ID_FUENTE_AGREGAR:
        print(
            f"error: source id {id_fuente!r} is {len(id_fuente)} characters, "
            f"over the {LIMITE_ID_FUENTE_AGREGAR}-character limit",
            file=sys.stderr,
        )
        return 1

    _migrar_si_necesario(config)
    existentes = modulo_fuentes.listar_fuentes(config.directorio_datos)
    if any(f.id == id_fuente for f in existentes):
        print(f"error: a source named {id_fuente!r} already exists", file=sys.stderr)
        return 1

    modulo_fuentes.guardar_fuente(
        config.directorio_datos,
        FuenteConfig(
            id=id_fuente,
            proveedor="imap",
            direccion=direccion,
            etiqueta=etiqueta or direccion,
            token_finanzas_ref=token_finanzas,
            activa=True,
            host=host,
            port=puerto,
            carpetas=tuple(carpetas) if carpetas else None,
        ),
    )
    print(f"fuente {id_fuente!r} agregada: ejecute 'entrar --fuente {id_fuente}' para firmar.")
    return 0


def comando_carpetas(config: Config, id_fuente: str) -> int:
    """Read-only: logs in to ONE imap source with its already-stored app
    password and prints every folder the server's own `LIST` returns --
    name, flags, and whether this source would read it today -- so the
    operator can see, before the first sync, whether a shared mailbox like
    Zoho's is exposed at all, and under what name. Never prints message
    content, and never the credential (`BUZON-IMAP-CARPETAS-INCLUIDAS-1`).

    For every folder THIS source would read, also prints its own counts
    (`BUZON-CARPETAS-CONTEO-1`): MESSAGES, UIDNEXT, UIDVALIDITY (from the
    same EXAMINE `cliente_imap.diagnosticar_carpeta` issues), this source's
    own stored UID watermark for that folder (`marca`, "sin marca" when
    none is stored yet), and how many messages carry a UID past it
    (`nuevos`) -- the line that tells apart "no mail arrived" (`nuevos=0`)
    from "mail is there and a pass is not seeing it" (`nuevos` > 0 while
    `sincronizar` keeps reporting `vistos=0`).

    For every folder THIS source would NOT read, also prints MESSAGES and
    UIDNEXT (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`, `cliente_imap.
    diagnosticar_carpeta_no_leida`, the same read-only EXAMINE, never
    UIDVALIDITY or a watermark, which this source has none of for a folder
    it has never synced) -- so an operator can tell "nothing arrived
    anywhere" apart from "mail is piling up somewhere this source was never
    going to look". A Junk/Spam folder among them also gets its own count
    of messages that arrived in the last 7 days (`ultimos_7_dias`, one more
    read-only `UID SEARCH SINCE`), or `ultimos_7_dias=desconocido` with the
    server's own reason whenever that SEARCH itself fails -- never guessed.

    One folder's own broken EXAMINE or SEARCH is reported on its own line
    and never stops the rest of this report (same isolation `listar_mensajes`
    already gives a live pass, BUZON-IMAP-MENSAJE-AISLADO-1) -- only a
    connection-level failure still stops the whole command."""
    _migrar_si_necesario(config)
    todas = modulo_fuentes.listar_fuentes(config.directorio_datos)
    try:
        fuente = next(f for f in todas if f.id == id_fuente)
    except StopIteration:
        print(f"error: no such source: {id_fuente}", file=sys.stderr)
        return 1

    if fuente.proveedor != "imap":
        print(f"error: {id_fuente!r} is not an imap source", file=sys.stderr)
        return 1

    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    try:
        password = credencial_imap.obtener_credencial(config, directorio)
    except (credencial_imap.SinCredencialError, cripto.ClaveInvalidaError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    assert fuente.host is not None and fuente.port is not None
    cursor_proveedor_inicial = modulo_cursor.cargar_cursor_proveedor(directorio)
    cliente = ClienteImap(
        host=fuente.host,
        puerto=fuente.port,
        usuario=fuente.direccion,
        password=password,
        carpetas=fuente.carpetas,
        cursor_proveedor_inicial=cursor_proveedor_inicial,
    )
    desde_7_dias = _ahora() - datetime.timedelta(days=7)
    try:
        try:
            listado = cliente.listar_carpetas_con_estado()
        except ClienteImapError as exc:
            print(f"error: imap {exc}", file=sys.stderr)
            return 1

        for nombre, banderas, incluida in listado:
            banderas_txt = ",".join(banderas) if banderas else "-"
            linea = f"carpeta={nombre!r} banderas={banderas_txt} leida={'si' if incluida else 'no'}"
            if incluida:
                try:
                    diagnostico = cliente.diagnosticar_carpeta(nombre)
                except ClienteImapErrorTransitorio as exc:
                    linea += f" error=imap {exc}"
                else:
                    marca_txt = (
                        f"{diagnostico.marca[0]}:{diagnostico.marca[1]}"
                        if diagnostico.marca is not None
                        else "sin marca"
                    )
                    nuevos_txt = str(diagnostico.nuevos) if diagnostico.nuevos is not None else "sin marca"
                    linea += (
                        f" mensajes={diagnostico.mensajes} uidnext={diagnostico.uidnext} "
                        f"uidvalidity={diagnostico.uidvalidity} marca={marca_txt} nuevos={nuevos_txt}"
                    )
            else:
                try:
                    diagnostico_no_leida = cliente.diagnosticar_carpeta_no_leida(
                        nombre, banderas, desde_7_dias=desde_7_dias
                    )
                except ClienteImapErrorTransitorio as exc:
                    linea += f" error=imap {exc}"
                else:
                    linea += (
                        f" mensajes={diagnostico_no_leida.mensajes} "
                        f"uidnext={diagnostico_no_leida.uidnext}"
                    )
                    if diagnostico_no_leida.es_spam:
                        if diagnostico_no_leida.ultimos_7_dias is not None:
                            linea += f" ultimos_7_dias={diagnostico_no_leida.ultimos_7_dias}"
                        else:
                            linea += (
                                " ultimos_7_dias=desconocido"
                                f" error=imap {diagnostico_no_leida.ultimos_7_dias_error}"
                            )
            print(linea)
    finally:
        cliente.cerrar()
    return 0


def comando_carpetas_graph(config: Config, id_fuente: str) -> int:
    """Read-only: the microsoft-source twin of `comando_carpetas` above
    (`BUZON-CARPETAS-MICROSOFT-CLI-1`) -- signs in with the already-stored
    token and prints every top-level mail folder Graph's own
    `/me/mailFolders` returns: display name, id, and well-known name
    where one applies, so the operator can choose a `carpetas` entry for
    `fijar-carpetas` without guessing. The Junk Email row also prints its
    own `totalItemCount` as `total_junk` (`BUZON-CARPETAS-CONTEO-NO-
    LEIDAS-1`) and, now, the actual Microsoft twin of the IMAP report's
    own Junk/Spam 7-day ARRIVAL count as `ultimos_7_dias`
    (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1`,
    `graph.GraphClient.listar_carpetas`'s own `desde_7_dias`) -- never
    prints message content."""
    _migrar_si_necesario(config)
    todas = modulo_fuentes.listar_fuentes(config.directorio_datos)
    try:
        fuente = next(f for f in todas if f.id == id_fuente)
    except StopIteration:
        print(f"error: no such source: {id_fuente}", file=sys.stderr)
        return 1

    if fuente.proveedor != "microsoft":
        print(f"error: {id_fuente!r} is not a microsoft source", file=sys.stderr)
        return 1

    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    try:
        token = auth.obtener_token(config, directorio)
    except auth.SinCuentaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    desde_7_dias = _ahora() - datetime.timedelta(days=7)
    cliente = GraphClient(token)
    try:
        listado = cliente.listar_carpetas(desde_7_dias=desde_7_dias)
    except GraphError as exc:
        print(f"error: {exc.motivo}", file=sys.stderr)
        return 1
    finally:
        cliente.cerrar()

    for carpeta in listado:
        bien_conocida = carpeta.bien_conocida or "-"
        linea = f"carpeta={carpeta.nombre!r} bien_conocida={bien_conocida} id={carpeta.id}"
        if carpeta.total_junk is not None:
            linea += f" total_junk={carpeta.total_junk}"
        if carpeta.ultimos_7_dias is not None:
            linea += f" ultimos_7_dias={carpeta.ultimos_7_dias}"
        elif carpeta.ultimos_7_dias_error is not None:
            linea += f" ultimos_7_dias=desconocido error={carpeta.ultimos_7_dias_error}"
        print(linea)
    return 0


def comando_fijar_carpetas(
    config: Config, id_fuente: str, *, carpetas: list[str] | None, todas: bool
) -> int:
    """Sets (`carpetas` given) or, with `todas`, removes `carpetas` on an
    existing imap or microsoft source's `fuente.json` -- the operator
    tool `deploy/host/README.md` used to say did not exist for a
    microsoft source (BUZON-CARPETAS-MICROSOFT-CLI-1; `agregar-fuente
    imap`'s own `--carpeta` already covers it at CREATE time, but not for
    an EXISTING source of either provider). Writes atomically
    (`fuentes.guardar_fuente_atomico`), preserving every other field, and
    never touches `credencial.bin` or the cursor."""
    _migrar_si_necesario(config)
    try:
        fuente = modulo_fuentes.cargar_fuente(config.directorio_datos, id_fuente)
    except FuenteInvalidaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if fuente.proveedor not in ("imap", "microsoft"):
        print(
            f"error: {id_fuente!r} is a {fuente.proveedor!r} source; fijar-carpetas only "
            "supports imap and microsoft sources",
            file=sys.stderr,
        )
        return 1

    antes = list(fuente.carpetas) if fuente.carpetas else []
    nuevas: tuple[str, ...] | None = None if todas else tuple(carpetas or [])
    modulo_fuentes.guardar_fuente_atomico(
        config.directorio_datos, dataclasses.replace(fuente, carpetas=nuevas or None)
    )
    despues = list(nuevas) if nuevas else []
    print(f"fuente={id_fuente} carpetas antes={antes}")
    print(f"fuente={id_fuente} carpetas despues={despues}")
    return 0


def comando_rebobinar_cursor(
    config: Config, id_fuente: str, fecha: str, *, aplicar: bool
) -> int:
    """Rewinds one source's own date cursor to an earlier ISO date, so its
    next `sincronizar` pass re-reads everything the provider still has
    from that date on -- the only way to re-read a source after a bad
    pass (BUZON-CURSOR-REBOBINAR-CLI-1); today that otherwise means
    hand-editing `cursor.json` on the server. DRY-RUN by default: prints
    the current cursor and the computed new one, writes nothing. Only
    `--aplicar` writes, atomically (`cursor.guardar_cursor_atomico`, the
    same temp-file-then-`os.replace` technique `fijar-carpetas` already
    uses for `fuente.json`), and also clears `cursor_proveedor.json` --
    required for an IMAP source, whose own per-folder UID watermark would
    otherwise override the rewound date on the very next pass (see
    `cursor.borrar_cursor_proveedor`'s own docstring); a safe no-op for
    Microsoft and Gmail, which never read that file.

    Refuses: an unknown source (`FuenteInvalidaError`, same message
    `fijar-carpetas` already uses), a date that is not valid ISO 8601, a
    date in the future, and a date more than `LIMITE_REBOBINAR_DIAS` days
    before now.

    `--aplicar` takes `bloqueo.py`'s own pass lock before writing
    (BUZON-REBOBINAR-CURSOR-BLOQUEO-1): without it, a rewind that lands
    while a `sincronizar` pass is mid-flight on the SAME source races that
    pass's own read-modify-write of `cursor.json`/`cursor_proveedor.json`,
    and whichever of the two finishes last silently overwrites the
    other's -- mail then gets skipped (the pass's own advance lost under
    the rewind) or re-read and re-counted (the rewind lost under the
    pass's own advance). Refused with the same one-line, content-free
    `error:` `sincronizar` itself prints when the lock is already held,
    and the same non-zero exit; never blocks waiting for it to clear. The
    dry-run path never touches the lock, since it writes nothing.

    Re-forwarding mail already sent is NOT this command's own job to
    prevent: the next pass's own duplicate guard
    (`sincronizar.ejecutar_pasada`, via Finanzas' 200-vs-201 response on
    `id_externo` -- `finanzas.FinanzasClient.enviar_entrada`) answers
    every re-seen message `"duplicated"`, counted in
    `Contadores.duplicados`, never `reenviados` -- so a rewind can only
    ever re-count or newly forward mail, never re-forward what Finanzas
    already holds."""
    _migrar_si_necesario(config)
    try:
        fuente = modulo_fuentes.cargar_fuente(config.directorio_datos, id_fuente)
    except FuenteInvalidaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        nueva = datetime.datetime.fromisoformat(fecha)
    except ValueError:
        print(f"error: {fecha!r} is not a valid ISO 8601 date", file=sys.stderr)
        return 1
    if nueva.tzinfo is None:
        nueva = nueva.replace(tzinfo=datetime.UTC)

    ahora = _ahora()
    if nueva > ahora:
        print(f"error: {fecha!r} is in the future", file=sys.stderr)
        return 1
    if nueva < ahora - datetime.timedelta(days=LIMITE_REBOBINAR_DIAS):
        print(
            f"error: {fecha!r} is more than {LIMITE_REBOBINAR_DIAS} days back "
            f"(the {LIMITE_REBOBINAR_DIAS}-day limit)",
            file=sys.stderr,
        )
        return 1

    directorio = str(modulo_fuentes.directorio_fuente(config.directorio_datos, fuente.id))
    ruta_cursor = Path(directorio) / modulo_cursor.NOMBRE_ARCHIVO
    actual = (
        modulo_cursor.cargar_cursor(directorio, valor_inicial=nueva) if ruta_cursor.is_file() else None
    )
    antes_txt = actual.isoformat() if actual is not None else "none"
    tenia_cursor_proveedor = (Path(directorio) / modulo_cursor.NOMBRE_ARCHIVO_PROVEEDOR).is_file()

    print(f"fuente={fuente.id} cursor antes={antes_txt}")
    print(f"fuente={fuente.id} cursor despues={nueva.isoformat()}")
    if tenia_cursor_proveedor:
        print(f"fuente={fuente.id} cursor_proveedor antes=presente despues=none")

    if not aplicar:
        print(f"fuente={fuente.id} dry-run: nothing written (pass --aplicar to write)")
        return 0

    try:
        modulo_bloqueo.adquirir_bloqueo_pasada(config.directorio_datos)
    except modulo_bloqueo.BloqueoActivoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        modulo_cursor.guardar_cursor_atomico(directorio, nueva)
        modulo_cursor.borrar_cursor_proveedor(directorio)
    finally:
        modulo_bloqueo.liberar_bloqueo_pasada(config.directorio_datos)
    print(f"fuente={fuente.id} cursor rebobinado")
    return 0
