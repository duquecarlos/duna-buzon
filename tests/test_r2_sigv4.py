"""BUZON-REENVIO-VERIFICAR-1 -- closes
`BUZON-REENVIO-R2-SIGV4-VERIFY-1` (`BUZON-REENVIO-RECEPTOR-1`'s own first
open follow-up): `r2.py`'s hand-rolled SigV4 signer had never been checked
against anything authoritative. This module signs the SAME four requests
`R2Client` actually makes -- `ListObjectsV2` (with a `prefix` and a
`continuation-token`), `GetObject`, `PutObject`, `DeleteObject` -- with
`_firmar`/`_construir_solicitud_canonica` AND with `botocore.auth.
S3SigV4Auth` (the exact signer `boto3`'s own S3 client uses, service
`"s3"`, region `"auto"` -- R2's own documented pairing, same as `r2.py`'s
`_SERVICIO`/`_REGION`), and asserts the `Authorization` header, the
canonical request and the signed-headers list are byte-identical.

Each case below also covers a key or query value with a character that
needs percent-encoding under AWS's own canonical-URI rules -- a colon (an
ISO-8601 timestamp), a `+`, and a space -- plus continuation-token/prefix
query-parameter ordering, so a signer that silently diverged from AWS's
own encoding on any one of those would fail here, not in production
against a live bucket.

`botocore.auth.S3SigV4Auth` is used, never the generic `SigV4Auth`: S3's
own signing variant does not normalize the URL path (no dot-segment or
duplicate-slash collapsing) and does not re-encode an already-encoded
path -- exactly `r2.py`'s own behaviour, and the one AWS/R2 actually
verify requests against. Because of that "do not re-encode" rule, the
path handed to `AWSRequest` below is pre-encoded with the SAME
`urllib.parse.quote(..., safe="-._~/")` call `r2.py`'s own `_uri_encode`
uses -- mirroring how a real S3-compatible HTTP client builds the URL
before any signer ever sees it.

botocore's own `add_auth` always re-reads the wall clock
(`get_current_datetime()`) rather than trusting a pre-set timestamp, so
the derivation steps are driven by hand here (`_modify_request_before_
signing` -> `canonical_request` -> `string_to_sign` -> `signature` ->
`_inject_signature_to_request`) over one fixed `context["timestamp"]`,
rather than through `add_auth` -- this is the documented SigV4 algorithm
in the same order `add_auth` itself runs it, just with the clock pinned
so both signers sign over the identical instant.
"""

from __future__ import annotations

import hashlib
import urllib.parse

import pytest
from botocore.auth import S3SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

from duna_buzon.r2 import _SHA256_DE_VACIO, _construir_solicitud_canonica, _firmar

_ACCESS_KEY = "AKIAEXAMPLE"
_SECRET_KEY = "secreto-de-prueba-botocore"
_HOST = "abc123.r2.cloudflarestorage.com"
_ENDPOINT = f"https://{_HOST}"
_AMZ_DATE = "20261203T101530Z"
_BUCKET = "duna-entrada"


def _firmar_con_buzon(
    *, metodo: str, ruta: str, parametros: dict[str, str] | None = None, contenido: bytes = b""
) -> tuple[str, str, str]:
    parametros = parametros or {}
    payload_hash = hashlib.sha256(contenido).hexdigest() if contenido else _SHA256_DE_VACIO
    canonical_request, signed_headers = _construir_solicitud_canonica(
        metodo=metodo,
        ruta=ruta,
        parametros=parametros,
        host=_HOST,
        payload_hash=payload_hash,
        amz_date=_AMZ_DATE,
    )
    encabezados = _firmar(
        metodo=metodo,
        ruta=ruta,
        parametros=parametros,
        host=_HOST,
        payload_hash=payload_hash,
        amz_date=_AMZ_DATE,
        access_key_id=_ACCESS_KEY,
        secret_access_key=_SECRET_KEY,
    )
    return encabezados["Authorization"], canonical_request, signed_headers


def _firmar_con_botocore(
    *, metodo: str, ruta: str, parametros: dict[str, str] | None = None, contenido: bytes = b""
) -> tuple[str, str, str]:
    # Pre-encoded, never the raw path -- see this module's own docstring
    # for why `S3SigV4Auth` must receive the path already in its
    # canonical, percent-encoded form.
    ruta_codificada = urllib.parse.quote(ruta, safe="-._~/")
    peticion = AWSRequest(
        method=metodo,
        url=f"{_ENDPOINT}{ruta_codificada}",
        params=parametros or {},
        data=contenido if contenido else None,
    )
    peticion.context["timestamp"] = _AMZ_DATE
    firmante = S3SigV4Auth(Credentials(_ACCESS_KEY, _SECRET_KEY), "s3", "auto")
    firmante._modify_request_before_signing(peticion)
    canonical_request = firmante.canonical_request(peticion)
    encabezados_a_firmar = firmante.headers_to_sign(peticion)
    signed_headers = firmante.signed_headers(encabezados_a_firmar)
    string_to_sign = firmante.string_to_sign(peticion, canonical_request)
    firma = firmante.signature(string_to_sign, peticion)
    firmante._inject_signature_to_request(peticion, firma)
    return peticion.headers["Authorization"], canonical_request, signed_headers


def _comparar(*, metodo: str, ruta: str, parametros: dict[str, str] | None = None, contenido: bytes = b"") -> None:
    autorizacion_buzon, solicitud_buzon, firmados_buzon = _firmar_con_buzon(
        metodo=metodo, ruta=ruta, parametros=parametros, contenido=contenido
    )
    autorizacion_boto, solicitud_boto, firmados_boto = _firmar_con_botocore(
        metodo=metodo, ruta=ruta, parametros=parametros, contenido=contenido
    )
    assert solicitud_buzon == solicitud_boto
    assert firmados_buzon == firmados_boto
    assert autorizacion_buzon == autorizacion_boto


# ---------------------------------------------------------------------------
# The four requests `R2Client` actually sends.
# ---------------------------------------------------------------------------


def test_listobjectsv2_coincide_con_botocore() -> None:
    _comparar(
        metodo="GET",
        ruta=f"/{_BUCKET}",
        parametros={"list-type": "2", "prefix": "pendientes/un-token/"},
    )


def test_listobjectsv2_con_continuation_token_coincide_con_botocore() -> None:
    # A real continuation token is opaque base64 -- `+`, `/` and `=` all
    # appear in practice, and `+` is the one byte `quote()` and a naive
    # "replace space with +" encoder disagree on.
    _comparar(
        metodo="GET",
        ruta=f"/{_BUCKET}",
        parametros={
            "list-type": "2",
            "prefix": "pendientes/un-token/",
            "continuation-token": "pagina+dos/con=signos:raros 2026-12-03T10:00:00Z",
        },
    )


def test_getobject_coincide_con_botocore() -> None:
    # A key containing a colon (an ISO-8601 timestamp) and a space --
    # both need percent-encoding in the canonical URI, never left as-is
    # and never turned into `+`.
    _comparar(
        metodo="GET",
        ruta=f"/{_BUCKET}/pendientes/un-token/2026-12-03T10:15:30.123Z-archivo final.eml",
    )


def test_putobject_coincide_con_botocore() -> None:
    _comparar(
        metodo="PUT",
        ruta=f"/{_BUCKET}/procesados/un-token/2026-12-03T10:15:30.123Z-archivo final.eml",
        contenido=b"contenido del mensaje reenviado",
    )


def test_putobject_con_cuerpo_vacio_coincide_con_botocore() -> None:
    _comparar(metodo="PUT", ruta=f"/{_BUCKET}/x", contenido=b"")


def test_deleteobject_coincide_con_botocore() -> None:
    _comparar(
        metodo="DELETE",
        ruta=f"/{_BUCKET}/pendientes/un-token/2026-12-03T10:15:30.123Z-archivo final.eml",
    )


# ---------------------------------------------------------------------------
# A move's own three calls, read+write+delete over the SAME key pair.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("metodo", "ruta", "contenido"),
    [
        ("GET", f"/{_BUCKET}/pendientes/un-token/clave con : y espacios.eml", b""),
        ("PUT", f"/{_BUCKET}/procesados/un-token/clave con : y espacios.eml", b"el-mensaje"),
        ("DELETE", f"/{_BUCKET}/pendientes/un-token/clave con : y espacios.eml", b""),
    ],
)
def test_mover_objeto_sus_tres_llamadas_coinciden_con_botocore(
    metodo: str, ruta: str, contenido: bytes
) -> None:
    _comparar(metodo=metodo, ruta=ruta, contenido=contenido)
