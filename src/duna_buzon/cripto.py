"""AES-256-GCM at rest, for the MSAL token cache file --
`contracts/host-deploy-v1-amendment-sensitive-data.md` rule 2. A fresh nonce
on every write; the nonce travels with the ciphertext (prefix) since GCM
needs it again to decrypt, and reusing a key never reusing a nonce is the
one rule this module exists to enforce.
"""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_LONGITUD_NONCE_BYTES = 12
_MODO_DIRECTORIO = 0o700
_MODO_ARCHIVO = 0o600


class ClaveInvalidaError(Exception):
    """The configured key could not decrypt this ciphertext -- a wrong key,
    or data corrupted at rest."""


def cifrar(datos_claros: bytes, clave: bytes) -> bytes:
    """`nonce || ciphertext_con_tag`, a fresh `nonce` every call."""
    nonce = os.urandom(_LONGITUD_NONCE_BYTES)
    aesgcm = AESGCM(clave)
    return nonce + aesgcm.encrypt(nonce, datos_claros, None)


def descifrar(datos_cifrados: bytes, clave: bytes) -> bytes:
    nonce, texto_cifrado = (
        datos_cifrados[:_LONGITUD_NONCE_BYTES],
        datos_cifrados[_LONGITUD_NONCE_BYTES:],
    )
    aesgcm = AESGCM(clave)
    try:
        return aesgcm.decrypt(nonce, texto_cifrado, None)
    except InvalidTag as exc:
        raise ClaveInvalidaError(
            "BUZON_CLAVE_CIFRADO could not decrypt this file: wrong key, or the file is corrupted"
        ) from exc


def _asegurar_permisos_soportados() -> bool:
    # chmod is a no-op approximation on Windows; the mode bits below are
    # meaningless there, so tests skip the exact-mode assertion on that
    # platform, with a reason, per the slice's own test list.
    return os.name == "posix"


def asegurar_directorio_datos(ruta: Path) -> None:
    ruta.mkdir(parents=True, exist_ok=True)
    if _asegurar_permisos_soportados():
        os.chmod(ruta, _MODO_DIRECTORIO)


def escribir_archivo_sensible(ruta: Path, contenido: bytes) -> None:
    """Writes `contenido` to `ruta` via a temp file in the SAME directory
    (created mode 0600 from the start, by `tempfile.mkstemp`'s own default
    -- never a window where a default-mode file briefly exists) followed by
    `os.replace` -- the same crash-safe pattern `cursor.py`/`historial.py`/
    `fuentes.py` already use for every OTHER state file this connector
    writes. Before this, this was the one remaining truncate-in-place
    writer (`O_TRUNC`, write, done): a process killed mid-write -- systemd's
    own `TimeoutStartSec`, the OOM killer, a host crash or power loss,
    exactly the host-runtime failure modes this connector must survive --
    left `ruta` truncated or half-written, never the previous, still-valid
    content. Every caller (`auth.py`'s `cache.bin`, `credencial_imap.py`'s
    `credencial.bin`, `alerta.py`'s five markers, `cli.py`'s `estado.json`)
    gets this guarantee for free, with no change to its own code."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(dir=str(ruta.parent), prefix=".sensible-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "wb") as archivo:
            archivo.write(contenido)
        if _asegurar_permisos_soportados():
            os.chmod(temporal, _MODO_ARCHIVO)
        os.replace(temporal, ruta)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporal)
        raise


def modo_octal(ruta: Path) -> int:
    return stat.S_IMODE(ruta.stat().st_mode)


@dataclass(frozen=True)
class ResultadoReparacionPermisos:
    """Counts from one `reparar_permisos_datos` sweep -- never a path, only
    how many directories/files it actually CHANGED this pass, and how many
    chmod attempts failed. Invariant 2 (logs say counts, never content)
    applies to this result exactly like every other log-bound value in this
    codebase."""

    directorios: int
    archivos: int
    fallos: int


def _propietario(ruta: Path) -> str | None:
    """The POSIX owning username of `ruta`, or `None` when this OS has no
    such concept (`os.name != "posix"`) or the lookup itself fails (a uid
    with no passwd entry, a race where the path vanished). Never raises --
    this is status output, not a critical path."""
    if not _asegurar_permisos_soportados():
        return None
    import pwd

    try:
        return pwd.getpwuid(ruta.stat().st_uid).pw_name
    except (KeyError, OSError):
        return None


@dataclass(frozen=True)
class InfoPermisosFuente:
    """BUZON-ESTADO-UNIDAD-HONESTA-1 -- what `estado` prints per source so
    Carlos can confirm read-only on the host without a hand `stat`: this
    source's own directory mode and owner, and a count of files under it
    that are NOT at `_MODO_ARCHIVO` (0600) -- never a path, never which
    file, invariant 2 (logs say counts, never content). `modo`/
    `propietario` are `None` on Windows, where POSIX mode bits are
    meaningless (the same seam `reparar_permisos_datos` already uses),
    or when the directory does not exist at all -- `archivos_no_0600` is
    always `0` in either case, since there is nothing under it to count."""

    modo: int | None
    propietario: str | None
    archivos_no_0600: int


def info_permisos_fuente(directorio_fuente: Path) -> InfoPermisosFuente:
    """A read-only sweep of `directorio_fuente` -- never chmods, never
    chowns, unlike `reparar_permisos_datos`. Never follows a symlink out of
    the directory, same rule as `reparar_permisos_datos`: a symlinked
    subdirectory is dropped from `os.walk`'s own traversal before this
    function ever descends into it, and a symlinked file is skipped
    outright rather than counted either way. A file this cannot even
    `stat` (removed mid-sweep, a dangling permission) is counted as NOT at
    0600 -- "could not verify" is never silently read as "fine"."""
    if not _asegurar_permisos_soportados() or not directorio_fuente.is_dir():
        return InfoPermisosFuente(modo=None, propietario=None, archivos_no_0600=0)

    modo = modo_octal(directorio_fuente)
    propietario = _propietario(directorio_fuente)

    archivos_no_0600 = 0
    for dirpath, dirnames, filenames in os.walk(directorio_fuente, followlinks=False):
        base = Path(dirpath)
        dirnames[:] = [nombre for nombre in dirnames if not (base / nombre).is_symlink()]
        for nombre in filenames:
            ruta = base / nombre
            if ruta.is_symlink():
                continue
            try:
                if modo_octal(ruta) != _MODO_ARCHIVO:
                    archivos_no_0600 += 1
            except OSError:
                archivos_no_0600 += 1

    return InfoPermisosFuente(modo=modo, propietario=propietario, archivos_no_0600=archivos_no_0600)


def reparar_permisos_datos(directorio_datos: Path) -> ResultadoReparacionPermisos:
    """BUZON-PERMISOS-EXISTENTES-1 -- idempotently tightens every directory
    under `directorio_datos` (itself included, so this also covers a
    `fuentes/<id>/` directory that predates `guardar_fuente`'s own fix,
    BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-D) to `_MODO_DIRECTORIO` and
    every file to `_MODO_ARCHIVO`. Repairs what a past write left loose --
    a directory created before this discipline existed, or by anything
    outside this program's own writers -- rather than only guarding the
    write path the way `asegurar_directorio_datos`/`escribir_archivo_
    sensible` already do.

    A no-op, zero counts, on Windows (`_asegurar_permisos_soportados`, the
    same seam every other mode assertion in this module already uses) and
    when `directorio_datos` does not exist yet or is itself a symlink --
    nothing to repair on a fresh install, and never a reason to chmod
    through a link at the root.

    Never follows a symlink out of the data directory: a symlinked
    subdirectory is dropped from `os.walk`'s own `dirnames` (also stopping
    `os.walk(followlinks=False)` from ever listing ITS children at all)
    before this function's own loop can reach it, and a symlinked file is
    skipped outright -- `os.chmod` has no safe `follow_symlinks=False` form
    on every platform this runs on, so the only safe rule is to never call
    it on a symlink, full stop. Never calls `os.chown` -- an owner is never
    touched here.

    Idempotent: `os.stat` is read first, and `os.chmod` only runs on an
    actual mismatch, so a second sweep over an already-repaired tree finds
    every mode already correct and changes nothing. A failure (`OSError`,
    from either the `stat` or the `chmod`) on one path is caught, counted
    in `fallos`, and never stops the sweep -- one stuck path must never
    block repairing every other one."""
    if not _asegurar_permisos_soportados():
        return ResultadoReparacionPermisos(0, 0, 0)
    if not directorio_datos.is_dir() or directorio_datos.is_symlink():
        return ResultadoReparacionPermisos(0, 0, 0)

    directorios = 0
    archivos = 0
    fallos = 0

    def _ajustar(ruta: Path, modo: int) -> None:
        nonlocal directorios, archivos, fallos
        try:
            actual = stat.S_IMODE(ruta.stat().st_mode)
            if actual == modo:
                return
            os.chmod(ruta, modo)
        except OSError:
            fallos += 1
            return
        if modo == _MODO_DIRECTORIO:
            directorios += 1
        else:
            archivos += 1

    _ajustar(directorio_datos, _MODO_DIRECTORIO)

    for dirpath, dirnames, filenames in os.walk(directorio_datos, followlinks=False):
        base = Path(dirpath)
        dirnames[:] = [nombre for nombre in dirnames if not (base / nombre).is_symlink()]
        for nombre in dirnames:
            _ajustar(base / nombre, _MODO_DIRECTORIO)
        for nombre in filenames:
            ruta = base / nombre
            if ruta.is_symlink():
                continue
            _ajustar(ruta, _MODO_ARCHIVO)

    return ResultadoReparacionPermisos(directorios, archivos, fallos)
