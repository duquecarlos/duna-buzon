"""BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA -- one lock for the whole
`sincronizar` pass, directly under `$BUZON_DATOS` (covering every source
kind at once -- local or cuenta, imap/microsoft/gmail/zoho/reenvio alike --
since `comando_sincronizar` is the one command that loops over all of them
and writes every one of their cursor/historial/estado files). Before this,
nothing in this codebase serialised two overlapping invocations of that
command: the systemd timer cannot start a second instance of the SAME unit
while one is still active (`deploy/systemd/duna-buzon.timer`'s own
docstring), but that guarantee is about the unit, not about this program --
an operator running `python -m duna_buzon sincronizar` directly on the host
while the timer-triggered instance is still active is a second, independent
process systemd knows nothing about. Two such processes, each loading the
SAME stale `cursor.json`/`historial.jsonl`/`estado.json` at their own start
and each doing its own read-modify-write of them, race: whichever finishes
LAST overwrites the other's own historial entry and cursor advance outright
-- a silent lost update, not merely a slower pass (Finanzas' own idempotency
on `id_externo` already absorbs a message posted twice by both, but it
never protects a FILE two processes both read, then write, independently).

`adquirir_bloqueo_pasada` creates `sincronizar.lock` with `O_EXCL` (atomic:
either this call wins the file or it does not, with no window for a race
against a second caller doing the exact same thing), holding this process's
own pid in plain text -- the one thing this lock ever needs; never a path,
a source id or anything else invariant 2 would forbid. Finding the file
already there, it reads that pid and checks whether a process by that id is
still actually running (`_proceso_vivo`): this is a PID file, not a dead
marker. A process that held it and then crashed, was OOM-killed, or was
killed by systemd's own `TimeoutStartSec` (`BUZON-PASE-LARGO-RECUPERACION-1`)
leaves the file behind, and the NEXT pass must not stay blocked by it
forever -- the spec's own "a stale lock that blocks every future pass" risk.
Still held by a live pid raises `BloqueoActivoError`; anything else (no live
process by that pid, or the file's own content is not even a pid) is
reclaimed: removed and recreated under the same `O_EXCL` guarantee, raising
`BloqueoActivoError` instead of looping forever on the rare chance a THIRD
process wins that recreate first.
"""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator
from pathlib import Path

from duna_buzon import cripto

NOMBRE_ARCHIVO = "sincronizar.lock"


class BloqueoActivoError(Exception):
    """Another live process already holds the pass lock."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        super().__init__(f"another sincronizar pass is already running (pid={pid})")


def _ruta(directorio_datos: str) -> Path:
    return Path(directorio_datos) / NOMBRE_ARCHIVO


def _leer_pid(ruta: Path) -> int | None:
    """`None` when the file is gone, unreadable, or does not hold a plain
    integer -- every one of those is treated as "cannot vouch this is a
    live holder", the same "could not measure" -> never silently fine rule
    `cripto.py`'s own permission sweep already follows."""
    try:
        contenido = ruta.read_text(encoding="ascii").strip()
    except OSError:
        return None
    try:
        return int(contenido)
    except ValueError:
        return None


def _proceso_vivo_posix(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Exists, owned by someone else (a different user) -- still live.
        return True
    except OSError:
        return False
    return True


def _proceso_vivo_windows(pid: int) -> bool:
    import ctypes

    limite_consulta = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
    identificador = ctypes.windll.kernel32.OpenProcess(limite_consulta, False, pid)  # type: ignore[attr-defined]
    if not identificador:
        return False
    ctypes.windll.kernel32.CloseHandle(identificador)  # type: ignore[attr-defined]
    return True


def _proceso_vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _proceso_vivo_windows(pid)
    return _proceso_vivo_posix(pid)


def _crear_archivo_bloqueo(ruta: Path) -> None:
    """The one atomic step this whole module relies on: `O_EXCL` fails with
    `FileExistsError` when the file is already there, with no window in
    between for a second caller to also believe it won."""
    descriptor = os.open(str(ruta), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "w") as archivo:
            archivo.write(str(os.getpid()))
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(ruta)
        raise


def adquirir_bloqueo_pasada(directorio_datos: str) -> None:
    """Raises `BloqueoActivoError` whenever a genuinely live process already
    holds the lock -- including the rare case where a third process wins
    the reclaim race below -- never silently proceeds into a second,
    overlapping pass."""
    cripto.asegurar_directorio_datos(Path(directorio_datos))
    ruta = _ruta(directorio_datos)
    try:
        _crear_archivo_bloqueo(ruta)
        return
    except FileExistsError:
        pass

    pid_existente = _leer_pid(ruta)
    if pid_existente is not None and _proceso_vivo(pid_existente):
        raise BloqueoActivoError(pid_existente)

    with contextlib.suppress(FileNotFoundError):
        os.remove(ruta)

    try:
        _crear_archivo_bloqueo(ruta)
    except FileExistsError:
        raise BloqueoActivoError(_leer_pid(ruta) or 0) from None


def liberar_bloqueo_pasada(directorio_datos: str) -> None:
    """Removes the lock file ONLY when it still names this process's own
    pid -- never a lock a stale-reclaim has since handed to someone else,
    which would otherwise let a slow, previously-"dead" holder release a
    live successor's own lock out from under it the moment it finally
    returns."""
    ruta = _ruta(directorio_datos)
    if _leer_pid(ruta) != os.getpid():
        return
    with contextlib.suppress(FileNotFoundError):
        os.remove(ruta)


@contextlib.contextmanager
def bloqueo_pasada(directorio_datos: str) -> Iterator[None]:
    adquirir_bloqueo_pasada(directorio_datos)
    try:
        yield
    finally:
        liberar_bloqueo_pasada(directorio_datos)
