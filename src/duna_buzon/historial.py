"""Bounded per-source pass history -- `$BUZON_DATOS/fuentes/<id>/historial.jsonl`,
written beside `estado.json`'s own single-pass summary (never replacing it --
every reader of `estado.json` keeps working unchanged). Keeps the most
recent `CAPACIDAD` pass summaries so bulk/background work stays visible
after it runs (`BUZON-ESTADO-HISTORIAL-PASADAS-1`, follow-up to
`BUZON-HUB-CENSO-2026-11-19`, hub principle `hit_01m7syzg15w97bzrbfz4dmc6fq`):
a pass that forwarded nothing, or failed, no longer erases what the ones
before it did, because `estado.json` was always overwritten on every pass.

Every write (`agregar_pasada`) rewrites the whole file atomically -- a temp
file in the SAME directory, then `os.replace` -- trimmed to the cap in that
same write, so a reader never sees more than `CAPACIDAD` lines and never a
half-written file. One JSON object per line, oldest first.

Counts only, same invariant as `estado.json` and `registro.py`'s own summary
line -- never a subject, a sender, or any other message content. `errors` is
the pass's own stop reason (`sincronizar.ResultadoPasada.motivo`, already a
controlled, content-free vocabulary -- "auth error=...", "finanzas enviar
http=...", never message content), or `None` for a pass that finished
cleanly. `leyo_buzon` (BUZON-ESTADO-REAL-2) is whether THIS pass actually
reached the mailbox (or, for `reenvio`, its own R2 bucket), set by `cli.py`
at the one place that knows -- before this field existed, that fact had to be
INFERRED from `errors`' own prefix (`cli.py`'s now-legacy `_leyo_buzon`
fallback), which silently misclassified any future stop reason nobody
remembered to add to that list. `None` for every line written before this
slice; `cli.py` falls back to the prefix rule for those, read-only, never
rewriting them.

`rechazo_permanente` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A) is whether
THIS pass stopped on a permanent Finanzas rejection
(`sincronizar.ResultadoPasada.detenida_por_rechazo_permanente` /
`reenvio.ResultadoPasadaReenvio.detenida_por_rechazo_permanente`) -- set
directly by `cli.py` at the one place that knows, the same convention
`leyo_buzon` already established, rather than inferred later from `errors`'
own text. Unlike `leyo_buzon`, this needs no tri-state: a line written
before this field existed never had this condition tracked at all, and
`False` is the correct, non-fabricated default for it, not a guess -- it
simply was never flagged by the alert this field now drives
(`cli._entrada_rechazo_permanente`).

`reintentos_finanzas` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ) is how many
in-pass retries `FinanzasClient` used posting THIS source's own entries this
pass -- a delta the caller computes from `FinanzasClient.reintentos_usados`
(shared across every source in the pass), never that client's own running
total. `0` for every line written before this field existed, same reasoning
as `rechazo_permanente`'s own default above: that pass's own Finanzas
retries, if any, were simply never recorded, not a measurement of zero.

`ya_enviados` (BUZON-YA-ENVIADOS-CONTADOR-1) is how many messages THIS pass
skipped LOCALLY because the overlap re-read one it had already finished in an
earlier pass (`sincronizar.Contadores.ya_enviados`) -- never posted, never
answered by Finanzas at all, and from this field on DISTINCT from `duplicados`
(a real Finanzas `200 duplicated` answer, same meaning it had before
BUZON-RELEE-ULTIMO-1 folded this local skip into it). `0` for every line
written before this field existed, same reasoning as `reintentos_finanzas`'s
own default above: that pass's own local skips, if any, were simply counted
as `duplicados` back then, never separately, so `0` here is correct, not a
guess that nothing was skipped.

`ultimo_exito.json`, beside this same file (BUZON-ESTADO-REAL-2), carries the
LATEST pass whose `leyo_buzon` was `True` -- finish time, `vistos`,
`reenviados` only, the same three numbers the heartbeat reports -- kept
OUTSIDE `historial.jsonl`'s own `CAPACIDAD` bound so a source whose retained
window (the most recent 20 passes) is now entirely failures still has a true,
non-fabricated answer for "when did this source last actually sync", however
long the failing streak runs. Overwritten unconditionally on every pass that
reads the mailbox, exactly like `alerta.marcar_ultimo_visto`'s own
latest-sighting marker -- never on a pass that does not.

`total_diario.json` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-H) answers a
question `historial.jsonl` cannot: what did this source forward and skip
TODAY. The timer runs this connector every 10 minutes (`deploy/systemd/
duna-buzon.timer`) -- 144 passes a day against `CAPACIDAD`'s own 20-pass
window, so by mid-morning the detailed table has already rolled the start of
the day off the end, and an operator reading `estado` has no way to add up a
whole day's own `reenviados`/`omitidos` by hand. This file holds exactly one
running total, keyed by its own BUSINESS calendar date (`fecha`, the
finished pass's own date in `cli.ZONA_NEGOCIO` -- America/Bogota, never UTC
and never the date `estado` happens to be read on): the SAME counters
`historial.jsonl` already carries per pass (`vistos`, `reenviados`,
`duplicados`, `omitidos`, and -- BUZON-YA-ENVIADOS-CONTADOR-1 -- `ya_enviados`),
summed, plus `pasadas` (how many passes contributed). `acumular_total_diario`
resets to the one pass's own numbers the moment its date is STRICTLY BEFORE
what is stored -- never carries a previous day's total into a new one, and
never needs a background job to roll over at midnight, since the reset
happens lazily on the next pass that runs. Overwritten atomically on EVERY
pass, successful or not (unlike `ultimo_exito.json`, which only moves on a
pass that reached the mailbox): a pass that saw nothing, or failed outright,
still truthfully contributes
`vistos=0 reenviados=0 duplicados=0 omitidos=0 ya_enviados=0` to today's own
total.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP -- this file used to be keyed by
UTC's own calendar date, which from 19:00 America/Bogota onward already
reads as tomorrow (Colombia is UTC-05:00 year-round, no DST): Carlos reads
`estado` on Bogota time, so the business runs on Bogota's own day, not
UTC's. `acumular_total_diario`'s own reset condition used to be `anterior.
fecha == fecha` -- changed to "never reset when `anterior.fecha` is NOT
strictly before `fecha`" so the one historical file ever written under the
old UTC-keyed scheme self-migrates on the first pass after this fix: if
that pass lands in the one window where the old scheme had already rolled
the stored `fecha` one day past what `cli.ZONA_NEGOCIO` now computes for
"today" (a clock only ever moves forward, so `anterior.fecha > fecha` can
never happen again once every writer uses the same Bogota clock), the
day's own count already on disk is folded into today's total rather than
being discarded by a reset that would have lost it. No explicit migration
step, no version marker on the file -- the existing per-pass reset is
simply no longer tricked by a `fecha` that looks like it is in the future.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

NOMBRE_ARCHIVO = "historial.jsonl"
NOMBRE_ARCHIVO_ULTIMO_EXITO = "ultimo_exito.json"
NOMBRE_ARCHIVO_TOTAL_DIARIO = "total_diario.json"

# How many pass summaries are kept on disk -- `estado --pasadas N` can never
# show more than this, however large `N` is.
CAPACIDAD = 20


@dataclass(frozen=True)
class RegistroPasada:
    finalizado_en: str
    vistos: int
    reenviados: int
    duplicados: int
    omitidos: int
    errors: str | None = None
    # `0` for every line written before BUZON-YA-ENVIADOS-CONTADOR-1 -- see
    # this module's own docstring and `sincronizar.Contadores.ya_enviados`.
    # A pass that predates this field genuinely never counted this
    # separately from `duplicados`, so `0` here is simply correct, not a
    # guess -- same reasoning as `rechazo_permanente`/`reintentos_finanzas`
    # below.
    ya_enviados: int = 0
    # `None` for every line written before BUZON-ESTADO-REAL-2 -- see this
    # module's own docstring.
    leyo_buzon: bool | None = None
    # `False` for every line written before BUZON-SIGUIENTE-SEGUIMIENTO-
    # 2026-12-04-A -- see this module's own docstring.
    rechazo_permanente: bool = False
    # `0` for every line written before BUZON-SIGUIENTE-SEGUIMIENTO-
    # 2026-12-04-AJ -- see this module's own docstring.
    reintentos_finanzas: int = 0


@dataclass(frozen=True)
class UltimoExito:
    """The latest pass whose `leyo_buzon` was `True` -- see this module's own
    docstring for why this lives outside `historial.jsonl`'s own bound."""

    finalizado_en: str
    vistos: int
    reenviados: int


@dataclass(frozen=True)
class TotalDiario:
    """This source's own running total for ONE America/Bogota calendar date
    -- see this module's own docstring for why `historial.jsonl` cannot
    answer this on its own, and for why this is Bogota's own day, not
    UTC's."""

    fecha: str
    vistos: int
    reenviados: int
    duplicados: int
    omitidos: int
    pasadas: int
    # `0` for a total accumulated entirely from passes written before
    # BUZON-YA-ENVIADOS-CONTADOR-1 -- see `RegistroPasada.ya_enviados`.
    ya_enviados: int = 0


def _ruta(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO


def _ruta_ultimo_exito(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_ULTIMO_EXITO


def _ruta_total_diario(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_TOTAL_DIARIO


def _a_dict(registro: RegistroPasada) -> dict[str, object]:
    return {
        "finalizado_en": registro.finalizado_en,
        "vistos": registro.vistos,
        "reenviados": registro.reenviados,
        "duplicados": registro.duplicados,
        "omitidos": registro.omitidos,
        "errors": registro.errors,
        "leyo_buzon": registro.leyo_buzon,
        "rechazo_permanente": registro.rechazo_permanente,
        "reintentos_finanzas": registro.reintentos_finanzas,
        "ya_enviados": registro.ya_enviados,
    }


def _registro_desde_dict(datos: dict[str, object]) -> RegistroPasada:
    return RegistroPasada(
        finalizado_en=str(datos["finalizado_en"]),
        vistos=int(datos["vistos"]),  # type: ignore[arg-type]
        reenviados=int(datos["reenviados"]),  # type: ignore[arg-type]
        duplicados=int(datos["duplicados"]),  # type: ignore[arg-type]
        omitidos=int(datos["omitidos"]),  # type: ignore[arg-type]
        errors=datos.get("errors"),  # type: ignore[arg-type]
        # `.get` (never a plain index): a line written before this slice has
        # no such key at all, and that absence -- not `False` -- is exactly
        # what must come back, so `cli.py` can tell "never recorded" apart
        # from "recorded as not having read the mailbox".
        leyo_buzon=datos.get("leyo_buzon"),  # type: ignore[arg-type]
        # `.get(..., False)`: absent on a line written before this field
        # existed, and `False` is simply correct there -- that pass was
        # never flagged by the alert this field drives, not a fact being
        # guessed.
        rechazo_permanente=bool(datos.get("rechazo_permanente", False)),
        # `.get(..., 0)`: absent on a line written before this field
        # existed, and `0` is simply correct there -- see this module's own
        # docstring.
        reintentos_finanzas=int(datos.get("reintentos_finanzas", 0)),  # type: ignore[arg-type]
        # `.get(..., 0)`: absent on a line written before BUZON-YA-ENVIADOS-
        # CONTADOR-1, and `0` is simply correct there -- see this module's
        # own docstring and `RegistroPasada.ya_enviados` above.
        ya_enviados=int(datos.get("ya_enviados", 0)),  # type: ignore[arg-type]
    )


def _escribir_atomico_bytes(ruta: Path, contenido: bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(dir=str(ruta.parent), prefix=".historial-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "wb") as archivo:
            archivo.write(contenido)
        if os.name == "posix":
            os.chmod(temporal, 0o600)
        os.replace(temporal, ruta)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporal)
        raise


def _escribir_atomico(ruta: Path, registros: list[RegistroPasada]) -> None:
    contenido = "".join(json.dumps(_a_dict(r)) + "\n" for r in registros)
    _escribir_atomico_bytes(ruta, contenido.encode("utf-8"))


def leer_historial(directorio_fuente: str) -> tuple[list[RegistroPasada], int]:
    """Every pass recorded, oldest first, plus how many lines were corrupt
    and had to be skipped. A missing file is an empty history, not an error.
    A line that is not valid JSON, or is missing a required field, is
    skipped and counted -- never raised, so one bad line never hides every
    other pass."""
    ruta = _ruta(directorio_fuente)
    if not ruta.is_file():
        return [], 0
    registros: list[RegistroPasada] = []
    descartadas = 0
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        if not linea.strip():
            continue
        try:
            datos = json.loads(linea)
            registros.append(_registro_desde_dict(datos))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            descartadas += 1
    return registros, descartadas


def agregar_pasada(directorio_fuente: str, registro: RegistroPasada) -> None:
    """Appends one pass's summary, then rewrites the file keeping only the
    most recent `CAPACIDAD` entries. Reads first with `leer_historial`, so a
    corrupt line already on disk is dropped rather than carried forward --
    self-healing on the very next pass, never a reason to fail this one."""
    anteriores, _ = leer_historial(directorio_fuente)
    recortadas = [*anteriores, registro][-CAPACIDAD:]
    _escribir_atomico(_ruta(directorio_fuente), recortadas)


def cargar_ultimo_exito(directorio_fuente: str) -> UltimoExito | None:
    """The latest pass whose `leyo_buzon` was `True`, or `None` when this
    source has never once reached the mailbox. A corrupt or missing file
    reads as `None` -- never raised, same as `leer_historial`'s own
    tolerance for a bad line, since this is a derived convenience file, not
    the record of truth `historial.jsonl` already is."""
    ruta = _ruta_ultimo_exito(directorio_fuente)
    if not ruta.is_file():
        return None
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return UltimoExito(
            finalizado_en=str(datos["finalizado_en"]),
            vistos=int(datos["vistos"]),
            reenviados=int(datos["reenviados"]),
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None


def guardar_ultimo_exito(directorio_fuente: str, registro: UltimoExito) -> None:
    """Overwrites `ultimo_exito.json` UNCONDITIONALLY with `registro` --
    every pass that reads the mailbox replaces the last, exactly like
    `alerta.marcar_ultimo_visto`'s own latest-sighting marker. Written
    atomically (a temp file in the SAME directory, then `os.replace`), same
    as `historial.jsonl` itself, never in place."""
    contenido = json.dumps(
        {
            "finalizado_en": registro.finalizado_en,
            "vistos": registro.vistos,
            "reenviados": registro.reenviados,
        }
    ).encode("utf-8")
    _escribir_atomico_bytes(_ruta_ultimo_exito(directorio_fuente), contenido)


def cargar_total_diario(directorio_fuente: str) -> TotalDiario | None:
    """Whatever is currently stored in `total_diario.json`, for WHATEVER
    date it was last written under -- the caller decides whether that date
    is still today's. `None` when the file is missing, corrupt, or missing a
    required field -- same tolerance as `cargar_ultimo_exito`, since this is
    also a derived convenience file, not the record of truth."""
    ruta = _ruta_total_diario(directorio_fuente)
    if not ruta.is_file():
        return None
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return TotalDiario(
            fecha=str(datos["fecha"]),
            vistos=int(datos["vistos"]),
            reenviados=int(datos["reenviados"]),
            duplicados=int(datos["duplicados"]),
            omitidos=int(datos["omitidos"]),
            pasadas=int(datos["pasadas"]),
            # `.get(..., 0)`: absent in a file last written before
            # BUZON-YA-ENVIADOS-CONTADOR-1 -- `0` is correct there, same
            # reasoning as `RegistroPasada.ya_enviados`.
            ya_enviados=int(datos.get("ya_enviados", 0)),
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None


def acumular_total_diario(directorio_fuente: str, registro: RegistroPasada, *, fecha: str) -> TotalDiario:
    """Folds `registro` (this pass's own counts) into `total_diario.json`,
    keyed by `fecha` (the pass's own America/Bogota calendar date, never
    UTC's and never the clock at read time). When nothing is stored yet, or
    what is stored is for a date STRICTLY BEFORE `fecha`, starts fresh from
    this one pass -- a new day never inherits a number from the one before
    it. Otherwise (the same date, or -- see this module's own docstring --
    a date that looks like it is still ahead of `fecha`, which only ever
    happens once, migrating a file last written under the old UTC-keyed
    scheme) adds to what is already there and counts this as one more
    contributing pass, re-labelling it under today's own correct `fecha`.
    Written atomically, same as every other file in this module; returns
    the value now on disk so a caller never has to re-read it."""
    anterior = cargar_total_diario(directorio_fuente)
    if anterior is not None and anterior.fecha >= fecha:
        nuevo = TotalDiario(
            fecha=fecha,
            vistos=anterior.vistos + registro.vistos,
            reenviados=anterior.reenviados + registro.reenviados,
            duplicados=anterior.duplicados + registro.duplicados,
            omitidos=anterior.omitidos + registro.omitidos,
            pasadas=anterior.pasadas + 1,
            ya_enviados=anterior.ya_enviados + registro.ya_enviados,
        )
    else:
        nuevo = TotalDiario(
            fecha=fecha,
            vistos=registro.vistos,
            reenviados=registro.reenviados,
            duplicados=registro.duplicados,
            omitidos=registro.omitidos,
            pasadas=1,
            ya_enviados=registro.ya_enviados,
        )
    contenido = json.dumps(
        {
            "fecha": nuevo.fecha,
            "vistos": nuevo.vistos,
            "reenviados": nuevo.reenviados,
            "duplicados": nuevo.duplicados,
            "omitidos": nuevo.omitidos,
            "pasadas": nuevo.pasadas,
            "ya_enviados": nuevo.ya_enviados,
        }
    ).encode("utf-8")
    _escribir_atomico_bytes(_ruta_total_diario(directorio_fuente), contenido)
    return nuevo
