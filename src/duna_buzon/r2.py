"""A minimal, read/write S3-compatible client for Cloudflare R2, hand-signed
with AWS Signature Version 4 -- never a bearer token, never account-wide
credentials other than the one read/write R2 API token Carlos pastes
through the host's own hidden secret prompt (`runbooks/reenvio-cloudflare.md`).

Hand-rolled rather than `boto3`: every other provider in this repository
(`graph.py`, `gmail.py`, `zoho.py`, `cliente_imap.py`) is a hand-written
client over `httpx`/`imaplib`, never an SDK, and `boto3` would pull
`botocore`/`s3transfer`/`urllib3`/`python-dateutil` into a project that
otherwise depends on nothing but `httpx`. A wrong signature fails LOUDLY --
R2 answers every call with a `403`, never a silent misdelivery -- so the
blast radius of a signing mistake here is a pass that stops and retries on
the next scheduled run, never a corrupted entry. See `tests/test_r2.py`
for what is verified from first principles (the well-known empty-payload
SHA-256, canonical-querystring sorting and percent-encoding, header
presence and shape) and `tests/test_r2_sigv4.py`
(BUZON-REENVIO-VERIFICAR-1) for the authoritative check: this signer's
`Authorization` header, canonical request and signed-headers list, signed
against the same ListObjectsV2/GetObject/PutObject/DeleteObject requests
this client actually sends, matched byte-for-byte against
`botocore.auth.S3SigV4Auth` -- the same algorithm AWS's own SDK ships,
never guessed from this module's own re-reading of its own code. Still
never exercised against a real R2 bucket -- `runbooks/reenvio-
cloudflare.md`'s own manual test step is what first proves THAT, and a
signing bug surviving to there would still surface as a loud, unmistakable
`403`, not a silent one.

Exactly four operations, each one HTTP call, path-style addressing
(`https://<endpoint>/<bucket>/<key>`, R2's own documented alternative to
virtual-hosted-style, simpler here since this client builds its own path
anyway): `listar_objetos` (`GET ?list-type=2`, paginated via
`continuation-token`), `leer_objeto` (`GET`), `escribir_objeto` (`PUT`),
`eliminar_objeto` (`DELETE`). `mover_objeto` is read+write+delete -- R2's
own `CopyObject` exists, but every object here is small (<=10 MB, the
Worker's own cap -- `worker/src/index.ts`), so three simple calls cost
nothing meaningful and need no extra signing code path.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import httpx

from duna_buzon import temporizadores

# Cloudflare R2's own documented SigV4 pairing for its S3-compatible API --
# the service is always "s3", the region is always the literal string
# "auto", regardless of which data centre the bucket actually lives in.
_SERVICIO = "s3"
_REGION = "auto"

# The S3 XML response namespace -- R2's own ListObjectsV2 response mirrors
# AWS S3's XML schema exactly, the whole point of "S3-compatible".
_NS_S3 = "{http://s3.amazonaws.com/doc/2006-03-01/}"

_SHA256_DE_VACIO = hashlib.sha256(b"").hexdigest()


class R2Error(Exception):
    """Base for every failure this client raises. Carries only the step
    (`peticion`/`listar`/`leer`/`escribir`/`eliminar`), the HTTP status if
    any, and -- for a transport failure -- the exception's CLASS name,
    never its message, never a key or a credential."""

    def __init__(
        self, paso: str, *, http_status: int | None = None, clase_excepcion: str | None = None
    ) -> None:
        self.paso = paso
        self.http_status = http_status
        self.clase_excepcion = clase_excepcion
        super().__init__(self.motivo)

    @property
    def motivo(self) -> str:
        if self.http_status is not None:
            return f"r2 {self.paso} http={self.http_status}"
        return f"r2 {self.paso} error={self.clase_excepcion}"


@dataclass(frozen=True)
class ObjetoR2:
    clave: str
    tamano: int


def _sha256_hex(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


def _hmac_sha256(clave: bytes, mensaje: str) -> bytes:
    return hmac.new(clave, mensaje.encode("utf-8"), hashlib.sha256).digest()


def _uri_encode(valor: str, *, mantener_barra: bool) -> str:
    """AWS's own canonical URI-encoding: unreserved characters
    (`A-Za-z0-9-._~`) pass through untouched, everything else becomes
    `%XX` (uppercase hex -- `urllib.parse.quote`'s own default). The
    canonical URI (a path) keeps `/` unencoded; a query parameter's own
    key or value does NOT -- both must be passed through this exact same
    encoding, just with `mantener_barra` set the other way."""
    seguro = "-._~/" if mantener_barra else "-._~"
    return urllib.parse.quote(valor, safe=seguro)


def _canonical_querystring(parametros: dict[str, str]) -> str:
    """Sorted by key (AWS's own canonical form), both key and value
    percent-encoded with `/` NOT exempted -- a `prefix` value containing
    `/` (every one this client ever sends) is encoded exactly like any
    other reserved character here."""
    pares = sorted(parametros.items())
    return "&".join(
        f"{_uri_encode(k, mantener_barra=False)}={_uri_encode(v, mantener_barra=False)}"
        for k, v in pares
    )


def _construir_solicitud_canonica(
    *,
    metodo: str,
    ruta: str,
    parametros: dict[str, str],
    host: str,
    payload_hash: str,
    amz_date: str,
) -> tuple[str, str]:
    """AWS's own documented canonical-request step, split out from
    `_firmar` so `tests/test_r2_sigv4.py` (BUZON-REENVIO-VERIFICAR-1) can
    assert this exact string, and the `signed_headers` alongside it,
    against `botocore.auth.S3SigV4Auth`'s own equivalent -- not just the
    final signature, which could coincidentally match on a canonical
    request that does not."""
    canonical_uri = _uri_encode(ruta, mantener_barra=True)
    canonical_querystring = _canonical_querystring(parametros)
    canonical_headers = f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_request = (
        f"{metodo}\n{canonical_uri}\n{canonical_querystring}\n"
        f"{canonical_headers}\n{signed_headers}\n{payload_hash}"
    )
    return canonical_request, signed_headers


def _firmar(
    *,
    metodo: str,
    ruta: str,
    parametros: dict[str, str],
    host: str,
    payload_hash: str,
    amz_date: str,
    access_key_id: str,
    secret_access_key: str,
) -> dict[str, str]:
    """AWS's own documented SigV4 algorithm: canonical request -> string to
    sign -> HMAC-SHA256 derivation chain -> `Authorization` header. Returns
    only the headers THIS request still needs set (`Authorization`,
    `x-amz-date`, `x-amz-content-sha256`) -- never `Host`: the caller's own
    HTTP client already sends the identical value from the request's own
    URL, so `host` is read here only to build the canonical request that
    value must match."""
    fecha = amz_date[:8]
    canonical_request, signed_headers = _construir_solicitud_canonica(
        metodo=metodo,
        ruta=ruta,
        parametros=parametros,
        host=host,
        payload_hash=payload_hash,
        amz_date=amz_date,
    )
    credential_scope = f"{fecha}/{_REGION}/{_SERVICIO}/aws4_request"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n"
        f"{_sha256_hex(canonical_request.encode('utf-8'))}"
    )
    k_date = _hmac_sha256(f"AWS4{secret_access_key}".encode("utf-8"), fecha)
    k_region = _hmac_sha256(k_date, _REGION)
    k_service = _hmac_sha256(k_region, _SERVICIO)
    k_signing = _hmac_sha256(k_service, "aws4_request")
    firma = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    autorizacion = (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={firma}"
    )
    return {
        "Authorization": autorizacion,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
    }


class R2Client:
    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._bucket = bucket
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._cliente = httpx.Client(
            base_url=endpoint, transport=transport, timeout=temporizadores.TIMEOUT_HTTPX
        )
        self._host = httpx.URL(endpoint).host

    def cerrar(self) -> None:
        self._cliente.close()

    def _peticion(
        self,
        metodo: str,
        clave: str,
        *,
        parametros: dict[str, str] | None = None,
        contenido: bytes = b"",
        encabezados_extra: dict[str, str] | None = None,
    ) -> httpx.Response:
        ruta = f"/{self._bucket}/{clave}" if clave else f"/{self._bucket}"
        amz_date = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
        payload_hash = _sha256_hex(contenido) if contenido else _SHA256_DE_VACIO
        encabezados = _firmar(
            metodo=metodo,
            ruta=ruta,
            parametros=parametros or {},
            host=self._host,
            payload_hash=payload_hash,
            amz_date=amz_date,
            access_key_id=self._access_key_id,
            secret_access_key=self._secret_access_key,
        )
        if encabezados_extra:
            encabezados.update(encabezados_extra)
        try:
            return self._cliente.request(
                metodo,
                ruta,
                params=parametros,
                content=contenido if contenido else None,
                headers=encabezados,
            )
        except httpx.TransportError as exc:
            raise R2Error("peticion", clase_excepcion=type(exc).__name__) from exc

    def listar_objetos(self, prefijo: str) -> list[ObjetoR2]:
        objetos: list[ObjetoR2] = []
        token_continuacion: str | None = None
        while True:
            parametros = {"list-type": "2", "prefix": prefijo}
            if token_continuacion is not None:
                parametros["continuation-token"] = token_continuacion
            respuesta = self._peticion("GET", "", parametros=parametros)
            if respuesta.status_code != 200:
                raise R2Error("listar", http_status=respuesta.status_code)
            try:
                raiz = ET.fromstring(respuesta.content)
            except ET.ParseError as exc:
                raise R2Error("listar", clase_excepcion=type(exc).__name__) from exc
            for contenido in raiz.findall(f"{_NS_S3}Contents"):
                clave = contenido.findtext(f"{_NS_S3}Key") or ""
                tamano_texto = contenido.findtext(f"{_NS_S3}Size") or "0"
                if clave:
                    objetos.append(ObjetoR2(clave=clave, tamano=int(tamano_texto)))
            es_truncado = (raiz.findtext(f"{_NS_S3}IsTruncated") or "false").strip().lower() == "true"
            if not es_truncado:
                return objetos
            token_continuacion = raiz.findtext(f"{_NS_S3}NextContinuationToken")
            if not token_continuacion:
                return objetos

    def leer_objeto(self, clave: str) -> bytes:
        respuesta = self._peticion("GET", clave)
        if respuesta.status_code != 200:
            raise R2Error("leer", http_status=respuesta.status_code)
        return respuesta.content

    def escribir_objeto(self, clave: str, contenido: bytes, *, tipo_contenido: str) -> None:
        respuesta = self._peticion(
            "PUT", clave, contenido=contenido, encabezados_extra={"Content-Type": tipo_contenido}
        )
        if respuesta.status_code not in (200, 201):
            raise R2Error("escribir", http_status=respuesta.status_code)

    def eliminar_objeto(self, clave: str) -> None:
        respuesta = self._peticion("DELETE", clave)
        if respuesta.status_code not in (200, 204):
            raise R2Error("eliminar", http_status=respuesta.status_code)

    def mover_objeto(self, origen: str, destino: str, *, tipo_contenido: str = "message/rfc822") -> None:
        """Read + write + delete, never R2's own `CopyObject` -- see this
        module's own docstring for why. Not atomic: a crash between the
        write and the delete leaves the object at BOTH `origen` and
        `destino` until the next pass, which re-reads `origen` (still
        there), re-matches and re-sends to Finanzas (answered
        `"duplicated"`, never re-forwarded, by Finanzas' own idempotency on
        `id_externo`), and retries the move -- never a lost or
        double-forwarded message."""
        contenido = self.leer_objeto(origen)
        self.escribir_objeto(destino, contenido, tipo_contenido=tipo_contenido)
        self.eliminar_objeto(origen)
