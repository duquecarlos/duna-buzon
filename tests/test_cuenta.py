from __future__ import annotations

import datetime

import httpx
import pytest

from duna_buzon import temporizadores
from duna_buzon.cuenta import (
    AUDIENCIA_FINANZAS_BUZON,
    ESTADO_REMITENTE_CONFIRMADO,
    ESTADO_REMITENTE_POR_CONFIRMAR,
    CuentaClient,
    CuentaPullError,
    FuenteCuenta,
    FuenteEstadoWire,
    PaginaPersonas,
    enmascarar_direccion,
)


def _cliente_con(handler, **kwargs) -> CuentaClient:
    transporte = httpx.MockTransport(handler)
    return CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id=kwargs.get("client_id", "buzon"),
        client_secret=kwargs.get("client_secret", "secreto"),
        sub=kwargs.get("sub", "sub-carlos"),
        transport=transporte,
    )


def test_pull_exitoso_devuelve_las_fuentes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/servicio/fuentes/sub-carlos"
        return httpx.Response(
            200,
            json={
                "fuentes": [
                    {
                        "id": "abc123",
                        "proveedor": "google",
                        "direccion": "carlos@gmail.com",
                        "access_token": "token-fresco",
                        "expira_en_segundos": 3600,
                    },
                    {
                        "id": "def456",
                        "proveedor": "microsoft",
                        "direccion": "carlos@outlook.com",
                        "access_token": "otro-token",
                        "expira_en_segundos": 1800,
                    },
                ]
            },
        )

    cliente = _cliente_con(handler)
    fuentes = cliente.listar_fuentes()
    cliente.cerrar()

    assert fuentes == [
        FuenteCuenta(
            id="abc123",
            proveedor="google",
            direccion="carlos@gmail.com",
            access_token="token-fresco",
            expira_en_segundos=3600,
        ),
        FuenteCuenta(
            id="def456",
            proveedor="microsoft",
            direccion="carlos@outlook.com",
            access_token="otro-token",
            expira_en_segundos=1800,
        ),
    ]


def test_pull_fuente_zoho_trae_servidor_cuentas_y_dominio_api() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "fuentes": [
                    {
                        "id": "zoho1",
                        "proveedor": "zoho",
                        "direccion": "persona@zoho.eu",
                        "access_token": "token-zoho",
                        "expira_en_segundos": 3600,
                        "servidor_cuentas": "https://accounts.zoho.eu",
                        "dominio_api": "https://www.zohoapis.eu",
                    }
                ]
            },
        )

    cliente = _cliente_con(handler)
    fuentes = cliente.listar_fuentes()
    cliente.cerrar()

    assert fuentes == [
        FuenteCuenta(
            id="zoho1",
            proveedor="zoho",
            direccion="persona@zoho.eu",
            access_token="token-zoho",
            expira_en_segundos=3600,
            servidor_cuentas="https://accounts.zoho.eu",
            dominio_api="https://www.zohoapis.eu",
        )
    ]


def test_pull_fuente_google_sin_servidor_cuentas_queda_nulo() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "fuentes": [
                    {
                        "id": "abc123",
                        "proveedor": "google",
                        "direccion": "carlos@gmail.com",
                        "access_token": "token-fresco",
                        "expira_en_segundos": 3600,
                    }
                ]
            },
        )

    cliente = _cliente_con(handler)
    fuentes = cliente.listar_fuentes()
    cliente.cerrar()

    assert fuentes[0].servidor_cuentas is None
    assert fuentes[0].dominio_api is None


def test_pull_lista_vacia_no_es_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"fuentes": []})

    cliente = _cliente_con(handler)
    assert cliente.listar_fuentes() == []
    cliente.cerrar()


def test_usa_basic_auth_con_el_client_id_y_secret() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, json={"fuentes": []})

    cliente = _cliente_con(handler, client_id="buzon", client_secret="secreto-xyz")
    cliente.listar_fuentes()
    cliente.cerrar()

    assert len(capturadas) == 1
    assert "Authorization" in capturadas[0].headers
    assert capturadas[0].headers["Authorization"].startswith("Basic ")


def test_404_lanza_cuenta_pull_error_con_el_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "cuenta_no_encontrada"})

    cliente = _cliente_con(handler)
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.listar_fuentes()
    cliente.cerrar()
    assert excinfo.value.http_status == 404
    assert excinfo.value.motivo == "cuenta fuentes http=404"


def test_error_de_transporte_lanza_cuenta_pull_error_con_la_clase() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.listar_fuentes()
    cliente.cerrar()
    assert excinfo.value.clase_excepcion == "ConnectError"
    assert excinfo.value.motivo == "cuenta fuentes error=ConnectError"


def test_500_lanza_cuenta_pull_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    cliente = _cliente_con(handler)
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.listar_fuentes()
    cliente.cerrar()
    assert excinfo.value.motivo == "cuenta fuentes http=500"


def test_el_cliente_usa_el_timeout_explicito_compartido() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"fuentes": []}))
    try:
        assert cliente._cliente.timeout == temporizadores.TIMEOUT_HTTPX
    finally:
        cliente.cerrar()


# ---------------------------------------------------------------------------
# `enviar_estado` (BUZON-ESTADO-A-CUENTA-1)
# ---------------------------------------------------------------------------


def test_enmascarar_direccion_sigue_el_ejemplo_del_contrato() -> None:
    assert enmascarar_direccion("carlos@hotmail.com") == "c***@hotmail.com"


def test_enmascarar_direccion_sin_arroba_no_lanza() -> None:
    assert enmascarar_direccion("no-es-un-correo") == "***"


def _fuente_wire(**overrides: object) -> FuenteEstadoWire:
    base: dict[str, object] = dict(
        fuente_id="hotmail-carlos",
        proveedor="microsoft",
        direccion="carlos@hotmail.com",
        etiqueta="Hotmail",
        origen="buzon",
        ultimo_paso_en="2026-11-26T10:00:00Z",
        vistos=12,
        reenviados=3,
        alerta=None,
        fuente_conectada_id=None,
    )
    base.update(overrides)
    return FuenteEstadoWire(**base)  # type: ignore[arg-type]


def test_enviar_estado_pega_al_route_y_sub_del_contrato() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(204)

    cliente = _cliente_con(handler, sub="sub-carlos")
    cliente.enviar_estado(
        [_fuente_wire()], enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC)
    )
    cliente.cerrar()

    assert len(capturadas) == 1
    assert capturadas[0].method == "POST"
    assert capturadas[0].url.path == "/servicio/buzon/estado/sub-carlos"
    assert capturadas[0].headers["Authorization"].startswith("Basic ")


def test_enviar_estado_el_cuerpo_tiene_exactamente_los_campos_del_contrato() -> None:
    cuerpos: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        cuerpos.append(json.loads(request.content))
        return httpx.Response(204)

    cliente = _cliente_con(handler)
    cliente.enviar_estado(
        [
            _fuente_wire(
                fuente_id="cuenta-abc123",
                proveedor="google",
                direccion="carlos@gmail.com",
                etiqueta=None,
                origen="cuenta",
                vistos=5,
                reenviados=1,
                alerta="reingreso_requerido",
                fuente_conectada_id="3fa85f64-5717-4562-b3fc-2c963f66afa6",
            )
        ],
        enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC),
    )
    cliente.cerrar()

    assert len(cuerpos) == 1
    cuerpo = cuerpos[0]
    assert set(cuerpo.keys()) == {"fuentes", "enviado_en"}
    assert cuerpo["enviado_en"] == "2026-11-26T10:05:00Z"
    assert len(cuerpo["fuentes"]) == 1
    fila = cuerpo["fuentes"][0]
    assert set(fila.keys()) == {
        "fuente_id",
        "proveedor",
        "direccion_enmascarada",
        "etiqueta",
        "origen",
        "ultimo_paso_en",
        "vistos",
        "reenviados",
        "alerta",
        "fuente_conectada_id",
    }
    assert fila == {
        "fuente_id": "cuenta-abc123",
        "proveedor": "google",
        "direccion_enmascarada": "c***@gmail.com",
        "etiqueta": None,
        "origen": "cuenta",
        "ultimo_paso_en": "2026-11-26T10:00:00Z",
        "vistos": 5,
        "reenviados": 1,
        "alerta": "reingreso_requerido",
        "fuente_conectada_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    }


# ---------------------------------------------------------------------------
# `fuente_conectada_id` (CUENTA-BUZON-FUENTE-ID-ECO-2)
# ---------------------------------------------------------------------------


def test_enviar_estado_fuente_local_manda_fuente_conectada_id_nulo() -> None:
    cuerpos: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        cuerpos.append(json.loads(request.content))
        return httpx.Response(204)

    cliente = _cliente_con(handler)
    cliente.enviar_estado(
        [_fuente_wire(origen="buzon", fuente_conectada_id=None)],
        enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC),
    )
    cliente.cerrar()

    assert cuerpos[0]["fuentes"][0]["fuente_conectada_id"] is None


def test_enviar_estado_id_malformado_se_manda_como_nulo_sin_lanzar() -> None:
    cuerpos: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        cuerpos.append(json.loads(request.content))
        return httpx.Response(204)

    cliente = _cliente_con(handler)
    cliente.enviar_estado(
        [_fuente_wire(origen="cuenta", fuente_conectada_id="no-es-un-uuid")],
        enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC),
    )
    cliente.cerrar()

    assert cuerpos[0]["fuentes"][0]["fuente_conectada_id"] is None


def test_enviar_estado_id_malformado_imprime_una_linea_de_conteo_sin_el_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cliente = _cliente_con(lambda request: httpx.Response(204))
    cliente.enviar_estado(
        [_fuente_wire(origen="cuenta", fuente_conectada_id="no-es-un-uuid-secreto")],
        enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC),
    )
    cliente.cerrar()

    salida = capsys.readouterr()
    assert "cuenta: fuente_conectada_id invalido omitidos=1" in salida.err
    assert "no-es-un-uuid-secreto" not in salida.err


def test_enviar_estado_id_valido_no_imprime_nada(capsys: pytest.CaptureFixture[str]) -> None:
    cliente = _cliente_con(lambda request: httpx.Response(204))
    cliente.enviar_estado(
        [_fuente_wire(origen="cuenta", fuente_conectada_id="3fa85f64-5717-4562-b3fc-2c963f66afa6")],
        enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC),
    )
    cliente.cerrar()

    salida = capsys.readouterr()
    assert salida.err == ""


def test_enviar_estado_nunca_manda_la_direccion_sin_enmascarar() -> None:
    cuerpos_crudos: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        cuerpos_crudos.append(request.content)
        return httpx.Response(204)

    cliente = _cliente_con(handler)
    cliente.enviar_estado(
        [_fuente_wire(direccion="carlos@hotmail.com")],
        enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC),
    )
    cliente.cerrar()

    assert b"carlos@hotmail.com" not in cuerpos_crudos[0]
    assert b"c***@hotmail.com" in cuerpos_crudos[0]


def test_enviar_estado_204_no_lanza() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(204))
    cliente.enviar_estado(
        [], enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC)
    )
    cliente.cerrar()


def test_enviar_estado_404_lanza_cuenta_pull_error_con_paso_estado() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(404, json={"detail": "cuenta_no_encontrada"}))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.enviar_estado(
            [], enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC)
        )
    cliente.cerrar()
    assert excinfo.value.motivo == "cuenta estado http=404"


# ---------------------------------------------------------------------------
# A "reenvio" row (BUZON-REENVIO-RECEPTOR-1) -- no `access_token`, no
# `expira_en_segundos`: `contracts/reenvio-entrada-v1.md`'s own "no refresh
# token, no scopes", "buzon needs nothing else (no token to refresh)".
# ---------------------------------------------------------------------------


def test_pull_fuente_reenvio_sin_token_ni_expiracion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "fuentes": [
                    {
                        "id": "reenvio1",
                        "proveedor": "reenvio",
                        "direccion": "abc123@entrada.duna.solutions",
                    }
                ]
            },
        )

    cliente = _cliente_con(handler)
    fuentes = cliente.listar_fuentes()
    cliente.cerrar()

    assert fuentes == [
        FuenteCuenta(
            id="reenvio1",
            proveedor="reenvio",
            direccion="abc123@entrada.duna.solutions",
            access_token="",
            expira_en_segundos=0,
        )
    ]


# ---------------------------------------------------------------------------
# `enviar_confirmacion_reenvio` (BUZON-REENVIO-RECEPTOR-1)
# ---------------------------------------------------------------------------


def test_enviar_confirmacion_reenvio_pega_a_la_ruta_del_contrato() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(204)

    cliente = _cliente_con(handler, sub="sub-carlos")
    cliente.enviar_confirmacion_reenvio(codigo="12345678901234", desde="abc123")
    cliente.cerrar()

    assert len(capturadas) == 1
    assert capturadas[0].method == "POST"
    assert capturadas[0].url.path == "/servicio/fuentes/sub-carlos/reenvio/confirmacion"
    assert capturadas[0].headers["Authorization"].startswith("Basic ")


def test_enviar_confirmacion_reenvio_el_cuerpo_tiene_codigo_y_desde() -> None:
    import json as json_module

    cuerpos: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        cuerpos.append(json_module.loads(request.content))
        return httpx.Response(204)

    cliente = _cliente_con(handler)
    cliente.enviar_confirmacion_reenvio(codigo="12345678901234", desde="abc123")
    cliente.cerrar()

    assert cuerpos == [{"codigo": "12345678901234", "desde": "abc123"}]


def test_enviar_confirmacion_reenvio_404_lanza_cuenta_pull_error_con_paso_confirmacion() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(404))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.enviar_confirmacion_reenvio(codigo="1", desde="abc123")
    cliente.cerrar()
    assert excinfo.value.motivo == "cuenta confirmacion http=404"


def test_enviar_confirmacion_reenvio_error_de_transporte_lanza_cuenta_pull_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.enviar_confirmacion_reenvio(codigo="1", desde="abc123")
    cliente.cerrar()
    assert excinfo.value.clase_excepcion == "ConnectError"


def test_enviar_estado_error_de_transporte_lanza_cuenta_pull_error_con_paso_estado() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.enviar_estado(
            [], enviado_en=datetime.datetime(2026, 11, 26, 10, 5, tzinfo=datetime.UTC)
        )
    cliente.cerrar()
    assert excinfo.value.motivo == "cuenta estado error=ConnectError"


# ---------------------------------------------------------------------------
# `consultar_remitente_reenvio` (BUZON-REENVIO-REMITENTE-1)
# ---------------------------------------------------------------------------


def test_consultar_remitente_reenvio_pega_a_la_ruta_del_contrato_con_el_cuerpo() -> None:
    import json as json_module

    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, json={"estado": "confirmado"})

    cliente = _cliente_con(handler, sub="sub-carlos")
    estado = cliente.consultar_remitente_reenvio(remitente="carlos@gmail.com")
    cliente.cerrar()

    assert estado == ESTADO_REMITENTE_CONFIRMADO
    assert len(capturadas) == 1
    assert capturadas[0].method == "POST"
    assert capturadas[0].url.path == "/servicio/fuentes/sub-carlos/reenvio/remitente"
    assert capturadas[0].headers["Authorization"].startswith("Basic ")
    assert json_module.loads(capturadas[0].content) == {"remitente": "carlos@gmail.com"}


def test_consultar_remitente_reenvio_devuelve_por_confirmar() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"estado": "por_confirmar"}))
    estado = cliente.consultar_remitente_reenvio(remitente="otra-cuenta@gmail.com")
    cliente.cerrar()
    assert estado == ESTADO_REMITENTE_POR_CONFIRMAR


def test_consultar_remitente_reenvio_404_lanza_cuenta_pull_error_con_paso_remitente() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(404, json={"detail": "cuenta_no_encontrada"}))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.consultar_remitente_reenvio(remitente="carlos@gmail.com")
    cliente.cerrar()
    assert excinfo.value.paso == "remitente"
    assert excinfo.value.motivo == "cuenta remitente http=404"


def test_consultar_remitente_reenvio_error_de_transporte_lanza_cuenta_pull_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.consultar_remitente_reenvio(remitente="carlos@gmail.com")
    cliente.cerrar()
    assert excinfo.value.paso == "remitente"
    assert excinfo.value.clase_excepcion == "ConnectError"


def test_consultar_remitente_reenvio_estado_desconocido_lanza_cuenta_pull_error() -> None:
    """A 200 with no recognised `estado` is treated the same as a malformed
    answer -- `reenvio.py` must never read anything but the two states the
    contract names as a free pass to post."""
    cliente = _cliente_con(lambda request: httpx.Response(200, json={"estado": "algo_mas"}))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.consultar_remitente_reenvio(remitente="carlos@gmail.com")
    cliente.cerrar()
    assert excinfo.value.paso == "remitente"


def test_pull_de_fuentes_sigue_usando_el_paso_fuentes_por_defecto() -> None:
    """Backward compatibility: `listar_fuentes`'s own errors never changed
    shape when `enviar_estado` was added."""
    cliente = _cliente_con(lambda request: httpx.Response(500, text="boom"))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.listar_fuentes()
    cliente.cerrar()
    assert excinfo.value.paso == "fuentes"
    assert excinfo.value.motivo == "cuenta fuentes http=500"


# ---------------------------------------------------------------------------
# BUZON-VARIAS-PERSONAS-1 -- `listar_fuentes`/`enviar_estado`/
# `enviar_confirmacion_reenvio`/`consultar_remitente_reenvio` all accept a
# call-time `sub` override, for the shared client built with `sub=None`.
# ---------------------------------------------------------------------------


def test_cliente_sin_sub_requiere_el_override_en_cada_llamada() -> None:
    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"fuentes": []})),
    )
    try:
        with pytest.raises(AssertionError):
            cliente.listar_fuentes()
    finally:
        cliente.cerrar()


def test_cliente_sin_sub_con_override_llega_a_la_ruta_de_esa_persona() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, json={"fuentes": []})

    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(handler),
    )
    cliente.listar_fuentes(sub="sub-otra-persona")
    cliente.cerrar()

    assert capturadas[0].url.path == "/servicio/fuentes/sub-otra-persona"


def test_cliente_con_sub_el_override_gana_sobre_el_de_construccion() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, json={"fuentes": []})

    cliente = _cliente_con(handler, sub="sub-propietario")
    cliente.listar_fuentes(sub="sub-otra-persona")
    cliente.cerrar()

    assert capturadas[0].url.path == "/servicio/fuentes/sub-otra-persona"


# ---------------------------------------------------------------------------
# `listar_personas` (BUZON-VARIAS-PERSONAS-1) -- `GET /servicio/fuentes`,
# no `{sub}`, paginated.
# ---------------------------------------------------------------------------


def test_listar_personas_pega_a_la_ruta_sin_sub() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, json={"personas": [{"sub": "a"}, {"sub": "b"}], "siguiente": None})

    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(handler),
    )
    pagina = cliente.listar_personas()
    cliente.cerrar()

    assert capturadas[0].method == "GET"
    assert capturadas[0].url.path == "/servicio/fuentes"
    assert pagina == PaginaPersonas(personas=("a", "b"), siguiente=None)


def test_listar_personas_manda_desde_como_query_param() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, json={"personas": [], "siguiente": None})

    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(handler),
    )
    cliente.listar_personas(desde="cursor-abc")
    cliente.cerrar()

    assert capturadas[0].url.params["desde"] == "cursor-abc"


def test_listar_personas_trae_siguiente_cuando_hay_mas_paginas() -> None:
    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, json={"personas": [{"sub": "a"}], "siguiente": "cursor-2"}
            )
        ),
    )
    pagina = cliente.listar_personas()
    cliente.cerrar()
    assert pagina.siguiente == "cursor-2"


def test_listar_personas_404_cliente_no_es_buzon_lanza_cuenta_pull_error() -> None:
    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="otro-cliente",
        client_secret="secreto",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(404, json={"detail": "cuenta_no_encontrada"})
        ),
    )
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.listar_personas()
    cliente.cerrar()
    assert excinfo.value.paso == "personas"
    assert excinfo.value.http_status == 404


def test_listar_personas_error_de_transporte_lanza_cuenta_pull_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.listar_personas()
    cliente.cerrar()
    assert excinfo.value.paso == "personas"
    assert excinfo.value.clase_excepcion == "ConnectError"


# ---------------------------------------------------------------------------
# `crear_asercion` (BUZON-VARIAS-PERSONAS-1) -- `POST /servicio/aserciones`.
# ---------------------------------------------------------------------------


def test_crear_asercion_pega_a_la_ruta_con_el_sub_y_la_audiencia() -> None:
    import json as json_module

    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(
            200, json={"asercion": "jwt-de-prueba", "expira_en": "2026-12-04T10:01:00Z"}
        )

    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(handler),
    )
    asercion = cliente.crear_asercion(sub="sub-otra-persona")
    cliente.cerrar()

    assert asercion == "jwt-de-prueba"
    assert capturadas[0].method == "POST"
    assert capturadas[0].url.path == "/servicio/aserciones"
    assert json_module.loads(capturadas[0].content) == {
        "sub": "sub-otra-persona",
        "audiencia": AUDIENCIA_FINANZAS_BUZON,
    }


@pytest.mark.parametrize("codigo", [403, 404, 422, 500])
def test_crear_asercion_error_lanza_cuenta_pull_error_con_el_status(codigo: int) -> None:
    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(lambda request: httpx.Response(codigo, json={"detail": "x"})),
    )
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.crear_asercion(sub="sub-otra-persona")
    cliente.cerrar()
    assert excinfo.value.paso == "aserciones"
    assert excinfo.value.http_status == codigo


def test_crear_asercion_error_de_transporte_lanza_cuenta_pull_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.crear_asercion(sub="sub-otra-persona")
    cliente.cerrar()
    assert excinfo.value.paso == "aserciones"
    assert excinfo.value.clase_excepcion == "ConnectError"


# ---------------------------------------------------------------------------
# BUZON-PERSONAS-RESPUESTA-RARA-1 -- a 200 whose body does not have the
# contract's shape is a FAILED call, never a `.get(...)` default that reads
# as an empty, complete answer. Every case below is a 200.
# ---------------------------------------------------------------------------


def _cliente_sin_sub(handler) -> CuentaClient:
    return CuentaClient(
        url_base="https://cuenta.duna.internal",
        client_id="buzon",
        client_secret="secreto",
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.parametrize(
    "cuerpo_crudo",
    [
        b"esto no es json",
        b"[]",
        b"{}",
        b"null",
        b'{"fuentes": null}',
        b'{"fuentes": "no-es-una-lista"}',
        b'{"fuentes": [1, 2]}',
        b'{"fuentes": [{"proveedor": "google", "direccion": "a@gmail.com", "access_token": "t", "expira_en_segundos": 1}]}',
    ],
)
def test_listar_fuentes_forma_invalida_lanza_cuenta_pull_error(cuerpo_crudo: bytes) -> None:
    """Not JSON, a JSON list, the key missing, the key null, the key not a
    list, a list of non-objects, and a row without its `id` -- all FAIL the
    whole call, never a partial or empty `fuentes` list."""
    cliente = _cliente_sin_sub(lambda request: httpx.Response(200, content=cuerpo_crudo))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.listar_fuentes(sub="sub-x")
    cliente.cerrar()
    assert excinfo.value.paso == "fuentes"
    assert excinfo.value.http_status is None


def test_listar_fuentes_lista_vacia_con_la_clave_sigue_siendo_valida() -> None:
    cliente = _cliente_sin_sub(lambda request: httpx.Response(200, json={"fuentes": []}))
    assert cliente.listar_fuentes(sub="sub-x") == []
    cliente.cerrar()


@pytest.mark.parametrize(
    "cuerpo_crudo",
    [
        b"esto no es json",
        b"[]",
        b"{}",
        b"null",
        b'{"personas": null}',
        b'{"personas": "no-es-una-lista"}',
        b'{"personas": [1, 2]}',
        b'{"personas": [{}]}',
        b'{"personas": [{"sub": ""}]}',
        b'{"personas": [{"sub": null}]}',
        b'{"personas": [{"sub": "a"}], "siguiente": ""}',
        b'{"personas": [{"sub": "a"}], "siguiente": 123}',
    ],
)
def test_listar_personas_forma_invalida_lanza_cuenta_pull_error(cuerpo_crudo: bytes) -> None:
    """Not JSON, a JSON list, the key missing, the key null, a row without
    `sub`, an empty `sub`, and a malformed `siguiente` -- all FAIL the call,
    never a partial or empty `personas` page."""
    cliente = _cliente_sin_sub(lambda request: httpx.Response(200, content=cuerpo_crudo))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.listar_personas()
    cliente.cerrar()
    assert excinfo.value.paso == "personas"
    assert excinfo.value.http_status is None


def test_listar_personas_lista_vacia_con_la_clave_sigue_siendo_valida() -> None:
    cliente = _cliente_sin_sub(lambda request: httpx.Response(200, json={"personas": [], "siguiente": None}))
    assert cliente.listar_personas() == PaginaPersonas(personas=(), siguiente=None)
    cliente.cerrar()


def test_listar_personas_siguiente_ausente_sigue_siendo_valido() -> None:
    cliente = _cliente_sin_sub(lambda request: httpx.Response(200, json={"personas": []}))
    assert cliente.listar_personas() == PaginaPersonas(personas=(), siguiente=None)
    cliente.cerrar()


@pytest.mark.parametrize(
    "cuerpo_crudo",
    [
        b"esto no es json",
        b"[]",
        b"{}",
        b"null",
        b'{"asercion": null}',
        b'{"asercion": ""}',
        b'{"asercion": 123}',
    ],
)
def test_crear_asercion_forma_invalida_lanza_cuenta_pull_error(cuerpo_crudo: bytes) -> None:
    """Not JSON, a JSON list, the key missing, the key null, and an empty
    `asercion` all FAIL the call."""
    cliente = _cliente_sin_sub(lambda request: httpx.Response(200, content=cuerpo_crudo))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.crear_asercion(sub="sub-x")
    cliente.cerrar()
    assert excinfo.value.paso == "aserciones"
    assert excinfo.value.http_status is None


@pytest.mark.parametrize(
    "cuerpo_crudo",
    [
        b"esto no es json",
        b"[]",
        b"{}",
        b"null",
        b'{"estado": null}',
    ],
)
def test_consultar_remitente_reenvio_forma_invalida_falla_cerrado(cuerpo_crudo: bytes) -> None:
    """`consultar_remitente_reenvio` must keep failing CLOSED -- a
    malformed body never reaches `reenvio.py` as a free pass to post."""
    cliente = _cliente_sin_sub(lambda request: httpx.Response(200, content=cuerpo_crudo))
    with pytest.raises(CuentaPullError) as excinfo:
        cliente.consultar_remitente_reenvio(remitente="carlos@gmail.com", sub="sub-x")
    cliente.cerrar()
    assert excinfo.value.paso == "remitente"
