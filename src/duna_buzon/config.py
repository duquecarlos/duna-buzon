"""Environment-only configuration. Every value comes from `os.environ`, never
from a config file or an argument -- a missing variable is refused by NAME,
never by printing what (if anything) was actually set for it.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

_VAR_CLIENT_ID = "BUZON_GRAPH_CLIENT_ID"
_VAR_CLAVE_CIFRADO = "BUZON_CLAVE_CIFRADO"
_VAR_FINANZAS_TOKEN = "FINANZAS_BUZON_TOKEN"
_VAR_DATOS = "BUZON_DATOS"
_VAR_FINANZAS_URL = "BUZON_FINANZAS_URL"

# BUZON-ORIGEN-WIRE-1 -- OFF unless set to exactly "1" or "true": Finanzas'
# `origen` field (`EntradaBuzonMeta`, `extra="forbid"`) is not live until
# Finanzas Release 37 deploys, and sending it before then gets every entry
# refused with a 422. See README.md / deploy/host/README.md.
_VAR_ENVIAR_ORIGEN = "BUZON_ENVIAR_ORIGEN"
_VALORES_ENVIAR_ORIGEN_VERDADEROS = frozenset({"1", "true"})

# Cuenta Duna (CUENTA-API-FUENTES-CONECTADAS-1) -- OPTIONAL as a group: a
# deployment that has not yet connected any source through Cuenta Duna sets
# none of these four, and this connector works exactly as before, with only
# its local (`entrar`-signed) sources. The moment ANY one of them is set,
# all four are required -- a half-configured group is refused by name,
# never silently treated as "not configured" (that would hide a real
# operator mistake behind a connector that quietly never pulls anything).
_VAR_CUENTA_URL = "BUZON_CUENTA_URL"
_VAR_CUENTA_CLIENT_ID = "BUZON_CUENTA_CLIENT_ID"
_VAR_CUENTA_CLIENT_SECRET = "BUZON_CUENTA_CLIENT_SECRET"
_VAR_CUENTA_SUB = "BUZON_CUENTA_SUB"
_VARS_CUENTA = (_VAR_CUENTA_URL, _VAR_CUENTA_CLIENT_ID, _VAR_CUENTA_CLIENT_SECRET, _VAR_CUENTA_SUB)

# BUZON-REENVIO-RECEPTOR-1 -- the R2 bucket a "reenvio" source's own queue
# lives in (`r2.py`, `reenvio.py`): Cloudflare's own S3-compatible API, read
# AND written (a matched/discarded object is moved, never left in
# `pendientes/`). OPTIONAL as a group, same discipline as `_VARS_CUENTA`
# above -- a deployment with no `reenvio`-provider source configured sets
# none of these four, and this connector works exactly as before. The
# access key id/secret are the "read/write R2 API token" Carlos pastes
# through the host's own hidden secret prompt (see
# `runbooks/reenvio-cloudflare.md`), never this connector's own guess.
#
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AT -- unlike `BUZON_FINANZAS_URL`/
# `BUZON_CUENTA_URL`, the endpoint used to have NO scheme/shape check at
# all: a malformed value (missing scheme, no hostname) was never silent --
# `r2.py`'s own first real HTTP call still fails loudly -- but only once a
# pass actually reaches it, deep inside a `reenvio` source's own run,
# instead of at startup where every other URL-shaped setting here already
# fails. `_validar_url_reenvio_r2` closes that gap with the exact same
# "http:// or https://, real hostname" check `_validar_url_cuenta` already
# applies -- R2 is a separate service, not this connector's own loopback
# peer (invariant 3 is Finanzas-only), so no loopback requirement here either.
_VAR_REENVIO_R2_ENDPOINT = "BUZON_REENVIO_R2_ENDPOINT"
_VAR_REENVIO_R2_BUCKET = "BUZON_REENVIO_R2_BUCKET"
_VAR_REENVIO_R2_ACCESS_KEY_ID = "BUZON_REENVIO_R2_ACCESS_KEY_ID"
_VAR_REENVIO_R2_SECRET_ACCESS_KEY = "BUZON_REENVIO_R2_SECRET_ACCESS_KEY"
_VARS_REENVIO_R2 = (
    _VAR_REENVIO_R2_ENDPOINT,
    _VAR_REENVIO_R2_BUCKET,
    _VAR_REENVIO_R2_ACCESS_KEY_ID,
    _VAR_REENVIO_R2_SECRET_ACCESS_KEY,
)

# BUZON-VARIAS-PERSONAS-1 -- OFF unless set to exactly "1" or "true": a
# second Finanzas Personal user per Cuenta-connected source
# (`CUENTA-API-FUENTES-CONECTADAS-1`'s own `GET /servicio/fuentes`, listing
# every person, not just the one configured below) is not live for this
# connector until this slice's own build is turned on, deliberately, by a
# separate go. Requires Cuenta Duna to already be configured
# (`_VARS_CUENTA`) -- refused at config load, in one clear line, never a
# later crash deep inside a pass.
_VAR_VARIAS_PERSONAS = "BUZON_VARIAS_PERSONAS"
_VALORES_VARIAS_PERSONAS_VERDADEROS = frozenset({"1", "true"})

# BUZON-ALERTA-AUTH-1 -- how long a source's own unbroken run of auth
# failures (`alerta.py`) must last before `estado`/`alertas` call it an
# ALERTA. A named, non-secret setting, never a literal buried in `cli.py`.
_VAR_ALERTA_AUTH_HORAS = "BUZON_ALERTA_AUTH_HORAS"
_ALERTA_AUTH_HORAS_PREDETERMINADO = 24

# BUZON-ALERTA-SILENCIO-1 -- how long a source's own `ultimo_visto_en`
# marker (`alerta.py`) can go without moving before `alertas` calls it a
# silent source. 24 hours by default: the same threshold as the auth
# alert, and a reasonable floor for a business mailbox that gets at least
# one message a day -- long enough that a normal quiet weekend or a slow
# afternoon never fires, short enough that a connector gone silent for a
# whole business day still gets flagged the next morning.
_VAR_ALERTA_SILENCIO_HORAS = "BUZON_ALERTA_SILENCIO_HORAS"
_ALERTA_SILENCIO_HORAS_PREDETERMINADO = 24

# BUZON-ESTADO-A-CUENTA-1 -- OFF unless set to exactly "1" or "true": the
# push side of `../dev-protocol/contracts/buzon-estado-a-cuenta-v1.md`
# stays off until Cuenta Duna's own receiver (`CUENTA-API-BUZON-ESTADO-
# RECEPTOR-1`) is live, same shape as `_VAR_ENVIAR_ORIGEN` above.
_VAR_ENVIAR_ESTADO_CUENTA = "BUZON_ENVIAR_ESTADO_CUENTA"
_VALORES_ENVIAR_ESTADO_CUENTA_VERDADEROS = frozenset({"1", "true"})

_DATOS_PREDETERMINADO = "/srv/duna/data/buzon"
_FINANZAS_URL_PREDETERMINADA = "http://127.0.0.1:8010"

_LONGITUD_CLAVE_BYTES = 32

_NOMBRES_HOST_LOOPBACK = {"localhost"}


class ConfigError(Exception):
    """Raised with a message naming the missing or invalid variable, never
    its value."""


def _requerido(entorno: Mapping[str, str], nombre: str) -> str:
    valor = entorno.get(nombre)
    if valor is None or valor == "":
        raise ConfigError(f"missing required environment variable: {nombre}")
    return valor


def _decodificar_clave(valor_base64: str) -> bytes:
    import base64
    import binascii

    try:
        clave = base64.b64decode(valor_base64, validate=True)
    except binascii.Error as exc:
        raise ConfigError(
            f"{_VAR_CLAVE_CIFRADO} is not valid base64"
        ) from exc
    if len(clave) != _LONGITUD_CLAVE_BYTES:
        raise ConfigError(
            f"{_VAR_CLAVE_CIFRADO} must decode to exactly {_LONGITUD_CLAVE_BYTES} bytes"
        )
    return clave


def _es_host_loopback(host: str) -> bool:
    host_normalizado = host.strip("[]").lower()
    if host_normalizado in _NOMBRES_HOST_LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(host_normalizado).is_loopback
    except ValueError:
        return False


def _validar_url_finanzas(url: str) -> str:
    partes = urlsplit(url)
    if partes.scheme != "http":
        raise ConfigError(
            f"{_VAR_FINANZAS_URL} must be an http:// URL on loopback, got scheme {partes.scheme!r}"
        )
    if not partes.hostname or not _es_host_loopback(partes.hostname):
        raise ConfigError(
            f"{_VAR_FINANZAS_URL} must point at loopback (127.0.0.1/::1/localhost), "
            f"got host {partes.hostname!r}"
        )
    return url


def _validar_url_http_o_https(url: str, nombre: str) -> str:
    # Shared by every URL-shaped setting that is a separate SERVICE, not
    # this connector's own loopback peer -- no loopback requirement, only a
    # sane scheme. Unlike Finanzas (invariant 3), nothing asks for these to
    # be loopback-only.
    partes = urlsplit(url)
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ConfigError(f"{nombre} must be an http:// or https:// URL, got {url!r}")
    return url


def _validar_url_cuenta(url: str) -> str:
    return _validar_url_http_o_https(url, _VAR_CUENTA_URL)


def _validar_url_reenvio_r2(url: str) -> str:
    return _validar_url_http_o_https(url, _VAR_REENVIO_R2_ENDPOINT)


def _horas_positivas_desde_entorno(entorno: Mapping[str, str], nombre: str, predeterminado: int) -> int:
    valor = entorno.get(nombre)
    if valor is None or valor == "":
        return predeterminado
    try:
        horas = int(valor)
    except ValueError as exc:
        raise ConfigError(f"{nombre} must be a positive integer") from exc
    if horas <= 0:
        raise ConfigError(f"{nombre} must be a positive integer")
    return horas


def _alerta_auth_horas_desde_entorno(entorno: Mapping[str, str]) -> int:
    return _horas_positivas_desde_entorno(entorno, _VAR_ALERTA_AUTH_HORAS, _ALERTA_AUTH_HORAS_PREDETERMINADO)


def _alerta_silencio_horas_desde_entorno(entorno: Mapping[str, str]) -> int:
    return _horas_positivas_desde_entorno(
        entorno, _VAR_ALERTA_SILENCIO_HORAS, _ALERTA_SILENCIO_HORAS_PREDETERMINADO
    )


def _cuenta_desde_entorno(entorno: Mapping[str, str]) -> tuple[str | None, str | None, str | None, str | None]:
    valores = {nombre: entorno.get(nombre) or None for nombre in _VARS_CUENTA}
    presentes = {nombre: valor for nombre, valor in valores.items() if valor}
    if not presentes:
        return None, None, None, None
    if len(presentes) != len(_VARS_CUENTA):
        faltante = next(nombre for nombre in _VARS_CUENTA if not valores[nombre])
        raise ConfigError(f"missing required environment variable: {faltante}")
    return (
        _validar_url_cuenta(valores[_VAR_CUENTA_URL]),  # type: ignore[arg-type]
        valores[_VAR_CUENTA_CLIENT_ID],
        valores[_VAR_CUENTA_CLIENT_SECRET],
        valores[_VAR_CUENTA_SUB],
    )


def _reenvio_r2_desde_entorno(
    entorno: Mapping[str, str],
) -> tuple[str | None, str | None, str | None, str | None]:
    """Same "optional as a group" discipline as `_cuenta_desde_entorno`
    above -- see `_VARS_REENVIO_R2`'s own docstring."""
    valores = {nombre: entorno.get(nombre) or None for nombre in _VARS_REENVIO_R2}
    presentes = {nombre: valor for nombre, valor in valores.items() if valor}
    if not presentes:
        return None, None, None, None
    if len(presentes) != len(_VARS_REENVIO_R2):
        faltante = next(nombre for nombre in _VARS_REENVIO_R2 if not valores[nombre])
        raise ConfigError(f"missing required environment variable: {faltante}")
    return (
        _validar_url_reenvio_r2(valores[_VAR_REENVIO_R2_ENDPOINT]),  # type: ignore[arg-type]
        valores[_VAR_REENVIO_R2_BUCKET],
        valores[_VAR_REENVIO_R2_ACCESS_KEY_ID],
        valores[_VAR_REENVIO_R2_SECRET_ACCESS_KEY],
    )


@dataclass(frozen=True)
class Config:
    """Everything the connector reads from the environment."""

    graph_client_id: str
    clave_cifrado: bytes
    finanzas_token: str
    directorio_datos: str
    url_finanzas: str
    # Cuenta Duna -- all four `None` when not configured at all; see
    # `_VARS_CUENTA` above. `cuenta_configurada` is the one thing callers
    # should check before building a `CuentaClient`.
    cuenta_url: str | None = None
    cuenta_client_id: str | None = None
    cuenta_client_secret: str | None = None
    cuenta_sub: str | None = None
    # BUZON-ORIGEN-WIRE-1 -- see `_VAR_ENVIAR_ORIGEN` above. False for every
    # deployment that never set the variable, which is every deployment
    # before this slice.
    enviar_origen: bool = False
    # BUZON-ALERTA-AUTH-1 -- see `_VAR_ALERTA_AUTH_HORAS` above. 24 for every
    # deployment that never set the variable.
    alerta_auth_horas: int = _ALERTA_AUTH_HORAS_PREDETERMINADO
    # BUZON-ALERTA-SILENCIO-1 -- see `_VAR_ALERTA_SILENCIO_HORAS` above. 24
    # for every deployment that never set the variable.
    alerta_silencio_horas: int = _ALERTA_SILENCIO_HORAS_PREDETERMINADO
    # BUZON-ESTADO-A-CUENTA-1 -- see `_VAR_ENVIAR_ESTADO_CUENTA` above. False
    # for every deployment that never set the variable, which is every
    # deployment before this slice.
    enviar_estado_cuenta: bool = False
    # BUZON-REENVIO-RECEPTOR-1 -- all four `None` when not configured at
    # all; see `_VARS_REENVIO_R2` above. `reenvio_r2_configurado` is the one
    # thing callers should check before building an `r2.R2Client`.
    reenvio_r2_endpoint: str | None = None
    reenvio_r2_bucket: str | None = None
    reenvio_r2_access_key_id: str | None = None
    reenvio_r2_secret_access_key: str | None = None
    # BUZON-VARIAS-PERSONAS-1 -- see `_VAR_VARIAS_PERSONAS` above. `False`
    # for every deployment that never set the variable, which is every
    # deployment before this slice: a pass behaves exactly as it does today.
    varias_personas: bool = False

    @property
    def cuenta_configurada(self) -> bool:
        return self.cuenta_url is not None

    @property
    def reenvio_r2_configurado(self) -> bool:
        return self.reenvio_r2_endpoint is not None

    @classmethod
    def desde_entorno(cls, entorno: Mapping[str, str]) -> "Config":
        graph_client_id = _requerido(entorno, _VAR_CLIENT_ID)
        clave_cifrado = _decodificar_clave(_requerido(entorno, _VAR_CLAVE_CIFRADO))
        finanzas_token = _requerido(entorno, _VAR_FINANZAS_TOKEN)
        # An explicitly empty BUZON_DATOS (a blank EnvironmentFile line, a
        # templating bug) must fall back to the default exactly like an
        # absent one, the same "empty counts as unset" convention every
        # other optional-with-default variable in this module already
        # follows (`_horas_positivas_desde_entorno`). `dict.get(key,
        # default)` alone only substitutes the default when the key is
        # MISSING, never when it is present and empty -- left as `""`, this
        # silently became `Path("")`, which resolves to the process's own
        # current working directory (the repository checkout itself, under
        # this service's `WorkingDirectory=`), writing the encrypted token
        # cache, the cursor and every other sensitive state file there
        # instead of refusing or using the documented default.
        directorio_datos = entorno.get(_VAR_DATOS) or _DATOS_PREDETERMINADO
        url_finanzas = _validar_url_finanzas(
            entorno.get(_VAR_FINANZAS_URL, _FINANZAS_URL_PREDETERMINADA)
        )
        cuenta_url, cuenta_client_id, cuenta_client_secret, cuenta_sub = _cuenta_desde_entorno(entorno)
        enviar_origen = entorno.get(_VAR_ENVIAR_ORIGEN) in _VALORES_ENVIAR_ORIGEN_VERDADEROS
        alerta_auth_horas = _alerta_auth_horas_desde_entorno(entorno)
        alerta_silencio_horas = _alerta_silencio_horas_desde_entorno(entorno)
        enviar_estado_cuenta = (
            entorno.get(_VAR_ENVIAR_ESTADO_CUENTA) in _VALORES_ENVIAR_ESTADO_CUENTA_VERDADEROS
        )
        (
            reenvio_r2_endpoint,
            reenvio_r2_bucket,
            reenvio_r2_access_key_id,
            reenvio_r2_secret_access_key,
        ) = _reenvio_r2_desde_entorno(entorno)
        varias_personas = entorno.get(_VAR_VARIAS_PERSONAS) in _VALORES_VARIAS_PERSONAS_VERDADEROS
        if varias_personas and cuenta_url is None:
            raise ConfigError(
                f"{_VAR_VARIAS_PERSONAS} is set but Cuenta Duna is not configured "
                f"(set {', '.join(_VARS_CUENTA)})"
            )
        return cls(
            graph_client_id=graph_client_id,
            clave_cifrado=clave_cifrado,
            finanzas_token=finanzas_token,
            directorio_datos=directorio_datos,
            url_finanzas=url_finanzas,
            cuenta_url=cuenta_url,
            cuenta_client_id=cuenta_client_id,
            cuenta_client_secret=cuenta_client_secret,
            cuenta_sub=cuenta_sub,
            enviar_origen=enviar_origen,
            alerta_auth_horas=alerta_auth_horas,
            alerta_silencio_horas=alerta_silencio_horas,
            enviar_estado_cuenta=enviar_estado_cuenta,
            reenvio_r2_endpoint=reenvio_r2_endpoint,
            reenvio_r2_bucket=reenvio_r2_bucket,
            reenvio_r2_access_key_id=reenvio_r2_access_key_id,
            reenvio_r2_secret_access_key=reenvio_r2_secret_access_key,
            varias_personas=varias_personas,
        )
