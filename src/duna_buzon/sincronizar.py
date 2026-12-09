"""One pass: pull candidate messages from Graph, decide which match a rule,
build and post the ones that do, advance the cursor past what was finished.
Never logs or returns anything about a message's own content -- only
counts, in `Contadores`.

BUZON-GMAIL-MENSAJE-AISLADO-1: when the provider itself skipped one or more
messages THIS pass (`omitidos_por_error_proveedor`, read the same way
`cli.py` already reads it) and the pass otherwise finishes cleanly, the
datetime cursor this function returns is capped at `cursor_inicial` --
never advanced at all this pass. A provider with its own per-item resume
primitive (IMAP's per-folder UID watermark, `cursor_proveedor_final`)
already retries a skipped item correctly regardless of this cap, so it
costs that provider nothing but a wider, harmless re-scan; a provider
with NO such primitive (Microsoft, Gmail) never even learns the skipped
message's own date -- that is exactly what the failed fetch would have
told it -- so this datetime cursor is the ONLY thing standing between a
retried skip and a silently lost one, and advancing it past a message
whose date is unknown risks pushing the next pass's own overlap window
past it for good. The three early-return paths below (an unauthorized or
permanently-rejected Finanzas response, or a transient one) never reach
this cap because `ResultadoPasada.debe_persistir_cursor` is already
`False` for all three -- `cli.py` never writes `cursor_final` to disk for
them regardless of its value.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F: before this slice, `cli.py` wrote
`cursor.json`/`cursor_proveedor.json` exactly ONCE, after this whole
generator was exhausted or stopped on a HANDLED condition (auth, a
permanent or transient Finanzas rejection). A pass recovering from a long
outage can see a backlog of hundreds or thousands of messages, built from
this ONE pass alone (there is no batching -- see "Open follow-ups" in
README.md for the separate, deploy-side `TimeoutStartSec` risk this does
not fix). Anything that ends the process WITHOUT returning a
`ResultadoPasada` at all -- systemd killing a `oneshot` unit past its own
start timeout, an unanticipated exception from a provider's own listing
generator (never caught by the per-message `try` below, which only wraps
what happens AFTER a message is already yielded), a host crash, `kill -9`
-- throws away every byte of progress THIS pass made, however many
messages it had already safely forwarded, because nothing was ever
persisted until the very end. The next run starts the identical scan over
again from the SAME pre-outage cursor; a transient fault that recurs
partway through a large backlog on every attempt (an intermittent network
blip, Finanzas briefly flapping) can keep the connector re-scanning the
same prefix forever without ever reaching the newer mail behind it.

`punto_de_control`, when given, is called every time `_avanzar` is -- i.e.
only for a message this pass has ALREADY finished with (forwarded,
duplicated, rejected, or skipped by rule/cap/limit; never one left
mid-flight) -- with the exact SAME values (`cursor_final`,
`cursor_proveedor_final`, `ids_ventana_final`) this function would return
if it stopped right there. It is therefore bound by the identical safety
rule the final return value already follows: the datetime cursor it
reports is capped at `cursor_inicial` for as long as
`omitidos_por_error_proveedor` stays nonzero (computed live, the same
`getattr` the end-of-pass line below uses), so a checkpoint can never leak
past a provider row whose own date is unknown. `cli.py` wires this to
persist both files immediately, monotonically advancing what is already
on disk -- so a kill mid-pass loses at most the work since the LAST
checkpoint, never the whole pass, and a normal completion (or a handled
stop) ends by writing the exact value this module always computed,
unchanged byte for byte from before this slice.

BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-B: before this slice,
`punto_de_control` carried only the two cursor values -- `ids_ventana`
(BUZON-RELEE-ULTIMO-1) was persisted to `cursor.json` only at this whole
pass's own end (`cli.py`'s own post-loop `guardar_cursor` call), never at
a live checkpoint along the way. A kill or an unanticipated crash
mid-pass (the exact scenario this checkpoint already exists to cover)
lost the entire overlap memory this pass had built, even though the
cursor DATE itself was already safely persisted -- the next pass would
resume from the right cursor but with an EMPTY `ids_ventana`, so its own
first overlap re-read of the message(s) already finished just before the
crash would count as a fresh, real send attempt rather than a known
`ya_enviados` skip (still protected by Finanzas' own `id_externo`
idempotency, never by this local memory alone, so no message was ever
actually duplicated -- only the LOCAL half of BUZON-YA-ENVIADOS-
CONTADOR-1's own distinction was lost for that one message, until the
next normal pass end). `ids_ventana_final` is already the exact live
value `_avanzar` maintains at every call, so threading it through costs
nothing new to compute -- only to pass along.

BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1: the paragraph above is only true
when `listar_mensajes` yields in non-decreasing `recibido_en` order --
otherwise a live checkpoint can persist a date NEWER than an older message
still queued behind it, and a kill or handled stop right then would make
the next pass's own overlap start AFTER that older message, skipping it
forever, silently (see `_avanzar`'s own comment). `graph.py` is confirmed
safe (`$orderby=receivedDateTime asc`); `cliente_imap.py` never depends on
this at all (its own per-folder UID watermark resumes correctly regardless
of date order). `zoho.py` (confirmed newest-first) and `gmail.py` (never
confirmed either way) are not safe, so `Proveedor.orden_fecha_ascendente_
confirmado` (`getattr` default `True`, so every provider and every test
fake that does not set it keeps today's behaviour) lets this module cap
their own live checkpoint at `cursor_inicial` for the whole pass, the same
way an `omitidos_por_error_proveedor` gap already does.
"""

from __future__ import annotations

import datetime
import email.message
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from duna_buzon.adjuntos import AdjuntoCandidato, empacar
from duna_buzon.cursor import SOLAPE
from duna_buzon.finanzas import FinanzasClient, MetaEntrada, ResultadoEnvio
from duna_buzon.graph import AdjuntoMetadata, MensajeResumen
from duna_buzon.identidad import identidad_de_contenido
from duna_buzon.limites import FUENTE_CORREO, excede_limites_no_truncables, truncar_asunto
from duna_buzon.proveedor import Proveedor
from duna_buzon.proveedor_errores import ProveedorAutenticacionError, ProveedorErrorTransitorio
from duna_buzon.reglas import MensajeCandidato, Reglas, coincide, parece_financiero_sin_coincidir
from duna_buzon.texto import (
    LIMITE_CARACTERES,
    entrada_excede_limite,
    html_a_texto,
    html_a_texto_con_saltos,
)


# BUZON-SINCRONIZAR-PROGRESO-OPERADOR-1 -- closed by
# BUZON-PASE-LARGO-RECUPERACION-1. Before this, a long recovery pass
# printed nothing at all until it finished or stopped (`cli.py` prints the
# ONE summary line only after `ejecutar_pasada` returns) -- an operator
# reading `registros` while one was still running had no way to tell a
# pass working through a big backlog from one that had hung. A progress
# call fires whichever threshold the running pass crosses FIRST since the
# last one (or since the pass started): every this many messages, or every
# this many seconds -- so an ordinary, short pass never fires one at all
# (byte-identical stdout to before this slice, the same "only shown when it
# found something" discipline every other optional counter in this
# connector already follows), while a slow one still gives the operator a
# pulse well inside `duna-buzon.timer`'s own 10-minute `OnCalendar=*:0/10`.
PROGRESO_CADA_N_MENSAJES = 200
PROGRESO_CADA_M_SEGUNDOS = 60.0


def _motivo_finanzas(resultado: ResultadoEnvio) -> str:
    """Builds the stop reason for a Finanzas response: side, step (always
    `enviar`, the client's only call) and the HTTP status, or -- for a
    transport failure -- the exception's class name. Never the token, a
    sender or a subject."""
    if resultado.codigo_http is not None:
        return f"finanzas enviar http={resultado.codigo_http}"
    return f"finanzas enviar error={resultado.clase_excepcion}"


# BUZON-VARIAS-PERSONAS-1 -- distinct, greppable text for the two estados
# `FinanzasClient.enviar_entrada` only ever returns under an assertion
# credential, so `cli.py`'s own multi-person loop can tell them apart from
# an ordinary `retry`/`rechazo_permanente` stop by the `motivo` string
# alone, without widening `_ejecutar_una_fuente`'s own return shape (kept
# exactly as it was for every existing caller/test).
def _motivo_usuario_no_existe(resultado: ResultadoEnvio) -> str:
    return f"cuenta/finanzas usuario_no_existe http={resultado.codigo_http}"


def _motivo_cuenta_rechazo_cliente(resultado: ResultadoEnvio) -> str:
    return f"cuenta rechazo_cliente http={resultado.codigo_http}"


@dataclass
class Contadores:
    vistos: int = 0
    reenviados: int = 0
    duplicados: int = 0
    # BUZON-YA-ENVIADOS-CONTADOR-1 -- a message skipped LOCALLY, before ever
    # building a request, because its own raw provider id is already in
    # `ids_ventana_inicial` (the overlap re-reading a message this SOURCE
    # already finished in an earlier pass -- see `ejecutar_pasada`'s own
    # `ids_ya_enviados` below). Never posted, never leaves this process.
    # Counted here BECAUSE `BUZON-RELEE-ULTIMO-1` folded it into `duplicados`
    # above -- the exact same counter a real Finanzas `200 duplicated`
    # answer also increments -- so a desk reading `duplicados=2` after that
    # slice could not tell "Finanzas said duplicated twice" from "this
    # source skipped its own overlap twice without ever asking Finanzas",
    # and the live proof that slice actually works (no repeated real POST)
    # read identically to the case it was built to fix. From this slice on,
    # `duplicados` means ONLY a real Finanzas `200 duplicated` answer again,
    # exactly as it did before `BUZON-RELEE-ULTIMO-1` ever existed.
    ya_enviados: int = 0
    omitidos_por_reglas: int = 0
    # A SUBSET of `omitidos_por_reglas` above, never a second total: how
    # many of those rule-skips carried a PDF/XML/ZIP attachment
    # (`reglas.parece_financiero_sin_coincidir`) -- a bank or employer
    # receipt-shaped message `reglas.json` was never told to recognise, by
    # sender, subject wording, or at all. Never a sender, a subject or a
    # filename -- a count only, same as every other counter here.
    omitidos_por_reglas_con_adjunto_financiero: int = 0
    # Also counts a message skipped BEFORE posting because `id_externo` or
    # `remitente` is over its own wire cap (`limites.py`) -- the same
    # permanent, cursor-advancing skip a 413/422 from Finanzas gets. ALSO
    # (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D) one whose own data this
    # pass could not turn into a postable entry at all -- an unexpected
    # exception from `ejecutar_pasada`'s own per-message `try` or
    # `reenvio.ejecutar_pasada_reenvio`'s own per-object one. Deliberately
    # the SAME counter, never a new field: every one of these is the exact
    # same observable outcome Carlos already reads today -- a message this
    # pass chose not to post, permanently, the cursor advancing past it
    # exactly like a 413/422 does -- never a new kind of output.
    omitidos_por_413_422: int = 0
    adjuntos_descartados: int = 0
    # BUZON-ADJUNTO-DESCARTADO-RAZON-1 -- the SAME total `adjuntos_
    # descartados` above counts, split by WHY: a size over `adjuntos.
    # LIMITE_TAMANO_ARCHIVO_BYTES` (caught either by a provider's own
    # pre-fetch check, `MensajeCompleto.adjuntos_descartados_por_tamano`,
    # or by `adjuntos.empacar` itself), a type `sniff_tipo_contenido` does
    # not recognise, the 10-attachments-per-entry cap, or the whole-request
    # 12,582,912-byte budget. `adjuntos_descartados` keeps meaning exactly
    # what it always did -- every existing reader stays correct -- these
    # four are a NEW breakdown of the same count, never a second total.
    adjuntos_descartados_por_tamano: int = 0
    adjuntos_descartados_por_tipo: int = 0
    adjuntos_descartados_por_cantidad: int = 0
    adjuntos_descartados_por_cuerpo: int = 0
    # BUZON-REENVIO-REMITENTE-1 -- a `reenvio` source only: the message's own
    # forwarding mailbox was not the one Cuenta Duna already has on file (or
    # could not be checked at all -- Cuenta unreachable, or no identifiable
    # forwarding mailbox on the message). Never moved, never posted: the
    # object stays in `pendientes/` for the next pass. Always 0 for every
    # other source kind.
    omitidos_por_confirmar: int = 0
    # BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1 -- a SUBSET of
    # `reenviados` (never a second total): how many of those were matched
    # not on the message's own outer sender/subject (`listar_mensajes`'s
    # own fields), but on the ORIGINAL sender/subject recovered from a
    # forwarded message's own body (`reenvio.extraer_origen`, reused
    # unchanged). Lets an operator see this path actually firing, never a
    # sender or a subject -- a count only, same as every other counter
    # here.
    coincididos_por_remitente_original: int = 0
    # BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- a SUBSET of `reenviados`
    # (never a second total, and never double-counted with `coincididos_
    # por_remitente_original` above -- the two tiers are mutually
    # exclusive per message, see `ejecutar_pasada`): how many were matched
    # on the ORIGINAL sender/subject recovered from a NESTED `message/
    # rfc822` attachment (Outlook's/Gmail's own "forward as attachment"),
    # never the outer wrapper's own fields. Never a sender or a subject --
    # a count only, same as every other counter here.
    coincididos_por_mensaje_anidado: int = 0
    # How many INLINE attachments (Graph/Gmail/IMAP's own `es_en_linea`)
    # were fetched and forwarded ANYWAY, because their own name looked
    # PDF/XML/ZIP-shaped (`reglas.nombre_parece_adjunto_financiero`) rather
    # than the decorative image `Content-Disposition: inline` almost always
    # means -- see each provider's own `obtener_mensaje_completo`. Never a
    # subset of `adjuntos_descartados` (these are INCLUDED, not dropped);
    # never a filename -- a count only, same as every other counter here
    # (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G).
    adjuntos_en_linea_incluidos: int = 0
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N -- Finanzas' own 200/201
    # response body carries `adjuntos_omitidos`: how many of the attachments
    # THIS entry's multipart POST included were themselves dropped on
    # Finanzas' own side (its own dedup, type or storage rule -- never
    # guessed here, only read off the wire; see `finanzas.ResultadoEnvio`).
    # Before this slice that field was parsed and then discarded -- an email
    # Finanzas stored (`reenviados`/`duplicados`) could still be missing the
    # one attachment that made it a receipt, with nothing anywhere saying
    # so. A SUBSET of neither `reenviados` nor `adjuntos_descartados` (this
    # connector's own pre-POST drops) -- a sum across every entry this pass
    # posted, never a filename or an entry id.
    adjuntos_omitidos_por_finanzas: int = 0
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AI -- a matched message whose
    # own HTML body was over `texto.LIMITE_CARACTERES_ENTRADA` BEFORE
    # `texto.html_a_texto` ever parsed it (named by `BUZON-SIGUIENTE-
    # SEGUIMIENTO-2026-12-04-T`'s own census: no provider caps a body's
    # size before fetching or decoding it). The message is still recorded
    # and posted -- `cuerpo_texto` carries a real, if truncated, prefix of
    # the body, never dropped -- and its attachments are fetched and
    # forwarded exactly as for any other message; this counts ONLY that
    # the text Finanzas received started from a capped body, never a
    # sender, a subject or a byte of the body itself.
    cuerpos_truncados_por_tamano: int = 0


@dataclass(frozen=True)
class ResultadoPasada:
    contadores: Contadores = field(default_factory=Contadores)
    cursor_final: datetime.datetime | None = None
    # The provider's own opaque resume token, carried the same way
    # `cursor_final` is -- see `graph.MensajeResumen.cursor_proveedor`.
    cursor_proveedor_final: str | None = None
    # BUZON-RELEE-ULTIMO-1 -- every raw provider id (`MensajeResumen.id`)
    # `_avanzar` finished this pass (whether freshly processed or already
    # skipped via `ids_ventana_inicial` below), keyed to its own `recibido_
    # en` -- `cli.py`'s `cursor.guardar_cursor` persists this alongside
    # `cursor_final`, the same way it already persists `cursor_proveedor_
    # final`. Carried on every return path, including a stopping failure,
    # exactly like `cursor_final` already is -- `debe_persistir_cursor`
    # below is what actually gates whether `cli.py` ever writes it to disk.
    ids_ventana_final: Mapping[str, datetime.datetime] = field(default_factory=dict)
    detenida_por_autenticacion: bool = False
    detenida_por_error_transitorio: bool = False
    detenida_por_rechazo_permanente: bool = False
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- a SUBSET of
    # `detenida_por_error_transitorio` above (never set without it): `True`
    # only when THIS stop is specifically Finanzas returning
    # `estado="retry"` after its own in-pass retries are exhausted
    # (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R`), never a provider-side
    # `ProveedorErrorTransitorio`. `cli.py`'s own `alerta.
    # marcar_finanzas_transitorio_consecutivas` reads this, not the broader
    # flag, so a source wedged on its OWN provider is never counted as
    # wedged on Finanzas.
    detenida_por_error_transitorio_finanzas: bool = False
    # BUZON-VARIAS-PERSONAS-1 -- the person this entry was posted for has no
    # Finanzas Personal user yet, or Cuenta Duna refused to sign for them
    # (403/404) -- never a unit failure, never the permanent-rejection
    # alert, only its own counted reason. Only ever set when the caller
    # passed `obtener_asercion`.
    detenida_por_usuario_no_existe: bool = False
    # Cuenta Duna refused the `buzon` CLIENT itself while signing (401, or
    # 422 `audiencia_no_permitida`) -- a misconfiguration of the whole
    # varias-personas path, not one person's own access. The caller stops
    # that path for the rest of the pass and fails the unit.
    detenida_por_cuenta_rechazo_cliente: bool = False
    # Which side (`graph`/`finanzas`), which step, and the HTTP status or
    # exception class -- set whenever any `detenida_por_*` flag above is
    # True. Never content: see `sincronizar.py`'s own `_motivo_finanzas` and
    # `graph.py`'s `GraphError.motivo`.
    motivo: str | None = None

    @property
    def debe_persistir_cursor(self) -> bool:
        return not (
            self.detenida_por_autenticacion
            or self.detenida_por_error_transitorio
            or self.detenida_por_rechazo_permanente
            or self.detenida_por_usuario_no_existe
            or self.detenida_por_cuenta_rechazo_cliente
        )


def _candidato_por_remitente_original(
    proveedor: Proveedor, mensaje: MensajeResumen, candidato: MensajeCandidato, reglas: Reglas
) -> MensajeCandidato | None:
    """`candidato` already failed `coincide` on `mensaje`'s own OUTER
    sender/subject, from an ORDINARY source (Graph/Gmail/IMAP) -- never the
    dedicated `reenvio` source, which already runs `reenvio.extraer_origen`
    over a real `.eml`. Called ONLY when the subject already looks
    forwarded (`reenvio.asunto_parece_reenviado`, the caller's own cheap
    gate) -- a message a provider's listing already shows is NOT a forward
    costs nothing beyond today's `omitidos_por_reglas` skip.

    Fetches ONLY this message's own body: `proveedor.obtener_mensaje_
    completo` called with an EMPTY attachment list, so no attachment is
    ever fetched for this check (point 3 of this slice's own spec) --
    `texto.html_a_texto_con_saltos` turns it into plain text WITHOUT
    collapsing it to one line, unlike the `html_a_texto` a matched message
    is actually posted with: the quoted-block regex below needs real line
    breaks. A synthetic single-part message is built from
    the OUTER sender/subject plus that body text and handed to `reenvio.
    extraer_origen` (never a second parser) -- its own tier 2 (a quoted
    "From: ... Subject: ..." block) recovers the ORIGINAL sender/subject
    when the body carries one; its own tier 3 fallback (no such block)
    returns the outer sender/subject unchanged, which can never newly
    match here (it already failed `coincide` moments ago) -- `None` in
    both that case and a genuine non-match on the recovered values; the
    nested-message-attachment shape (tier 1) is a named follow-up, never
    attempted here, since recognising it without ever fetching a real
    attachment's own bytes needs a provider-specific peek this slice does
    not build. Attachment NAMES stay the real outer message's own (never
    reconstructed from the body), exactly like `reenvio.py`'s own tier 2
    already keeps the outer message's real attachments."""
    from duna_buzon import reenvio

    completo = proveedor.obtener_mensaje_completo(mensaje.id, [])
    if not completo.cuerpo_html:
        cuerpo_texto = ""
    elif completo.es_html:
        cuerpo_texto = html_a_texto_con_saltos(completo.cuerpo_html)
    else:
        # Already plain text (a genuine `text/plain` leaf IMAP/Gmail
        # chose) -- never run through an HTML parser, which would read a
        # bank's own `<address@banco.com>` as a bogus tag and drop it.
        cuerpo_texto = completo.cuerpo_html.replace("\r\n", "\n")

    sintetico = email.message.EmailMessage()
    if mensaje.remitente:
        sintetico["From"] = mensaje.remitente
    if mensaje.asunto is not None:
        sintetico["Subject"] = mensaje.asunto
    sintetico.set_content(cuerpo_texto)

    origen = reenvio.extraer_origen(sintetico.as_bytes(), clave_objeto=mensaje.internet_message_id)
    candidato_original = MensajeCandidato(
        remitente=origen.remitente,
        asunto=origen.asunto,
        nombres_adjuntos=candidato.nombres_adjuntos,
    )
    if not coincide(candidato_original, reglas):
        return None
    return candidato_original


def _candidato_por_mensaje_anidado(
    proveedor: Proveedor, mensaje: MensajeResumen, metadatos_adjuntos: Sequence[AdjuntoMetadata], reglas: Reglas
) -> tuple[MensajeCandidato | None, tuple[AdjuntoCandidato, ...], str | None]:
    """`BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1` -- the OTHER forwarded
    shape `_candidato_por_remitente_original` above explicitly declines
    (its own docstring's "tier 1"): Outlook's/Gmail's own "forward as
    attachment", where the real bank's own From/Subject/attachments sit on
    a NESTED `message/rfc822` entity, never anywhere in this outer
    message's own fields or quoted body text. Gated on `metadatos_adjuntos`
    already in hand (`es_mensaje_anidado`, each provider's own cheap,
    already-fetched metadata) -- never a subject-prefix guess: a message
    with no such attachment costs nothing beyond today's `omitidos_por_
    reglas` skip, exactly like `_candidato_por_remitente_original`'s own
    gate.

    `proveedor.obtener_adjunto_crudo` is reached via `getattr` (`None` for
    a provider that does not implement it at all -- the `reenvio`/Zoho
    sources never call this function; every ordinary source's own client
    does) and never raises: `None` back means "no usable shape here",
    never a whole-pass stop over one unverified provider detail. The raw
    bytes it returns ARE a complete RFC822 message by MIME's own
    definition of what a `message/rfc822` part's content is -- so
    `reenvio.extraer_origen`, the SAME stdlib parser the dedicated
    `reenvio` source already uses for its own identical tier 1, reads them
    uniformly across every provider, with no second parser for this
    shape. `(None, (), None)` for every one of: no nested attachment, the
    fetch failing, or a genuine non-match on the recovered sender/subject/
    attachment names -- the outer message is then handled exactly as
    before this slice."""
    from duna_buzon import reenvio

    metadato_anidado = next((m for m in metadatos_adjuntos if m.es_mensaje_anidado), None)
    if metadato_anidado is None:
        return None, (), None

    obtener_adjunto_crudo = getattr(proveedor, "obtener_adjunto_crudo", None)
    if obtener_adjunto_crudo is None:
        return None, (), None

    crudo = obtener_adjunto_crudo(mensaje.id, metadato_anidado)
    if crudo is None:
        return None, (), None

    origen = reenvio.extraer_origen(crudo, clave_objeto=mensaje.internet_message_id)
    candidato_anidado = MensajeCandidato(
        remitente=origen.remitente,
        asunto=origen.asunto,
        nombres_adjuntos=[a.nombre for a in origen.adjuntos],
    )
    if not coincide(candidato_anidado, reglas):
        return None, (), None
    return candidato_anidado, origen.adjuntos, origen.cuerpo_texto


def ejecutar_pasada(
    *,
    proveedor: Proveedor,
    cliente_finanzas: FinanzasClient,
    reglas: Reglas,
    cursor_inicial: datetime.datetime,
    cursor_proveedor_inicial: str | None = None,
    # BUZON-RELEE-ULTIMO-1 -- the raw provider ids (`cursor.cargar_ids_
    # ventana`, `cli.py`'s own job to load) this source already finished as
    # of the START of this pass -- `None` (every caller before this slice,
    # and every test that does not pass it) means today's behaviour
    # exactly: nothing is known yet, so nothing is skipped on that basis.
    # Fixes the literal overlap re-read `cursor.SOLAPE`'s own docstring
    # already names: `desde_con_solape` below re-lists any message still
    # within 10 minutes of `cursor_inicial` -- INCLUDING the message that
    # IS `cursor_inicial`'s own boundary -- on every future pass for as
    # long as no newer mail moves the cursor past it, which before this
    # slice relied ENTIRELY on Finanzas answering `duplicated` for the same
    # `id_externo`. Keyed by the provider's own raw id (`MensajeResumen.id`,
    # available before any per-message fetch), never `id_externo` itself --
    # checking membership here costs nothing beyond what `listar_mensajes`
    # already yielded, unlike computing `id_externo` which can need a full
    # metadata fetch for a header-less message.
    ids_ventana_inicial: Mapping[str, datetime.datetime] | None = None,
    # BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1 -- a FIXED, one-time boundary
    # (`cursor.cargar_corte_identidad_zoho`/`guardar_corte_identidad_zoho`,
    # `cli.py`'s own job to load/create), never the moving `cursor_inicial`
    # above -- see `cursor.py`'s own docstring for why. `None` (every
    # caller before this slice, and every test that does not pass it) means
    # today's behaviour exactly: `es_identidad_de_contenido` alone decides,
    # unconditionally, exactly as before. When given, a message whose own
    # `recibido_en` is BEFORE this boundary keeps its provider's OLD
    # identity (`internet_message_id`) even when `es_identidad_de_
    # contenido` is set -- it is one this source could already have
    # forwarded under that old identity, before this boundary existed.
    corte_identidad_contenido: datetime.datetime | None = None,
    # The wire `origen` value for every entry this pass sends, already
    # resolved by the caller (`cli.py`): `None` with `BUZON_ENVIAR_ORIGEN`
    # unset or this source's own label over its wire cap
    # (`BUZON-ORIGEN-WIRE-1`).
    etiqueta_origen: str | None = None,
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F -- see this module's own
    # docstring. `None` (every caller before this slice, and every test
    # that does not pass it) means today's behaviour exactly: nothing
    # persisted until this function returns.
    punto_de_control: (
        Callable[[datetime.datetime, str | None, Mapping[str, datetime.datetime]], None] | None
    ) = None,
    # BUZON-SINCRONIZAR-PROGRESO-OPERADOR-1 -- see this module's own
    # `PROGRESO_CADA_N_MENSAJES`/`PROGRESO_CADA_M_SEGUNDOS`. `None` (every
    # caller before this slice, and every test that does not pass it) means
    # today's behaviour exactly: no progress line, ever.
    progreso: Callable[[Contadores], None] | None = None,
    # Injectable only so a test can pin elapsed time without really
    # sleeping -- every real caller leaves this at `time.monotonic`, never
    # wall-clock `datetime.datetime.now`, since this only ever measures an
    # INTERVAL within one process's own run, never a calendar moment.
    reloj: Callable[[], float] = time.monotonic,
    # BUZON-VARIAS-PERSONAS-1 -- threaded straight through to
    # `cliente_finanzas.enviar_entrada`; see that method's own docstring.
    # `None` (every caller before this slice) keeps the configured person's
    # own bearer token, unchanged.
    obtener_asercion: Callable[[], str] | None = None,
) -> ResultadoPasada:
    contadores = Contadores()
    cursor_final = cursor_inicial
    cursor_proveedor_final = cursor_proveedor_inicial
    desde_con_solape = cursor_inicial - SOLAPE

    # BUZON-RELEE-ULTIMO-1 -- `ids_ya_enviados` is a FIXED snapshot of what
    # was already known at the start of this pass (never mutated), so the
    # skip-check below never reacts to what THIS pass itself just finished;
    # `ids_ventana_final` is what grows, via `_avanzar`, into this pass's
    # own answer -- every id it already held, plus every one `_avanzar`
    # touches this time, which `cli.py` then persists as the NEXT pass's
    # own `ids_ventana_inicial`.
    ids_ya_enviados = frozenset(ids_ventana_inicial) if ids_ventana_inicial else frozenset()
    ids_ventana_final: dict[str, datetime.datetime] = (
        dict(ids_ventana_inicial) if ids_ventana_inicial else {}
    )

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

    def _avanzar(mensaje: MensajeResumen) -> None:
        nonlocal cursor_final, cursor_proveedor_final
        cursor_final = max(cursor_final, mensaje.recibido_en)
        ids_ventana_final[mensaje.id] = mensaje.recibido_en
        if mensaje.cursor_proveedor is not None:
            cursor_proveedor_final = mensaje.cursor_proveedor
        if punto_de_control is not None:
            # The identical cap the end-of-pass return applies below --
            # computed live, so a checkpoint never advances past a
            # provider row whose own date this pass never learned.
            #
            # BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1: the SAME cap also
            # applies for the whole pass whenever `proveedor` does not
            # confirm (`orden_fecha_ascendente_confirmado`, `getattr`
            # default `True` -- every provider before this slice, and
            # every fake a test builds without setting it) that
            # `listar_mensajes` yields in non-decreasing `recibido_en`
            # order. `max(cursor_final, ...)` above has no way to tell
            # "every message up to here is done" from "a NEWER message
            # happened to be listed before an OLDER, still-unprocessed
            # one" -- `graph.py` requests `$orderby=receivedDateTime asc`
            # explicitly (confirmed safe), and `cliente_imap.py` never
            # relies on this cap at all (its own per-folder UID watermark,
            # `cursor_proveedor_final`, resumes correctly regardless of
            # date order). `zoho.py` requests `sortorder=false` --
            # DOCUMENTED, CONFIRMED newest-first -- and `gmail.py`'s own
            # order was never confirmed either way. For both, a live
            # checkpoint taken mid-pass could otherwise persist a date
            # newer than an older, not-yet-seen message still queued
            # behind it; a kill or a handled stop (auth, a transient or
            # permanent Finanzas rejection) right then would make the next
            # pass's own `desde_con_solape` start AFTER that older
            # message, skipping it forever with no counter anywhere ever
            # naming it -- unlike `omitidos_por_error_proveedor`'s own
            # gap, which at least increments a count. Capping here costs
            # Zoho/Gmail only the INCREMENTAL part of `BUZON-SIGUIENTE-
            # SEGUIMIENTO-2026-12-04-F`'s own benefit (an interrupted pass
            # re-scans its whole backlog next time, exactly as every
            # provider already did before that slice) -- it never changes
            # what a pass that finishes normally persists, since by then
            # every message in range was already seen.
            cursor_seguro = (
                cursor_inicial
                if getattr(proveedor, "omitidos_por_error_proveedor", 0)
                or not getattr(proveedor, "orden_fecha_ascendente_confirmado", True)
                else cursor_final
            )
            punto_de_control(cursor_seguro, cursor_proveedor_final, ids_ventana_final)
        _tal_vez_progreso()

    try:
        for mensaje in proveedor.listar_mensajes(desde_con_solape):
            contadores.vistos += 1

            # BUZON-RELEE-ULTIMO-1 -- this message's own raw id was already
            # finished in an EARLIER pass (never this one: `ids_ya_enviados`
            # is a fixed snapshot of before this loop started), so the
            # overlap re-listing it is the known, accepted cost of `cursor.
            # SOLAPE` -- never a reason to fetch its body/attachments or
            # post it to Finanzas again. Counted as `ya_enviados`
            # (BUZON-YA-ENVIADOS-CONTADOR-1) -- a DIFFERENT counter from a
            # real Finanzas-side `duplicated` answer below, precisely
            # because this message never leaves this process at all: no
            # request was ever built or sent, so Finanzas never had a chance
            # to answer anything.
            if mensaje.id in ids_ya_enviados:
                contadores.ya_enviados += 1
                _avanzar(mensaje)
                continue

            # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D -- everything from
            # here through `empacar` reads THIS ONE message's own data
            # (provider-returned attachment metadata/body, its own subject,
            # its own date already known-good because `listar_mensajes`
            # already yielded it) and nothing else. Three prior slices each
            # found ONE call here that could raise on malformed data
            # (Graph's `contentBytes`, Zoho's `attachmentSize`, an unknown
            # charset) uncaught by this function and by `cli.py`'s own
            # per-source loop -- crashing not just this source's pass but
            # every OTHER source still queued behind it in the same run.
            # Rather than keep finding the next one, this `try` makes the
            # guarantee structural: ANY exception here, from ANY provider,
            # known today or not, means only THIS message could not be
            # turned into a postable entry -- skipped and counted exactly
            # like a 413/422 skip (`Contadores.omitidos_por_413_422`, see
            # its own docstring), never posted, never blocking. The cursor
            # still advances past it (`_avanzar`) because, unlike a row
            # `listar_mensajes` itself could not even parse (`omitidos_por_
            # error_proveedor`, whose date is genuinely unknown), THIS
            # message's own `recibido_en` is already known-good -- advancing
            # past it is a deliberate, permanent skip, not a guess.
            # `ProveedorAutenticacionError`/`ProveedorErrorTransitorio` are
            # re-raised unchanged: those mean the PROVIDER itself (not this
            # one message) is unreachable or unauthenticated, and must still
            # stop the whole pass exactly as before this slice. The
            # `cliente_finanzas.enviar_entrada` call below stays OUTSIDE
            # this `try` on purpose -- Finanzas' own response shape is a
            # cross-repo wire contract this slice does not touch, and
            # `enviar_entrada` never raises (`finanzas.py`'s own `except
            # httpx.TransportError` already turns a transport failure into
            # a `ResultadoEnvio`), so nothing here changes its behavior.
            try:
                metadatos_adjuntos: list[AdjuntoMetadata] = []
                if mensaje.tiene_adjuntos:
                    metadatos_adjuntos = proveedor.listar_adjuntos_metadata(mensaje.id)
                nombres_adjuntos = [metadato.nombre for metadato in metadatos_adjuntos]

                # BUZON-DEDUPE-SIN-MESSAGE-ID-1 -- this message's own real
                # RFC822 `Message-ID` header (`mensaje.internet_message_id`
                # unchanged, the ordinary case) is what Finanzas dedupes on
                # whenever one exists. Only when `mensaje.es_identidad_de_
                # contenido` says it does NOT -- `graph.py`/`gmail.py`/
                # `cliente_imap.py` each set it when THEIR OWN row carried
                # no such header -- is `id_externo` replaced with a hash
                # every provider reading the SAME physical message derives
                # identically, so the overlap this repository can now have
                # (`BUZON-DEDUPE-CUENTA-Y-LOCAL-1`) stops posting it twice
                # even without one.
                # BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1 -- `corte_identidad_
                # contenido` is `None` for every provider except Zoho
                # (`cli.py` only ever resolves and passes one for a
                # `proveedor == "zoho"` source), so this condition reduces
                # to exactly `mensaje.es_identidad_de_contenido` for
                # Graph/Gmail/IMAP, unchanged from before this slice.
                usar_identidad_de_contenido = mensaje.es_identidad_de_contenido and (
                    corte_identidad_contenido is None
                    or mensaje.recibido_en >= corte_identidad_contenido
                )
                id_externo = (
                    identidad_de_contenido(
                        remitente=mensaje.remitente,
                        recibido_en=mensaje.recibido_en,
                        asunto=mensaje.asunto,
                        adjuntos=[(metadato.nombre, metadato.tamano) for metadato in metadatos_adjuntos],
                    )
                    if usar_identidad_de_contenido
                    else mensaje.internet_message_id
                )

                candidato = MensajeCandidato(
                    remitente=mensaje.remitente,
                    asunto=mensaje.asunto,
                    nombres_adjuntos=nombres_adjuntos,
                )
                remitente_entrada = mensaje.remitente
                asunto_entrada = mensaje.asunto
                # Set only when this message matched via the NESTED
                # `message/rfc822` tier below -- its own adjuntos/cuerpo_
                # texto, already extracted, replace the outer message's
                # own `obtener_mensaje_completo` fetch entirely, since the
                # real financial attachments live one level down, never on
                # this outer wrapper (BUZON-REMITENTE-ORIGINAL-
                # ADJUNTO-RFC822-1).
                adjuntos_anidados: tuple[AdjuntoCandidato, ...] | None = None
                cuerpo_texto_anidado: str | None = None

                if not coincide(candidato, reglas):
                    # BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- tried
                    # FIRST (mirrors `reenvio.py`'s own tier ordering, 1
                    # before 2): Outlook's/Gmail's own "forward as
                    # attachment", the real bank's own From/Subject/
                    # attachments sitting on a NESTED `message/rfc822`
                    # entity. Gated on already-fetched metadata
                    # (`es_mensaje_anidado`) -- never an extra call for a
                    # message that carries no such attachment.
                    candidato_anidado, adjuntos_anidados_candidatos, cuerpo_texto_candidato = (
                        _candidato_por_mensaje_anidado(proveedor, mensaje, metadatos_adjuntos, reglas)
                    )
                    if candidato_anidado is not None:
                        contadores.coincididos_por_mensaje_anidado += 1
                        remitente_entrada = candidato_anidado.remitente
                        asunto_entrada = candidato_anidado.asunto
                        adjuntos_anidados = adjuntos_anidados_candidatos
                        cuerpo_texto_anidado = cuerpo_texto_candidato
                    else:
                        # BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1 --
                        # no nested-attachment shape (or it did not match);
                        # see if the ORIGINAL (bank) sender inside a
                        # forwarded message's own quoted body would have --
                        # gated by `asunto_parece_reenviado` so a message
                        # that is plainly not a forward pays nothing extra
                        # (no body fetch) and behaves byte for byte as it
                        # did before this slice.
                        from duna_buzon import reenvio

                        candidato_original = (
                            _candidato_por_remitente_original(proveedor, mensaje, candidato, reglas)
                            if reenvio.asunto_parece_reenviado(mensaje.asunto)
                            else None
                        )
                        if candidato_original is None:
                            contadores.omitidos_por_reglas += 1
                            if parece_financiero_sin_coincidir(candidato):
                                contadores.omitidos_por_reglas_con_adjunto_financiero += 1
                            _avanzar(mensaje)
                            continue
                        contadores.coincididos_por_remitente_original += 1
                        remitente_entrada = candidato_original.remitente
                        asunto_entrada = candidato_original.asunto

                if excede_limites_no_truncables(
                    id_externo=id_externo, remitente=remitente_entrada
                ):
                    contadores.omitidos_por_413_422 += 1
                    _avanzar(mensaje)
                    continue

                if adjuntos_anidados is not None:
                    cuerpo_texto = cuerpo_texto_anidado
                    candidatos_adjuntos = list(adjuntos_anidados)
                    adjuntos_descartados_proveedor = 0
                    adjuntos_descartados_por_tamano_proveedor = 0
                    adjuntos_en_linea_incluidos_proveedor = 0
                else:
                    completo = proveedor.obtener_mensaje_completo(mensaje.id, metadatos_adjuntos)
                    if not completo.cuerpo_html:
                        cuerpo_texto = None
                    elif completo.es_html:
                        if entrada_excede_limite(completo.cuerpo_html):
                            contadores.cuerpos_truncados_por_tamano += 1
                        cuerpo_texto = html_a_texto(completo.cuerpo_html)
                    else:
                        # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-S -- a
                        # genuine plain-text body (no HTML part at all,
                        # `MensajeCompleto.es_html=False`) is never run
                        # through the HTML parser, which would read a
                        # bare `<cuenta@banco.com>` or an account marker
                        # like `<1234-5678>` as a tag and silently drop
                        # it -- `MensajeCompleto.es_html`'s own docstring
                        # already named this exact gap for this one call
                        # site. Truncated to the same wire cap, mirroring
                        # `reenvio._adjuntos_y_cuerpo`'s own identical
                        # plain-text branch -- never collapsed, since this
                        # is already plain text, not HTML markup noise.
                        cuerpo_texto = completo.cuerpo_html[:LIMITE_CARACTERES]
                    candidatos_adjuntos = [
                        AdjuntoCandidato(nombre=a.nombre, contenido=a.contenido) for a in completo.adjuntos
                    ]
                    adjuntos_descartados_proveedor = completo.adjuntos_descartados
                    adjuntos_descartados_por_tamano_proveedor = completo.adjuntos_descartados_por_tamano
                    adjuntos_en_linea_incluidos_proveedor = completo.adjuntos_en_linea_incluidos
                asunto = truncar_asunto(asunto_entrada) if asunto_entrada is not None else None

                meta = MetaEntrada(
                    fuente=FUENTE_CORREO,
                    id_externo=id_externo,
                    remitente=remitente_entrada,
                    asunto=asunto,
                    recibido_en=mensaje.recibido_en,
                    cuerpo_texto=cuerpo_texto,
                    origen=etiqueta_origen,
                )
                empaque = empacar(meta.como_json(), candidatos_adjuntos)
            except (ProveedorAutenticacionError, ProveedorErrorTransitorio):
                raise
            except Exception:
                contadores.omitidos_por_413_422 += 1
                _avanzar(mensaje)
                continue

            contadores.adjuntos_descartados += (
                adjuntos_descartados_proveedor
                + adjuntos_descartados_por_tamano_proveedor
                + empaque.descartados
            )
            contadores.adjuntos_descartados_por_tamano += (
                adjuntos_descartados_por_tamano_proveedor + empaque.descartados_por_tamano
            )
            contadores.adjuntos_descartados_por_tipo += empaque.descartados_por_tipo
            contadores.adjuntos_descartados_por_cantidad += empaque.descartados_por_cantidad
            contadores.adjuntos_descartados_por_cuerpo += empaque.descartados_por_cuerpo
            contadores.adjuntos_en_linea_incluidos += adjuntos_en_linea_incluidos_proveedor

            resultado = cliente_finanzas.enviar_entrada(
                meta, empaque.incluidos, obtener_asercion=obtener_asercion
            )

            if resultado.estado == "forwarded":
                contadores.reenviados += 1
                if resultado.adjuntos_omitidos:
                    contadores.adjuntos_omitidos_por_finanzas += resultado.adjuntos_omitidos
                _avanzar(mensaje)
            elif resultado.estado == "duplicated":
                contadores.duplicados += 1
                if resultado.adjuntos_omitidos:
                    contadores.adjuntos_omitidos_por_finanzas += resultado.adjuntos_omitidos
                _avanzar(mensaje)
            elif resultado.estado == "rejected":
                contadores.omitidos_por_413_422 += 1
                _avanzar(mensaje)
            elif resultado.estado == "unauthorized":
                return ResultadoPasada(
                    contadores=contadores,
                    cursor_final=cursor_final,
                    cursor_proveedor_final=cursor_proveedor_final,
                    ids_ventana_final=ids_ventana_final,
                    detenida_por_autenticacion=True,
                    motivo=_motivo_finanzas(resultado),
                )
            elif resultado.estado == "rechazo_permanente":
                return ResultadoPasada(
                    contadores=contadores,
                    cursor_final=cursor_final,
                    cursor_proveedor_final=cursor_proveedor_final,
                    ids_ventana_final=ids_ventana_final,
                    detenida_por_rechazo_permanente=True,
                    motivo=_motivo_finanzas(resultado),
                )
            elif resultado.estado == "usuario_no_existe":
                return ResultadoPasada(
                    contadores=contadores,
                    cursor_final=cursor_final,
                    cursor_proveedor_final=cursor_proveedor_final,
                    ids_ventana_final=ids_ventana_final,
                    detenida_por_usuario_no_existe=True,
                    motivo=_motivo_usuario_no_existe(resultado),
                )
            elif resultado.estado == "cuenta_rechazo_cliente":
                return ResultadoPasada(
                    contadores=contadores,
                    cursor_final=cursor_final,
                    cursor_proveedor_final=cursor_proveedor_final,
                    ids_ventana_final=ids_ventana_final,
                    detenida_por_cuenta_rechazo_cliente=True,
                    motivo=_motivo_cuenta_rechazo_cliente(resultado),
                )
            else:  # "retry": 408, 429, a 5xx, or a connection error
                return ResultadoPasada(
                    contadores=contadores,
                    cursor_final=cursor_final,
                    cursor_proveedor_final=cursor_proveedor_final,
                    ids_ventana_final=ids_ventana_final,
                    detenida_por_error_transitorio=True,
                    detenida_por_error_transitorio_finanzas=True,
                    motivo=_motivo_finanzas(resultado),
                )
    except ProveedorAutenticacionError as exc:
        return ResultadoPasada(
            contadores=contadores,
            cursor_final=cursor_final,
            cursor_proveedor_final=cursor_proveedor_final,
            ids_ventana_final=ids_ventana_final,
            detenida_por_autenticacion=True,
            motivo=str(exc),
        )
    except ProveedorErrorTransitorio as exc:
        return ResultadoPasada(
            contadores=contadores,
            cursor_final=cursor_final,
            cursor_proveedor_final=cursor_proveedor_final,
            ids_ventana_final=ids_ventana_final,
            detenida_por_error_transitorio=True,
            motivo=str(exc),
        )

    cursor_final_seguro = cursor_inicial if getattr(proveedor, "omitidos_por_error_proveedor", 0) else cursor_final
    return ResultadoPasada(
        contadores=contadores,
        cursor_final=cursor_final_seguro,
        cursor_proveedor_final=cursor_proveedor_final,
        ids_ventana_final=ids_ventana_final,
    )
