"""Per-source markers that turn a silent problem into a visible one --
`$BUZON_DATOS/fuentes/<id>/alerta.json` and `.../visto.json`, written
beside that same source's own `cursor.json` and `historial.jsonl`.

`alerta.json` carries only a timestamp: the UTC instant the FIRST auth
failure of the CURRENT unbroken run happened. Absent means this source
authenticated on its last completed pass, or has never failed at all.
`cli.py` is the one caller that decides WHEN a pass counts as an auth
failure (`ProveedorAutenticacionError`, the Finanzas `unauthorized` status,
or the `SinCuentaError`/`SinCredencialError`/`ClaveInvalidaError` family
raised before a provider is even built) -- this module only persists the
one timestamp, set once and kept until a pass clears it.

`visto.json` (BUZON-ALERTA-SILENCIO-1) carries only a timestamp too: the UTC
instant of the MOST RECENT pass that saw at least one message
(`Contadores.vistos > 0`) -- never set-once like `alerta.json`'s own
marker, since here the LATEST sighting is what matters. Deliberately not
`historial.jsonl`: that file is bounded to `historial.CAPACIDAD` (20)
entries, which for a source that runs every few minutes can hold as little
as 3h20 of history -- far too short to notice a mailbox that quietly
stopped producing anything a day ago. Absent means this source has never
once seen a message -- not "used to see mail", so `cli.py`'s own
`_estado_silencio` never calls that silence FROM `visto.json` alone.

`primera_pasada.json` (BUZON-CARPETAS-CONTEO-1) carries only a timestamp
too: the UTC instant of the FIRST pass this connector EVER attempted for
this source, set once and kept forever after -- `visto.json` above is
`None` for a source that has NEVER once seen a message, and before this
marker existed that meant `_estado_silencio` could never call such a
source silent either, however many empty passes it ran: a mailbox that
never once produced anything from the very start stayed invisible forever,
which is exactly the failure BUZON-ALERTA-SILENCIO-1 was meant to end.
`cli.py`'s own `_estado_silencio` falls back to THIS marker only when
`visto.json` is absent, so a source that used to see mail still measures
silence from its own last sighting, never from this older marker.

`aislados.json` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG) carries only
`{"aislados_consecutivos": <int>}`: the number of CONSECUTIVE passes,
ending with the most recent one, where this source's own provider
reported `omitidos_por_error_proveedor > 0` -- the same counter
`cli.py` already prints and folds into `historial.jsonl`'s `omitidos`
(BUZON-IMAP-MENSAJE-AISLADO-1/BUZON-GMAIL-MENSAJE-AISLADO-1), but never
itself persisted across passes before this slice, so a message a
provider isolates (its own FETCH or parse failing deterministically, the
cursor therefore never advancing past it) was retried, and re-skipped, on
every later pass forever with nothing anywhere naming how long that had
been going on. The caller (`cli.py`'s own `_ejecutar_una_fuente`) decides
the count each pass -- `0` whenever that pass's own `omitidos_por_error_
proveedor` is `0` (a "success": nothing isolated THIS pass, whether
because the stuck item finally cleared or there never was one), one more
than whatever was stored otherwise -- and calls `marcar_aislados_
consecutivos` unconditionally with that number; `0` deletes the file
rather than writing it, so "never counted" and "cleared back to zero"
read identically (absent). `cli.py`'s own `UMBRAL_AISLADOS_CONSECUTIVOS`
is the one place that decides when this count is high enough to raise an
ALERTA -- this module only persists the number.

`finanzas_transitorio.json` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH)
carries only `{"finanzas_transitorio_consecutivas": <int>}`: the number of
CONSECUTIVE passes, ending with the most recent one, where THIS source's
own pass stopped because `finanzas.FinanzasClient.enviar_entrada` returned
`estado="retry"` (a transport failure, 408, 429, or any 5xx, AFTER
`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R`'s own in-pass retries were
already exhausted) -- never a provider-side transient failure
(`ProveedorErrorTransitorio`, an R2 problem, or Cuenta Duna being
unreachable while confirming a `reenvio` sender): those already stop the
pass the same `detenida_por_error_transitorio` way, but this marker counts
ONLY the Finanzas-specific flag (`sincronizar.ResultadoPasada`/`reenvio.
ResultadoPasadaReenvio`'s own `detenida_por_error_transitorio_finanzas`),
since a source wedged on Finanzas itself needs a different remedy (check
Finanzas, not this mailbox or R2) than one wedged on its own provider or on
Cuenta. The caller (`cli.py`'s own `_ejecutar_una_fuente`/`_ejecutar_una_
fuente_reenvio`) decides the count each pass -- `0` whenever that pass did
NOT stop this way (a clean pass, or a stop for any other reason: "a success,
or an unrelated stop, both clear the count"), one more than whatever was
stored otherwise -- and calls `marcar_finanzas_transitorio_consecutivas`
unconditionally with that number; `0` deletes the file rather than writing
it, so "never counted" and "cleared back to zero" read identically
(absent), the same convention `aislados.json` above already set.
`cli.py`'s own `UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS` is the one place
that decides when this count is high enough to raise an ALERTA -- this
module only persists the number.

`mensajes_aislados.json` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO) carries
`{"mensajes": {"<id>": {"consecutivas": <int>, "pasadas_sin_ver": <int>}}}`:
one entry per message a provider has isolated at least once, keyed by a
SHA-256 digest of that provider's own stable id for it (`cli.py`'s own
`_huella_mensaje_aislado`) -- NEVER the raw provider id itself (a Gmail/
Graph/Zoho message id, or `ClienteImap`'s own `<carpeta>:<uidvalidity>:<uid>`/
`carpeta:<carpeta>`): invariant 2 (`CLAUDE.md`) forbids printing or logging a
Graph message id, or any provider's own equivalent, ANYWHERE in this
codebase, and `alertas --json` prints exactly this key (`cli.py`'s own
`_entrada_mensaje_aislado`). This module itself never hashes anything -- it
only ever sees, stores and returns whatever string its caller passes it,
which is always already a hash by the time it gets here; a test of THIS
module alone is free to pass a plain string instead, since nothing here
cares what shape an id takes, only whether the SAME one repeats. This is
`aislados.json` above's own fix: that marker counts a pass with
ANY isolated message the same as one stuck on the SAME message forever, so a
source whose isolated message changes every pass (never the same one twice)
reads identically to one truly wedged on one -- and a message that recovers
while a DIFFERENT one is still failing never clears anything, because the old
counter only sees "something failed again." `consecutivas` is this ONE id's own
streak -- one more than its last value when this id is isolated again THIS
pass, `0` the very first pass it is NOT (a recovery, cleared immediately, never
lingering at its old count). `pasadas_sin_ver` counts consecutive passes this id
has gone unseen; once it reaches `LIMITE_PASADAS_SIN_VER_MENSAJE_AISLADO` the
entry is dropped entirely, so a mailbox that isolates many different messages
over its life never grows this file forever. The caller (`cli.py`'s own
`_ejecutar_una_fuente`) decides the ids isolated each pass -- a provider with no
id of its own for an omission it still counted (none today) falls back to one
shared synthetic id, so that omission still accumulates a streak instead of
vanishing from this mechanism entirely -- and calls `marcar_mensajes_aislados`
unconditionally with that set; `cli.py` then takes the MAXIMUM streak across
every tracked id as this pass's own `aislados_consecutivos` (written to
`aislados.json` exactly as before), so `UMBRAL_AISLADOS_CONSECUTIVOS` and every
existing reader of that marker keep working unchanged, now measuring the right
thing.

`revocada.json` (BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1) carries only
`{"revocada_desde": <timestamp>}`: the UTC instant `cli.py`'s own
`_pull_fuentes_cuenta` first saw THIS `reenvio` source revoked (Cuenta Duna
stopped returning it) -- set once and kept until a reconnect clears it,
exactly like `alerta.json`'s own "start of the current unbroken run" marker
above, never overwritten by a later pass that still finds it revoked. A
source revoked before this marker existed, or whose write never happened
for any other reason, is NOT backdated by `_limpiar_reenvio_revocados`
(`cli.py`) the first time it notices the marker absent -- it records this
pass's own `momento` as `revocada_desde` instead, so the one thing never
guessed is WHEN a revocation this connector did not itself witness actually
happened. `limpiar_revocada` removes the marker the moment Cuenta Duna
returns the source again, so a reconnect-then-revoke-again cycle restarts
the retention countdown from the truly latest revocation, never a stale one
still sitting here from before.

`carpetas_actual.json`/`carpetas_base.json` (BUZON-SILENCIO-SIN-CORREO-
NUEVO-1) each carry one `{"carpetas_uidnext": {<carpeta>: <uidnext>}}`
map -- counts and UIDs only, never a subject, sender or address. `actual`
is simply the MOST RECENT pass's own map (`ClienteImap.carpetas_uidnext`,
BUZON-CARPETAS-CONTEO-1's own live-pass twin), overwritten every pass that
has one at all. `base` is the same shape but is the map from the START of
the CURRENT silence window: overwritten whenever a pass sees mail
(`vistos>0`, the window restarts) or set once, the very first time any map
is available at all, so a source that has never once seen mail still gets
a baseline to compare against instead of staying forever without one.
`cli.py`'s own `_proveedor_sin_cambios` compares the two: equal (same
folders, same UIDNEXTs) means nothing new has reached the provider since
the window started, so there is nothing in Buzon's own reach to check;
either one missing (no pass with folder/marker data yet, or that pass's
own marker call failed) always reads as "could not measure", never as
"nothing to check". Gmail and Graph populate this SAME map too
(BUZON-SILENCIO-INFO-GMAIL-GRAPH-1), via `GmailClient.carpetas_uidnext`/
`GraphClient.carpetas_uidnext` -- a single sentinel entry rather than real
folder names, since neither has a folder concept of its own, set by their
own dedicated `medir_marca_buzon` call rather than a byproduct of
`listar_mensajes` the way IMAP's UIDNEXT is."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Iterable

from duna_buzon import cripto

NOMBRE_ARCHIVO = "alerta.json"
NOMBRE_ARCHIVO_VISTO = "visto.json"
NOMBRE_ARCHIVO_PRIMERA_PASADA = "primera_pasada.json"
NOMBRE_ARCHIVO_AISLADOS = "aislados.json"
NOMBRE_ARCHIVO_MENSAJES_AISLADOS = "mensajes_aislados.json"
NOMBRE_ARCHIVO_FINANZAS_TRANSITORIO = "finanzas_transitorio.json"
NOMBRE_ARCHIVO_CARPETAS_ACTUAL = "carpetas_actual.json"
NOMBRE_ARCHIVO_CARPETAS_BASE = "carpetas_base.json"
NOMBRE_ARCHIVO_REVOCADA = "revocada.json"

# One more than `UMBRAL_AISLADOS_CONSECUTIVOS` (`cli.py`, 3) could ever need to
# stay meaningful, and the same order of magnitude as `historial.CAPACIDAD`
# (20) -- comfortably enough passes that a message genuinely mid-streak is
# never dropped out from under it, while a mailbox that isolates a different
# message every pass for a long time still has this file bounded.
LIMITE_PASADAS_SIN_VER_MENSAJE_AISLADO = 20


def _ruta(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO


def _ruta_visto(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_VISTO


def _ruta_primera_pasada(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_PRIMERA_PASADA


def _ruta_aislados(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_AISLADOS


def _ruta_finanzas_transitorio(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_FINANZAS_TRANSITORIO


def _ruta_carpetas_actual(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_CARPETAS_ACTUAL


def _ruta_carpetas_base(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_CARPETAS_BASE


def _ruta_revocada(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_REVOCADA


def cargar_auth_fallando_desde(directorio_fuente: str) -> datetime.datetime | None:
    ruta = _ruta(directorio_fuente)
    if not ruta.is_file():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return datetime.datetime.fromisoformat(datos["auth_fallando_desde"])


def marcar_auth_fallando(directorio_fuente: str, momento: datetime.datetime) -> None:
    """Sets `auth_fallando_desde` to `momento` ONLY when nothing is stored
    yet -- the first failure of an unbroken run is the one that sticks;
    every call after it, for the same run, is a no-op, by construction,
    so the alert's own `desde` always names the START of the run."""
    if cargar_auth_fallando_desde(directorio_fuente) is not None:
        return
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    contenido = json.dumps({"auth_fallando_desde": momento.isoformat()}).encode("utf-8")
    cripto.escribir_archivo_sensible(_ruta(directorio_fuente), contenido)


def limpiar_auth_fallando(directorio_fuente: str) -> None:
    """Removes the marker if present -- a no-op when there was none."""
    _ruta(directorio_fuente).unlink(missing_ok=True)


def cargar_ultimo_visto_en(directorio_fuente: str) -> datetime.datetime | None:
    """The UTC instant of the most recent pass that saw at least one
    message, or `None` when this source has never once seen one."""
    ruta = _ruta_visto(directorio_fuente)
    if not ruta.is_file():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return datetime.datetime.fromisoformat(datos["ultimo_visto_en"])


def marcar_ultimo_visto(directorio_fuente: str, momento: datetime.datetime) -> None:
    """Sets `ultimo_visto_en` to `momento` UNCONDITIONALLY -- unlike
    `marcar_auth_fallando`'s own set-once marker, this one tracks the
    LATEST sighting, so every pass that sees mail moves it forward."""
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    contenido = json.dumps({"ultimo_visto_en": momento.isoformat()}).encode("utf-8")
    cripto.escribir_archivo_sensible(_ruta_visto(directorio_fuente), contenido)


def cargar_primera_pasada_en(directorio_fuente: str) -> datetime.datetime | None:
    """The UTC instant of the FIRST pass this connector ever attempted for
    this source, or `None` when it has never attempted one at all."""
    ruta = _ruta_primera_pasada(directorio_fuente)
    if not ruta.is_file():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return datetime.datetime.fromisoformat(datos["primera_pasada_en"])


def marcar_primera_pasada(directorio_fuente: str, momento: datetime.datetime) -> None:
    """Sets `primera_pasada_en` to `momento` ONLY when nothing is stored
    yet -- the FIRST pass this source ever attempts is the one that
    sticks, set once and kept forever after (BUZON-CARPETAS-CONTEO-1), so
    `_estado_silencio`'s own fallback below always names when this
    connector actually started watching this source, never "now"."""
    if cargar_primera_pasada_en(directorio_fuente) is not None:
        return
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    contenido = json.dumps({"primera_pasada_en": momento.isoformat()}).encode("utf-8")
    cripto.escribir_archivo_sensible(_ruta_primera_pasada(directorio_fuente), contenido)


def cargar_aislados_consecutivos(directorio_fuente: str) -> int:
    """`0` when no marker is stored -- never counted yet, or cleared back
    to zero by a pass with nothing isolated; both read identically."""
    ruta = _ruta_aislados(directorio_fuente)
    if not ruta.is_file():
        return 0
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return int(datos["aislados_consecutivos"])


def marcar_aislados_consecutivos(directorio_fuente: str, consecutivas: int) -> None:
    """Overwrites the stored count with `consecutivas` -- the caller
    (`cli.py`) decides each pass whether that is `0` (a success) or one
    more than before. `0` removes the file instead of writing it, so a
    source that has never once isolated a message leaves no marker at
    all, exactly like a cleared one."""
    if consecutivas <= 0:
        _ruta_aislados(directorio_fuente).unlink(missing_ok=True)
        return
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    contenido = json.dumps({"aislados_consecutivos": consecutivas}).encode("utf-8")
    cripto.escribir_archivo_sensible(_ruta_aislados(directorio_fuente), contenido)


def _ruta_mensajes_aislados(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_MENSAJES_AISLADOS


def _cargar_mensajes_aislados_completo(directorio_fuente: str) -> dict[str, dict[str, int]]:
    ruta = _ruta_mensajes_aislados(directorio_fuente)
    if not ruta.is_file():
        return {}
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    mensajes = datos.get("mensajes") if isinstance(datos, dict) else None
    if not isinstance(mensajes, dict):
        return {}
    resultado: dict[str, dict[str, int]] = {}
    for id_bruto, entrada in mensajes.items():
        if not isinstance(entrada, dict):
            continue
        try:
            consecutivas = int(entrada["consecutivas"])
            pasadas_sin_ver = int(entrada["pasadas_sin_ver"])
        except (KeyError, TypeError, ValueError):
            continue
        resultado[str(id_bruto)] = {"consecutivas": consecutivas, "pasadas_sin_ver": pasadas_sin_ver}
    return resultado


def cargar_mensajes_aislados(directorio_fuente: str) -> dict[str, int]:
    """`{<id>: <racha consecutiva>}` for every message id this source has
    tracked -- `{}` when none is stored. Never exposes `pasadas_sin_ver`:
    that is this module's own bookkeeping for when to drop an id, not
    something a caller needs to decide whether a message is alert-worthy."""
    return {
        id_: entrada["consecutivas"] for id_, entrada in _cargar_mensajes_aislados_completo(directorio_fuente).items()
    }


def marcar_mensajes_aislados(directorio_fuente: str, ids_aislados_esta_pasada: Iterable[str]) -> dict[str, int]:
    """Called unconditionally, every pass, with every message id THIS pass's
    own provider isolated (possibly empty -- a clean pass). An id in that set
    gets one more than its last streak (`0` if never tracked before); an id
    NOT in that set -- tracked before, now recovered -- drops straight back to
    `0` (the alert for THAT id clears immediately, never lingering at its old
    count) and its own `pasadas_sin_ver` counts up, until it reaches
    `LIMITE_PASADAS_SIN_VER_MENSAJE_AISLADO` and the entry is dropped entirely.
    Returns the resulting `{<id>: <racha>}` map, the same shape
    `cargar_mensajes_aislados` would read back, so the caller (`cli.py`) never
    has to re-read the file it just wrote to find this pass's own maximum."""
    actuales = {str(id_) for id_ in ids_aislados_esta_pasada}
    anterior = _cargar_mensajes_aislados_completo(directorio_fuente)
    nuevo: dict[str, dict[str, int]] = {}
    for id_, entrada in anterior.items():
        if id_ in actuales:
            continue  # handled below, together with any brand-new id
        pasadas_sin_ver = entrada["pasadas_sin_ver"] + 1
        if pasadas_sin_ver >= LIMITE_PASADAS_SIN_VER_MENSAJE_AISLADO:
            continue  # bounded: dropped rather than kept forever
        nuevo[id_] = {"consecutivas": 0, "pasadas_sin_ver": pasadas_sin_ver}
    for id_ in actuales:
        consecutivas_previas = anterior.get(id_, {}).get("consecutivas", 0)
        nuevo[id_] = {"consecutivas": consecutivas_previas + 1, "pasadas_sin_ver": 0}
    if nuevo:
        cripto.asegurar_directorio_datos(Path(directorio_fuente))
        contenido = json.dumps({"mensajes": nuevo}).encode("utf-8")
        cripto.escribir_archivo_sensible(_ruta_mensajes_aislados(directorio_fuente), contenido)
    else:
        _ruta_mensajes_aislados(directorio_fuente).unlink(missing_ok=True)
    return {id_: entrada["consecutivas"] for id_, entrada in nuevo.items()}


def cargar_finanzas_transitorio_consecutivas(directorio_fuente: str) -> int:
    """`0` when no marker is stored -- never counted yet, or cleared back
    to zero by a pass that did not stop on this SAME Finanzas-specific
    transient condition; both read identically."""
    ruta = _ruta_finanzas_transitorio(directorio_fuente)
    if not ruta.is_file():
        return 0
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return int(datos["finanzas_transitorio_consecutivas"])


def marcar_finanzas_transitorio_consecutivas(directorio_fuente: str, consecutivas: int) -> None:
    """Overwrites the stored count with `consecutivas` -- the caller
    (`cli.py`) decides each pass whether that is `0` (a clean pass, or a
    stop for any other reason) or one more than before. `0` removes the
    file instead of writing it, so a source that has never once stopped
    this way leaves no marker at all, exactly like a cleared one."""
    if consecutivas <= 0:
        _ruta_finanzas_transitorio(directorio_fuente).unlink(missing_ok=True)
        return
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    contenido = json.dumps({"finanzas_transitorio_consecutivas": consecutivas}).encode("utf-8")
    cripto.escribir_archivo_sensible(_ruta_finanzas_transitorio(directorio_fuente), contenido)


def _cargar_mapa_carpetas(ruta: Path) -> dict[str, int | str] | None:
    if not ruta.is_file():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    mapa = datos.get("carpetas_uidnext") if isinstance(datos, dict) else None
    return mapa if isinstance(mapa, dict) else None


def cargar_carpetas_actual(directorio_fuente: str) -> dict[str, int | str] | None:
    """This source's own marker map as of its MOST RECENT pass -- `{carpeta:
    uidnext}` for IMAP, one sentinel-keyed entry for Gmail/Graph
    (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1) -- or `None` when no pass has ever
    recorded one (no pass has completed with marker data yet)."""
    return _cargar_mapa_carpetas(_ruta_carpetas_actual(directorio_fuente))


def marcar_carpetas_actual(directorio_fuente: str, mapa: dict[str, int | str]) -> None:
    """Overwrites `carpetas_actual.json` UNCONDITIONALLY with `mapa` --
    every pass that has one replaces the last, exactly like
    `marcar_ultimo_visto`'s own latest-sighting marker."""
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    contenido = json.dumps({"carpetas_uidnext": mapa}).encode("utf-8")
    cripto.escribir_archivo_sensible(_ruta_carpetas_actual(directorio_fuente), contenido)


def cargar_carpetas_base(directorio_fuente: str) -> dict[str, int | str] | None:
    """This source's own marker map as of the START of the CURRENT silence
    window, or `None` when none has ever been recorded."""
    return _cargar_mapa_carpetas(_ruta_carpetas_base(directorio_fuente))


def borrar_carpetas_actual(directorio_fuente: str) -> None:
    """Removes `carpetas_actual.json` if present -- a no-op when there was
    none. Used when a pass could not measure ANY folder's own UIDNEXT at
    all (every included folder's own `EXAMINE`/`SEARCH` failed this pass,
    or none is included) -- a stale map an earlier pass left behind must
    never sit there looking like a fresh measurement that just happens to
    match `carpetas_base.json`; `cli.py`'s own `_proveedor_sin_cambios`
    then reads this source's data as missing, the same "could not
    measure" fallback it already gives a provider with no folder concept
    at all (BUZON-SIGUIENTE-SEGUIMIENTO-2026-11-28-B)."""
    _ruta_carpetas_actual(directorio_fuente).unlink(missing_ok=True)


def marcar_carpetas_base(directorio_fuente: str, mapa: dict[str, int | str]) -> None:
    """Overwrites `carpetas_base.json` UNCONDITIONALLY with `mapa` -- the
    caller (`cli.py`) decides WHEN this should happen: on a pass that sees
    mail (the window restarts) or the very first time any map is ever
    available (so a source that has never once seen mail still gets a
    baseline instead of none at all), never on every pass."""
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    contenido = json.dumps({"carpetas_uidnext": mapa}).encode("utf-8")
    cripto.escribir_archivo_sensible(_ruta_carpetas_base(directorio_fuente), contenido)


def cargar_revocada_desde(directorio_fuente: str) -> datetime.datetime | None:
    """The UTC instant this `reenvio` source was first seen revoked, or
    `None` when it is active or has never been revoked at all."""
    ruta = _ruta_revocada(directorio_fuente)
    if not ruta.is_file():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return datetime.datetime.fromisoformat(datos["revocada_desde"])


def marcar_revocada(directorio_fuente: str, momento: datetime.datetime) -> None:
    """Sets `revocada_desde` to `momento` ONLY when nothing is stored yet --
    the FIRST pass that sees this source revoked is the one that sticks, so
    the 30-day retention this marker feeds (`BUZON-REENVIO-TOKEN-REVOCADO-
    LIMPIEZA-1`) always counts from the true start of the current revoked
    run, never reset forward by every later pass that still finds it
    revoked."""
    if cargar_revocada_desde(directorio_fuente) is not None:
        return
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    contenido = json.dumps({"revocada_desde": momento.isoformat()}).encode("utf-8")
    cripto.escribir_archivo_sensible(_ruta_revocada(directorio_fuente), contenido)


def limpiar_revocada(directorio_fuente: str) -> None:
    """Removes the marker if present -- a no-op when there was none. Called
    the moment Cuenta Duna returns this source again (a reconnect), so a
    source revoked a second time later starts its own 30-day countdown
    fresh, never resuming a stale one left over from before."""
    _ruta_revocada(directorio_fuente).unlink(missing_ok=True)
