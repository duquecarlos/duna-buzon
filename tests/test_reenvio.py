from __future__ import annotations

import datetime
import json
import re
from email.mime.application import MIMEApplication
from email.mime.message import MIMEMessage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import httpx

from duna_buzon.config import Config
from duna_buzon.cuenta import ESTADO_REMITENTE_CONFIRMADO, CuentaPullError
from duna_buzon.finanzas import FinanzasClient
from duna_buzon.r2 import ObjetoR2, R2Error
from duna_buzon.reenvio import (
    TOKEN_PRUEBA_RESERVADO,
    ejecutar_pasada_reenvio,
    eliminar_pendientes_revocado,
    es_confirmacion_gmail,
    extraer_codigo_confirmacion_gmail,
    extraer_enlace_confirmacion_gmail,
    extraer_origen,
    extraer_remitente_reenvio,
)
from duna_buzon.reglas import Reglas

from .conftest import CLAVE_VALIDA_BASE64

_TOKEN = "abcdefghijklmnopqrstuvwxyz"[:26]


class FakeR2:
    """A minimal in-memory stand-in for `r2.R2Client` -- `reenvio.py` only
    ever calls `listar_objetos`/`leer_objeto`/`mover_objeto`/`eliminar_objeto`
    on it, duck-typed, so this never needs to touch real SigV4 signing
    (covered on its own in `test_r2.py`)."""

    def __init__(self, objetos: dict[str, bytes]) -> None:
        self.objetos = dict(objetos)
        self.movimientos: list[tuple[str, str]] = []
        self.eliminados: list[str] = []

    def listar_objetos(self, prefijo: str) -> list[ObjetoR2]:
        return [
            ObjetoR2(clave=clave, tamano=len(contenido))
            for clave, contenido in sorted(self.objetos.items())
            if clave.startswith(prefijo)
        ]

    def leer_objeto(self, clave: str) -> bytes:
        return self.objetos[clave]

    def mover_objeto(self, origen: str, destino: str, **_kwargs: object) -> None:
        self.movimientos.append((origen, destino))
        self.objetos[destino] = self.objetos.pop(origen)

    def eliminar_objeto(self, clave: str) -> None:
        self.eliminados.append(clave)
        del self.objetos[clave]


class FakeCuenta:
    def __init__(
        self,
        *,
        falla: bool = False,
        estado_remitente: str = ESTADO_REMITENTE_CONFIRMADO,
        falla_remitente: bool = False,
    ) -> None:
        self.llamadas: list[tuple[str, str]] = []
        self.llamadas_remitente: list[str] = []
        self._falla = falla
        self._estado_remitente = estado_remitente
        self._falla_remitente = falla_remitente

    def enviar_confirmacion_reenvio(self, *, codigo: str, desde: str, sub: str | None = None) -> None:
        self.llamadas.append((codigo, desde))
        if self._falla:
            raise CuentaPullError(paso="confirmacion", http_status=500)

    def consultar_remitente_reenvio(self, *, remitente: str, sub: str | None = None) -> str:
        self.llamadas_remitente.append(remitente)
        if self._falla_remitente:
            raise CuentaPullError(paso="remitente", http_status=503)
        return self._estado_remitente


def _config(tmp_path) -> Config:
    return Config.desde_entorno(
        {
            "BUZON_GRAPH_CLIENT_ID": "cliente",
            "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
            "FINANZAS_BUZON_TOKEN": "token-de-prueba",
            "BUZON_DATOS": str(tmp_path),
            "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        }
    )


def _finanzas(handler, tmp_path, *, dormir=lambda segundos: None) -> FinanzasClient:
    # No-op by default so a persistent transient handler (503, a transport
    # failure) never actually sleeps through the in-pass retry backoff
    # (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R).
    return FinanzasClient(_config(tmp_path), transport=httpx.MockTransport(handler), dormir=dormir)


def _reglas(**overrides: object) -> Reglas:
    base: dict[str, object] = dict(
        desde=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        remitentes=("banco-ejemplo.com",),
        palabras=(),
    )
    base.update(overrides)
    return Reglas(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# `extraer_origen` -- the three tiers (BUZON-REENVIO-RECEPTOR-1)
# ---------------------------------------------------------------------------


def _correo_reenviado_como_adjunto() -> bytes:
    """Tier 1: a `message/rfc822` attachment -- "forward as attachment",
    the shape Gmail's and Outlook's own UI both offer."""
    original = MIMEMultipart()
    original["From"] = "Banco Ejemplo <alertas@banco-ejemplo.com>"
    original["Subject"] = "Aviso de cargo"
    original["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
    original["Message-ID"] = "<original-123@banco-ejemplo.com>"
    original.attach(MIMEText("Se realizo un cargo de $100.", "plain"))
    adjunto = MIMEApplication(b"%PDF-1.4 contenido falso", _subtype="pdf")
    adjunto.add_header("Content-Disposition", "attachment", filename="recibo.pdf")
    original.attach(adjunto)

    exterior = MIMEMultipart()
    exterior["From"] = "carlos@gmail.com"
    exterior["Subject"] = "Fwd: Aviso de cargo"
    exterior["Date"] = "Tue, 01 Dec 2026 10:05:00 +0000"
    exterior["Message-ID"] = "<wrapper-456@gmail.com>"
    exterior.attach(MIMEText("Fijate esto.", "plain"))
    exterior.attach(MIMEMessage(original))
    return exterior.as_bytes()


def test_extrae_el_remitente_del_mensaje_anidado_rfc822() -> None:
    origen = extraer_origen(_correo_reenviado_como_adjunto(), clave_objeto="pendientes/x/1.eml")
    assert origen.remitente == "alertas@banco-ejemplo.com"
    assert origen.asunto == "Aviso de cargo"
    assert origen.id_externo == "<original-123@banco-ejemplo.com>"


def test_extrae_los_adjuntos_del_mensaje_anidado_no_del_envoltorio() -> None:
    origen = extraer_origen(_correo_reenviado_como_adjunto(), clave_objeto="pendientes/x/1.eml")
    assert [a.nombre for a in origen.adjuntos] == ["recibo.pdf"]


def _correo_reenviado_con_bloque_citado(
    *,
    wrapper_message_id: str = "<wrapper-1@gmail.com>",
    wrapper_fecha: str = "Tue, 01 Dec 2026 10:05:00 +0000",
) -> bytes:
    """Tier 2: no separate MIME structure -- a manually forwarded message
    whose own body quotes the original's headers as plain text, Gmail's
    "---------- Forwarded message ---------" shape. `wrapper_message_id`/
    `wrapper_fecha` are THIS SEND's own identity (the wrapper email the
    person just composed and sent), never the original bank email's --
    two different values here, everything else unchanged, is exactly what
    forwarding the same original a second time produces."""
    cuerpo = (
        "Fijate esto\n\n"
        "---------- Forwarded message ---------\n"
        "From: Banco Ejemplo <alertas@banco-ejemplo.com>\n"
        "Date: Tue, 1 Dec 2026 10:00:00 +0000\n"
        "Subject: Aviso de cargo\n"
        "To: carlos@gmail.com\n\n"
        "Se realizo un cargo de $100."
    )
    mensaje = MIMEMultipart()
    mensaje["From"] = "carlos@gmail.com"
    mensaje["Subject"] = "Fwd: Aviso de cargo"
    mensaje["Date"] = wrapper_fecha
    mensaje["Message-ID"] = wrapper_message_id
    # `BUZON-REENVIO-REMITENTE-1`'s own gate (`extraer_remitente_reenvio`)
    # reads this from the OUTER message only -- every test built on this
    # fixture needs an identifiable forwarding mailbox to clear that gate,
    # exactly like `_correo_reenvio_automatico`'s own `X-Forwarded-For`.
    mensaje["X-Forwarded-For"] = "carlos@gmail.com"
    mensaje.attach(MIMEText(cuerpo, "plain"))
    adjunto = MIMEApplication(b"%PDF-1.4 contenido falso", _subtype="pdf")
    adjunto.add_header("Content-Disposition", "attachment", filename="recibo.pdf")
    mensaje.attach(adjunto)
    return mensaje.as_bytes()


def test_extrae_el_remitente_del_bloque_citado_cuando_no_hay_rfc822() -> None:
    origen = extraer_origen(_correo_reenviado_con_bloque_citado(), clave_objeto="pendientes/x/1.eml")
    assert origen.remitente == "alertas@banco-ejemplo.com"
    assert origen.asunto == "Aviso de cargo"


def test_bloque_citado_usa_los_adjuntos_del_mensaje_exterior() -> None:
    origen = extraer_origen(_correo_reenviado_con_bloque_citado(), clave_objeto="pendientes/x/1.eml")
    assert [a.nombre for a in origen.adjuntos] == ["recibo.pdf"]


def test_bloque_citado_extrae_la_fecha_original_no_la_del_envoltorio() -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Y -- the quoted block's own
    `Date:` line (the ORIGINAL's own send time, 10:00) wins over the
    wrapper's own `Date` header (when this forward was actually sent,
    10:05 in this fixture)."""
    origen = extraer_origen(_correo_reenviado_con_bloque_citado(), clave_objeto="pendientes/x/1.eml")
    assert origen.recibido_en == datetime.datetime(2026, 12, 1, 10, 0, 0, tzinfo=datetime.UTC)


def test_bloque_citado_no_usa_el_message_id_del_envoltorio_como_id_externo() -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Y -- the wrapper's own
    `Message-ID` is this ONE send's own identity, never the original
    bank email's; using it as `id_externo` would give two separate
    forwards of the same original two different values, defeating
    Finanzas' own idempotency on that field entirely."""
    origen = extraer_origen(_correo_reenviado_con_bloque_citado(), clave_objeto="pendientes/x/1.eml")
    assert origen.id_externo != "<wrapper-1@gmail.com>"
    assert origen.id_externo.startswith("sin-message-id:")


def test_dos_reenvios_del_mismo_original_con_bloque_citado_producen_el_mismo_id_externo() -> None:
    """The fix, proven directly against `extraer_origen`: two separate
    sends (different wrapper `Message-ID`, different wrapper `Date` --
    exactly what re-forwarding the same email a second time produces) of
    the SAME quoted original now resolve to the SAME `id_externo`, so
    Finanzas' own idempotency on that field can catch the repeat."""
    primero = extraer_origen(
        _correo_reenviado_con_bloque_citado(
            wrapper_message_id="<wrapper-1@gmail.com>", wrapper_fecha="Tue, 01 Dec 2026 10:05:00 +0000"
        ),
        clave_objeto="pendientes/x/1.eml",
    )
    segundo = extraer_origen(
        _correo_reenviado_con_bloque_citado(
            wrapper_message_id="<wrapper-2@gmail.com>", wrapper_fecha="Tue, 01 Dec 2026 11:30:00 +0000"
        ),
        clave_objeto="pendientes/x/2.eml",
    )
    assert primero.id_externo == segundo.id_externo


def test_dos_bloques_citados_con_fecha_original_distinta_no_comparten_id_externo() -> None:
    """The negative check the fix must also earn: two REAL, distinct bank
    emails (a different ORIGINAL `Date:` line inside the quoted block)
    forwarded through the same quoted-block shape must never collide onto
    the same `id_externo` -- a second genuine transaction must never be
    silently treated as a duplicate of the first."""

    def _con_fecha_original(fecha_original: str) -> bytes:
        cuerpo = (
            "Fijate esto\n\n"
            "---------- Forwarded message ---------\n"
            "From: Banco Ejemplo <alertas@banco-ejemplo.com>\n"
            f"Date: {fecha_original}\n"
            "Subject: Aviso de cargo\n"
            "To: carlos@gmail.com\n\n"
            "Se realizo un cargo de $100."
        )
        mensaje = MIMEMultipart()
        mensaje["From"] = "carlos@gmail.com"
        mensaje["Subject"] = "Fwd: Aviso de cargo"
        mensaje["Date"] = "Tue, 01 Dec 2026 10:05:00 +0000"
        mensaje.attach(MIMEText(cuerpo, "plain"))
        return mensaje.as_bytes()

    primero = extraer_origen(
        _con_fecha_original("Tue, 1 Dec 2026 10:00:00 +0000"), clave_objeto="pendientes/x/1.eml"
    )
    segundo = extraer_origen(
        _con_fecha_original("Wed, 2 Dec 2026 09:00:00 +0000"), clave_objeto="pendientes/x/2.eml"
    )
    assert primero.id_externo != segundo.id_externo


def _correo_reenvio_automatico(remitente_reenvio: str = "carlos@gmail.com") -> bytes:
    """Tier 3: Gmail's/Outlook's own AUTO-forward, which keeps the
    original sender's own headers on the message it actually delivers --
    no nested structure, no quoted block needed. Carries Gmail's own
    `X-Forwarded-For` (BUZON-REENVIO-REMITENTE-1's own forwarding-mailbox
    signal, `extraer_remitente_reenvio`) so every test built on this
    fixture has an identifiable forwarding mailbox to check against
    Cuenta Duna's own gate -- `remitente_reenvio=""` omits the header
    entirely, for the tests that need that absence."""
    mensaje = MIMEMultipart()
    mensaje["From"] = "Banco Ejemplo <alertas@banco-ejemplo.com>"
    mensaje["Subject"] = "Aviso de cargo"
    mensaje["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
    mensaje["Message-ID"] = "<original-789@banco-ejemplo.com>"
    if remitente_reenvio:
        mensaje["X-Forwarded-For"] = remitente_reenvio
    mensaje.attach(MIMEText("Se realizo un cargo de $100.", "plain"))
    return mensaje.as_bytes()


def test_mensaje_reenviado_automaticamente_usa_sus_propios_encabezados() -> None:
    origen = extraer_origen(_correo_reenvio_automatico(), clave_objeto="pendientes/x/1.eml")
    assert origen.remitente == "alertas@banco-ejemplo.com"
    assert origen.asunto == "Aviso de cargo"
    assert origen.id_externo == "<original-789@banco-ejemplo.com>"


def test_sin_message_id_usa_la_clave_del_objeto_como_id_externo() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Subject"] = "sin id"
    origen = extraer_origen(mensaje.as_bytes(), clave_objeto="pendientes/x/unico.eml")
    assert origen.id_externo == "pendientes/x/unico.eml"


def test_fecha_de_encabezado_futura_mas_alla_del_margen_se_descarta_por_la_de_la_clave() -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-U -- a sender's own `Date`
    header claiming this message was received YEARS after Cloudflare's own
    trusted clock already saw it forwarded and stored (the key's own
    timestamp) is provably wrong, not merely implausible, and must never
    reach Finanzas as `recibido_en` -- the trusted key timestamp wins
    instead."""
    mensaje = MIMEText("Se realizo un cargo de $100.", "plain")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Subject"] = "Aviso de cargo"
    mensaje["Date"] = "Wed, 01 Jan 2099 00:00:00 +0000"
    origen = extraer_origen(
        mensaje.as_bytes(), clave_objeto="pendientes/x/20261201T100500123Z-abc.eml"
    )
    assert origen.recibido_en == datetime.datetime(2026, 12, 1, 10, 5, 0, 123000, tzinfo=datetime.UTC)


def test_fecha_de_encabezado_con_pequeno_desfase_de_reloj_se_mantiene() -> None:
    """Ordinary clock skew between a sender's server and Cloudflare's own
    (minutes, not years) must never trip the guard above -- the `Date`
    header still wins, exactly as before this slice."""
    mensaje = MIMEText("Se realizo un cargo de $100.", "plain")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Subject"] = "Aviso de cargo"
    mensaje["Date"] = "Tue, 01 Dec 2026 10:08:00 +0000"
    origen = extraer_origen(
        mensaje.as_bytes(), clave_objeto="pendientes/x/20261201T100500000Z-abc.eml"
    )
    assert origen.recibido_en == datetime.datetime(2026, 12, 1, 10, 8, 0, tzinfo=datetime.UTC)


def test_fecha_de_encabezado_futura_sin_clave_con_marca_confiable_se_mantiene() -> None:
    """With no trusted key timestamp to check against (`_fecha_desde_clave`
    returns `None` for a key that does not carry one -- every test above
    this one in this file uses such a key), the guard has nothing to
    compare against and leaves the `Date` header exactly as it was before
    this slice: this residual gap is named as an open follow-up, not
    guessed at here."""
    mensaje = MIMEText("Se realizo un cargo de $100.", "plain")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Subject"] = "Aviso de cargo"
    mensaje["Date"] = "Wed, 01 Jan 2099 00:00:00 +0000"
    origen = extraer_origen(mensaje.as_bytes(), clave_objeto="pendientes/x/sin-marca.eml")
    assert origen.recibido_en == datetime.datetime(2099, 1, 1, tzinfo=datetime.UTC)


def test_fecha_de_encabezado_pasada_mas_alla_del_margen_se_descarta_por_la_de_la_clave() -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AL -- `-U`'s own follow-up #2:
    a sender's clock stuck at (or near) the Unix epoch is exactly as
    implausible, next to the object's own trusted upload time, as a
    far-future header is -- the trusted key timestamp wins instead,
    exactly like the far-future case."""
    mensaje = MIMEText("Se realizo un cargo de $100.", "plain")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Subject"] = "Aviso de cargo"
    mensaje["Date"] = "Thu, 01 Jan 1970 00:00:00 +0000"
    origen = extraer_origen(
        mensaje.as_bytes(), clave_objeto="pendientes/x/20261201T100500123Z-abc.eml"
    )
    assert origen.recibido_en == datetime.datetime(2026, 12, 1, 10, 5, 0, 123000, tzinfo=datetime.UTC)
    assert origen.id_externo == "pendientes/x/20261201T100500123Z-abc.eml"


def test_fecha_de_encabezado_pasada_dentro_del_margen_se_mantiene() -> None:
    """A header a few years old, well inside `MARGEN_RELOJ_PASADO`, is left
    exactly as before this slice: the header still wins, no false positive
    on a plausible (if unusual) old forward."""
    mensaje = MIMEText("Se realizo un cargo de $100.", "plain")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Subject"] = "Aviso de cargo"
    mensaje["Date"] = "Tue, 01 Dec 2020 10:00:00 +0000"
    origen = extraer_origen(
        mensaje.as_bytes(), clave_objeto="pendientes/x/20261201T100500000Z-abc.eml"
    )
    assert origen.recibido_en == datetime.datetime(2020, 12, 1, 10, 0, 0, tzinfo=datetime.UTC)


def test_fecha_de_encabezado_pasada_sin_clave_con_marca_confiable_se_mantiene() -> None:
    """With no trusted key timestamp to check against, the guard has
    nothing to compare and leaves the far-past header exactly as it was
    before this slice -- the same residual gap the far-future case already
    documents above."""
    mensaje = MIMEText("Se realizo un cargo de $100.", "plain")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Subject"] = "Aviso de cargo"
    mensaje["Date"] = "Thu, 01 Jan 1970 00:00:00 +0000"
    origen = extraer_origen(mensaje.as_bytes(), clave_objeto="pendientes/x/sin-marca.eml")
    assert origen.recibido_en == datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC)


def test_charset_de_cuerpo_desconocido_no_bloquea_la_extraccion() -> None:
    """A `Content-Type` `charset` parameter that is not a codec Python
    recognises (a typo, or a name this client has simply never seen) must
    never crash `extraer_origen`: before this slice `crudo.decode(charset,
    ...)` raised `LookupError` straight out of `_adjuntos_y_cuerpo`/
    `_primer_cuerpo`, uncaught anywhere in `ejecutar_pasada_reenvio`'s own
    per-object loop (it only ever catches `R2Error`), which stopped the
    WHOLE pass on this one object and, since it is never moved out of
    `pendientes/` on that path, retried and failed identically on every
    future pass -- the whole token's queue wedged behind it forever."""
    mensaje = MIMEText("Se realizo un cargo de $100 en tu cuenta.", "plain", _charset="utf-8")
    mensaje.set_param("charset", "bogus-charset-xyz")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Subject"] = "Aviso de cargo"
    origen = extraer_origen(mensaje.as_bytes(), clave_objeto="pendientes/x/1.eml")
    assert origen.cuerpo_texto == "Se realizo un cargo de $100 en tu cuenta."


def test_charset_de_asunto_codificado_desconocido_no_bloquea_la_extraccion() -> None:
    """Same gap, the RFC 2047 encoded-word form: `=?<charset>?Q?...?=`'s
    own `<charset>` is read straight off the header by `email.header.
    decode_header`, never validated, and fed to the same `.decode(...)`
    this slice now guards everywhere in this module."""
    crudo = (
        b"From: alertas@banco-ejemplo.com\r\n"
        b"Subject: =?bogus-charset-xyz?Q?Aviso_de_cargo?=\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Se realizo un cargo."
    )
    origen = extraer_origen(crudo, clave_objeto="pendientes/x/1.eml")
    assert origen.asunto == "Aviso de cargo"


# ---------------------------------------------------------------------------
# `extraer_remitente_reenvio` -- the forwarding mailbox, never the bank
# (BUZON-REENVIO-REMITENTE-1)
# ---------------------------------------------------------------------------


def test_extrae_remitente_reenvio_de_resent_from() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Resent-From"] = "Carlos <carlos@gmail.com>"
    assert extraer_remitente_reenvio(mensaje.as_bytes()) == "carlos@gmail.com"


def test_extrae_remitente_reenvio_de_x_forwarded_for_si_no_hay_resent_from() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["X-Forwarded-For"] = "carlos@gmail.com"
    assert extraer_remitente_reenvio(mensaje.as_bytes()) == "carlos@gmail.com"


def test_extrae_remitente_reenvio_del_return_path_como_ultimo_recurso() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Return-Path"] = "<carlos@gmail.com>"
    assert extraer_remitente_reenvio(mensaje.as_bytes()) == "carlos@gmail.com"


def test_resent_from_tiene_prioridad_sobre_los_otros_dos() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["Resent-From"] = "carlos@gmail.com"
    mensaje["X-Forwarded-For"] = "otra-cuenta@gmail.com"
    mensaje["Return-Path"] = "<otra-mas@gmail.com>"
    assert extraer_remitente_reenvio(mensaje.as_bytes()) == "carlos@gmail.com"


def test_x_forwarded_for_tiene_prioridad_sobre_return_path() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    mensaje["X-Forwarded-For"] = "carlos@gmail.com"
    mensaje["Return-Path"] = "<otra-cuenta@gmail.com>"
    assert extraer_remitente_reenvio(mensaje.as_bytes()) == "carlos@gmail.com"


def test_sin_ningun_encabezado_de_reenvio_devuelve_cadena_vacia() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    assert extraer_remitente_reenvio(mensaje.as_bytes()) == ""


# ---------------------------------------------------------------------------
# Gmail's own forwarding-confirmation message
# ---------------------------------------------------------------------------


def test_reconoce_el_remitente_de_confirmacion_de_gmail() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "forwarding-noreply@google.com"
    assert es_confirmacion_gmail(mensaje.as_bytes()) is True


def test_un_remitente_distinto_no_es_confirmacion_de_gmail() -> None:
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alertas@banco-ejemplo.com"
    assert es_confirmacion_gmail(mensaje.as_bytes()) is False


def test_extrae_el_codigo_de_confirmacion_del_cuerpo_en_espanol() -> None:
    mensaje = MIMEText(
        "Se solicito reenviar correo a tu direccion. "
        "Codigo de confirmacion: 123456789. "
        "Si no reconoces esto, ignora este mensaje."
    )
    mensaje["From"] = "forwarding-noreply@google.com"
    assert extraer_codigo_confirmacion_gmail(mensaje.as_bytes()) == "123456789"


def test_extrae_el_codigo_de_confirmacion_del_cuerpo_en_espanol_con_tildes() -> None:
    mensaje = MIMEText("Código de confirmación: 123456789.")
    mensaje["From"] = "forwarding-noreply@google.com"
    assert extraer_codigo_confirmacion_gmail(mensaje.as_bytes()) == "123456789"


def test_extrae_el_codigo_de_confirmacion_del_cuerpo_en_ingles() -> None:
    mensaje = MIMEText(
        "You requested to forward your mail. "
        "Confirmation code: 987654321. "
        "If you did not request this, ignore this email."
    )
    mensaje["From"] = "forwarding-noreply@google.com"
    assert extraer_codigo_confirmacion_gmail(mensaje.as_bytes()) == "987654321"


def test_extrae_el_codigo_de_confirmacion_del_asunto_si_no_esta_en_el_cuerpo() -> None:
    mensaje = MIMEText("ver el enlace para confirmar el reenvio")
    mensaje["From"] = "forwarding-noreply@google.com"
    mensaje["Subject"] = "Confirmation code: 123456789"
    assert extraer_codigo_confirmacion_gmail(mensaje.as_bytes()) == "123456789"


def test_un_numero_largo_dentro_de_una_url_nunca_se_toma_como_codigo() -> None:
    mensaje = MIMEText(
        "Confirma el reenvio visitando "
        "https://mail-settings.google.com/mail/vf-123456789012345 "
        "en los proximos tres dias."
    )
    mensaje["From"] = "forwarding-noreply@google.com"
    assert extraer_codigo_confirmacion_gmail(mensaje.as_bytes()) is None


def test_fallback_al_digito_mas_largo_fuera_de_una_url_si_no_hay_etiqueta() -> None:
    mensaje = MIMEText(
        "Visita https://mail-settings.google.com/mail/vf-123456789012345 "
        "o usa este numero sin etiqueta: 987654321 para confirmar."
    )
    mensaje["From"] = "forwarding-noreply@google.com"
    assert extraer_codigo_confirmacion_gmail(mensaje.as_bytes()) == "987654321"


def test_sin_codigo_en_el_cuerpo_devuelve_none() -> None:
    mensaje = MIMEText("no hay ningun codigo aqui")
    mensaje["From"] = "forwarding-noreply@google.com"
    assert extraer_codigo_confirmacion_gmail(mensaje.as_bytes()) is None


def test_extrae_el_enlace_de_confirmacion_mail_settings() -> None:
    mensaje = MIMEText(
        "Confirmation code: 123456789. "
        "Click here to confirm: https://mail-settings.google.com/mail/vf-abc123."
    )
    mensaje["From"] = "forwarding-noreply@google.com"
    assert (
        extraer_enlace_confirmacion_gmail(mensaje.as_bytes())
        == "https://mail-settings.google.com/mail/vf-abc123"
    )


def test_extrae_el_enlace_de_confirmacion_mail_google_com() -> None:
    mensaje = MIMEText(
        "Codigo de confirmacion: 123456789. "
        "Confirma aqui: https://mail.google.com/mail/vf-xyz789?hl=es"
    )
    mensaje["From"] = "forwarding-noreply@google.com"
    assert (
        extraer_enlace_confirmacion_gmail(mensaje.as_bytes())
        == "https://mail.google.com/mail/vf-xyz789?hl=es"
    )


def test_sin_enlace_de_confirmacion_devuelve_none() -> None:
    mensaje = MIMEText("Codigo de confirmacion: 123456789. Sin ningun enlace aqui.")
    mensaje["From"] = "forwarding-noreply@google.com"
    assert extraer_enlace_confirmacion_gmail(mensaje.as_bytes()) is None


# ---------------------------------------------------------------------------
# `ejecutar_pasada_reenvio` -- matching, posting, moving
# ---------------------------------------------------------------------------


def test_un_mensaje_que_coincide_se_reenvia_y_se_mueve_a_procesados(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    cuenta = FakeCuenta()
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=cuenta, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert cuenta.llamadas_remitente == ["carlos@gmail.com"]
    assert resultado.contadores.vistos == 1
    assert resultado.contadores.reenviados == 1
    assert resultado.motivo is None
    assert r2.movimientos == [(clave, f"procesados/{_TOKEN}/1.eml")]
    assert clave not in r2.objetos


def test_un_mensaje_duplicado_tambien_se_mueve_a_procesados(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    finanzas = _finanzas(
        lambda request: httpx.Response(200, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=FakeCuenta(), reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.contadores.duplicados == 1
    assert r2.movimientos == [(clave, f"procesados/{_TOKEN}/1.eml")]


def test_dos_envios_del_mismo_reenvio_citado_dedupe_en_finanzas_no_doble_posteo(tmp_path) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Y, end to end: two R2
    objects standing in for two separate SENDS of the same original
    (quoted-block tier -- not "forward as attachment") -- a real-world
    "not sure the first one worked" repeat -- now resolve to the SAME
    `id_externo`, so a real Finanzas' own idempotency (simulated here the
    same way `tests/test_sincronizar.py`'s own `finanzas_real_simulada`
    already does: 201 the first time an `id_externo` is seen, 200 every
    time after) reports the second one `duplicated` instead of posting
    the same charge twice."""
    clave_1 = f"pendientes/{_TOKEN}/1.eml"
    clave_2 = f"pendientes/{_TOKEN}/2.eml"
    r2 = FakeR2(
        {
            clave_1: _correo_reenviado_con_bloque_citado(
                wrapper_message_id="<wrapper-1@gmail.com>",
                wrapper_fecha="Tue, 01 Dec 2026 10:05:00 +0000",
            ),
            clave_2: _correo_reenviado_con_bloque_citado(
                wrapper_message_id="<wrapper-2@gmail.com>",
                wrapper_fecha="Tue, 01 Dec 2026 11:30:00 +0000",
            ),
        }
    )
    almacenados: set[str] = set()

    def finanzas_real_simulada(request: httpx.Request) -> httpx.Response:
        coincidencia = re.search(
            r'name="meta"\r\n\r\n(.*?)\r\n--', request.read().decode("utf-8"), re.DOTALL
        )
        assert coincidencia is not None
        id_externo = json.loads(coincidencia.group(1))["id_externo"]
        ya_estaba = id_externo in almacenados
        almacenados.add(id_externo)
        return httpx.Response(200 if ya_estaba else 201, json={"id": "e", "adjuntos_omitidos": 0})

    finanzas = _finanzas(finanzas_real_simulada, tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=FakeCuenta(),
        reglas=_reglas(),
        token=_TOKEN,
    )
    finanzas.cerrar()

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.duplicados == 1
    assert len(almacenados) == 1


def test_finanzas_reporta_adjunto_omitido_en_reenvio_se_cuenta(tmp_path) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N -- same wire field,
    `reenvio`'s own twin of the ordinary-source test: Finanzas' `201` can
    report `adjuntos_omitidos > 0` for an entry it still stored."""
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    cuenta = FakeCuenta()
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 1}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=cuenta, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.adjuntos_omitidos_por_finanzas == 1


def test_adjuntos_descartados_por_razon_se_propagan_en_reenvio(tmp_path) -> None:
    """BUZON-ADJUNTO-DESCARTADO-RAZON-1 -- the `reenvio` source posts
    through the same `adjuntos.empacar`; its own breakdown counters must
    be wired too, not just the ordinary sources'."""
    mensaje = MIMEMultipart()
    mensaje["From"] = "Banco Ejemplo <alertas@banco-ejemplo.com>"
    mensaje["Subject"] = "Aviso de cargo"
    mensaje["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
    mensaje["Message-ID"] = "<original-999@banco-ejemplo.com>"
    mensaje["X-Forwarded-For"] = "carlos@gmail.com"
    mensaje.attach(MIMEText("Se realizo un cargo de $100.", "plain"))
    adjunto_desconocido = MIMEApplication(b"no reconocible", _subtype="octet-stream")
    adjunto_desconocido.add_header("Content-Disposition", "attachment", filename="misterio.bin")
    mensaje.attach(adjunto_desconocido)

    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: mensaje.as_bytes()})
    cuenta = FakeCuenta()
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=cuenta, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.contadores.reenviados == 1
    assert resultado.contadores.adjuntos_descartados == 1
    assert resultado.contadores.adjuntos_descartados_por_tipo == 1
    assert resultado.contadores.adjuntos_descartados_por_tamano == 0
    assert resultado.contadores.adjuntos_descartados_por_cantidad == 0
    assert resultado.contadores.adjuntos_descartados_por_cuerpo == 0


def test_un_mensaje_que_no_coincide_se_descarta_sin_llamar_a_finanzas(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    mensaje = MIMEText("cuerpo")
    mensaje["From"] = "alguien@no-es-un-banco.com"
    mensaje["Subject"] = "hola"
    r2 = FakeR2({clave: mensaje.as_bytes()})
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        return httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0})

    finanzas = _finanzas(handler, tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=None, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert llamadas == []
    assert resultado.contadores.omitidos_por_reglas == 1
    assert r2.movimientos == [(clave, f"descartados/{_TOKEN}/1.eml")]


def test_un_mensaje_con_pdf_que_no_coincide_marca_el_contador_de_riesgo(tmp_path) -> None:
    mensaje = MIMEMultipart()
    mensaje["From"] = "alguien@banco-nuevo-sin-configurar.com"
    mensaje["Subject"] = "tu resumen del mes"
    mensaje.attach(MIMEText("cuerpo", "plain"))
    adjunto = MIMEApplication(b"%PDF-1.4 contenido falso", _subtype="pdf")
    adjunto.add_header("Content-Disposition", "attachment", filename="resumen.pdf")
    mensaje.attach(adjunto)

    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: mensaje.as_bytes()})
    finanzas = _finanzas(lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=None, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.contadores.omitidos_por_reglas == 1
    assert resultado.contadores.omitidos_por_reglas_con_adjunto_financiero == 1
    assert r2.movimientos == [(clave, f"descartados/{_TOKEN}/1.eml")]


def test_un_error_transitorio_de_finanzas_detiene_la_pasada_y_no_mueve_el_objeto(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    finanzas = _finanzas(lambda request: httpx.Response(503), tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=FakeCuenta(), reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.detenida_por_error_transitorio is True
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- the Finanzas-specific
    # flag `alerta.py`'s new per-source marker reads.
    assert resultado.detenida_por_error_transitorio_finanzas is True
    assert resultado.motivo == "finanzas enviar http=503"
    assert r2.movimientos == []
    assert clave in r2.objetos


def test_un_rechazo_permanente_detiene_la_pasada(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    finanzas = _finanzas(lambda request: httpx.Response(403), tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=FakeCuenta(), reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.detenida_por_rechazo_permanente is True
    assert r2.movimientos == []


# ---------------------------------------------------------------------------
# BUZON-VARIAS-PERSONAS-1 -- `obtener_asercion`/`sub_cuenta` threaded
# through, and the two new estados `enviar_entrada` only returns under an
# assertion credential.
# ---------------------------------------------------------------------------


def test_usuario_no_existe_detiene_sin_mover_el_objeto(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    finanzas = _finanzas(
        lambda request: httpx.Response(404, json={"detail": "x", "motivo": "usuario_no_existe"}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=FakeCuenta(),
        reglas=_reglas(),
        token=_TOKEN,
        obtener_asercion=lambda: "jwt-persona",
    )
    finanzas.cerrar()

    assert resultado.detenida_por_usuario_no_existe is True
    assert resultado.detenida_por_rechazo_permanente is False
    assert resultado.motivo == "cuenta/finanzas usuario_no_existe http=404"
    assert r2.movimientos == []


def test_cuenta_rechazo_cliente_detiene_sin_mover_el_objeto(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    finanzas = _finanzas(lambda request: httpx.Response(500), tmp_path)

    def obtener_asercion() -> str:
        raise CuentaPullError(paso="aserciones", http_status=422)

    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=FakeCuenta(),
        reglas=_reglas(),
        token=_TOKEN,
        obtener_asercion=obtener_asercion,
    )
    finanzas.cerrar()

    assert resultado.detenida_por_cuenta_rechazo_cliente is True
    assert resultado.motivo == "cuenta rechazo_cliente http=422"
    assert r2.movimientos == []


def test_sub_cuenta_se_pasa_a_la_confirmacion_de_gmail_y_al_gate_de_remitente(tmp_path) -> None:
    sub_visto: list[str | None] = []

    class _CuentaConSub(FakeCuenta):
        def enviar_confirmacion_reenvio(self, *, codigo, desde, sub=None):
            sub_visto.append(sub)
            return super().enviar_confirmacion_reenvio(codigo=codigo, desde=desde, sub=sub)

        def consultar_remitente_reenvio(self, *, remitente, sub=None):
            sub_visto.append(sub)
            return super().consultar_remitente_reenvio(remitente=remitente, sub=sub)

    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=_CuentaConSub(),
        reglas=_reglas(),
        token=_TOKEN,
        sub_cuenta="sub-persona-b",
    )
    finanzas.cerrar()

    assert sub_visto == ["sub-persona-b"]


def test_objeto_con_dato_ilegible_se_descarta_sin_bloquear_los_demas(tmp_path, monkeypatch) -> None:
    """BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D -- the SAME structural
    guarantee `sincronizar.ejecutar_pasada` now gives every other source:
    an exception this module's own census did not name individually (a
    future one included) must skip and count only the ONE object it hit,
    moving it to `descartados/` rather than wedging the whole token's queue
    behind it, and leave every other queued object untouched."""
    clave_mala = f"pendientes/{_TOKEN}/1.eml"
    clave_buena = f"pendientes/{_TOKEN}/2.eml"
    r2 = FakeR2(
        {
            clave_mala: _correo_reenvio_automatico(remitente_reenvio="malo@gmail.com"),
            clave_buena: _correo_reenvio_automatico(remitente_reenvio="bueno@gmail.com"),
        }
    )

    import duna_buzon.reenvio as modulo_reenvio

    original = modulo_reenvio.extraer_remitente_reenvio

    def _falla_para_el_objeto_malo(mensaje_crudo: bytes) -> str:
        if b"malo@gmail.com" in mensaje_crudo:
            raise RuntimeError("dato de proveedor ilegible")
        return original(mensaje_crudo)

    monkeypatch.setattr(modulo_reenvio, "extraer_remitente_reenvio", _falla_para_el_objeto_malo)

    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=FakeCuenta(), reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.contadores.vistos == 2
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.contadores.reenviados == 1
    assert resultado.detenida_por_error_transitorio is False
    assert resultado.detenida_por_rechazo_permanente is False
    assert (clave_mala, f"descartados/{_TOKEN}/1.eml") in r2.movimientos
    assert (clave_buena, f"procesados/{_TOKEN}/2.eml") in r2.movimientos


def test_varios_objetos_se_procesan_en_la_misma_pasada(tmp_path) -> None:
    r2 = FakeR2(
        {
            f"pendientes/{_TOKEN}/1.eml": _correo_reenvio_automatico(),
            f"pendientes/{_TOKEN}/2.eml": _correo_reenvio_automatico(),
        }
    )
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=FakeCuenta(), reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.contadores.vistos == 2
    assert resultado.contadores.reenviados == 2


def test_solo_lista_el_prefijo_del_propio_token(tmp_path) -> None:
    otro_token = "0123456789abcdefghjkmnpq"
    r2 = FakeR2(
        {
            f"pendientes/{_TOKEN}/1.eml": _correo_reenvio_automatico(),
            f"pendientes/{otro_token}/1.eml": _correo_reenvio_automatico(),
        }
    )
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=FakeCuenta(), reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.contadores.vistos == 1
    assert f"pendientes/{otro_token}/1.eml" in r2.objetos


# ---------------------------------------------------------------------------
# BUZON-REENVIO-PROGRESO-OPERADOR-1 -- the SAME mechanism `sincronizar.
# ejecutar_pasada` already gives every other source, wired into this
# source's own loop: whichever threshold (message count, elapsed seconds)
# this pass crosses first since the last call, counts only, never on an
# ordinary short pass.
# ---------------------------------------------------------------------------


def test_progreso_no_se_llama_en_una_pasada_de_reenvio_corta(tmp_path) -> None:
    r2 = FakeR2({f"pendientes/{_TOKEN}/{i}.eml": _correo_reenvio_automatico() for i in range(5)})
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    llamadas: list[int] = []

    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=FakeCuenta(),
        reglas=_reglas(),
        token=_TOKEN,
        progreso=lambda c: llamadas.append(c.vistos),
    )
    finanzas.cerrar()

    assert resultado.contadores.vistos == 5
    assert llamadas == []


def test_progreso_de_reenvio_se_llama_al_cruzar_el_umbral_de_mensajes(tmp_path) -> None:
    """`LIMITE_OBJETOS_POR_PASADA` (200) is itself the message-count
    threshold (`PROGRESO_CADA_N_MENSAJES`), so a full pass crosses it
    exactly once, on the very last object -- still proof the SAME
    threshold this source now shares with every other one actually fires,
    with real counts (seen/forwarded/duplicates) in the callback's own
    argument."""
    r2 = FakeR2({f"pendientes/{_TOKEN}/{i}.eml": _correo_reenvio_automatico() for i in range(200)})
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    llamadas: list[tuple[int, int, int]] = []

    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=FakeCuenta(),
        reglas=_reglas(),
        token=_TOKEN,
        progreso=lambda c: llamadas.append((c.vistos, c.reenviados, c.duplicados)),
    )
    finanzas.cerrar()

    assert resultado.contadores.vistos == 200
    assert resultado.contadores.reenviados == 200
    assert llamadas == [(200, 200, 0)]


def test_progreso_de_reenvio_se_llama_al_cruzar_el_umbral_de_tiempo(tmp_path) -> None:
    """Far under the message-count threshold (10 objects, not 200) --
    only a fake clock that advances 35 simulated seconds per check can
    cross the 60-second threshold, proving the SECOND half of "whichever
    comes first" independently of the first test's message-count path."""
    r2 = FakeR2({f"pendientes/{_TOKEN}/{i}.eml": _correo_reenvio_automatico() for i in range(10)})
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    llamadas: list[int] = []
    reloj_estado = {"segundos": 0.0}

    def reloj_falso() -> float:
        reloj_estado["segundos"] += 35.0
        return reloj_estado["segundos"]

    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=FakeCuenta(),
        reglas=_reglas(),
        token=_TOKEN,
        progreso=lambda c: llamadas.append(c.vistos),
        reloj=reloj_falso,
    )
    finanzas.cerrar()

    assert resultado.contadores.vistos == 10
    assert llamadas == [2, 4, 6, 8, 10]


def test_progreso_de_reenvio_nunca_incluye_contenido(tmp_path, capsys) -> None:
    """The callback's own argument is a `Contadores` dataclass -- counts
    only, structurally incapable of carrying a sender, subject, body or
    object key -- but this proves it end to end anyway: every object here
    carries a unique marker in its forwarded-from sender, and the marker
    never reaches anything printed from inside the progress callback."""
    marcador = "MARCADOR-PROGRESO-REENVIO-7c1f3a"
    r2 = FakeR2(
        {
            f"pendientes/{_TOKEN}/{i}.eml": _correo_reenvio_automatico(f"{marcador}@gmail.com")
            for i in range(205)
        }
    )
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )

    def _progreso(contadores) -> None:  # type: ignore[no-untyped-def]
        print(f"progreso vistos={contadores.vistos}")

    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=FakeCuenta(),
        reglas=_reglas(),
        token=_TOKEN,
        progreso=_progreso,
    )
    finanzas.cerrar()

    assert resultado.contadores.vistos == 200  # capped at LIMITE_OBJETOS_POR_PASADA
    salida = capsys.readouterr()
    assert "progreso vistos=200" in salida.out
    assert marcador not in salida.out


# ---------------------------------------------------------------------------
# The "who may post" gate (BUZON-REENVIO-REMITENTE-1) --
# `/servicio/fuentes/{sub}/reenvio/remitente`
# ---------------------------------------------------------------------------


def test_remitente_por_confirmar_no_postea_y_el_objeto_queda_pendiente(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico("otra-cuenta@gmail.com")})
    cuenta = FakeCuenta(estado_remitente="por_confirmar")
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        return httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0})

    finanzas = _finanzas(handler, tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=cuenta, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert cuenta.llamadas_remitente == ["otra-cuenta@gmail.com"]
    assert llamadas == []  # never reaches Finanzas
    assert resultado.contadores.omitidos_por_confirmar == 1
    assert resultado.contadores.reenviados == 0
    assert resultado.motivo is None
    assert r2.movimientos == []
    assert clave in r2.objetos  # left pending, never discarded


def test_cuenta_inalcanzable_en_el_gate_de_remitente_detiene_la_pasada_sin_postear(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico("carlos@gmail.com")})
    cuenta = FakeCuenta(falla_remitente=True)
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        return httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0})

    finanzas = _finanzas(handler, tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=cuenta, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert llamadas == []
    assert resultado.detenida_por_error_transitorio is True
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- this is CUENTA being
    # unreachable, not Finanzas, so the Finanzas-specific flag must stay
    # clear.
    assert resultado.detenida_por_error_transitorio_finanzas is False
    assert resultado.motivo == "cuenta remitente http=503"
    assert r2.movimientos == []
    assert clave in r2.objetos


def test_sin_cliente_cuenta_un_mensaje_que_coincide_no_postea_y_queda_pendiente(tmp_path) -> None:
    """A `reenvio` source with no Cuenta Duna configured at all cannot
    check the gate -- fails exactly as closed as an unreachable Cuenta."""
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico("carlos@gmail.com")})
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        return httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0})

    finanzas = _finanzas(handler, tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=None, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert llamadas == []
    assert resultado.detenida_por_error_transitorio is True
    assert resultado.detenida_por_error_transitorio_finanzas is False
    assert resultado.motivo == "cuenta remitente error=no_configurado"
    assert r2.movimientos == []
    assert clave in r2.objetos


def test_sin_remitente_de_reenvio_identificable_queda_pendiente_sin_llamar_a_cuenta(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico("")})  # no forwarding header at all
    cuenta = FakeCuenta()
    finanzas = _finanzas(
        lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )

    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=cuenta, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert cuenta.llamadas_remitente == []  # never called with an empty remitente
    assert resultado.contadores.omitidos_por_confirmar == 1
    assert r2.movimientos == []
    assert clave in r2.objetos


# ---------------------------------------------------------------------------
# Gmail confirmation handled before the normal matcher
# ---------------------------------------------------------------------------


def test_confirmacion_de_gmail_se_posta_a_cuenta_y_se_descarta(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    mensaje = MIMEText("Codigo de confirmacion: 987654321.")
    mensaje["From"] = "forwarding-noreply@google.com"
    r2 = FakeR2({clave: mensaje.as_bytes()})
    cuenta = FakeCuenta()
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        return httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0})

    finanzas = _finanzas(handler, tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=cuenta, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert cuenta.llamadas == [("987654321", _TOKEN)]
    assert llamadas == []  # never reaches Finanzas -- it is not a bank entry
    assert resultado.confirmaciones_gmail == 1
    assert r2.movimientos == [(clave, f"descartados/{_TOKEN}/1.eml")]


def test_si_cuenta_rechaza_la_confirmacion_el_objeto_queda_pendiente_para_reintentar(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    mensaje = MIMEText("Codigo de confirmacion: 987654321.")
    mensaje["From"] = "forwarding-noreply@google.com"
    r2 = FakeR2({clave: mensaje.as_bytes()})
    cuenta = FakeCuenta(falla=True)
    finanzas = _finanzas(lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path)

    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=cuenta, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert cuenta.llamadas == [("987654321", _TOKEN)]
    assert resultado.confirmaciones_gmail == 0
    assert r2.movimientos == []
    assert clave in r2.objetos  # left for the next pass to retry


def test_sin_cliente_cuenta_la_confirmacion_se_descarta_sin_postear(tmp_path) -> None:
    clave = f"pendientes/{_TOKEN}/1.eml"
    mensaje = MIMEText("Codigo de confirmacion: 987654321.")
    mensaje["From"] = "forwarding-noreply@google.com"
    r2 = FakeR2({clave: mensaje.as_bytes()})
    finanzas = _finanzas(lambda request: httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path)

    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=None, reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.confirmaciones_gmail == 1
    assert r2.movimientos == [(clave, f"descartados/{_TOKEN}/1.eml")]


# ---------------------------------------------------------------------------
# Idempotency on re-run
# ---------------------------------------------------------------------------


def test_el_token_de_prueba_reservado_nunca_llega_a_finanzas(tmp_path) -> None:
    """BUZON-REENVIO-RUNBOOK-FIX-1 -- the runbook's own manual-test
    address uses this exact token; whatever lands under its own
    `pendientes/` must never reach Finanzas, even though it would match
    every rule."""
    clave = f"pendientes/{TOKEN_PRUEBA_RESERVADO}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico()})
    llamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request.method)
        return httpx.Response(201, json={"id": "e1", "adjuntos_omitidos": 0})

    finanzas = _finanzas(handler, tmp_path)
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2,
        cliente_finanzas=finanzas,
        cliente_cuenta=None,
        reglas=_reglas(),
        token=TOKEN_PRUEBA_RESERVADO,
    )
    finanzas.cerrar()

    assert llamadas == []
    assert resultado.contadores.vistos == 0
    assert r2.movimientos == []
    assert clave in r2.objetos


def test_reprocesar_tras_un_movimiento_parcial_nunca_reenvia_dos_veces(tmp_path) -> None:
    """Simulates a crash between the write and the delete half of
    `mover_objeto`: the object sits at BOTH locations. The next pass's own
    listing only ever looks under `pendientes/`, re-sends it (Finanzas
    answers "duplicated", never "forwarded" again), and this time the move
    completes."""
    clave = f"pendientes/{_TOKEN}/1.eml"
    destino = f"procesados/{_TOKEN}/1.eml"
    r2 = FakeR2({clave: _correo_reenvio_automatico(), destino: _correo_reenvio_automatico()})
    finanzas = _finanzas(
        lambda request: httpx.Response(200, json={"id": "e1", "adjuntos_omitidos": 0}), tmp_path
    )
    resultado = ejecutar_pasada_reenvio(
        cliente_r2=r2, cliente_finanzas=finanzas, cliente_cuenta=FakeCuenta(), reglas=_reglas(), token=_TOKEN
    )
    finanzas.cerrar()

    assert resultado.contadores.duplicados == 1
    assert resultado.contadores.reenviados == 0
    assert clave not in r2.objetos
    assert destino in r2.objetos


# ---------------------------------------------------------------------------
# BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1 -- `eliminar_pendientes_revocado`
# itself, the low-level R2 half; `cli.py`'s own `_limpiar_reenvio_revocados`
# (the 30-day decision and the per-source sweep) is tested in `test_cli.py`.
# ---------------------------------------------------------------------------


def test_elimina_todo_lo_que_queda_bajo_pendientes_del_token() -> None:
    r2 = FakeR2(
        {
            f"pendientes/{_TOKEN}/1.eml": b"uno",
            f"pendientes/{_TOKEN}/2.eml": b"dos",
        }
    )
    eliminados = eliminar_pendientes_revocado(r2, _TOKEN)
    assert eliminados == 2
    assert r2.objetos == {}
    assert sorted(r2.eliminados) == [f"pendientes/{_TOKEN}/1.eml", f"pendientes/{_TOKEN}/2.eml"]


def test_nunca_toca_procesados_ni_descartados_del_mismo_token() -> None:
    r2 = FakeR2(
        {
            f"pendientes/{_TOKEN}/1.eml": b"uno",
            f"procesados/{_TOKEN}/2.eml": b"dos",
            f"descartados/{_TOKEN}/3.eml": b"tres",
        }
    )
    eliminados = eliminar_pendientes_revocado(r2, _TOKEN)
    assert eliminados == 1
    assert f"procesados/{_TOKEN}/2.eml" in r2.objetos
    assert f"descartados/{_TOKEN}/3.eml" in r2.objetos


def test_nunca_toca_el_pendientes_de_otro_token() -> None:
    otro_token = "0123456789abcdefghjkmnpq"
    r2 = FakeR2(
        {
            f"pendientes/{_TOKEN}/1.eml": b"uno",
            f"pendientes/{otro_token}/1.eml": b"de otro",
        }
    )
    eliminados = eliminar_pendientes_revocado(r2, _TOKEN)
    assert eliminados == 1
    assert f"pendientes/{otro_token}/1.eml" in r2.objetos


def test_sin_nada_pendiente_no_elimina_nada() -> None:
    r2 = FakeR2({})
    assert eliminar_pendientes_revocado(r2, _TOKEN) == 0
    assert r2.eliminados == []


def test_llama_cada_eliminacion_una_vez_por_objeto_eliminado() -> None:
    r2 = FakeR2(
        {
            f"pendientes/{_TOKEN}/1.eml": b"uno",
            f"pendientes/{_TOKEN}/2.eml": b"dos",
        }
    )
    llamadas = []
    eliminar_pendientes_revocado(r2, _TOKEN, cada_eliminacion=lambda: llamadas.append(1))
    assert llamadas == [1, 1]


def test_un_error_de_r2_al_eliminar_propaga_y_lo_ya_eliminado_queda_eliminado() -> None:
    class R2QueFallaEnElSegundo(FakeR2):
        def eliminar_objeto(self, clave: str) -> None:
            if len(self.eliminados) == 1:
                raise R2Error("eliminar", http_status=500)
            super().eliminar_objeto(clave)

    r2 = R2QueFallaEnElSegundo(
        {
            f"pendientes/{_TOKEN}/1.eml": b"uno",
            f"pendientes/{_TOKEN}/2.eml": b"dos",
        }
    )
    try:
        eliminar_pendientes_revocado(r2, _TOKEN)
        raise AssertionError("expected R2Error")
    except R2Error:
        pass
    assert len(r2.eliminados) == 1
    assert len(r2.objetos) == 1
