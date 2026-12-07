"""Per-source layout and config -- `$BUZON_DATOS/fuentes/<id>/{fuente.json,
credencial.bin, cursor.json, reglas.json}`. Each source is independent: its
own credential, its own cursor, its own rules. `fuente.json` carries no
secret (the credential lives apart, in `credencial.bin`, encrypted exactly
like today's single `cache.bin` was) -- only the source's own identity and
whether it is active.

`token_finanzas_ref` names which Finanzas credential this source posts
with. For the configured person's own sources (local, or `origen="cuenta"`
under `BUZON_CUENTA_SUB`) it is still that one shared `FINANZAS_BUZON_TOKEN`
bearer token, read straight from `Config` (`BUZON-FUENTES-ESQUEMA-1`). With
`BUZON_VARIAS_PERSONAS` on (`BUZON-VARIAS-PERSONAS-1`), a source pulled on
behalf of ANOTHER person Cuenta Duna lists carries that person's own `sub`
here too -- `cuenta_sub` below is the authoritative field for that; this
one is kept for every source's own record of who it posts for, and as the
fallback `cuenta_sub_efectiva` reads for a `fuente.json` written before
that slice.

`origen` (`BUZON-FUENTES-PULL-1`) tells `cli.py` where this source's own
credential comes from: `"local"` (default, every source before this slice)
means the usual `entrar`/`credencial.bin` dance this module's own sibling
modules (`auth.py`, `credencial_imap.py`) already do; `"cuenta"` means this
source's identity and a fresh access token are PULLED from Cuenta Duna
every `sincronizar` pass (`cli.py`'s own `_pull_fuentes_cuenta`, against
`cuenta.py`) -- such a source has NO `credencial.bin` at all, since its
token is never written to disk, and its `fuente.json` is rewritten on every
successful pull rather than written once by `agregar-fuente`. Only
`"microsoft"`, `"google"` and `"zoho"` (BUZON-ZOHO-REST-1) can ever be
`origen="cuenta"` (the providers Cuenta Duna's own wire names); only
`"microsoft"` and `"imap"` can be `origen="local"` -- Carlos never signs
this connector into a Google or Zoho account directly, only through
Cuenta Duna's OAuth.

`carpetas` (`BUZON-IMAP-CARPETAS-INCLUIDAS-1`) narrows which folders an `imap`
source reads to a named allow-list, for the shared-mailbox case: a Zoho
login that exposes several SHARED MAILBOXES (not separate logins) alongside
the signed-in account's own personal folders, where only the shared ones
belong to Finanzas. Absent (the default, and every `fuente.json` written
before this slice) means today's behaviour exactly -- every selectable
folder minus Trash/Junk/Sent/Drafts/All-Mail, Carlos's own personal mail
included. See `cliente_imap.py`'s own docstring for how an entry matches.

Extended to `proveedor == "microsoft"` (`BUZON-GRAPH-502-1`): the same field,
parsed the same way, but there it narrows which `/me/mailFolders/{carpeta}/
messages` calls `graph.py`'s `GraphClient` makes instead of one `/me/
messages` call -- the lever for a mailbox too big for Graph to list as a
whole (`parada=graph listar http=502`). Each entry is whatever Graph itself
accepts there: a well-known folder name (`inbox`, `archive`, ...) or a
folder id -- never validated against a live mailbox at parse time, only
shaped (a non-empty list of non-empty strings), exactly like the `imap`
case. Absent means today's behaviour exactly: `/me/messages`, every folder
in one call. Not meaningful for `proveedor == "google"` -- unset there,
same as before this slice.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from duna_buzon import cripto

NOMBRE_SUBDIRECTORIO = "fuentes"
NOMBRE_ARCHIVO_FUENTE = "fuente.json"
NOMBRE_ARCHIVO_CREDENCIAL = "credencial.bin"

# "imap" is any generic IMAP mailbox (legal@duna.solutions on Zoho today);
# "google" is Gmail, reached ONLY through a Cuenta Duna-pulled token
# (origen="cuenta", never a local sign-in); "zoho" (BUZON-ZOHO-REST-1) is a
# Zoho Mail source, read through its own REST API (`zoho.py`) -- also only
# ever `origen="cuenta"`, since Cuenta Duna is the only thing that ever
# connects one. "reenvio" (BUZON-REENVIO-RECEPTOR-1) is a private forwarding
# address Cuenta Duna minted (`<token>@entrada.duna.solutions`,
# `contracts/reenvio-entrada-v1.md`) -- also only ever `origen="cuenta"`:
# this connector never mints or signs in to one itself, only reads the
# queue `direccion`'s own token names (`r2.py`, `reenvio.py`). The field
# accepts only these five spellings so a typo in a hand-edited fuente.json
# is caught here, not three steps later as "unknown provider".
ProveedorId = Literal["microsoft", "imap", "google", "zoho", "reenvio"]
_PROVEEDORES_VALIDOS = frozenset({"microsoft", "imap", "google", "zoho", "reenvio"})
_PROVEEDORES_CUENTA = frozenset({"microsoft", "google", "zoho", "reenvio"})
_PROVEEDORES_LOCAL = frozenset({"microsoft", "imap"})

OrigenFuente = Literal["local", "cuenta"]
_ORIGENES_VALIDOS = frozenset({"local", "cuenta"})

ID_FUENTE_MIGRADA = "hotmail-carlos"


class FuenteInvalidaError(Exception):
    """A `fuente.json` is missing, malformed, or missing a required field,
    or names an id that does not exist under `fuentes/`."""


@dataclass(frozen=True)
class FuenteConfig:
    id: str
    proveedor: ProveedorId
    direccion: str
    etiqueta: str
    token_finanzas_ref: str
    activa: bool
    # Only meaningful for `proveedor == "imap"` -- `None` for every
    # Microsoft source, and required (validated below) for every IMAP one.
    host: str | None = None
    port: int | None = None
    # See this module's own docstring. Defaults to "local" so every
    # `fuente.json` written before this slice (no `origen` key at all)
    # keeps meaning exactly what it always meant.
    origen: OrigenFuente = "local"
    # Meaningful for `proveedor in ("imap", "microsoft")` only -- `None`
    # (absent from `fuente.json`) means today's behaviour exactly: for
    # `imap`, every selectable folder minus Trash/Junk/Sent/Drafts/All-Mail
    # (BUZON-IMAP-CARPETAS-INCLUIDAS-1); for `microsoft`, one `/me/messages`
    # call reaching every folder. Present means ONLY the named folders --
    # for `imap`, whose LIST name equals one of these entries or sits under
    # one of them in the server's own hierarchy, still minus those same
    # excluded kinds; for `microsoft`, whatever Graph itself accepts as a
    # `/me/mailFolders/{carpeta}/...` segment (BUZON-GRAPH-502-1).
    carpetas: tuple[str, ...] | None = None
    # CUENTA-BUZON-FUENTE-ID-ECO-2 -- only ever set for `origen == "cuenta"`,
    # written by `cli.py`'s own `_pull_fuentes_cuenta` from the exact `id`
    # Cuenta Duna returned for this mailbox (`GET /servicio/fuentes/{sub}`).
    # `None` for a local source, and also `None` for a `fuente.json` written
    # before this slice -- `id_fuente_conectada_efectiva` below recovers that
    # case from the `cuenta-` prefix `id_fuente_cuenta` itself writes.
    id_fuente_conectada: str | None = None
    # BUZON-ZOHO-REST-1 -- only ever set for `proveedor == "zoho"`, the exact
    # pair Cuenta Duna stored on this mailbox's row at connection time
    # (`GET /servicio/fuentes/{sub}`'s own `servidor_cuentas`/`dominio_api`,
    # additive): `servidor_cuentas` is that mailbox's own OAuth accounts
    # server (Zoho's own `accounts-server`), from which `zoho.py` derives
    # the REGIONAL Mail API host this provider reads from -- never a
    # guessed default host. `dominio_api` is Zoho's own `api_domain`;
    # parsed and stored but NOT used to build the Mail API host (see
    # `zoho.py`'s own docstring). `None` for every Google/Microsoft/IMAP
    # source, always, and also `None` for a Zoho source Cuenta Duna has not
    # yet learned a data centre for -- `_pull_fuentes_cuenta` (`cli.py`)
    # flags that case for reconnection rather than ever reading it.
    servidor_cuentas: str | None = None
    dominio_api: str | None = None
    # BUZON-VARIAS-PERSONAS-1 -- only ever set for `origen == "cuenta"`:
    # whose own person this source belongs to, the Cuenta Duna `sub` it was
    # pulled under. `None` for a local source, always, and also `None` for
    # a `fuente.json` written before this slice -- `cuenta_sub_efectiva`
    # below falls back to `token_finanzas_ref`, which has always carried
    # that same sub for an `origen == "cuenta"` source
    # (`cli._pull_fuentes_cuenta`). A source's own id never moves to a
    # different sub once written: `cli._pull_fuentes_persona` refuses to
    # overwrite or run a source whose id already belongs to a different one.
    cuenta_sub: str | None = None

    @property
    def etiqueta_registro(self) -> str:
        """`"<proveedor>:<id>"` -- this source's own identity, for LOGS and
        status output (`fuentes`, `estado`, a future per-source log line)
        and, behind `Config.enviar_origen`, as the wire's own `origen`
        field (`BUZON-ORIGEN-WIRE-1`). Never sent as the wire `fuente`
        field: that field is the CHANNEL, always `"correo"` for every mail
        source, never this value (`BUZON-FUENTE-WIRE-CORREO-1`, correcting
        `BUZON-FUENTES-ESQUEMA-1`, which sent this as the wire `fuente` and
        got it wrong)."""
        return f"{self.proveedor}:{self.id}"


def directorio_fuentes(directorio_datos: str) -> Path:
    return Path(directorio_datos) / NOMBRE_SUBDIRECTORIO


def directorio_fuente(directorio_datos: str, id_fuente: str) -> Path:
    return directorio_fuentes(directorio_datos) / id_fuente


def _ruta_fuente_json(directorio_datos: str, id_fuente: str) -> Path:
    return directorio_fuente(directorio_datos, id_fuente) / NOMBRE_ARCHIVO_FUENTE


def _fuente_desde_json(id_fuente: str, datos: dict) -> FuenteConfig:
    try:
        proveedor = datos["proveedor"]
        direccion = datos["direccion"]
        etiqueta = datos["etiqueta"]
        token_finanzas_ref = datos["token_finanzas_ref"]
        activa = datos["activa"]
    except KeyError as exc:
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} is missing required field: {exc.args[0]}"
        ) from exc

    if proveedor not in _PROVEEDORES_VALIDOS:
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} names an unknown provider: {proveedor!r}"
        )
    if "id" in datos and datos["id"] != id_fuente:
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} carries a different 'id' inside it: {datos['id']!r}"
        )

    origen = datos.get("origen", "local")
    if origen not in _ORIGENES_VALIDOS:
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} names an unknown origen: {origen!r}"
        )
    if origen == "cuenta" and proveedor not in _PROVEEDORES_CUENTA:
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} has origen='cuenta' but proveedor {proveedor!r}, "
            "which Cuenta Duna never returns"
        )
    if origen == "local" and proveedor not in _PROVEEDORES_LOCAL:
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} names proveedor {proveedor!r}, which only ever "
            "comes from Cuenta Duna (origen='cuenta')"
        )

    host: str | None = None
    port: int | None = None
    carpetas: tuple[str, ...] | None = None
    if proveedor == "imap":
        host = datos.get("host")
        port = datos.get("port")
        if not isinstance(host, str) or not host:
            raise FuenteInvalidaError(
                f"fuente.json for {id_fuente!r} is missing required field: host"
            )
        if not isinstance(port, int) or isinstance(port, bool):
            raise FuenteInvalidaError(
                f"fuente.json for {id_fuente!r} is missing required field: port"
            )

    # BUZON-GRAPH-502-1 -- `carpetas` is meaningful for `imap` (unchanged
    # from before this slice) and now also for `microsoft`; parsed the same
    # way for both, never for `google`.
    if proveedor in ("imap", "microsoft") and "carpetas" in datos and datos["carpetas"] is not None:
        valor_carpetas = datos["carpetas"]
        if (
            not isinstance(valor_carpetas, list)
            or not valor_carpetas
            or not all(isinstance(c, str) and c for c in valor_carpetas)
        ):
            raise FuenteInvalidaError(
                f"fuente.json for {id_fuente!r} names an invalid carpetas: {valor_carpetas!r}"
            )
        carpetas = tuple(valor_carpetas)

    # CUENTA-BUZON-FUENTE-ID-ECO-2 -- absent on every `fuente.json` written
    # before this slice, which must keep loading exactly as before.
    id_fuente_conectada = datos.get("id_fuente_conectada")
    if id_fuente_conectada is not None and not isinstance(id_fuente_conectada, str):
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} names an invalid id_fuente_conectada: "
            f"{id_fuente_conectada!r}"
        )

    # BUZON-ZOHO-REST-1 -- absent (== null) on every `fuente.json` written
    # before this slice, and `null` by invariant for every Google/Microsoft/
    # IMAP source, always.
    servidor_cuentas = datos.get("servidor_cuentas")
    if servidor_cuentas is not None and not isinstance(servidor_cuentas, str):
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} names an invalid servidor_cuentas: {servidor_cuentas!r}"
        )
    dominio_api = datos.get("dominio_api")
    if dominio_api is not None and not isinstance(dominio_api, str):
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} names an invalid dominio_api: {dominio_api!r}"
        )

    # BUZON-VARIAS-PERSONAS-1 -- absent (`None`) on every `fuente.json`
    # written before this slice, and always `None` for a local source.
    cuenta_sub = datos.get("cuenta_sub")
    if cuenta_sub is not None and not isinstance(cuenta_sub, str):
        raise FuenteInvalidaError(
            f"fuente.json for {id_fuente!r} names an invalid cuenta_sub: {cuenta_sub!r}"
        )

    return FuenteConfig(
        id=id_fuente,
        proveedor=proveedor,
        direccion=str(direccion),
        etiqueta=str(etiqueta),
        token_finanzas_ref=str(token_finanzas_ref),
        activa=bool(activa),
        host=host,
        port=port,
        origen=origen,
        carpetas=carpetas,
        id_fuente_conectada=id_fuente_conectada,
        servidor_cuentas=servidor_cuentas,
        dominio_api=dominio_api,
        cuenta_sub=cuenta_sub,
    )


def cargar_fuente(directorio_datos: str, id_fuente: str) -> FuenteConfig:
    ruta = _ruta_fuente_json(directorio_datos, id_fuente)
    if not ruta.is_file():
        raise FuenteInvalidaError(f"no such source: {id_fuente}")
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FuenteInvalidaError(f"fuente.json for {id_fuente!r} is not valid JSON") from exc
    return _fuente_desde_json(id_fuente, datos)


def _contenido_fuente_json(fuente: FuenteConfig) -> bytes:
    return json.dumps(
        {
            "id": fuente.id,
            "proveedor": fuente.proveedor,
            "direccion": fuente.direccion,
            "etiqueta": fuente.etiqueta,
            "token_finanzas_ref": fuente.token_finanzas_ref,
            "activa": fuente.activa,
            "host": fuente.host,
            "port": fuente.port,
            "origen": fuente.origen,
            "carpetas": list(fuente.carpetas) if fuente.carpetas is not None else None,
            "id_fuente_conectada": fuente.id_fuente_conectada,
            "servidor_cuentas": fuente.servidor_cuentas,
            "dominio_api": fuente.dominio_api,
            "cuenta_sub": fuente.cuenta_sub,
        }
    ).encode("utf-8")


def guardar_fuente(directorio_datos: str, fuente: FuenteConfig) -> None:
    """Writes `fuente.json` under the same 0700/0600 discipline as every
    other file in the data directory, even though this one file carries no
    secret -- one uniform permission story is simpler than two.

    Secures the SOURCE'S OWN directory (`fuentes/<id>/`) before writing, the
    same way `credencial_imap.entrar`/`auth.entrar`/`cursor.guardar_cursor`
    already do for theirs -- `cripto.escribir_archivo_sensible`'s own
    `mkdir(parents=True, exist_ok=True)` creates a brand-new directory at
    the OS default mode, never 0700, so a source that is only ever written
    through THIS function (every `origen="cuenta"` source --
    `cli._pull_fuentes_cuenta` -- which never calls `entrar` and so never
    gets a `credencial.bin` write to fix the directory after the fact) had
    its own `fuentes/<id>/` left listable by another host user for as long
    as that source exists, not only for a short window before the next
    write (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-D)."""
    ruta = _ruta_fuente_json(directorio_datos, fuente.id)
    cripto.asegurar_directorio_datos(ruta.parent)
    cripto.escribir_archivo_sensible(ruta, _contenido_fuente_json(fuente))


def guardar_fuente_atomico(directorio_datos: str, fuente: FuenteConfig) -> None:
    """Like `guardar_fuente`, but via a temp file in the SAME directory
    (so the rename stays on one filesystem) followed by `os.replace` --
    never a window where a reader (or a concurrent `sincronizar` pass)
    could see a truncated or half-written `fuente.json`. `fijar-carpetas`
    (`cli.py`, `BUZON-CARPETAS-MICROSOFT-CLI-1`) uses this; every other
    caller keeps `guardar_fuente`'s own truncate-in-place write, unchanged.
    The temp file is created mode 0600 up front (where the OS supports
    it) and replaces the target in one step, so the file's own owner and
    mode come through exactly as `guardar_fuente` always leaves them."""
    ruta = _ruta_fuente_json(directorio_datos, fuente.id)
    contenido = _contenido_fuente_json(fuente)
    cripto.asegurar_directorio_datos(ruta.parent)
    descriptor, temporal = tempfile.mkstemp(dir=str(ruta.parent), prefix=".fuente-", suffix=".tmp")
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


@dataclass(frozen=True)
class FuenteError:
    """One `fuentes/<id>/fuente.json` that `listar_fuentes_con_errores`
    could not parse -- `motivo` is `FuenteInvalidaError`'s own message,
    which (like every message that module raises) names only the id and
    the shape complaint, never a credential or a message's own content."""

    id: str
    motivo: str


def listar_fuentes_con_errores(directorio_datos: str) -> tuple[list[FuenteConfig], list[FuenteError]]:
    """Every source under `fuentes/`, sorted by id, split into the ones
    that parsed and the ones that did not. A single bad `fuente.json` is
    caught and reported HERE, never raised -- one broken child directory
    never aborts the listing of every other source
    (`BUZON-FUENTES-LISTAR-RESILIENTE-1`, hub principle `hit_01m7szasnqh2sqbs4dzjrsvyqm`:
    one failing part is reported, never takes the whole read down)."""
    base = directorio_fuentes(directorio_datos)
    if not base.is_dir():
        return [], []
    fuentes: list[FuenteConfig] = []
    errores: list[FuenteError] = []
    for hijo in sorted(base.iterdir(), key=lambda p: p.name):
        if not hijo.is_dir():
            continue
        if not (hijo / NOMBRE_ARCHIVO_FUENTE).is_file():
            continue
        try:
            fuentes.append(cargar_fuente(directorio_datos, hijo.name))
        except FuenteInvalidaError as exc:
            errores.append(FuenteError(id=hijo.name, motivo=str(exc)))
    return fuentes, errores


def listar_fuentes(directorio_datos: str) -> list[FuenteConfig]:
    """Every source under `fuentes/` that parsed cleanly, sorted by id. An
    absent or empty `fuentes/` directory is zero sources, never an error,
    and neither is one other source's broken `fuente.json` -- see
    `listar_fuentes_con_errores` for the one caller (`cli.comando_fuentes`)
    that also needs to know which source and why."""
    fuentes, _ = listar_fuentes_con_errores(directorio_datos)
    return fuentes


def fuentes_activas(directorio_datos: str) -> list[FuenteConfig]:
    return [f for f in listar_fuentes(directorio_datos) if f.activa]


def id_fuente_cuenta(id_cuenta: str) -> str:
    """The local source id a Cuenta Duna source `id_cuenta` is kept under
    (`fuentes/cuenta-<id_cuenta>/`) -- keyed by Cuenta Duna's own id, per
    this slice's build instructions, so a revoked-then-reconnected source
    resumes the SAME cursor and rules rather than starting over under a
    different id."""
    return f"cuenta-{id_cuenta}"


_PREFIJO_ID_FUENTE_CUENTA = "cuenta-"


def id_fuente_conectada_efectiva(fuente: FuenteConfig) -> str | None:
    """The Cuenta Duna id this source's own heartbeat echoes back
    (`CUENTA-BUZON-FUENTE-ID-ECO-2`), or `None` for a local source.
    Prefers `fuente.id_fuente_conectada` -- written by `cli.py`'s own
    `_pull_fuentes_cuenta` from Cuenta's own `id` on every pull since this
    slice. Falls back, for an `origen == "cuenta"` source whose
    `fuente.json` predates this slice and so carries no such field, to
    recovering it from the `cuenta-` prefix `id_fuente_cuenta` itself
    writes -- the ONE place this parsing happens, per this slice's own
    build instructions."""
    if fuente.id_fuente_conectada is not None:
        return fuente.id_fuente_conectada
    if fuente.origen != "cuenta":
        return None
    if fuente.id.startswith(_PREFIJO_ID_FUENTE_CUENTA):
        return fuente.id[len(_PREFIJO_ID_FUENTE_CUENTA):]
    return None


def cuenta_sub_efectiva(fuente: FuenteConfig) -> str | None:
    """BUZON-VARIAS-PERSONAS-1 -- whose person this source belongs to:
    `fuente.cuenta_sub` when present, else (for an `origen == "cuenta"`
    `fuente.json` written before this slice) `fuente.token_finanzas_ref`,
    which has always carried that same sub (`cli._pull_fuentes_cuenta`
    writes it as `config.cuenta_sub`, unconditionally, for every
    Cuenta-origin source it has ever written). `None` for a local source,
    always -- a local source belongs to the CONFIGURED person implicitly,
    never through this field."""
    if fuente.origen != "cuenta":
        return None
    if fuente.cuenta_sub is not None:
        return fuente.cuenta_sub
    return fuente.token_finanzas_ref or None


def _direccion_desde_cache_msal(contenido: bytes) -> str:
    """Best-effort only: MSAL's own serialized cache is plain JSON with an
    `Account` map whose entries carry `username`. Never raises -- a cache
    that cannot be parsed this way just migrates with an empty `direccion`,
    which Carlos can fill in by hand; it is a record field, never read by
    any provider logic."""
    try:
        datos = json.loads(contenido.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ""
    if not isinstance(datos, dict):
        return ""
    cuentas = datos.get("Account")
    if not isinstance(cuentas, dict):
        return ""
    for cuenta in cuentas.values():
        if isinstance(cuenta, dict):
            username = cuenta.get("username")
            if isinstance(username, str) and username:
                return username
    return ""


def migrar_fuente_unica_si_necesario(directorio_datos: str, clave_cifrado: bytes) -> bool:
    """Idempotent, automatic: moves today's single-mailbox layout
    (`cache.bin`/`cursor.json`/`reglas.json`/`estado.json` directly under
    `$BUZON_DATOS`) into `fuentes/hotmail-carlos/`, preserving the SAME
    cursor so no mail is re-sent and none is skipped. Returns True only when
    it actually moved something.

    Never runs twice: it is a no-op the moment `fuentes/` exists at all --
    migrated already, or a fresh multi-source install that never had the
    old layout, look identical from here and both mean "nothing to do".
    Also a no-op on a brand-new install where neither `fuentes/` nor any
    legacy file exists.
    """
    raiz = Path(directorio_datos)
    if directorio_fuentes(directorio_datos).is_dir():
        return False

    legado_credencial = raiz / "cache.bin"
    legado_cursor = raiz / "cursor.json"
    legado_reglas = raiz / "reglas.json"
    legado_estado = raiz / "estado.json"

    if not any(p.is_file() for p in (legado_credencial, legado_cursor, legado_reglas, legado_estado)):
        return False

    destino = directorio_fuente(directorio_datos, ID_FUENTE_MIGRADA)
    cripto.asegurar_directorio_datos(destino)

    direccion = ""
    if legado_credencial.is_file():
        cifrado = legado_credencial.read_bytes()
        if cifrado:
            try:
                direccion = _direccion_desde_cache_msal(cripto.descifrar(cifrado, clave_cifrado))
            except cripto.ClaveInvalidaError:
                direccion = ""
        legado_credencial.replace(destino / NOMBRE_ARCHIVO_CREDENCIAL)

    if legado_cursor.is_file():
        legado_cursor.replace(destino / "cursor.json")
    if legado_reglas.is_file():
        legado_reglas.replace(destino / "reglas.json")
    if legado_estado.is_file():
        legado_estado.replace(destino / "estado.json")

    guardar_fuente(
        directorio_datos,
        FuenteConfig(
            id=ID_FUENTE_MIGRADA,
            proveedor="microsoft",
            direccion=direccion,
            etiqueta="Hotmail",
            token_finanzas_ref="carlos",
            activa=True,
        ),
    )
    return True
