"""The `reenvio` source's own pass -- `contracts/reenvio-entrada-v1.md`'s
"buzon timer" half: for one person's forwarding address, list
`pendientes/<token>/` in R2, feed each message through the SAME matcher
(`reglas.coincide`) and post path (`finanzas.FinanzasClient.enviar_entrada`)
every other source uses, then move the object to `procesados/<token>/` (a
match, whatever Finanzas answered) or `descartados/<token>/` (no match, or
Gmail's own forwarding-confirmation message, which never matches a bank
rule).

Deliberately NOT a `proveedor.Proveedor` -- that protocol's own
`listar_mensajes(desde)` is a datetime-cursor abstraction over a mailbox
API (Graph/Gmail/Zoho/IMAP all have one); this source has no mailbox API
and no datetime cursor at all. The R2 object's own LOCATION is the only
state this source ever persists: once moved out of `pendientes/`, it can
never be re-processed, so there is nothing for a cursor to track. A crash
mid-pass (R2 unreachable, Finanzas unreachable) simply leaves whatever is
still in `pendientes/` exactly where it was, for the next scheduled pass to
pick up -- no cursor to roll back, nothing to lose.

Idempotent on re-run by construction: `mover_objeto`'s own read+write+delete
(`r2.py`) can leave an object at both its old and new location if it
crashes between the write and the delete, but the NEXT pass re-reads the
old location (still there), re-matches it, and re-sends it to Finanzas --
answered `"duplicated"`, never re-forwarded, by Finanzas' own idempotency
on `id_externo` -- before retrying the move. Never a lost or
double-forwarded message.

The forwarded-sender extraction (`extraer_origen`) follows
`reenvio-entrada-v1.md`'s own wording exactly: "matched on the forwarded
message's own headers when the forwarding keeps them (Gmail/Outlook
auto-forward do), else on the From: inside the attached/inline original."
Three tiers, each one a plain stdlib `email` read, never a guess from a
provider-specific API:

  1. An attached `message/rfc822` part (Gmail's/Outlook's own "forward as
     attachment") -- that NESTED message's own `From`/`Subject`/`Date`/
     `Message-ID`/attachments/body are what is used throughout; the
     attached-original's attachments are the real financial ones, never
     the empty outer wrapper's.
  2. No such part, but the first `text/plain` leaf's own body carries a
     classic quoted "forwarded message" header block (Gmail's
     "---------- Forwarded message ---------", Outlook's own "From: ...
     Sent: ... Subject: ..." block) -- `remitente`/`asunto` are read from
     THAT block via regex; attachments/body still come from the OUTER
     message (a manually-forwarded message's own real attachments stay
     real MIME parts on it, never reconstructible from quoted text).
  3. Neither -- the outer message's own headers are used as they are, the
     case `reenvio-entrada-v1.md` calls "the forwarding keeps them"
     (Gmail/Outlook auto-forward preserve the original sender's own
     headers on the message they actually deliver).

Gmail's own forwarding-confirmation message (`forwarding-noreply@
google.com`) is recognised and its code extracted and posted to Cuenta
Duna (`cuenta.CuentaClient.enviar_confirmacion_reenvio`) BEFORE the normal
matcher ever sees it -- it never matches a bank rule itself, so it always
ends up in `descartados/`, but only AFTER the code was either posted or
(this pass) could not be -- in which case the object is left in
`pendientes/` for the next pass to retry, rather than discarding a code
that was never delivered. BUZON-REENVIO-VERIFICAR-1 -- `_PATRON_CODIGO_
ETIQUETADO`'s own docstring names what is confirmed about this email's
shape (Gmail's own 9-digit code after an explicit "Confirmation code:"/
"Código de confirmación:" label) and what is still a best-effort fallback
for a forward this slice had no real sample of (any digit run with no
label at all). `extraer_enlace_confirmacion_gmail` extracts the
confirmation LINK the same email carries, but this slice does not thread
it onto the wire to Cuenta Duna -- see that function's own docstring and
this slice's own ledger entry for why, and for the follow-up it leaves.

BUZON-REENVIO-REMITENTE-1 -- a bank-sender match alone was never the full
gate: `contracts/reenvio-entrada-v1.md`'s own "who may post" rule is who did
the FORWARDING, checked against Cuenta Duna (`cuenta.CuentaClient.
consultar_remitente_reenvio`, `/servicio/fuentes/{sub}/reenvio/remitente`)
for every message that already matched a bank rule, before it is ever
packed for Finanzas. `extraer_remitente_reenvio`'s own docstring names the
three headers checked and why; a `"por_confirmar"` answer, an
unidentifiable forwarding mailbox, or Cuenta Duna itself being unreachable
all hold the message the SAME way -- never moved, never posted, counted in
`Contadores.omitidos_por_confirmar`, left in `pendientes/` for the next
pass. Gmail's own confirmation message is untouched by this gate: it is
recognised and routed to `/confirmacion` BEFORE the bank-rule matcher ever
runs, exactly as before this slice.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Y -- a message forwarded through
the quoted-block tier (tier 2 above -- no `message/rfc822` attachment, no
preserved original headers) was using the OUTER wrapper's own `Message-
ID` as `OrigenExtraido.id_externo` whenever that wrapper happened to carry
one -- which every real forward sent through a real mail server does, a
FRESH value generated for that one send, never the original bank email's
own identity. Forwarding the exact same original a second time (not sure
the first one worked, forwarding to a second address, anything) produced a
SECOND wrapper `Message-ID` and therefore a SECOND `id_externo`, so
Finanzas' own idempotency on that field -- the ONLY thing standing between
a repeat forward and a duplicated financial entry, this module's own
docstring above already leans on it for the R2-move-crash case -- never
caught it: both sends posted as `"forwarded"`, never `"duplicated"`. Fixed
by never trusting the wrapper's own `Message-ID` for this tier (it is
cleared before `id_externo` is ever chosen) and by extending
`_PATRON_BLOQUE_REENVIADO`'s own matched span with `_PATRON_FECHA_BLOQUE`,
which recovers the ORIGINAL's own `Date:`/`Sent:` line already sitting
inside that same quoted block -- so `extraer_origen` falls back to
`identidad.identidad_de_contenido` (the SAME content hash
`BUZON-DEDUPE-SIN-MESSAGE-ID-1` already proved for the ordinary sources)
built from the original's own remitente/date/subject/attachments, which a
second forward of the identical original reproduces byte-for-byte, rather
than to `clave_objeto` (the R2 object's own per-upload key, exactly as
unstable across repeat forwards as the wrapper's `Message-ID` was). Only
activates when a real date is actually in hand (the original header, or
this tier's own quoted `Date:`/`Sent:` line) -- never the R2 key's own
upload-time fallback, which is itself per-upload and would silently
re-introduce the same instability it is meant to fix. The one case with
no date signal at all keeps today's `clave_objeto` fallback unchanged; see
this slice's own ledger entry for why that corner is named as a follow-up
rather than fixed here.
"""

from __future__ import annotations

import datetime
import email
import email.header
import email.message
import email.utils
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Final

from duna_buzon.adjuntos import AdjuntoCandidato, empacar
from duna_buzon.cuenta import ESTADO_REMITENTE_CONFIRMADO, CuentaClient, CuentaPullError
from duna_buzon.finanzas import FinanzasClient, MetaEntrada, ResultadoEnvio
from duna_buzon.identidad import identidad_de_contenido
from duna_buzon.limites import FUENTE_CORREO, excede_limites_no_truncables, truncar_asunto
from duna_buzon.r2 import ObjetoR2, R2Client, R2Error
from duna_buzon.reglas import MensajeCandidato, Reglas, coincide, parece_financiero_sin_coincidir
from duna_buzon.sincronizar import PROGRESO_CADA_M_SEGUNDOS, PROGRESO_CADA_N_MENSAJES, Contadores
from duna_buzon.texto import LIMITE_CARACTERES, html_a_texto

# A single pass drains at most this many objects from `pendientes/<token>/`
# -- an engineering safety valve, never a requirement of the contract: a
# backlog larger than this simply waits for the next scheduled pass, since
# nothing in this source's own design loses or reorders an object that is
# left untouched.
LIMITE_OBJETOS_POR_PASADA = 200

# BUZON-REENVIO-RUNBOOK-FIX-1 -- a fixed, obviously-synthetic token,
# shaped exactly like a real one (`worker/src/token.ts`'s own
# `PATRON_TOKEN`) so Cloudflare's own wiring check accepts it, but
# reserved: `runbooks/reenvio-cloudflare.md`'s manual test has Carlos
# send to this exact address every time, and this pass must never let
# whatever lands under its own `pendientes/` reach Finanzas -- even if a
# Cuenta source were ever (by mistake) configured with this same literal
# token -- so it can be reused for that test indefinitely with no risk.
TOKEN_PRUEBA_RESERVADO: Final[str] = "test0000000000000000000000"

# BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1 -- how long a REVOKED source's own
# leftover `pendientes/<token>/` backlog is kept, unread, before the next
# ordinary pass deletes it. Named, not guessed: long enough that a mistaken
# revocation (Cuenta Duna flips a source `activa=False` by error, or Carlos
# revokes the wrong one, then reconnects it) can still be undone with
# nothing lost in between -- `cli.py`'s own `_limpiar_reenvio_revocados` is
# the one caller that measures elapsed time against this constant; this
# module only deletes once told to.
DIAS_RETENCION_REVOCADO: Final[int] = 30

_CARPETA_PENDIENTES = "pendientes"
_CARPETA_PROCESADOS = "procesados"
_CARPETA_DESCARTADOS = "descartados"

# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-U -- the forwarded message's own
# `Date` header is the ORIGINAL sender's unverified claim (`_parsear_fecha_
# encabezado`'s own docstring: "the Date header always wins when present
# and parseable"), never checked against anything before this slice. A
# header that PARSES cleanly but is simply wrong -- a sender's clock stuck
# in 1970, or set years into the future -- was sent straight to Finanzas as
# `recibido_en`, unbounded. `_fecha_desde_clave` already gives a second,
# TRUSTED timestamp for the same object: Cloudflare's own clock, at the
# moment it actually received and stored this forward (`worker/src/
# index.ts`'s own key format) -- a moment that must be AT OR AFTER the
# original message's own `Date`, since the message had to exist before it
# could be forwarded and stored. A `Date` header claiming to be later than
# that, by more than ordinary clock skew, is provably wrong, not merely
# implausible, so `extraer_origen` below discards it in favour of the
# trusted key timestamp exactly as if it had failed to parse. Generous on
# purpose -- real clock skew between a sender's server and Cloudflare's own
# is minutes, not days -- so this only ever catches a date that is
# categorically wrong, never a borderline one. A far-PAST header (no
# equivalent physical constraint rules it out -- see `MARGEN_RELOJ_PASADO`
# below, added by a later slice once that bound had standing to be set)
# and a header whose key does not carry a trusted timestamp at all
# (`_fecha_desde_clave` returns `None`) are both left exactly as they were
# before this slice -- the far-past case named as an open follow-up in
# this slice's own ledger entry, not guessed at here; the no-trusted-key
# case still open today, since no object key ever carries one without a
# trusted timestamp to bound against in the first place.
MARGEN_RELOJ_FUTURO = datetime.timedelta(days=1)

# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AL -- `-U`'s own follow-up #2,
# ruled on by the orchestrator (not guessed at by this slice alone): a
# far-PAST `Date` header has no equivalent PHYSICAL constraint the way a
# far-future one does (`MARGEN_RELOJ_FUTURO`'s own docstring -- a message
# cannot be received before it is sent), so this bound is a business
# threshold, not a causality one: this forwarding address exists to carry
# RECENT financial notices (bank/employer mail Carlos forwards close to
# when he gets it), so a header placing one more than `MARGEN_RELOJ_PASADO`
# BEFORE the object's own trusted upload time is never a genuine old
# forward of THIS kind of mail -- it is the paradigm case this follow-up
# itself named, a sender's mail-server clock stuck at or near zero (1970),
# not a borderline real one. Ten years, like `MARGEN_RELOJ_FUTURO`, is
# generous on purpose: wide enough that no plausible recent financial
# forward is ever caught by it, narrow enough that an epoch-stuck clock
# (decades away, not years) always is. Measured against `_fecha_desde_
# clave`'s own anchor -- never a fixed calendar year, which would only get
# LESS generous as time passes -- exactly like `MARGEN_RELOJ_FUTURO`
# already is.
MARGEN_RELOJ_PASADO = datetime.timedelta(days=365 * 10)

_REMITENTE_CONFIRMACION_GMAIL = "forwarding-noreply@google.com"

# BUZON-REENVIO-VERIFICAR-1 -- Gmail's own forwarding-confirmation email
# shows its code after an explicit label, "Confirmation code:" (English)
# or "Código de confirmación:" (Spanish; matched with or without the
# accents, since a mail client's own text extraction can drop them), as a
# 6-12 digit number -- never fewer (too easy to guess) nor more (Gmail's
# own codes are documented to be 9 digits; a wider range is kept here only
# as slack against a future length change, never to swallow an unrelated
# long number). `\b` on both sides -- never a PREFIX of a longer digit
# run, which `{6,12}` alone would quietly accept.
_PATRON_CODIGO_ETIQUETADO = re.compile(
    r"(?:confirmation\s+code|c[oó]digo\s+de\s+confirmaci[oó]n)\s*:?\s*\b(\d{6,12})\b",
    re.IGNORECASE,
)

# Fallback only -- no label found. The longest digit run in the text,
# picked from whatever is left AFTER every URL has been stripped out (see
# `_sin_urls`), so a tracking id or a verification token embedded in a
# link is never mistaken for the code itself.
_PATRON_CODIGO_FALLBACK = re.compile(r"\d{6,}")

# Any URL at all -- stripped from the text before either pattern above
# ever runs over it, so neither a labeled nor a fallback match can land
# on digits that are actually part of a link.
_PATRON_URL = re.compile(r"https?://\S+", re.IGNORECASE)

# Gmail's own forwarding-confirmation LINK -- always on one of these two
# hosts (`mail-settings.google.com`, or `mail.google.com/mail/...` with a
# `vf-` path segment for "verify forwarding"). Trailing sentence
# punctuation a plain-text body tacks on (`.`, `,`, `)`, closing quotes)
# is stripped by the caller, never matched into the link itself.
_PATRON_ENLACE_CONFIRMACION_GMAIL = re.compile(
    r"https?://(?:mail-settings\.google\.com|mail\.google\.com/mail)/\S+",
    re.IGNORECASE,
)

_PUNTUACION_FINAL = ".,;:)>]\"'"

# BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1 -- the cheap, already-known
# signal `sincronizar.ejecutar_pasada` uses to decide whether a message an
# ORDINARY source's (Graph/Gmail/IMAP) own outer-sender rule-check already
# skipped is even worth fetching its body for, so a message that is plainly
# not a forward never pays for that fetch at all: a manually-forwarded
# message's own mail client almost always prefixes the subject this way, in
# English or Spanish -- the one signal already in hand from `listar_
# mensajes` itself, no extra round trip. A forward whose client added no
# such prefix (or whose subject was edited) is simply never checked further
# by that caller -- a deliberate, documented gap, never a bug: the outer
# sender keeps deciding for it, exactly as before this slice.
_PATRON_ASUNTO_REENVIADO = re.compile(
    r"^\s*\[?(?:fwd|fw|rv|reenviado|reenviar)\]?\s*:", re.IGNORECASE
)


def asunto_parece_reenviado(asunto: str | None) -> bool:
    """Whether `asunto` carries a common forward prefix (`Fwd:`/`FW:`
    English, `RV:`/`Reenviado:`/`Reenviar:` Spanish), at the start, with an
    optional bracket (`[Fwd: ...]`). `False` for `None` or for a subject
    with no such prefix -- never a guess about the message's own content,
    which this function never reads."""
    if asunto is None:
        return False
    return _PATRON_ASUNTO_REENVIADO.match(asunto) is not None

# Gmail's "---------- Forwarded message ---------" block and Outlook's own
# "From: ... Sent: ... To: ... Subject: ..." block both put `From:` on its
# own line, followed somewhere later by `Subject:` on its own line -- this
# matches either, case-insensitively, never across a blank-line paragraph
# break that would mean the "From:"/"Subject:" lines are unrelated text.
_PATRON_BLOQUE_REENVIADO = re.compile(
    r"^[ \t]*From:[ \t]*(?P<remitente>[^\r\n]+?)\s*$"
    r"(?:(?!\r?\n[ \t]*\r?\n).)*?"
    r"^[ \t]*Subject:[ \t]*(?P<asunto>[^\r\n]+?)\s*$",
    re.IGNORECASE | re.MULTILINE | re.DOTALL,
)

# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Y -- Gmail's own block labels the
# original's send time `Date:`, Outlook's own labels it `Sent:`; both sit
# somewhere between the `From:` and `Subject:` lines `_PATRON_BLOQUE_
# REENVIADO` already matches, so this is searched over that SAME matched
# span only (`coincidencia.group(0)`, never the whole message body) -- a
# sentence elsewhere that happens to start with either word is never
# mistaken for it.
_PATRON_FECHA_BLOQUE = re.compile(
    r"^[ \t]*(?:Date|Sent):[ \t]*(?P<fecha>[^\r\n]+?)\s*$", re.IGNORECASE | re.MULTILINE
)

# `pendientes/<token>/<marca-utc-compacta>-<sufijo>.eml` -- `worker/src/
# index.ts`'s own key format. `_fecha_desde_clave` is the LAST-resort
# fallback for `recibido_en` (the `Date` header always wins when present
# and parseable) -- informational only, never part of any cursor.
_PATRON_MARCA_CLAVE = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(\d{3})Z$")


class ReenvioR2NoConfiguradoError(Exception):
    """`Config.reenvio_r2_configurado` is `False` -- a `reenvio` source is
    active but this deployment never set the `BUZON_REENVIO_R2_*` group.
    `cli.py` turns this into the same kind of "cannot even start" stop
    every other source's own missing-credential error already is."""


@dataclass(frozen=True)
class OrigenExtraido:
    remitente: str
    asunto: str | None
    recibido_en: datetime.datetime
    id_externo: str
    adjuntos: tuple[AdjuntoCandidato, ...]
    cuerpo_texto: str | None


@dataclass(frozen=True)
class ResultadoPasadaReenvio:
    contadores: Contadores = field(default_factory=Contadores)
    # Count-only, same invariant as every other counter here -- never which
    # object, never the code itself.
    confirmaciones_gmail: int = 0
    detenida_por_error_transitorio: bool = False
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- `sincronizar.
    # ResultadoPasada`'s own twin: a SUBSET of `detenida_por_error_
    # transitorio` above, `True` only when THIS stop is Finanzas returning
    # `estado="retry"`, never an `R2Error` or Cuenta Duna being unreachable
    # while confirming a forwarding sender.
    detenida_por_error_transitorio_finanzas: bool = False
    detenida_por_rechazo_permanente: bool = False
    # BUZON-VARIAS-PERSONAS-1 -- `sincronizar.ResultadoPasada`'s own twin;
    # see that dataclass's own docstring for what each means.
    detenida_por_usuario_no_existe: bool = False
    detenida_por_cuenta_rechazo_cliente: bool = False
    motivo: str | None = None


def _direccion(valor: str | None) -> str:
    return email.utils.parseaddr(valor or "")[1]


# BUZON-REENVIO-REMITENTE-1 -- `contracts/reenvio-entrada-v1.md` names three
# places, verbatim, with no ordering: "the envelope / X-Forwarded-For /
# Resent-From". Checked here most-specific first: `Resent-From` (a mail
# client's own explicit "resend" -- a person or client chose to set it),
# then `X-Forwarded-For` (Gmail's own documented auto-forward header, which
# names the forwarding account itself), then `Return-Path` for "the
# envelope" (the SMTP envelope's own MAIL FROM, reflected onto the message
# by the last MTA before Cloudflare handed it to the Worker -- the floor
# every forward can fall back to, when present). UNVERIFIED against a real
# Cloudflare Email Routing delivery, same as `worker/src/index.ts`'s own
# UNVERIFIED note -- this slice had no live message to confirm `Return-
# Path`'s presence or content against; see this slice's own ledger entry
# for the follow-up. A wrong guess here only ever moves a message from
# "confirmado" to "por_confirmar" (Cuenta's own `registrar_remitente_
# reenvio` never confirms an address it has not already recorded), so the
# fail mode is the safe one -- a held message, never a wrongly-posted one.
_ENCABEZADOS_REMITENTE_REENVIO: Final[tuple[str, ...]] = ("Resent-From", "X-Forwarded-For", "Return-Path")


def extraer_remitente_reenvio(mensaje_crudo: bytes) -> str:
    """The mailbox that did the FORWARDING -- never the bank inside, which
    `extraer_origen` already reads for rule matching. Checked on the OUTER
    message's own headers only (never the nested/attached original, nor
    the quoted block): the forwarding step is what put this message on the
    wire to `<token>@entrada.duna.solutions`, so its own identity lives on
    the OUTER message, whatever the bank's own mail looks like inside it.
    `""` when none of `_ENCABEZADOS_REMITENTE_REENVIO` carries a usable
    address -- `ejecutar_pasada_reenvio` never calls Cuenta Duna with that;
    an unidentifiable forwarding mailbox is held exactly like a
    `"por_confirmar"` answer, never sent as an empty string (Cuenta's own
    wire requires at least one character)."""
    mensaje = email.message_from_bytes(mensaje_crudo)
    for encabezado in _ENCABEZADOS_REMITENTE_REENVIO:
        remitente = _direccion(mensaje.get(encabezado))
        if remitente:
            return remitente
    return ""


def _decodificar_bytes_con_resguardo(crudo: bytes, codificacion: str) -> str:
    """`codificacion` comes straight from the message itself -- a header's
    own `=?charset?...?=` encoded word, or a MIME part's own `Content-
    Type` charset parameter -- never validated by anything upstream. A
    value that is not a codec Python recognises (a typo, a made-up name)
    raised `LookupError` straight out of whichever call site decoded it,
    uncaught anywhere in this module's own per-object loop
    (`ejecutar_pasada_reenvio` only ever catches `R2Error`), which stopped
    the WHOLE pass on this one object and, since it is never moved out of
    `pendientes/` on that path, retried and failed identically on EVERY
    future pass -- the whole token's queue wedged behind one malformed
    message forever. Falls back to UTF-8 (with `errors="replace"`,
    already lossy by design) exactly like every other decode in this
    module that does not depend on a message-named codec at all."""
    try:
        return crudo.decode(codificacion, errors="replace")
    except LookupError:
        return crudo.decode("utf-8", errors="replace")


def _decodificar_texto_encabezado(valor: str | None) -> str | None:
    if valor is None:
        return None
    trozos: list[str] = []
    for texto, codificacion in email.header.decode_header(valor):
        if isinstance(texto, bytes):
            trozos.append(_decodificar_bytes_con_resguardo(texto, codificacion or "ascii"))
        else:
            trozos.append(texto)
    return "".join(trozos)


def _parsear_fecha_encabezado(valor: str | None) -> datetime.datetime | None:
    if valor is None:
        return None
    try:
        fecha = email.utils.parsedate_to_datetime(valor)
    except (TypeError, ValueError):
        return None
    if fecha.tzinfo is None:
        return fecha.replace(tzinfo=datetime.UTC)
    return fecha.astimezone(datetime.UTC)


def _fecha_desde_clave(clave: str) -> datetime.datetime | None:
    nombre = clave.rsplit("/", 1)[-1].removesuffix(".eml")
    marca, _, _resto = nombre.partition("-")
    coincidencia = _PATRON_MARCA_CLAVE.match(marca)
    if coincidencia is None:
        return None
    anio, mes, dia, hora, minuto, segundo, milisegundos = (int(g) for g in coincidencia.groups())
    try:
        return datetime.datetime(
            anio, mes, dia, hora, minuto, segundo, milisegundos * 1000, tzinfo=datetime.UTC
        )
    except ValueError:
        return None


def _mensaje_anidado(mensaje: email.message.Message) -> email.message.Message | None:
    """The first `message/rfc822` part this message carries, parsed as its
    own nested `Message` -- Gmail's/Outlook's own "forward as attachment".
    `None` when there is none."""
    for parte in mensaje.walk():
        if parte.get_content_type() != "message/rfc822":
            continue
        carga = parte.get_payload()
        if isinstance(carga, list) and carga and isinstance(carga[0], email.message.Message):
            return carga[0]
    return None


def _primer_cuerpo(mensaje: email.message.Message, tipo_mime: str) -> str | None:
    for parte in mensaje.walk():
        if parte.is_multipart() or parte.get_content_type() != tipo_mime or parte.get_filename():
            continue
        crudo = parte.get_payload(decode=True)
        if crudo is None:
            continue
        charset = parte.get_content_charset() or "utf-8"
        return _decodificar_bytes_con_resguardo(crudo, charset)
    return None


def _remitente_asunto_de_bloque_citado(
    mensaje: email.message.Message,
) -> tuple[str, str | None, datetime.datetime | None] | None:
    """`reenvio-entrada-v1.md`'s own "the From: inside the attached/inline
    original" case, for a manual forward with no separate MIME
    structure -- see this module's own docstring. Checked only over the
    first plain-text leaf (never the HTML part, whose own markup would
    break the match). The third element is the ORIGINAL's own `Date:`/
    `Sent:` line from that SAME quoted block (`_PATRON_FECHA_BLOQUE`),
    `None` when the block carries no such line at all -- never the
    wrapper's own `Date` header, which `extraer_origen` already reads
    separately and which this function never touches."""
    texto = _primer_cuerpo(mensaje, "text/plain")
    if texto is None:
        return None
    coincidencia = _PATRON_BLOQUE_REENVIADO.search(texto)
    if coincidencia is None:
        return None
    remitente = _direccion(coincidencia.group("remitente"))
    if not remitente:
        return None
    asunto = coincidencia.group("asunto").strip() or None
    fecha_coincidencia = _PATRON_FECHA_BLOQUE.search(coincidencia.group(0))
    fecha = _parsear_fecha_encabezado(fecha_coincidencia.group("fecha")) if fecha_coincidencia else None
    return remitente, asunto, fecha


def _adjuntos_y_cuerpo(mensaje: email.message.Message) -> tuple[tuple[AdjuntoCandidato, ...], str | None]:
    adjuntos: list[AdjuntoCandidato] = []
    cuerpo_html: str | None = None
    cuerpo_texto_plano: str | None = None
    for parte in mensaje.walk():
        if parte.is_multipart() or parte.get_content_type() == "message/rfc822":
            continue
        nombre = parte.get_filename()
        if nombre:
            contenido = parte.get_payload(decode=True)
            if contenido:
                adjuntos.append(
                    AdjuntoCandidato(nombre=_decodificar_texto_encabezado(nombre) or nombre, contenido=contenido)
                )
            continue
        tipo = parte.get_content_type()
        if tipo == "text/html" and cuerpo_html is None:
            crudo = parte.get_payload(decode=True)
            if crudo is not None:
                cuerpo_html = _decodificar_bytes_con_resguardo(crudo, parte.get_content_charset() or "utf-8")
        elif tipo == "text/plain" and cuerpo_texto_plano is None:
            crudo = parte.get_payload(decode=True)
            if crudo is not None:
                cuerpo_texto_plano = _decodificar_bytes_con_resguardo(
                    crudo, parte.get_content_charset() or "utf-8"
                )

    if cuerpo_html is not None:
        cuerpo_texto = html_a_texto(cuerpo_html)
    elif cuerpo_texto_plano is not None:
        cuerpo_texto = cuerpo_texto_plano[:LIMITE_CARACTERES]
    else:
        cuerpo_texto = None
    return tuple(adjuntos), cuerpo_texto


def extraer_origen(crudo: bytes, *, clave_objeto: str) -> OrigenExtraido:
    mensaje = email.message_from_bytes(crudo)
    anidado = _mensaje_anidado(mensaje)
    base = anidado if anidado is not None else mensaje

    remitente = _direccion(base.get("From"))
    asunto = _decodificar_texto_encabezado(base.get("Subject"))
    fecha = _parsear_fecha_encabezado(base.get("Date"))
    message_id = (base.get("Message-ID") or base.get("Message-Id") or "").strip()

    if anidado is None:
        bloque = _remitente_asunto_de_bloque_citado(mensaje)
        if bloque is not None:
            remitente, asunto_bloque, fecha_bloque = bloque
            if asunto_bloque is not None:
                asunto = asunto_bloque
            if fecha_bloque is not None:
                fecha = fecha_bloque
            # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Y -- the quoted block
            # carries no Message-ID at all; `message_id` above, in this
            # tier, is the WRAPPER's own (this module's own docstring),
            # never the original's, and must never be used as this
            # message's identity.
            message_id = ""

    adjuntos, cuerpo_texto = _adjuntos_y_cuerpo(base)
    fecha_clave = _fecha_desde_clave(clave_objeto)
    if fecha is not None and fecha_clave is not None:
        if fecha > fecha_clave + MARGEN_RELOJ_FUTURO:
            # The sender's own `Date` claims this message was received AFTER
            # Cloudflare's trusted clock already saw it forwarded and stored --
            # physically impossible, so the `Date` header is treated exactly
            # like one that failed to parse (see this module's own
            # `MARGEN_RELOJ_FUTURO` docstring).
            fecha = None
        elif fecha < fecha_clave - MARGEN_RELOJ_PASADO:
            # The sender's own `Date` claims this message is implausibly OLD
            # next to Cloudflare's trusted upload time for the same object --
            # a business threshold, not a causality one (see this module's
            # own `MARGEN_RELOJ_PASADO` docstring), but the same marker and
            # the same fallback as the far-future case above: treated exactly
            # like a header that failed to parse.
            fecha = None
    recibido_en = fecha or fecha_clave or datetime.datetime.now(datetime.UTC)

    if message_id:
        id_externo = message_id
    elif fecha is not None:
        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Y -- `fecha` here is
        # always a real, content-derived date (the original's own header,
        # nested or preserved, or this tier's own quoted `Date:`/`Sent:`
        # line) -- NEVER `fecha_clave`, the R2 object's own per-upload
        # timestamp, which would be just as unstable across two repeat
        # forwards of the same original as `clave_objeto` itself already
        # is below.
        id_externo = identidad_de_contenido(
            remitente=remitente,
            recibido_en=fecha,
            asunto=asunto,
            adjuntos=((a.nombre, len(a.contenido)) for a in adjuntos),
        )
    else:
        id_externo = clave_objeto

    return OrigenExtraido(
        remitente=remitente,
        asunto=asunto,
        recibido_en=recibido_en,
        id_externo=id_externo,
        adjuntos=adjuntos,
        cuerpo_texto=cuerpo_texto,
    )


def es_confirmacion_gmail(mensaje_crudo: bytes) -> bool:
    mensaje = email.message_from_bytes(mensaje_crudo)
    return _direccion(mensaje.get("From")).strip().casefold() == _REMITENTE_CONFIRMACION_GMAIL


def _sin_urls(texto: str) -> str:
    """`texto` with every `http(s)://...` run replaced by a single space
    -- never simply deleted, so a label and a code that a URL happened to
    sit between do not get spliced into one new, spurious digit run."""
    return _PATRON_URL.sub(" ", texto)


def _cuerpo_de_confirmacion(mensaje: email.message.Message) -> str | None:
    texto = _primer_cuerpo(mensaje, "text/plain")
    if texto is None:
        html = _primer_cuerpo(mensaje, "text/html")
        texto = html_a_texto(html) if html is not None else None
    return texto


def extraer_codigo_confirmacion_gmail(mensaje_crudo: bytes) -> str | None:
    """`reenvio-entrada-v1.md`'s own wording, restated by
    `BUZON-REENVIO-VERIFICAR-1`: the code after Gmail's own label
    (`_PATRON_CODIGO_ETIQUETADO`), checked in the body first and then the
    subject -- a manually-forwarded confirmation sometimes carries the
    label only in one or the other. Falls back to the longest digit run
    in the body ONLY when no label matched anywhere, and never over a
    URL's own digits either way (`_sin_urls`)."""
    mensaje = email.message_from_bytes(mensaje_crudo)
    cuerpo = _sin_urls(_cuerpo_de_confirmacion(mensaje) or "")
    asunto = _sin_urls(_decodificar_texto_encabezado(mensaje.get("Subject")) or "")

    for texto in (cuerpo, asunto):
        coincidencia = _PATRON_CODIGO_ETIQUETADO.search(texto)
        if coincidencia is not None:
            return coincidencia.group(1)

    coincidencias_fallback = _PATRON_CODIGO_FALLBACK.findall(cuerpo)
    if not coincidencias_fallback:
        return None
    return max(coincidencias_fallback, key=len)


def extraer_enlace_confirmacion_gmail(mensaje_crudo: bytes) -> str | None:
    """The confirmation LINK Gmail's own email carries alongside the code
    -- `None` when neither the body nor the subject has one.
    BUZON-REENVIO-VERIFICAR-1's own follow-up: `cuenta.
    enviar_confirmacion_reenvio`'s wire (`contracts/reenvio-entrada-v1.md`)
    has no field for this link, and this slice does not add one -- doing
    so would be a cross-repo contract change this slice's own `touches:`
    was never approved for. See this slice's own ledger entry for the
    follow-up this leaves for Cuenta Duna."""
    mensaje = email.message_from_bytes(mensaje_crudo)
    cuerpo = _cuerpo_de_confirmacion(mensaje) or ""
    asunto = _decodificar_texto_encabezado(mensaje.get("Subject")) or ""
    for texto in (cuerpo, asunto):
        coincidencia = _PATRON_ENLACE_CONFIRMACION_GMAIL.search(texto)
        if coincidencia is not None:
            return coincidencia.group(0).rstrip(_PUNTUACION_FINAL)
    return None


def _ruta_destino(clave_pendiente: str, carpeta: str) -> str:
    """`"pendientes/<token>/<resto>"` -> `"<carpeta>/<token>/<resto>"`."""
    _pendientes, token, resto = clave_pendiente.split("/", 2)
    return f"{carpeta}/{token}/{resto}"


def _motivo_finanzas(resultado: ResultadoEnvio) -> str:
    if resultado.codigo_http is not None:
        return f"finanzas enviar http={resultado.codigo_http}"
    return f"finanzas enviar error={resultado.clase_excepcion}"


# BUZON-VARIAS-PERSONAS-1 -- `sincronizar.py`'s own twin of each, kept as
# this module's own copy rather than a shared import, the same "every
# provider owns its own copy of this shape" convention `_motivo_finanzas`
# above already follows.
def _motivo_usuario_no_existe(resultado: ResultadoEnvio) -> str:
    return f"cuenta/finanzas usuario_no_existe http={resultado.codigo_http}"


def _motivo_cuenta_rechazo_cliente(resultado: ResultadoEnvio) -> str:
    return f"cuenta rechazo_cliente http={resultado.codigo_http}"


def ejecutar_pasada_reenvio(
    *,
    cliente_r2: R2Client,
    cliente_finanzas: FinanzasClient,
    cliente_cuenta: CuentaClient | None,
    reglas: Reglas,
    token: str,
    etiqueta_origen: str | None = None,
    # BUZON-REENVIO-PROGRESO-OPERADOR-1 -- the exact same mechanism
    # `sincronizar.ejecutar_pasada` already gives every other source
    # (`PROGRESO_CADA_N_MENSAJES`/`PROGRESO_CADA_M_SEGUNDOS`, imported from
    # there rather than copied, so the two thresholds can never drift
    # apart): whichever threshold this pass crosses first since the last
    # call, counts only (invariant 2), never an object key or its content.
    # `None` (every caller before this slice, and every test that does not
    # pass it) means today's behaviour exactly: no progress line, ever.
    progreso: Callable[[Contadores], None] | None = None,
    # Injectable only so a test can pin elapsed time without really
    # sleeping -- same reasoning as `sincronizar.ejecutar_pasada`'s own
    # `reloj` parameter.
    reloj: Callable[[], float] = time.monotonic,
    # BUZON-VARIAS-PERSONAS-1 -- threaded straight through to `cliente_
    # finanzas.enviar_entrada`; `None` (every caller before this slice)
    # keeps the configured person's own bearer token, unchanged.
    obtener_asercion: Callable[[], str] | None = None,
    # Whose person `cliente_cuenta`'s own two calls below (the Gmail
    # confirmation and the "who may post" gate) act on -- `None` keeps
    # today's behaviour exactly (the client's own `sub`, set at
    # construction, for the configured person).
    sub_cuenta: str | None = None,
) -> ResultadoPasadaReenvio:
    if token == TOKEN_PRUEBA_RESERVADO:
        # Never even lists `pendientes/`, let alone calls Finanzas --
        # see TOKEN_PRUEBA_RESERVADO's own docstring above.
        return ResultadoPasadaReenvio()

    contadores = Contadores()
    confirmaciones_gmail = 0

    vistos_en_ultimo_progreso = 0
    momento_ultimo_progreso = reloj()

    def _tal_vez_progreso() -> None:
        nonlocal vistos_en_ultimo_progreso, momento_ultimo_progreso
        if progreso is None:
            return
        ahora = reloj()
        if (
            contadores.vistos - vistos_en_ultimo_progreso < PROGRESO_CADA_N_MENSAJES
            and ahora - momento_ultimo_progreso < PROGRESO_CADA_M_SEGUNDOS
        ):
            return
        progreso(contadores)
        vistos_en_ultimo_progreso = contadores.vistos
        momento_ultimo_progreso = ahora

    try:
        objetos: list[ObjetoR2] = cliente_r2.listar_objetos(f"{_CARPETA_PENDIENTES}/{token}/")
    except R2Error as exc:
        return ResultadoPasadaReenvio(
            contadores=contadores, detenida_por_error_transitorio=True, motivo=str(exc)
        )

    for objeto in objetos[:LIMITE_OBJETOS_POR_PASADA]:
        try:
            crudo = cliente_r2.leer_objeto(objeto.clave)
        except R2Error as exc:
            return ResultadoPasadaReenvio(
                contadores=contadores,
                confirmaciones_gmail=confirmaciones_gmail,
                detenida_por_error_transitorio=True,
                motivo=str(exc),
            )
        contadores.vistos += 1

        try:
            if es_confirmacion_gmail(crudo):
                codigo = extraer_codigo_confirmacion_gmail(crudo)
                if codigo is not None and cliente_cuenta is not None:
                    try:
                        cliente_cuenta.enviar_confirmacion_reenvio(
                            codigo=codigo, desde=token, sub=sub_cuenta
                        )
                    except CuentaPullError:
                        # Left in `pendientes/`: the code was never
                        # delivered, so this object is retried next pass
                        # rather than discarded with it lost.
                        _tal_vez_progreso()
                        continue
                confirmaciones_gmail += 1
                cliente_r2.mover_objeto(objeto.clave, _ruta_destino(objeto.clave, _CARPETA_DESCARTADOS))
                _tal_vez_progreso()
                continue

            origen = extraer_origen(crudo, clave_objeto=objeto.clave)
            candidato = MensajeCandidato(
                remitente=origen.remitente,
                asunto=origen.asunto,
                nombres_adjuntos=[a.nombre for a in origen.adjuntos],
            )
            if not coincide(candidato, reglas):
                contadores.omitidos_por_reglas += 1
                if parece_financiero_sin_coincidir(candidato):
                    contadores.omitidos_por_reglas_con_adjunto_financiero += 1
                cliente_r2.mover_objeto(objeto.clave, _ruta_destino(objeto.clave, _CARPETA_DESCARTADOS))
                _tal_vez_progreso()
                continue

            # BUZON-REENVIO-REMITENTE-1 -- the surface this slice fixes: a
            # bank-sender match alone was never enough, the contract's own
            # "who may post" gate must confirm the FORWARDING mailbox too,
            # before anything reaches Finanzas. Every held-pending outcome
            # below leaves the object exactly where it was, under
            # `pendientes/` -- this module's own docstring on why that is
            # always safe for this source (no cursor, nothing to lose).
            remitente_reenvio = extraer_remitente_reenvio(crudo)
            if not remitente_reenvio:
                contadores.omitidos_por_confirmar += 1
                _tal_vez_progreso()
                continue

            if cliente_cuenta is None:
                return ResultadoPasadaReenvio(
                    contadores=contadores,
                    confirmaciones_gmail=confirmaciones_gmail,
                    detenida_por_error_transitorio=True,
                    motivo="cuenta remitente error=no_configurado",
                )

            try:
                estado_remitente = cliente_cuenta.consultar_remitente_reenvio(
                    remitente=remitente_reenvio, sub=sub_cuenta
                )
            except CuentaPullError as exc:
                return ResultadoPasadaReenvio(
                    contadores=contadores,
                    confirmaciones_gmail=confirmaciones_gmail,
                    detenida_por_error_transitorio=True,
                    motivo=str(exc),
                )

            if estado_remitente != ESTADO_REMITENTE_CONFIRMADO:
                contadores.omitidos_por_confirmar += 1
                _tal_vez_progreso()
                continue

            if excede_limites_no_truncables(id_externo=origen.id_externo, remitente=origen.remitente):
                contadores.omitidos_por_413_422 += 1
                cliente_r2.mover_objeto(objeto.clave, _ruta_destino(objeto.clave, _CARPETA_PROCESADOS))
                _tal_vez_progreso()
                continue

            meta = MetaEntrada(
                fuente=FUENTE_CORREO,
                id_externo=origen.id_externo,
                remitente=origen.remitente,
                asunto=truncar_asunto(origen.asunto) if origen.asunto is not None else None,
                recibido_en=origen.recibido_en,
                cuerpo_texto=origen.cuerpo_texto,
                origen=etiqueta_origen,
            )
            empaque = empacar(meta.como_json(), list(origen.adjuntos))
            contadores.adjuntos_descartados += empaque.descartados
            contadores.adjuntos_descartados_por_tamano += empaque.descartados_por_tamano
            contadores.adjuntos_descartados_por_tipo += empaque.descartados_por_tipo
            contadores.adjuntos_descartados_por_cantidad += empaque.descartados_por_cantidad
            contadores.adjuntos_descartados_por_cuerpo += empaque.descartados_por_cuerpo

            resultado = cliente_finanzas.enviar_entrada(
                meta, empaque.incluidos, obtener_asercion=obtener_asercion
            )

            if resultado.estado == "forwarded":
                contadores.reenviados += 1
                if resultado.adjuntos_omitidos:
                    contadores.adjuntos_omitidos_por_finanzas += resultado.adjuntos_omitidos
                cliente_r2.mover_objeto(objeto.clave, _ruta_destino(objeto.clave, _CARPETA_PROCESADOS))
            elif resultado.estado == "duplicated":
                contadores.duplicados += 1
                if resultado.adjuntos_omitidos:
                    contadores.adjuntos_omitidos_por_finanzas += resultado.adjuntos_omitidos
                cliente_r2.mover_objeto(objeto.clave, _ruta_destino(objeto.clave, _CARPETA_PROCESADOS))
            elif resultado.estado == "rejected":
                contadores.omitidos_por_413_422 += 1
                cliente_r2.mover_objeto(objeto.clave, _ruta_destino(objeto.clave, _CARPETA_PROCESADOS))
            elif resultado.estado in ("unauthorized", "rechazo_permanente"):
                return ResultadoPasadaReenvio(
                    contadores=contadores,
                    confirmaciones_gmail=confirmaciones_gmail,
                    detenida_por_rechazo_permanente=True,
                    motivo=_motivo_finanzas(resultado),
                )
            elif resultado.estado == "usuario_no_existe":
                return ResultadoPasadaReenvio(
                    contadores=contadores,
                    confirmaciones_gmail=confirmaciones_gmail,
                    detenida_por_usuario_no_existe=True,
                    motivo=_motivo_usuario_no_existe(resultado),
                )
            elif resultado.estado == "cuenta_rechazo_cliente":
                return ResultadoPasadaReenvio(
                    contadores=contadores,
                    confirmaciones_gmail=confirmaciones_gmail,
                    detenida_por_cuenta_rechazo_cliente=True,
                    motivo=_motivo_cuenta_rechazo_cliente(resultado),
                )
            else:  # "retry": 408, 429, a 5xx, or a connection error
                return ResultadoPasadaReenvio(
                    contadores=contadores,
                    confirmaciones_gmail=confirmaciones_gmail,
                    detenida_por_error_transitorio=True,
                    detenida_por_error_transitorio_finanzas=True,
                    motivo=_motivo_finanzas(resultado),
                )
            # forwarded/duplicated/rejected above -- the pass continues,
            # so this object counts as finished for progress purposes too,
            # exactly like every `continue` above already does.
            _tal_vez_progreso()
        except R2Error as exc:
            return ResultadoPasadaReenvio(
                contadores=contadores,
                confirmaciones_gmail=confirmaciones_gmail,
                detenida_por_error_transitorio=True,
                motivo=str(exc),
            )
        except Exception:
            # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D -- the SAME
            # structural guarantee `sincronizar.ejecutar_pasada` now gives
            # every other source: this object's own bytes could not be
            # turned into a postable entry (a MIME shape, a header, a
            # charset this module has not seen -- `BUZON-SIGUIENTE-
            # SEGUIMIENTO-2026-12-03-A` already fixed the one such gap a
            # live message had actually hit, but the next one would have
            # repeated the exact same crash this `except` now closes for
            # good). `R2Error` is handled above and still propagates as a
            # transient stop; everything else means only THIS object is
            # bad. Moved to `descartados/` -- never retried, exactly like a
            # message `omitidos_por_reglas` already discards -- rather than
            # left in `pendientes/` where it would wedge every other queued
            # object behind it forever on every future pass, which is
            # exactly the failure mode `_decodificar_bytes_con_resguardo`'s
            # own docstring above describes for the one case `-A` already
            # fixed. A FAILED move here (a transient R2 problem on top of
            # an unparseable object) still stops the pass as transient,
            # never silently drops the object from `pendientes/` with
            # nothing moved.
            contadores.omitidos_por_413_422 += 1
            try:
                cliente_r2.mover_objeto(objeto.clave, _ruta_destino(objeto.clave, _CARPETA_DESCARTADOS))
            except R2Error as exc:
                return ResultadoPasadaReenvio(
                    contadores=contadores,
                    confirmaciones_gmail=confirmaciones_gmail,
                    detenida_por_error_transitorio=True,
                    motivo=str(exc),
                )
            _tal_vez_progreso()
            continue

    return ResultadoPasadaReenvio(contadores=contadores, confirmaciones_gmail=confirmaciones_gmail)


def eliminar_pendientes_revocado(
    cliente_r2: R2Client,
    token: str,
    *,
    cada_eliminacion: Callable[[], None] | None = None,
) -> int:
    """BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1 -- deletes every object still
    under `pendientes/<token>/`, for a `reenvio` source the caller
    (`cli.py`'s own `_limpiar_reenvio_revocados`) has already confirmed was
    revoked at least `DIAS_RETENCION_REVOCADO` days ago. Never touches
    `procesados/<token>/` or `descartados/<token>/` -- those are finished
    work, not the leftover backlog this follow-up names.

    `cada_eliminacion`, when given, is called once per object actually
    deleted, with no argument -- the same shape as `ejecutar_pasada_
    reenvio`'s own `progreso` callback, so the caller can print its own
    content-free log line (invariant 2: a count, never an object key) as
    each deletion happens, rather than only after every one of them
    succeeded. Returns how many objects were deleted.

    Raises `R2Error` the moment either the listing or a single delete
    fails -- the caller treats that exactly like any other transient R2
    problem. Whatever was deleted (and already reported through `cada_
    eliminacion`) before such a failure stays deleted; a retried pass
    simply finds a shorter list next time, never a double-count."""
    objetos = cliente_r2.listar_objetos(f"{_CARPETA_PENDIENTES}/{token}/")
    eliminados = 0
    for objeto in objetos:
        cliente_r2.eliminar_objeto(objeto.clave)
        eliminados += 1
        if cada_eliminacion is not None:
            cada_eliminacion()
    return eliminados
