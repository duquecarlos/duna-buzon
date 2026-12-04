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

`ultimo_exito.json`, beside this same file (BUZON-ESTADO-REAL-2), carries the
LATEST pass whose `leyo_buzon` was `True` -- finish time, `vistos`,
`reenviados` only, the same three numbers the heartbeat reports -- kept
OUTSIDE `historial.jsonl`'s own `CAPACIDAD` bound so a source whose retained
window (the most recent 20 passes) is now entirely failures still has a true,
non-fabricated answer for "when did this source last actually sync", however
long the failing streak runs. Overwritten unconditionally on every pass that
reads the mailbox, exactly like `alerta.marcar_ultimo_visto`'s own
latest-sighting marker -- never on a pass that does not.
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
    # `None` for every line written before BUZON-ESTADO-REAL-2 -- see this
    # module's own docstring.
    leyo_buzon: bool | None = None
    # `False` for every line written before BUZON-SIGUIENTE-SEGUIMIENTO-
    # 2026-12-04-A -- see this module's own docstring.
    rechazo_permanente: bool = False


@dataclass(frozen=True)
class UltimoExito:
    """The latest pass whose `leyo_buzon` was `True` -- see this module's own
    docstring for why this lives outside `historial.jsonl`'s own bound."""

    finalizado_en: str
    vistos: int
    reenviados: int


def _ruta(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO


def _ruta_ultimo_exito(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_ULTIMO_EXITO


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
