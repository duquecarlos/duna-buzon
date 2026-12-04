from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from duna_buzon import auth, cripto
from duna_buzon.config import Config

from .conftest import CLAVE_VALIDA_BASE64


def _config(tmp_path: Path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente-publico",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )


class _CacheFalsa:
    """A stand-in for `msal.SerializableTokenCache`: enough to round-trip
    through `serialize`/`deserialize`, nothing that touches a real token
    store."""

    def __init__(self) -> None:
        self.has_state_changed = False
        self._contenido = "{}"

    def serialize(self) -> str:
        return self._contenido

    def deserialize(self, datos: str) -> None:
        self._contenido = datos


class _AppMSALFalsa:
    """The seam: implements exactly the four calls `auth.py` makes, never
    reaching MSAL's real HTTP client or the network.

    `resultados_device_flow`, when given, is a QUEUE of results popped on
    successive `acquire_token_by_device_flow` calls, falling back to
    `resultado_device_flow` once exhausted -- so a test can shape "pending
    twice, then success" or "slow_down, then success" without this fake
    blocking for real. On a "slow_down" result, `flow["interval"]` is bumped
    by 5, exactly like the real msal's own `_obtain_token_by_device_flow`
    (`oauth2cli/oauth2.py`), since `auth.entrar` reads that field back
    rather than re-implementing the bump itself."""

    def __init__(
        self,
        token_cache: _CacheFalsa,
        *,
        cuentas: list[dict[str, Any]] | None = None,
        resultado_device_flow: dict[str, Any] | None = None,
        resultados_device_flow: list[dict[str, Any]] | None = None,
        resultado_silencioso: dict[str, Any] | None = None,
        campos_flujo_extra: dict[str, Any] | None = None,
    ) -> None:
        self.token_cache = token_cache
        self._cuentas = cuentas or []
        self._resultados_device_flow = (
            list(resultados_device_flow) if resultados_device_flow is not None else None
        )
        self._resultado_device_flow = resultado_device_flow or {
            "access_token": "token-de-acceso-falso"
        }
        self._resultado_silencioso = resultado_silencioso
        self._campos_flujo_extra = campos_flujo_extra or {}
        self.llamadas_device_flow = 0

    def initiate_device_flow(self, scopes: list[str]) -> dict[str, Any]:
        assert scopes == auth.ALCANCES
        flujo = {"user_code": "ABC123", "message": "go to https://microsoft.com/devicelogin and enter ABC123"}
        flujo.update(self._campos_flujo_extra)
        return flujo

    def acquire_token_by_device_flow(self, flow: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        self.llamadas_device_flow += 1
        if self._resultados_device_flow:
            resultado = self._resultados_device_flow.pop(0)
        else:
            resultado = self._resultado_device_flow
        if resultado.get("error") == "slow_down":
            flow["interval"] = flow.get("interval", 5) + 5
        if "access_token" in resultado:
            self.token_cache.has_state_changed = True
            self._cuentas = [{"username": "carlos@hotmail.com"}]
        return resultado

    def get_accounts(self) -> list[dict[str, Any]]:
        return self._cuentas

    def acquire_token_silent_with_error(
        self, scopes: list[str], account: dict[str, Any]
    ) -> dict[str, Any] | None:
        assert scopes == auth.ALCANCES
        self.token_cache.has_state_changed = True
        return self._resultado_silencioso


def _directorio_fuente(tmp_path: Path) -> str:
    ruta = tmp_path / "fuentes" / "hotmail-carlos"
    ruta.mkdir(parents=True, exist_ok=True)
    return str(ruta)


def test_entrar_imprime_la_url_y_guarda_la_cache_cifrada(tmp_path: Path, no_es_windows: None) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    mensajes: list[str] = []

    def construir_app(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(cache)

    auth.entrar(
        config,
        directorio,
        construir_app=construir_app,
        nueva_cache=_CacheFalsa,
        imprimir=mensajes.append,
    )

    assert any("devicelogin" in m for m in mensajes)
    ruta_cache = Path(directorio) / "credencial.bin"
    assert ruta_cache.is_file()
    assert cripto.modo_octal(ruta_cache) == 0o600

    # Decrypts under the real key, to the same cache content.
    descifrado = cripto.descifrar(ruta_cache.read_bytes(), config.clave_cifrado)
    assert descifrado.decode("utf-8") == "{}"


def test_entrar_imprime_la_hora_local_en_que_vence_el_codigo(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    mensajes: list[str] = []
    expira_en = 2_000_000_000.0

    def construir_app(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(cache, campos_flujo_extra={"interval": 5, "expires_at": expira_en})

    auth.entrar(
        config,
        directorio,
        construir_app=construir_app,
        nueva_cache=_CacheFalsa,
        imprimir=mensajes.append,
        dormir=lambda segundos: None,
        ahora=lambda: 1.0,
    )

    hora_esperada = datetime.fromtimestamp(expira_en).strftime("%H:%M")
    assert any(hora_esperada in m for m in mensajes)


def test_entrar_reintenta_en_authorization_pending_hasta_tener_exito(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    dormidos: list[float] = []

    def construir_app(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache,
            resultados_device_flow=[
                {"error": "authorization_pending", "error_description": "pendiente"},
                {"error": "authorization_pending", "error_description": "pendiente"},
            ],
            resultado_device_flow={"access_token": "token-final"},
            campos_flujo_extra={"interval": 5, "expires_at": 2_000_000_000.0},
        )

    app_falsa: list[_AppMSALFalsa] = []

    def construir_app_capturando(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        app = construir_app(_config, cache)
        app_falsa.append(app)
        return app

    auth.entrar(
        config,
        directorio,
        construir_app=construir_app_capturando,
        nueva_cache=_CacheFalsa,
        imprimir=lambda m: None,
        dormir=dormidos.append,
        ahora=lambda: 1.0,
    )

    assert dormidos == [5, 5]
    assert app_falsa[0].llamadas_device_flow == 3


def test_entrar_en_slow_down_respeta_el_intervalo_y_le_suma_5s(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    dormidos: list[float] = []

    def construir_app(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache,
            resultados_device_flow=[{"error": "slow_down", "error_description": "despacio"}],
            resultado_device_flow={"access_token": "token-final"},
            campos_flujo_extra={"interval": 5, "expires_at": 2_000_000_000.0},
        )

    auth.entrar(
        config,
        directorio,
        construir_app=construir_app,
        nueva_cache=_CacheFalsa,
        imprimir=lambda m: None,
        dormir=dormidos.append,
        ahora=lambda: 1.0,
    )

    # msal's own `_obtain_token_by_device_flow` bumps the interval by 5 on
    # slow_down; `entrar` reads that bumped value back, never its own +5.
    assert dormidos == [10]


def test_entrar_sobre_codigo_vencido_no_es_runtimeerror_generico(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)

    def construir_app(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache,
            resultado_device_flow={"error": "authorization_pending", "error_description": "pendiente"},
            campos_flujo_extra={"interval": 5, "expires_at": 100.0},
        )

    with pytest.raises(auth.FlujoExpiradoError) as excinfo:
        auth.entrar(
            config,
            directorio,
            construir_app=construir_app,
            nueva_cache=_CacheFalsa,
            imprimir=lambda m: None,
            dormir=lambda segundos: None,
            ahora=lambda: 1_000.0,  # past expires_at=100.0
        )

    assert "expiro" in str(excinfo.value)
    assert "otra vez" in str(excinfo.value)


def test_entrar_rechazado_no_es_runtimeerror_generico(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)

    def construir_app(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache,
            resultado_device_flow={
                "error": "authorization_declined",
                "error_description": "AADSTS70015: this request was denied",
            },
            campos_flujo_extra={"interval": 5, "expires_at": 2_000_000_000.0},
        )

    with pytest.raises(auth.FlujoRechazadoError, match="AADSTS70015"):
        auth.entrar(
            config,
            directorio,
            construir_app=construir_app,
            nueva_cache=_CacheFalsa,
            imprimir=lambda m: None,
            dormir=lambda segundos: None,
            ahora=lambda: 1.0,
        )


def test_entrar_sobre_error_real_sigue_siendo_runtimeerror(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)

    def construir_app(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache,
            resultado_device_flow={"error": "invalid_client", "error_description": "bad client id"},
            campos_flujo_extra={"interval": 5, "expires_at": 2_000_000_000.0},
        )

    with pytest.raises(RuntimeError, match="bad client id"):
        auth.entrar(
            config,
            directorio,
            construir_app=construir_app,
            nueva_cache=_CacheFalsa,
            imprimir=lambda m: None,
            dormir=lambda segundos: None,
            ahora=lambda: 1.0,
        )


def test_obtener_token_sin_cache_pide_entrar(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    with pytest.raises(auth.SinCuentaError, match="entrar"):
        auth.obtener_token(config, directorio, construir_app=lambda c, cache: _AppMSALFalsa(cache))


def test_obtener_token_usa_silencioso_y_no_pide_contrasena(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)

    # Seed a cache as if `entrar` had already run.
    def construir_app_para_entrar(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(cache)

    auth.entrar(
        config, directorio, construir_app=construir_app_para_entrar, nueva_cache=_CacheFalsa, imprimir=lambda m: None
    )

    def construir_app_silencioso(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache,
            cuentas=[{"username": "carlos@hotmail.com"}],
            resultado_silencioso={"access_token": "token-renovado"},
        )

    token = auth.obtener_token(config, directorio, construir_app=construir_app_silencioso, nueva_cache=_CacheFalsa)
    assert token == "token-renovado"


def test_obtener_token_sin_cuentas_pide_entrar(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    auth.entrar(
        config,
        directorio,
        construir_app=lambda c, cache: _AppMSALFalsa(cache),
        nueva_cache=_CacheFalsa,
        imprimir=lambda m: None,
    )

    def construir_app_sin_cuentas(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(cache, cuentas=[])

    with pytest.raises(auth.SinCuentaError, match="entrar"):
        auth.obtener_token(config, directorio, construir_app=construir_app_sin_cuentas, nueva_cache=_CacheFalsa)


def test_obtener_token_sin_resultado_silencioso_pide_entrar(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    auth.entrar(
        config,
        directorio,
        construir_app=lambda c, cache: _AppMSALFalsa(cache),
        nueva_cache=_CacheFalsa,
        imprimir=lambda m: None,
    )

    def construir_app_sin_refresh(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache, cuentas=[{"username": "carlos@hotmail.com"}], resultado_silencioso=None
        )

    with pytest.raises(auth.SinCuentaError, match="entrar"):
        auth.obtener_token(config, directorio, construir_app=construir_app_sin_refresh, nueva_cache=_CacheFalsa)


def test_obtener_token_invalid_grant_pide_entrar(tmp_path: Path) -> None:
    """The one error MSAL's own `obtain_token_by_refresh_token` discards the
    cached refresh token for -- a genuinely expired or revoked account."""
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    auth.entrar(
        config,
        directorio,
        construir_app=lambda c, cache: _AppMSALFalsa(cache),
        nueva_cache=_CacheFalsa,
        imprimir=lambda m: None,
    )

    def construir_app_invalid_grant(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache,
            cuentas=[{"username": "carlos@hotmail.com"}],
            resultado_silencioso={"error": "invalid_grant", "error_description": "AADSTS70008"},
        )

    with pytest.raises(auth.SinCuentaError, match="entrar"):
        auth.obtener_token(config, directorio, construir_app=construir_app_invalid_grant, nueva_cache=_CacheFalsa)


def test_obtener_token_error_transitorio_no_es_sincuentaerror(tmp_path: Path) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Z -- Microsoft's token endpoint
    throttling or erroring on THIS one refresh call, never
    `invalid_grant`, must not be read the same as a revoked account:
    `SinCuentaError` is what `cli.py` turns into "run entrar" and Carlos's
    own `reingreso_requerido` alert with no hour threshold at all. The
    cached refresh token is still good -- the next pass tries it again."""
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    auth.entrar(
        config,
        directorio,
        construir_app=lambda c, cache: _AppMSALFalsa(cache),
        nueva_cache=_CacheFalsa,
        imprimir=lambda m: None,
    )

    def construir_app_transitorio(_config: Config, cache: _CacheFalsa) -> _AppMSALFalsa:
        return _AppMSALFalsa(
            cache,
            cuentas=[{"username": "carlos@hotmail.com"}],
            resultado_silencioso={"error": "temporarily_unavailable", "error_description": "AADSTS90033"},
        )

    with pytest.raises(auth.RenovacionTransitoriaError):
        auth.obtener_token(config, directorio, construir_app=construir_app_transitorio, nueva_cache=_CacheFalsa)


def test_cache_cargable_con_clave_equivocada_es_falso(tmp_path: Path) -> None:
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    auth.entrar(
        config,
        directorio,
        construir_app=lambda c, cache: _AppMSALFalsa(cache),
        nueva_cache=_CacheFalsa,
        imprimir=lambda m: None,
    )

    otra_clave = bytes((b + 1) % 256 for b in config.clave_cifrado)
    config_con_otra_clave = Config(
        graph_client_id=config.graph_client_id,
        clave_cifrado=otra_clave,
        finanzas_token=config.finanzas_token,
        directorio_datos=config.directorio_datos,
        url_finanzas=config.url_finanzas,
    )
    assert auth.cache_cargable(config_con_otra_clave, directorio) is False
    assert auth.cache_cargable(config, directorio) is True


def test_cache_cargable_sin_archivo_es_verdadero(tmp_path: Path) -> None:
    # No cache yet is not itself a decrypt failure -- `estado`'s own health
    # check is "the file could be loaded", and an absent file loads as
    # empty, cleanly.
    config = _config(tmp_path)
    directorio = _directorio_fuente(tmp_path)
    assert auth.cache_cargable(config, directorio) is True


def test_authority_es_consumers_no_common() -> None:
    assert auth.AUTORIDAD == "https://login.microsoftonline.com/consumers"


def test_alcances_son_exactamente_mail_read_sin_reservado() -> None:
    # Exactly Mail.Read, and NO MSAL reserved scope -- MSAL adds
    # offline_access/openid/profile itself; listing one raises ValueError in
    # msal>=1.39 and this must never regress.
    assert auth.ALCANCES == ["Mail.Read"]
    reservados = {"offline_access", "openid", "profile"}
    assert reservados.isdisjoint(auth.ALCANCES)


def test_alcances_no_disparan_el_scope_reservado_de_msal_real() -> None:
    # Pure check against the REAL msal library (no network): this is exactly
    # what `initiate_device_flow` does internally before ever reaching Graph,
    # and it is what raised ValueError on the real host.
    import msal

    app = msal.PublicClientApplication(
        "id-de-prueba", authority="https://login.microsoftonline.com/consumers"
    )
    app._decorate_scope(auth.ALCANCES)
