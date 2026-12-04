from __future__ import annotations

import datetime
import json

import httpx
import pytest

from duna_buzon import temporizadores
from duna_buzon.config import Config
from duna_buzon.finanzas import FinanzasClient, MetaEntrada

from .conftest import CLAVE_VALIDA_BASE64


def _config(tmp_path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "el-token-secreto",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )


def _meta() -> MetaEntrada:
    return MetaEntrada(
        fuente="correo",
        id_externo="ext-1",
        remitente="banco@ejemplo.com",
        asunto="Alerta",
        recibido_en=datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
        cuerpo_texto="cuerpo",
    )


def _cliente_con(handler, tmp_path, *, dormir=lambda segundos: None) -> FinanzasClient:
    # `dormir` defaults to a no-op so an ordinary test never actually sleeps
    # through the in-pass retry backoff (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-
    # 04-R) -- a test that cares how long it waited passes its own list.append.
    return FinanzasClient(_config(tmp_path), transport=httpx.MockTransport(handler), dormir=dormir)


def test_meta_json_solo_lleva_las_seis_claves_del_contrato() -> None:
    datos = json.loads(_meta().como_json())
    assert set(datos) == {"fuente", "id_externo", "remitente", "asunto", "recibido_en", "cuerpo_texto"}


# ---------------------------------------------------------------------------
# `origen` (BUZON-ORIGEN-WIRE-1) -- optional seventh key, omitted entirely
# (never sent as JSON `null`) unless a caller passes a value.
# ---------------------------------------------------------------------------


def test_meta_sin_origen_omite_la_clave_por_completo() -> None:
    datos = json.loads(_meta().como_json())
    assert "origen" not in datos


def test_meta_con_origen_agrega_la_septima_clave() -> None:
    meta = MetaEntrada(
        fuente="correo",
        id_externo="ext-1",
        remitente="banco@ejemplo.com",
        asunto="Alerta",
        recibido_en=datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC),
        cuerpo_texto="cuerpo",
        origen="imap:legal-duna",
    )
    datos = json.loads(meta.como_json())
    assert set(datos) == {
        "fuente",
        "id_externo",
        "remitente",
        "asunto",
        "recibido_en",
        "cuerpo_texto",
        "origen",
    }
    assert datos["origen"] == "imap:legal-duna"


def test_autorizacion_bearer_y_meta_se_envian(tmp_path) -> None:
    capturada: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        capturada["auth"] = request.headers.get("authorization")
        capturada["content_type"] = request.headers.get("content-type", "")
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()

    assert capturada["auth"] == "Bearer el-token-secreto"
    assert "multipart/form-data" in capturada["content_type"]
    assert resultado.estado == "forwarded"
    assert resultado.id_entrada == "e1"


def test_201_es_forwarded(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "forwarded"
    assert resultado.codigo_http == 201


def test_200_es_duplicated(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "e1", "duplicada": True, "adjuntos_omitidos": 0})

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "duplicated"


def test_401_es_unauthorized(tmp_path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "unauthorized"})

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "unauthorized"


@pytest.mark.parametrize("codigo", [413, 422])
def test_413_422_son_rejected(tmp_path, codigo: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(codigo, json={"detail": "nope"})

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "rejected"
    assert resultado.codigo_http == codigo


@pytest.mark.parametrize("codigo", [503, 500, 502])
def test_5xx_es_retry(tmp_path, codigo: int) -> None:
    """Exhausting the in-pass retry budget still ends in `estado="retry"`
    (the next timer run is what actually retries), but only AFTER this
    client tried it `1 + _REINTENTOS_MAXIMOS` times itself -- never a single
    attempt (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R)."""
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        return httpx.Response(codigo, text="boom")

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "retry"
    assert intentos == 3
    assert cliente.reintentos_usados == 2


@pytest.mark.parametrize("codigo", [408, 429])
def test_408_429_son_retry(tmp_path, codigo: int) -> None:
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        return httpx.Response(codigo, text="boom")

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "retry"
    assert resultado.codigo_http == codigo
    assert intentos == 3


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R -- a transient reply is retried
# IN-PASS, with backoff, before this client gives up and lets the whole pass
# stop. Mirrors `graph.py`'s own `_get` retry loop (BUZON-GRAPH-TIMEOUT-1/
# 502-1), now proven for the Finanzas POST too.
# ---------------------------------------------------------------------------


def test_5xx_que_se_recupera_en_el_segundo_intento_no_detiene_la_pasada(tmp_path) -> None:
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        if intentos < 2:
            return httpx.Response(503, text="boom")
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    esperas: list[float] = []
    cliente = _cliente_con(handler, tmp_path, dormir=esperas.append)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "forwarded"
    assert resultado.id_entrada == "e1"
    assert intentos == 2
    assert esperas == [1.0]
    assert cliente.reintentos_usados == 1


def test_un_timeout_que_se_recupera_en_el_tercer_intento_no_detiene_la_pasada(tmp_path) -> None:
    """A timeout (or any transport failure) retries the same way a 5xx
    does, with the SAME backoff schedule, up to the SAME budget."""
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        if intentos < 3:
            raise httpx.ReadTimeout("se agoto el tiempo")
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    esperas: list[float] = []
    cliente = _cliente_con(handler, tmp_path, dormir=esperas.append)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "forwarded"
    assert intentos == 3
    assert esperas == [1.0, 4.0]


def test_los_adjuntos_sobreviven_intactos_a_un_reintento(tmp_path) -> None:
    """`archivos` is already plain `bytes`, never a stream a first POST
    attempt could exhaust -- the retried request still carries the exact
    same attachment, not an empty or truncated one."""
    intentos = 0
    cuerpo_recibido: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        if intentos < 2:
            return httpx.Response(503, text="boom")
        cuerpo_recibido["body"] = request.content
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    archivo = ("recibo.pdf", b"%PDF-1.4 contenido-de-prueba", "application/pdf")
    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [archivo])
    cliente.cerrar()
    assert resultado.estado == "forwarded"
    assert intentos == 2
    assert b"recibo.pdf" in cuerpo_recibido["body"]
    assert b"%PDF-1.4 contenido-de-prueba" in cuerpo_recibido["body"]


def test_un_reintento_que_finanzas_ya_proceso_vuelve_duplicated_nunca_dos_entradas(
    tmp_path,
) -> None:
    """The realistic "lost response" case: Finanzas stored the entry on the
    FIRST attempt, but the reply never reached this client (a timeout), so
    the retry resends the identical `id_externo` -- Finanzas' own dedup
    answers `200 duplicated`, never a second stored entry, and this client
    reports exactly that, never `forwarded` twice."""
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        if intentos == 1:
            raise httpx.ReadTimeout("la respuesta nunca llego")
        return httpx.Response(200, json={"id": "e1", "duplicada": True, "adjuntos_omitidos": 0})

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "duplicated"
    assert intentos == 2


def test_retry_after_se_respeta_y_se_limita(tmp_path) -> None:
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        if intentos == 1:
            return httpx.Response(503, text="boom", headers={"Retry-After": "2"})
        if intentos == 2:
            return httpx.Response(503, text="boom", headers={"Retry-After": "9999"})
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    esperas: list[float] = []
    cliente = _cliente_con(handler, tmp_path, dormir=esperas.append)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "forwarded"
    assert esperas == [2.0, 30.0]


@pytest.mark.parametrize("codigo", [401, 413, 422, 400, 403, 404, 405])
def test_una_respuesta_permanente_nunca_se_reintenta(tmp_path, codigo: int) -> None:
    """A real auth failure or an outright rejection fails on the FIRST
    attempt, exactly as before this slice -- never papered over with a
    resend."""
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        return httpx.Response(codigo, json={"detail": "nope"})

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert intentos == 1
    assert resultado.estado in ("unauthorized", "rejected", "rechazo_permanente")
    assert cliente.reintentos_usados == 0


@pytest.mark.parametrize("codigo", [400, 403, 404, 405])
def test_4xx_no_transitorios_son_rechazo_permanente(tmp_path, codigo: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(codigo, json={"detail": "nope"})

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "rechazo_permanente"
    assert resultado.codigo_http == codigo


def test_error_de_conexion_es_retry(tmp_path) -> None:
    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler, tmp_path)
    resultado = cliente.enviar_entrada(_meta(), [])
    cliente.cerrar()
    assert resultado.estado == "retry"
    assert resultado.clase_excepcion == "ConnectError"
    assert intentos == 3


def test_el_cliente_usa_el_timeout_explicito_compartido(tmp_path) -> None:
    cliente = _cliente_con(lambda request: httpx.Response(201, json={}), tmp_path)
    try:
        assert cliente._cliente.timeout == temporizadores.TIMEOUT_HTTPX
    finally:
        cliente.cerrar()
