"""The sync cursor -- `$BUZON_DATOS/cursor.json`, mode 0600. Advances only
past messages a pass stored or deliberately skipped (rule mismatch, or a
permanent 413/422 defect); never past a message a pass could not finish
because of a failure, by simply never being written for a pass that stops
early. A 10-minute overlap on every read is this module's caller's job
(`sincronizar.py`), not this one's -- Finanzas is idempotent on
`id_externo`, so a re-sent overlap message costs nothing.

BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1: that last sentence stops being true the
ONE time `id_externo`'s own FORMULA changes for a provider already running,
rather than a message's content being re-sent unchanged -- which is exactly
what switching Zoho onto `identidad.identidad_de_contenido` does (Zoho's
`messages/view` never carries a real RFC822 `Message-Id`, so it moves from
its own internal `messageId` to the content hash for every message, not
just a rare header-less one). A message already forwarded under the OLD
`messageId`-based `id_externo`, re-seen in the ordinary 10-minute overlap
window right after this change deploys, would otherwise compute a brand-new
content-hash `id_externo` Finanzas has never stored -- a real duplicate,
not an idempotent re-send. `cargar_corte_identidad_zoho`/`guardar_corte_
identidad_zoho` below fix a ONE-TIME, IMMUTABLE boundary per source,
`corte_identidad_zoho.json` (same 0600/atomic-write protection as
`cursor.json`): the first pass this code ever runs for a given Zoho source
captures that pass's own `cursor_inicial` (the exact overlap boundary at
that moment) and never overwrites it again. `sincronizar.ejecutar_pasada`
then keeps using the OLD identity (`internet_message_id`, Zoho's own
`messageId`) for any message received BEFORE that fixed boundary -- forever,
not just on the first pass -- and only ever uses the new content hash for a
message received AT OR AFTER it, i.e. one this source could never have
forwarded under the old formula in the first place. Deliberately NOT derived
from the ordinary MOVING `cursor_inicial` on every pass: that value advances
every pass, so comparing a message's `recibido_en` against it fresh each
time would flip the SAME message from "new" (content hash, on the pass that
first sees it) to "old" (its own `messageId`, on the very next pass's
ordinary overlap re-scan of that same message) -- manufacturing a brand-new
duplicate out of the overlap mechanism itself, not fixing one. A fixed
boundary, read unchanged forever once set, is what keeps a given message's
own identity decision stable across every pass that ever re-scans it.

This is one more piece of per-source state beyond `cache.bin`/`cursor.json`
-- the literal text of invariant 5 ("the token cache and the cursor are the
only state on disk") was already not exhaustive before this slice:
`historial.jsonl`, `total_diario.json`, `ultimo_exito.json`, `estado.json`,
`fuente.json`, `reglas.json` and `cursor_proveedor.json` all predate it as
on-disk, source-scoped state. What that invariant actually enforces, and
what this file follows exactly, is the PROTECTION every one of those already
gets: mode 0700 directory, mode 0600 file, atomic temp-file-then-`os.replace`
writes, counts/timestamps only, never message content.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path

from duna_buzon import cripto

NOMBRE_ARCHIVO = "cursor.json"
NOMBRE_ARCHIVO_PROVEEDOR = "cursor_proveedor.json"
NOMBRE_ARCHIVO_CORTE_IDENTIDAD_ZOHO = "corte_identidad_zoho.json"

SOLAPE = datetime.timedelta(minutes=10)


def _ruta(directorio_datos: str) -> Path:
    return Path(directorio_datos) / NOMBRE_ARCHIVO


def _ruta_proveedor(directorio_datos: str) -> Path:
    return Path(directorio_datos) / NOMBRE_ARCHIVO_PROVEEDOR


def _ruta_corte_identidad_zoho(directorio_datos: str) -> Path:
    return Path(directorio_datos) / NOMBRE_ARCHIVO_CORTE_IDENTIDAD_ZOHO


def cargar_cursor(directorio_datos: str, *, valor_inicial: datetime.datetime) -> datetime.datetime:
    """`valor_inicial` is `reglas.json`'s own `desde`, used only the very
    first time -- once a cursor file exists, it alone governs."""
    ruta = _ruta(directorio_datos)
    if not ruta.is_file():
        return valor_inicial
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return datetime.datetime.fromisoformat(datos["cursor"])


def _escribir_json_atomico(ruta: Path, contenido: bytes) -> None:
    """Writes `contenido` to `ruta` via a temp file in the SAME directory
    followed by `os.replace` -- never a window where a reader (or a
    concurrent `sincronizar` pass) could see a truncated or half-written
    file, and a crash or kill mid-write leaves the OLD file exactly as it
    was rather than a corrupt one `cargar_cursor`/`cargar_cursor_proveedor`
    cannot parse (BUZON-SIGUIENTE-SEGUIMIENTO-2026-11-28-C: a truncated
    `cursor.json` raises uncaught out of `cargar_cursor`, which
    `comando_sincronizar`'s own `for fuente in activas:` loop does not
    wrap per source -- one corrupted file stops every source still to run
    that pass, not only its own). The same shape
    `fuentes.guardar_fuente_atomico` already set for `fuente.json`."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(dir=str(ruta.parent), prefix=".cursor-", suffix=".tmp")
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


def cargar_ids_ventana(directorio_datos: str) -> dict[str, datetime.datetime]:
    """BUZON-RELEE-ULTIMO-1 -- the raw provider id (`MensajeResumen.id`,
    never `id_externo`, which needs a message's full metadata to compute)
    of every message this source already finished as of the last `guardar_
    cursor` call, keyed to its own `recibido_en`. `sincronizar.ejecutar_
    pasada` reads this to skip a message its own overlap re-lists (`cursor.
    SOLAPE`) WITHOUT ever posting it to Finanzas again -- belt and braces
    alongside Finanzas' own `id_externo` idempotency, never a replacement
    for it. `{}` for a source with no `cursor.json` yet, and for one saved
    by code older than this slice (no `ids_ventana` key at all)."""
    ruta = _ruta(directorio_datos)
    if not ruta.is_file():
        return {}
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    filas = datos.get("ids_ventana") or []
    return {
        fila["id"]: datetime.datetime.fromisoformat(fila["recibido_en"])
        for fila in filas
    }


def guardar_cursor(
    directorio_datos: str,
    momento: datetime.datetime,
    ids_ventana: Mapping[str, datetime.datetime] | None = None,
) -> None:
    """Writes `cursor.json` atomically (see `_escribir_json_atomico`) --
    every caller gets the same crash-safety, not only the operator-
    triggered `rebobinar-cursor --aplicar` path below.

    `ids_ventana` (BUZON-RELEE-ULTIMO-1), when given, is PRUNED to only the
    entries whose own `recibido_en` is still at or after `momento - SOLAPE`
    before being written -- anything older can never be re-listed by a
    future pass's own overlap query (`desde_con_solape = cursor_inicial -
    SOLAPE`), so keeping it on disk forever would only grow this file
    without ever being read again. `None` (every caller before this slice,
    and `rebobinar-cursor --aplicar`'s own deliberate rewind) writes no
    `ids_ventana` key at all -- `cargar_ids_ventana` then reads `{}`, the
    same as for a cursor saved before this slice existed."""
    cripto.asegurar_directorio_datos(Path(directorio_datos))
    contenido_dict: dict[str, object] = {"cursor": momento.isoformat()}
    if ids_ventana:
        limite = momento - SOLAPE
        contenido_dict["ids_ventana"] = [
            {"id": id_mensaje, "recibido_en": recibido_en.isoformat()}
            for id_mensaje, recibido_en in ids_ventana.items()
            if recibido_en >= limite
        ]
    contenido = json.dumps(contenido_dict).encode("utf-8")
    _escribir_json_atomico(_ruta(directorio_datos), contenido)


def guardar_cursor_atomico(
    directorio_datos: str,
    momento: datetime.datetime,
    ids_ventana: Mapping[str, datetime.datetime] | None = None,
) -> None:
    """Kept as its own name for `rebobinar-cursor --aplicar`'s own call
    site (BUZON-CURSOR-REBOBINAR-CLI-1) and its own tests -- `guardar_cursor`
    itself now writes atomically too, so this is an explicit alias, not a
    second implementation. `rebobinar-cursor --aplicar` never passes
    `ids_ventana` -- a rewind deliberately forgets this memory rather than
    carry it forward onto a cursor it no longer matches."""
    guardar_cursor(directorio_datos, momento, ids_ventana)


def cargar_cursor_proveedor(directorio_datos: str) -> str | None:
    """The provider's own opaque resume token (e.g. IMAP's
    `"<uidvalidity>:<uid>"`, from `graph.MensajeResumen.cursor_proveedor`)
    -- `None` for a provider that never sets one (Microsoft, today), and
    for a source that has not yet completed a pass."""
    ruta = _ruta_proveedor(directorio_datos)
    if not ruta.is_file():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return datos["cursor_proveedor"]


def guardar_cursor_proveedor(directorio_datos: str, valor: str) -> None:
    """Writes `cursor_proveedor.json` atomically, for the same reason as
    `guardar_cursor` above."""
    cripto.asegurar_directorio_datos(Path(directorio_datos))
    contenido = json.dumps({"cursor_proveedor": valor}).encode("utf-8")
    _escribir_json_atomico(_ruta_proveedor(directorio_datos), contenido)


def cargar_corte_identidad_zoho(directorio_datos: str) -> datetime.datetime | None:
    """The fixed, one-time boundary below which a Zoho source keeps using
    its OLD `messageId`-based `id_externo` -- see this module's own
    docstring. `None` when this source has never run under this slice's own
    code, exactly like `cargar_cursor_proveedor`'s `None` for a source with
    no provider cursor yet."""
    ruta = _ruta_corte_identidad_zoho(directorio_datos)
    if not ruta.is_file():
        return None
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    return datetime.datetime.fromisoformat(datos["corte"])


def guardar_corte_identidad_zoho(directorio_datos: str, momento: datetime.datetime) -> None:
    """Writes `corte_identidad_zoho.json` atomically, same as `guardar_
    cursor` -- called by `cli.py` EXACTLY ONCE per source, only when `cargar_
    corte_identidad_zoho` first returns `None`; every later pass only reads
    it, never rewrites it, so the boundary this source's own messages are
    judged against never moves once set."""
    cripto.asegurar_directorio_datos(Path(directorio_datos))
    contenido = json.dumps({"corte": momento.isoformat()}).encode("utf-8")
    _escribir_json_atomico(_ruta_corte_identidad_zoho(directorio_datos), contenido)


def borrar_cursor_proveedor(directorio_datos: str) -> None:
    """Removes `cursor_proveedor.json` if present. `rebobinar-cursor
    --aplicar` (BUZON-CURSOR-REBOBINAR-CLI-1) calls this alongside
    `guardar_cursor_atomico`: an IMAP source's own per-folder UID
    watermark (`cliente_imap.py`'s `_buscar_uids`) takes precedence over
    the date cursor whenever one is stored, so rewinding `cursor.json`
    alone would not make that source re-read anything -- clearing this
    file forces its next pass back onto the date-based `SINCE` fallback,
    from the rewound date. Microsoft and Gmail never read this file at
    all (`graph.py`, `gmail.py` are purely date-driven), so removing it
    is a safe no-op for them."""
    _ruta_proveedor(directorio_datos).unlink(missing_ok=True)
