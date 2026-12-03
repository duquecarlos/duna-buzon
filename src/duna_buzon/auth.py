"""Sign-in and the encrypted token cache for one Microsoft source --
device-code flow, NOTHING a password ever passes through. `authority` is
the `consumers` endpoint, since a personal Hotmail/Outlook account is what
this connector signs into, never `common` or a tenant GUID -- a work/school
account could otherwise sign in here, which this connector is not built to
hold.

Every function here takes `directorio_fuente`, the ONE source's own
directory (`fuentes/<id>/`, from `fuentes.py`) -- never the data root --
since each source carries its own `credencial.bin`, independent of every
other source's.

`construir_app` is the ONE seam: production passes the real
`msal.PublicClientApplication`; tests pass a fake with the same four calls
this module makes (`initiate_device_flow`, `acquire_token_by_device_flow`,
`get_accounts`, `acquire_token_silent`) and a `token_cache` carrying
`has_state_changed`/`serialize` -- never real MSAL reaching the network.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from duna_buzon import cripto
from duna_buzon.config import Config
from duna_buzon.fuentes import NOMBRE_ARCHIVO_CREDENCIAL

AUTORIDAD = "https://login.microsoftonline.com/consumers"
# MSAL adds offline_access/openid/profile itself; listing one is a ValueError
# in msal>=1.39 ("reserved scope"), and the refresh token still comes back.
ALCANCES = ["Mail.Read"]

# BUZON-ENTRAR-ESPERA-1 -- the two plain, non-traceback endings for a
# device-code sign-in that never completed: the code expired before Carlos
# entered it, or he (or whoever read the code) declined it. A real error
# from Microsoft -- anything else -- is still a RuntimeError.
_MENSAJE_EXPIRADO = "el codigo expiro: ejecute el mismo comando otra vez"

_logger = logging.getLogger(__name__)


class SinCuentaError(Exception):
    """No signed-in account, or a refresh that failed: `run entrar`."""


class FlujoExpiradoError(Exception):
    """The device code expired before the sign-in was completed -- `run
    entrar` again for a fresh code."""


class FlujoRechazadoError(Exception):
    """Whoever read the device code declined the sign-in request."""


class AplicacionMSAL(Protocol):
    """The four MSAL calls this module makes -- the seam tests inject a fake
    behind."""

    token_cache: Any

    def initiate_device_flow(self, scopes: list[str]) -> dict[str, Any]: ...

    def acquire_token_by_device_flow(
        self, flow: dict[str, Any], **kwargs: Any
    ) -> dict[str, Any]: ...

    def get_accounts(self) -> list[dict[str, Any]]: ...

    def acquire_token_silent(
        self, scopes: list[str], account: dict[str, Any]
    ) -> dict[str, Any] | None: ...


def _ruta_cache(directorio_fuente: str) -> Path:
    return Path(directorio_fuente) / NOMBRE_ARCHIVO_CREDENCIAL


def _cargar_cache_serializada(config: Config, directorio_fuente: str) -> str | None:
    ruta = _ruta_cache(directorio_fuente)
    if not ruta.is_file():
        return None
    cifrado = ruta.read_bytes()
    if not cifrado:
        return None
    return cripto.descifrar(cifrado, config.clave_cifrado).decode("utf-8")


def _guardar_cache_si_cambio(config: Config, directorio_fuente: str, cache: Any) -> None:
    if not cache.has_state_changed:
        return
    cripto.asegurar_directorio_datos(Path(directorio_fuente))
    serializado = cache.serialize().encode("utf-8")
    cripto.escribir_archivo_sensible(
        _ruta_cache(directorio_fuente), cripto.cifrar(serializado, config.clave_cifrado)
    )


def _construir_app_msal_real(config: Config, cache: Any) -> AplicacionMSAL:
    import msal

    return msal.PublicClientApplication(
        config.graph_client_id, authority=AUTORIDAD, token_cache=cache
    )


def _nueva_cache_vacia() -> Any:
    import msal

    return msal.SerializableTokenCache()


def entrar(
    config: Config,
    directorio_fuente: str,
    *,
    construir_app: Callable[[Config, Any], AplicacionMSAL] = _construir_app_msal_real,
    nueva_cache: Callable[[], Any] = _nueva_cache_vacia,
    imprimir: Callable[[str], None] = print,
    dormir: Callable[[float], None] = time.sleep,
    ahora: Callable[[], float] = time.time,
) -> None:
    """Device-code sign-in for the ONE source at `directorio_fuente`. Prints
    Microsoft's own URL and code for Carlos to complete in his own browser --
    no password reaches this process.

    Polls every `flujo["interval"]` seconds for as long as Microsoft answers
    "authorization_pending" or "slow_down" (msal itself grows the interval by
    5s on slow_down -- `oauth2cli`'s own `_obtain_token_by_device_flow` --
    we just read it back), until the code's own `expires_at`. Each poll is a
    single, non-blocking attempt (`exit_condition=lambda flow: True` turns
    off msal's own blocking wait -- see `obtain_token_by_device_flow`'s
    docstring in `msal/oauth2cli/oauth2.py`), so THIS loop drives the wait,
    not msal's: msal's default wait returns whatever the last poll happened
    to be once the clock runs out, which is normally still
    "authorization_pending" (AADSTS70016) rather than a clean expiry signal
    -- that stale result is exactly what reached `RuntimeError` before this
    slice. A real error, or the expiry, is the only way out."""
    cache = nueva_cache()
    serializado = _cargar_cache_serializada(config, directorio_fuente)
    if serializado is not None:
        cache.deserialize(serializado)

    app = construir_app(config, cache)
    flujo = app.initiate_device_flow(scopes=ALCANCES)
    if "user_code" not in flujo:
        raise RuntimeError("failed to start the device-code flow")
    imprimir(flujo["message"])
    expira_en = flujo.get("expires_at")
    if expira_en:
        hora_local = datetime.fromtimestamp(expira_en).strftime("%H:%M")
        imprimir(f"El codigo vence a las {hora_local}")

    while True:
        resultado = app.acquire_token_by_device_flow(flujo, exit_condition=lambda flow: True)
        if "access_token" in resultado:
            break
        error = resultado.get("error")
        if error in ("authorization_pending", "slow_down"):
            if expira_en and ahora() >= expira_en:
                raise FlujoExpiradoError(_MENSAJE_EXPIRADO)
            dormir(flujo.get("interval", 5))
            continue
        if error == "authorization_declined":
            raise FlujoRechazadoError(resultado.get("error_description", "sign-in declined"))
        descripcion = resultado.get("error_description", "sign-in failed")
        raise RuntimeError(descripcion)

    _guardar_cache_si_cambio(config, directorio_fuente, cache)


def obtener_token(
    config: Config,
    directorio_fuente: str,
    *,
    construir_app: Callable[[Config, Any], AplicacionMSAL] = _construir_app_msal_real,
    nueva_cache: Callable[[], Any] = _nueva_cache_vacia,
) -> str:
    """`sincronizar`'s own entry point for ONE source: silent acquisition
    ONLY -- never a flow that could prompt or touch a password. Raises
    `SinCuentaError` with "run entrar" when no account is cached or the
    refresh fails."""
    cache = nueva_cache()
    serializado = _cargar_cache_serializada(config, directorio_fuente)
    if serializado is None:
        raise SinCuentaError("no account is signed in: run entrar")
    cache.deserialize(serializado)

    app = construir_app(config, cache)
    cuentas = app.get_accounts()
    if not cuentas:
        raise SinCuentaError("no account is signed in: run entrar")

    resultado = app.acquire_token_silent(ALCANCES, account=cuentas[0])
    _guardar_cache_si_cambio(config, directorio_fuente, cache)
    if resultado is None or "access_token" not in resultado:
        raise SinCuentaError("token refresh failed: run entrar")
    return resultado["access_token"]


def cache_cargable(config: Config, directorio_fuente: str) -> bool:
    """`estado`'s own health signal for ONE source: the cache file decrypts
    under the configured key. Says nothing about whether a usable account
    is inside."""
    try:
        _cargar_cache_serializada(config, directorio_fuente)
    except cripto.ClaveInvalidaError:
        return False
    return True
