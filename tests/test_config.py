from __future__ import annotations

import base64

import pytest

from duna_buzon.config import Config, ConfigError


def test_configuracion_valida_se_construye(entorno_valido: dict[str, str]) -> None:
    config = Config.desde_entorno(entorno_valido)
    assert config.graph_client_id == entorno_valido["BUZON_GRAPH_CLIENT_ID"]
    assert config.finanzas_token == entorno_valido["FINANZAS_BUZON_TOKEN"]
    assert config.url_finanzas == "http://127.0.0.1:8010"


def test_variable_faltante_se_nombra_sin_valor(entorno_valido: dict[str, str]) -> None:
    del entorno_valido["BUZON_GRAPH_CLIENT_ID"]
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_GRAPH_CLIENT_ID" in str(excinfo.value)


@pytest.mark.parametrize(
    "variable",
    ["BUZON_GRAPH_CLIENT_ID", "BUZON_CLAVE_CIFRADO", "FINANZAS_BUZON_TOKEN"],
)
def test_cada_variable_requerida_se_nombra_al_faltar(
    entorno_valido: dict[str, str], variable: str
) -> None:
    del entorno_valido[variable]
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert variable in str(excinfo.value)
    # Never the value of any OTHER variable still present, and certainly
    # never a secret value of its own (there is none left to leak).
    assert entorno_valido.get("FINANZAS_BUZON_TOKEN", "") not in str(excinfo.value) or variable == (
        "FINANZAS_BUZON_TOKEN"
    )


def test_clave_cifrado_no_base64_es_rechazada(entorno_valido: dict[str, str]) -> None:
    entorno_valido["BUZON_CLAVE_CIFRADO"] = "no es base64 valido!!"
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_CLAVE_CIFRADO" in str(excinfo.value)


def test_clave_cifrado_de_longitud_incorrecta_es_rechazada(entorno_valido: dict[str, str]) -> None:
    entorno_valido["BUZON_CLAVE_CIFRADO"] = base64.b64encode(b"\x01" * 16).decode("ascii")
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_CLAVE_CIFRADO" in str(excinfo.value)


def test_directorio_datos_usa_el_valor_predeterminado(entorno_valido: dict[str, str]) -> None:
    del entorno_valido["BUZON_DATOS"]
    config = Config.desde_entorno(entorno_valido)
    assert config.directorio_datos == "/srv/duna/data/buzon"


def test_directorio_datos_vacio_usa_el_valor_predeterminado(entorno_valido: dict[str, str]) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-X -- an explicitly empty
    BUZON_DATOS (set, but blank) must fall back to the default exactly like
    an absent one, never silently become `Path("")` (the process's own
    current working directory)."""
    entorno_valido["BUZON_DATOS"] = ""
    config = Config.desde_entorno(entorno_valido)
    assert config.directorio_datos == "/srv/duna/data/buzon"


def test_url_finanzas_usa_el_valor_predeterminado(entorno_valido: dict[str, str]) -> None:
    del entorno_valido["BUZON_FINANZAS_URL"]
    config = Config.desde_entorno(entorno_valido)
    assert config.url_finanzas == "http://127.0.0.1:8010"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com:8010",
        "https://127.0.0.1:8010",
        "http://10.0.0.5:8010",
        "ftp://127.0.0.1:8010",
    ],
)
def test_url_finanzas_no_loopback_es_rechazada(entorno_valido: dict[str, str], url: str) -> None:
    entorno_valido["BUZON_FINANZAS_URL"] = url
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_FINANZAS_URL" in str(excinfo.value)


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:8010", "http://localhost:8010", "http://[::1]:8010"],
)
def test_url_finanzas_loopback_es_aceptada(entorno_valido: dict[str, str], url: str) -> None:
    entorno_valido["BUZON_FINANZAS_URL"] = url
    config = Config.desde_entorno(entorno_valido)
    assert config.url_finanzas == url


# ---------------------------------------------------------------------------
# Cuenta Duna -- optional as a GROUP (BUZON-FUENTES-PULL-1): absent entirely
# is valid (no Cuenta sources yet), but a half-set group is refused by name.
# ---------------------------------------------------------------------------


def test_cuenta_ausente_por_completo_es_valida(entorno_valido: dict[str, str]) -> None:
    config = Config.desde_entorno(entorno_valido)
    assert config.cuenta_configurada is False
    assert config.cuenta_url is None
    assert config.cuenta_client_id is None
    assert config.cuenta_client_secret is None
    assert config.cuenta_sub is None


def test_cuenta_completa_se_construye(entorno_valido: dict[str, str]) -> None:
    entorno_valido["BUZON_CUENTA_URL"] = "https://cuenta.duna.internal"
    entorno_valido["BUZON_CUENTA_CLIENT_ID"] = "buzon"
    entorno_valido["BUZON_CUENTA_CLIENT_SECRET"] = "secreto-cuenta"
    entorno_valido["BUZON_CUENTA_SUB"] = "sub-carlos"

    config = Config.desde_entorno(entorno_valido)
    assert config.cuenta_configurada is True
    assert config.cuenta_url == "https://cuenta.duna.internal"
    assert config.cuenta_client_id == "buzon"
    assert config.cuenta_client_secret == "secreto-cuenta"
    assert config.cuenta_sub == "sub-carlos"


@pytest.mark.parametrize(
    "variable_presente",
    ["BUZON_CUENTA_URL", "BUZON_CUENTA_CLIENT_ID", "BUZON_CUENTA_CLIENT_SECRET", "BUZON_CUENTA_SUB"],
)
def test_cuenta_a_medias_se_rechaza_nombrando_la_faltante(
    entorno_valido: dict[str, str], variable_presente: str
) -> None:
    entorno_valido[variable_presente] = "algo"
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_CUENTA_" in str(excinfo.value)
    # Never reveals the one value that WAS set, only names the missing var.
    assert "algo" not in str(excinfo.value)


@pytest.mark.parametrize("url", ["ftp://cuenta.duna.internal", "not-a-url", ""])
def test_cuenta_url_con_esquema_invalido_se_rechaza(entorno_valido: dict[str, str], url: str) -> None:
    entorno_valido["BUZON_CUENTA_URL"] = url
    entorno_valido["BUZON_CUENTA_CLIENT_ID"] = "buzon"
    entorno_valido["BUZON_CUENTA_CLIENT_SECRET"] = "secreto"
    entorno_valido["BUZON_CUENTA_SUB"] = "sub-carlos"
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_CUENTA_URL" in str(excinfo.value)


def test_cuenta_url_https_es_aceptada(entorno_valido: dict[str, str]) -> None:
    entorno_valido["BUZON_CUENTA_URL"] = "https://cuenta.duna.internal"
    entorno_valido["BUZON_CUENTA_CLIENT_ID"] = "buzon"
    entorno_valido["BUZON_CUENTA_CLIENT_SECRET"] = "secreto"
    entorno_valido["BUZON_CUENTA_SUB"] = "sub-carlos"
    config = Config.desde_entorno(entorno_valido)
    assert config.cuenta_url == "https://cuenta.duna.internal"


# ---------------------------------------------------------------------------
# BUZON_ENVIAR_ORIGEN (BUZON-ORIGEN-WIRE-1) -- off unless set to EXACTLY "1"
# or "true"; everything else, including an unset variable, stays off.
# ---------------------------------------------------------------------------


def test_enviar_origen_ausente_queda_apagado(entorno_valido: dict[str, str]) -> None:
    config = Config.desde_entorno(entorno_valido)
    assert config.enviar_origen is False


@pytest.mark.parametrize("valor", ["1", "true"])
def test_enviar_origen_se_enciende_con_los_valores_exactos(
    entorno_valido: dict[str, str], valor: str
) -> None:
    entorno_valido["BUZON_ENVIAR_ORIGEN"] = valor
    config = Config.desde_entorno(entorno_valido)
    assert config.enviar_origen is True


@pytest.mark.parametrize("valor", ["0", "false", "True", "TRUE", "yes", "on", ""])
def test_enviar_origen_con_cualquier_otro_valor_queda_apagado(
    entorno_valido: dict[str, str], valor: str
) -> None:
    entorno_valido["BUZON_ENVIAR_ORIGEN"] = valor
    config = Config.desde_entorno(entorno_valido)
    assert config.enviar_origen is False


# ---------------------------------------------------------------------------
# BUZON_ENVIAR_ESTADO_CUENTA (BUZON-ESTADO-A-CUENTA-1) -- off unless set to
# EXACTLY "1" or "true"; everything else, including an unset variable,
# stays off.
# ---------------------------------------------------------------------------


def test_enviar_estado_cuenta_ausente_queda_apagado(entorno_valido: dict[str, str]) -> None:
    config = Config.desde_entorno(entorno_valido)
    assert config.enviar_estado_cuenta is False


@pytest.mark.parametrize("valor", ["1", "true"])
def test_enviar_estado_cuenta_se_enciende_con_los_valores_exactos(
    entorno_valido: dict[str, str], valor: str
) -> None:
    entorno_valido["BUZON_ENVIAR_ESTADO_CUENTA"] = valor
    config = Config.desde_entorno(entorno_valido)
    assert config.enviar_estado_cuenta is True


@pytest.mark.parametrize("valor", ["0", "false", "True", "TRUE", "yes", "on", ""])
def test_enviar_estado_cuenta_con_cualquier_otro_valor_queda_apagado(
    entorno_valido: dict[str, str], valor: str
) -> None:
    entorno_valido["BUZON_ENVIAR_ESTADO_CUENTA"] = valor
    config = Config.desde_entorno(entorno_valido)
    assert config.enviar_estado_cuenta is False


# ---------------------------------------------------------------------------
# BUZON_ALERTA_AUTH_HORAS (BUZON-ALERTA-AUTH-1) -- threshold as DATA, never a
# literal in cli.py. 24 hours when unset; any other value must be a positive
# integer, named by error without echoing what was actually given.
# ---------------------------------------------------------------------------


def test_alerta_auth_horas_usa_el_valor_predeterminado(entorno_valido: dict[str, str]) -> None:
    config = Config.desde_entorno(entorno_valido)
    assert config.alerta_auth_horas == 24


def test_alerta_auth_horas_acepta_un_entero_positivo(entorno_valido: dict[str, str]) -> None:
    entorno_valido["BUZON_ALERTA_AUTH_HORAS"] = "6"
    config = Config.desde_entorno(entorno_valido)
    assert config.alerta_auth_horas == 6


@pytest.mark.parametrize("valor", ["0", "-1", "no-es-un-numero", "1.5", ""])
def test_alerta_auth_horas_invalido_se_rechaza_nombrando_la_variable(
    entorno_valido: dict[str, str], valor: str
) -> None:
    entorno_valido["BUZON_ALERTA_AUTH_HORAS"] = valor
    if valor == "":
        # Empty is treated the same as unset -- the default applies.
        config = Config.desde_entorno(entorno_valido)
        assert config.alerta_auth_horas == 24
        return
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_ALERTA_AUTH_HORAS" in str(excinfo.value)


# ---------------------------------------------------------------------------
# BUZON_ALERTA_SILENCIO_HORAS (BUZON-ALERTA-SILENCIO-1) -- same shape as
# BUZON_ALERTA_AUTH_HORAS above, its own threshold and its own name.
# ---------------------------------------------------------------------------


def test_alerta_silencio_horas_usa_el_valor_predeterminado(entorno_valido: dict[str, str]) -> None:
    config = Config.desde_entorno(entorno_valido)
    assert config.alerta_silencio_horas == 24


def test_alerta_silencio_horas_acepta_un_entero_positivo(entorno_valido: dict[str, str]) -> None:
    entorno_valido["BUZON_ALERTA_SILENCIO_HORAS"] = "6"
    config = Config.desde_entorno(entorno_valido)
    assert config.alerta_silencio_horas == 6


@pytest.mark.parametrize("valor", ["0", "-1", "no-es-un-numero", "1.5", ""])
def test_alerta_silencio_horas_invalido_se_rechaza_nombrando_la_variable(
    entorno_valido: dict[str, str], valor: str
) -> None:
    entorno_valido["BUZON_ALERTA_SILENCIO_HORAS"] = valor
    if valor == "":
        config = Config.desde_entorno(entorno_valido)
        assert config.alerta_silencio_horas == 24
        return
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_ALERTA_SILENCIO_HORAS" in str(excinfo.value)


# ---------------------------------------------------------------------------
# BUZON_REENVIO_R2_* (BUZON-REENVIO-RECEPTOR-1) -- optional as a GROUP, same
# shape as BUZON_CUENTA_* above: absent entirely is valid (no `reenvio`
# source configured yet), but a half-set group is refused by name.
# ---------------------------------------------------------------------------


def test_reenvio_r2_ausente_por_completo_es_valido(entorno_valido: dict[str, str]) -> None:
    config = Config.desde_entorno(entorno_valido)
    assert config.reenvio_r2_configurado is False
    assert config.reenvio_r2_endpoint is None
    assert config.reenvio_r2_bucket is None
    assert config.reenvio_r2_access_key_id is None
    assert config.reenvio_r2_secret_access_key is None


def test_reenvio_r2_completo_se_construye(entorno_valido: dict[str, str]) -> None:
    entorno_valido["BUZON_REENVIO_R2_ENDPOINT"] = "https://abc123.r2.cloudflarestorage.com"
    entorno_valido["BUZON_REENVIO_R2_BUCKET"] = "duna-entrada"
    entorno_valido["BUZON_REENVIO_R2_ACCESS_KEY_ID"] = "clave-de-acceso"
    entorno_valido["BUZON_REENVIO_R2_SECRET_ACCESS_KEY"] = "secreto-r2"

    config = Config.desde_entorno(entorno_valido)
    assert config.reenvio_r2_configurado is True
    assert config.reenvio_r2_endpoint == "https://abc123.r2.cloudflarestorage.com"
    assert config.reenvio_r2_bucket == "duna-entrada"
    assert config.reenvio_r2_access_key_id == "clave-de-acceso"
    assert config.reenvio_r2_secret_access_key == "secreto-r2"


@pytest.mark.parametrize(
    "variable_presente",
    [
        "BUZON_REENVIO_R2_ENDPOINT",
        "BUZON_REENVIO_R2_BUCKET",
        "BUZON_REENVIO_R2_ACCESS_KEY_ID",
        "BUZON_REENVIO_R2_SECRET_ACCESS_KEY",
    ],
)
def test_reenvio_r2_a_medias_se_rechaza_nombrando_la_faltante(
    entorno_valido: dict[str, str], variable_presente: str
) -> None:
    entorno_valido[variable_presente] = "algo"
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_REENVIO_R2_" in str(excinfo.value)
    # Never reveals the one value that WAS set, only names the missing var.
    assert "algo" not in str(excinfo.value)


@pytest.mark.parametrize("url", ["ftp://abc123.r2.cloudflarestorage.com", "not-a-url", ""])
def test_reenvio_r2_endpoint_con_esquema_invalido_se_rechaza(
    entorno_valido: dict[str, str], url: str
) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AT -- same scheme/hostname
    check `BUZON_CUENTA_URL` already gets, applied to the one URL-shaped
    `reenvio` setting that had none: a malformed endpoint now fails at
    config load, by name, instead of only once a pass reaches `r2.py`'s
    first real HTTP call."""
    entorno_valido["BUZON_REENVIO_R2_ENDPOINT"] = url
    entorno_valido["BUZON_REENVIO_R2_BUCKET"] = "duna-entrada"
    entorno_valido["BUZON_REENVIO_R2_ACCESS_KEY_ID"] = "clave-de-acceso"
    entorno_valido["BUZON_REENVIO_R2_SECRET_ACCESS_KEY"] = "secreto-r2"
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_REENVIO_R2_ENDPOINT" in str(excinfo.value)


def test_reenvio_r2_endpoint_https_es_aceptado(entorno_valido: dict[str, str]) -> None:
    entorno_valido["BUZON_REENVIO_R2_ENDPOINT"] = "https://abc123.r2.cloudflarestorage.com"
    entorno_valido["BUZON_REENVIO_R2_BUCKET"] = "duna-entrada"
    entorno_valido["BUZON_REENVIO_R2_ACCESS_KEY_ID"] = "clave-de-acceso"
    entorno_valido["BUZON_REENVIO_R2_SECRET_ACCESS_KEY"] = "secreto-r2"
    config = Config.desde_entorno(entorno_valido)
    assert config.reenvio_r2_endpoint == "https://abc123.r2.cloudflarestorage.com"


# ---------------------------------------------------------------------------
# BUZON_VARIAS_PERSONAS (BUZON-VARIAS-PERSONAS-1) -- off unless set to
# exactly "1"/"true", and refused at config load when Cuenta Duna is not
# configured at all (there would be no one to list sources for).
# ---------------------------------------------------------------------------


def test_varias_personas_ausente_queda_apagado(entorno_valido: dict[str, str]) -> None:
    config = Config.desde_entorno(entorno_valido)
    assert config.varias_personas is False


def _con_cuenta(entorno: dict[str, str]) -> dict[str, str]:
    entorno = dict(entorno)
    entorno["BUZON_CUENTA_URL"] = "https://cuenta.duna.internal"
    entorno["BUZON_CUENTA_CLIENT_ID"] = "buzon"
    entorno["BUZON_CUENTA_CLIENT_SECRET"] = "secreto-cuenta"
    entorno["BUZON_CUENTA_SUB"] = "sub-carlos"
    return entorno


@pytest.mark.parametrize("valor", ["1", "true"])
def test_varias_personas_se_enciende_con_los_valores_exactos_si_cuenta_esta_configurada(
    entorno_valido: dict[str, str], valor: str
) -> None:
    entorno = _con_cuenta(entorno_valido)
    entorno["BUZON_VARIAS_PERSONAS"] = valor
    config = Config.desde_entorno(entorno)
    assert config.varias_personas is True


@pytest.mark.parametrize("valor", ["0", "false", "True", "TRUE", "yes", "on", ""])
def test_varias_personas_con_cualquier_otro_valor_queda_apagado(
    entorno_valido: dict[str, str], valor: str
) -> None:
    entorno = _con_cuenta(entorno_valido)
    entorno["BUZON_VARIAS_PERSONAS"] = valor
    config = Config.desde_entorno(entorno)
    assert config.varias_personas is False


def test_varias_personas_sin_cuenta_configurada_se_rechaza(entorno_valido: dict[str, str]) -> None:
    """Off by default means nothing changes on deploy; turning it on with
    no Cuenta Duna configured at all would mean "serve everyone" with no
    one to even list -- refused at config load, in one clear line, never a
    later crash deep inside a pass."""
    entorno_valido["BUZON_VARIAS_PERSONAS"] = "1"
    with pytest.raises(ConfigError) as excinfo:
        Config.desde_entorno(entorno_valido)
    assert "BUZON_VARIAS_PERSONAS" in str(excinfo.value)
    assert "BUZON_CUENTA_URL" in str(excinfo.value)
