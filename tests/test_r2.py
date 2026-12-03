from __future__ import annotations

import hashlib

import httpx
import pytest

from duna_buzon import temporizadores
from duna_buzon.r2 import (
    ObjetoR2,
    R2Client,
    R2Error,
    _canonical_querystring,
    _firmar,
    _sha256_hex,
    _uri_encode,
)

_ENDPOINT = "https://abc123.r2.cloudflarestorage.com"
_LISTA_VACIA_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
    b"<IsTruncated>false</IsTruncated></ListBucketResult>"
)


def _cliente_con(handler) -> R2Client:
    return R2Client(
        endpoint=_ENDPOINT,
        bucket="duna-entrada",
        access_key_id="AKIAEXAMPLE",
        secret_access_key="secreto-de-prueba",
        transport=httpx.MockTransport(handler),
    )


def _lista_xml(*claves_y_tamanos: tuple[str, int], truncado: bool = False, token: str | None = None) -> bytes:
    contenidos = "".join(
        f"<Contents><Key>{clave}</Key><Size>{tamano}</Size></Contents>"
        for clave, tamano in claves_y_tamanos
    )
    cola = f"<NextContinuationToken>{token}</NextContinuationToken>" if token else ""
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        + contenidos.encode("utf-8")
        + f"<IsTruncated>{'true' if truncado else 'false'}</IsTruncated>".encode("utf-8")
        + cola.encode("utf-8")
        + b"</ListBucketResult>"
    )


# ---------------------------------------------------------------------------
# Pure helpers -- verifiable from first principles, never a guessed oracle.
# ---------------------------------------------------------------------------


def test_sha256_de_vacio_es_la_constante_bien_conocida() -> None:
    assert _sha256_hex(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_sha256_de_un_contenido_conocido() -> None:
    assert _sha256_hex(b"hola") == hashlib.sha256(b"hola").hexdigest()


def test_uri_encode_mantiene_la_barra_para_una_ruta() -> None:
    assert _uri_encode("/duna-entrada/pendientes/abc/x.eml", mantener_barra=True) == (
        "/duna-entrada/pendientes/abc/x.eml"
    )


def test_uri_encode_codifica_la_barra_para_un_valor_de_consulta() -> None:
    assert _uri_encode("pendientes/abc/", mantener_barra=False) == "pendientes%2Fabc%2F"


def test_canonical_querystring_ordena_por_clave_y_codifica_los_valores() -> None:
    assert (
        _canonical_querystring({"prefix": "pendientes/abc/", "list-type": "2"})
        == "list-type=2&prefix=pendientes%2Fabc%2F"
    )


def test_canonical_querystring_vacia_es_cadena_vacia() -> None:
    assert _canonical_querystring({}) == ""


def test_firmar_produce_el_formato_de_autorizacion_esperado() -> None:
    encabezados = _firmar(
        metodo="GET",
        ruta="/duna-entrada",
        parametros={"list-type": "2", "prefix": "pendientes/abc/"},
        host="abc123.r2.cloudflarestorage.com",
        payload_hash=_sha256_hex(b""),
        amz_date="20261203T101530Z",
        access_key_id="AKIAEXAMPLE",
        secret_access_key="secreto-de-prueba",
    )
    autorizacion = encabezados["Authorization"]
    assert autorizacion.startswith(
        "AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/20261203/auto/s3/aws4_request, "
        "SignedHeaders=host;x-amz-content-sha256;x-amz-date, Signature="
    )
    firma = autorizacion.rsplit("Signature=", 1)[1]
    assert len(firma) == 64
    assert all(c in "0123456789abcdef" for c in firma)
    assert encabezados["x-amz-date"] == "20261203T101530Z"
    assert encabezados["x-amz-content-sha256"] == _sha256_hex(b"")
    assert "Host" not in encabezados  # the HTTP client sets it, never duplicated here


def test_firmar_es_deterministico_para_las_mismas_entradas() -> None:
    kwargs = dict(
        metodo="GET",
        ruta="/duna-entrada/x.eml",
        parametros={},
        host="abc123.r2.cloudflarestorage.com",
        payload_hash=_sha256_hex(b""),
        amz_date="20261203T101530Z",
        access_key_id="AKIAEXAMPLE",
        secret_access_key="secreto-de-prueba",
    )
    assert _firmar(**kwargs) == _firmar(**kwargs)


def test_firmar_cambia_la_firma_si_cambia_el_secreto() -> None:
    kwargs = dict(
        metodo="GET",
        ruta="/duna-entrada/x.eml",
        parametros={},
        host="abc123.r2.cloudflarestorage.com",
        payload_hash=_sha256_hex(b""),
        amz_date="20261203T101530Z",
        access_key_id="AKIAEXAMPLE",
    )
    firma_a = _firmar(**kwargs, secret_access_key="secreto-uno")["Authorization"]
    firma_b = _firmar(**kwargs, secret_access_key="secreto-dos")["Authorization"]
    assert firma_a != firma_b


def test_firmar_cambia_la_firma_si_cambia_el_payload_hash() -> None:
    kwargs = dict(
        metodo="PUT",
        ruta="/duna-entrada/x.eml",
        parametros={},
        host="abc123.r2.cloudflarestorage.com",
        amz_date="20261203T101530Z",
        access_key_id="AKIAEXAMPLE",
        secret_access_key="secreto",
    )
    firma_a = _firmar(**kwargs, payload_hash=_sha256_hex(b"uno"))["Authorization"]
    firma_b = _firmar(**kwargs, payload_hash=_sha256_hex(b"dos"))["Authorization"]
    assert firma_a != firma_b


# ---------------------------------------------------------------------------
# The client itself -- request shape against a fake transport.
# ---------------------------------------------------------------------------


def test_el_cliente_usa_el_timeout_explicito_compartido() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, content=_LISTA_VACIA_XML))
    try:
        assert cliente._cliente.timeout == temporizadores.TIMEOUT_HTTPX
    finally:
        cliente.cerrar()


def test_listar_objetos_pega_a_list_type_2_con_el_prefijo() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, content=_lista_xml(("pendientes/abc/1.eml", 100)))

    cliente = _cliente_con(handler)
    objetos = cliente.listar_objetos("pendientes/abc/")
    cliente.cerrar()

    assert len(capturadas) == 1
    assert capturadas[0].method == "GET"
    assert capturadas[0].url.path == "/duna-entrada"
    assert capturadas[0].url.params["list-type"] == "2"
    assert capturadas[0].url.params["prefix"] == "pendientes/abc/"
    assert objetos == [ObjetoR2(clave="pendientes/abc/1.eml", tamano=100)]


def test_listar_objetos_sigue_la_paginacion() -> None:
    llamadas = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas["n"] += 1
        if "continuation-token" not in request.url.params:
            return httpx.Response(
                200, content=_lista_xml(("pendientes/abc/1.eml", 10), truncado=True, token="pagina2")
            )
        assert request.url.params["continuation-token"] == "pagina2"
        return httpx.Response(200, content=_lista_xml(("pendientes/abc/2.eml", 20)))

    cliente = _cliente_con(handler)
    objetos = cliente.listar_objetos("pendientes/abc/")
    cliente.cerrar()

    assert llamadas["n"] == 2
    assert [o.clave for o in objetos] == ["pendientes/abc/1.eml", "pendientes/abc/2.eml"]


def test_listar_objetos_vacio_no_es_error() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(200, content=_LISTA_VACIA_XML))
    assert cliente.listar_objetos("pendientes/abc/") == []
    cliente.cerrar()


def test_listar_objetos_http_no_200_lanza_r2error() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(403, content=b""))
    with pytest.raises(R2Error) as excinfo:
        cliente.listar_objetos("pendientes/abc/")
    cliente.cerrar()
    assert excinfo.value.motivo == "r2 listar http=403"


def test_leer_objeto_es_un_get_a_la_clave() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, content=b"contenido-crudo")

    cliente = _cliente_con(handler)
    contenido = cliente.leer_objeto("pendientes/abc/1.eml")
    cliente.cerrar()

    assert contenido == b"contenido-crudo"
    assert capturadas[0].method == "GET"
    assert capturadas[0].url.path == "/duna-entrada/pendientes/abc/1.eml"
    # GET never carries a body -- the signed payload hash is the
    # well-known empty-string constant.
    assert capturadas[0].headers["x-amz-content-sha256"] == _sha256_hex(b"")


def test_leer_objeto_404_lanza_r2error() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(404))
    with pytest.raises(R2Error) as excinfo:
        cliente.leer_objeto("pendientes/abc/1.eml")
    cliente.cerrar()
    assert excinfo.value.motivo == "r2 leer http=404"


def test_escribir_objeto_es_un_put_con_el_contenido_y_tipo() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200)

    cliente = _cliente_con(handler)
    cliente.escribir_objeto("procesados/abc/1.eml", b"cuerpo", tipo_contenido="message/rfc822")
    cliente.cerrar()

    assert capturadas[0].method == "PUT"
    assert capturadas[0].url.path == "/duna-entrada/procesados/abc/1.eml"
    assert capturadas[0].content == b"cuerpo"
    assert capturadas[0].headers["Content-Type"] == "message/rfc822"
    assert capturadas[0].headers["x-amz-content-sha256"] == _sha256_hex(b"cuerpo")


def test_escribir_objeto_rechazo_lanza_r2error() -> None:
    cliente = _cliente_con(lambda request: httpx.Response(500))
    with pytest.raises(R2Error) as excinfo:
        cliente.escribir_objeto("x", b"y", tipo_contenido="message/rfc822")
    cliente.cerrar()
    assert excinfo.value.motivo == "r2 escribir http=500"


def test_eliminar_objeto_es_un_delete() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(204)

    cliente = _cliente_con(handler)
    cliente.eliminar_objeto("pendientes/abc/1.eml")
    cliente.cerrar()

    assert capturadas[0].method == "DELETE"
    assert capturadas[0].url.path == "/duna-entrada/pendientes/abc/1.eml"


def test_mover_objeto_lee_escribe_y_elimina_en_orden() -> None:
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(f"{request.method} {request.url.path}")
        if request.method == "GET":
            return httpx.Response(200, content=b"el-mensaje")
        return httpx.Response(200 if request.method == "PUT" else 204)

    cliente = _cliente_con(handler)
    cliente.mover_objeto("pendientes/abc/1.eml", "procesados/abc/1.eml")
    cliente.cerrar()

    assert llamadas == [
        "GET /duna-entrada/pendientes/abc/1.eml",
        "PUT /duna-entrada/procesados/abc/1.eml",
        "DELETE /duna-entrada/pendientes/abc/1.eml",
    ]


def test_mover_objeto_si_falla_la_lectura_nunca_escribe_ni_elimina() -> None:
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        return httpx.Response(404)

    cliente = _cliente_con(handler)
    with pytest.raises(R2Error):
        cliente.mover_objeto("pendientes/abc/1.eml", "procesados/abc/1.eml")
    cliente.cerrar()

    assert llamadas == ["GET"]


def test_error_de_transporte_lanza_r2error_con_la_clase() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no se pudo conectar")

    cliente = _cliente_con(handler)
    with pytest.raises(R2Error) as excinfo:
        cliente.leer_objeto("x")
    cliente.cerrar()
    assert excinfo.value.clase_excepcion == "ConnectError"


def test_toda_peticion_lleva_un_encabezado_authorization_sigv4() -> None:
    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(200, content=_LISTA_VACIA_XML)

    cliente = _cliente_con(handler)
    cliente.listar_objetos("pendientes/abc/")
    cliente.cerrar()

    assert capturadas[0].headers["Authorization"].startswith("AWS4-HMAC-SHA256 ")
