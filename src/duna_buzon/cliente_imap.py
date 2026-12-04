"""The IMAP provider -- read-only, UID-addressed, satisfying `proveedor.Proveedor`
exactly the way `GraphClient` does, with no change to that shape.

NEVER CHANGE THE MAILBOX: this module opens every folder it reads with
`EXAMINE` (via `select(..., readonly=True)`), never `SELECT`; every fetch
of a message's content uses `BODY.PEEK[...]`, never `BODY[...]`, so
nothing is ever marked `\\Seen`; and there is no method anywhere in this
class that sends `STORE`, `COPY`, `MOVE` or `EXPUNGE` -- `tests/
test_cliente_imap.py` proves both from the outside, against a fake server
that records every command it receives, for every folder it examines, not
only `INBOX`.

BUZON-FUENTE-IMAP-CARPETAS-1: this provider reads every selectable folder,
not only `INBOX` -- `legal@duna.solutions` files invoices and contracts
into folders by Zoho rule, and a connector that only looked at `INBOX`
would miss them, unlike the Microsoft source (`graph.py`), whose
`/me/messages` already reaches every folder. A folder is skipped when:
`\\Noselect` is present (the server itself says it cannot be opened), or
one of the SPECIAL-USE attributes `\\Trash`, `\\Junk`, `\\Sent`,
`\\Drafts`, `\\All` (RFC 6154) is present. When a folder carries NO
SPECIAL-USE attribute at all -- not even a different one, like `\\Archive`
or `\\Flagged`, which would prove the server already answered the
question -- `_NOMBRES_EXCLUIDOS` excludes it by name instead. That name
list is NOT mirrored from the
Microsoft source: `graph.py`'s own docstring and `BUZON-FUENTE-IMAP-1`'s
open follow-up (`DECISIONS.md`) both record that `/me/messages` excludes
no folder at all, by name or otherwise, so there was nothing to cite --
`_NOMBRES_EXCLUIDOS` is this provider's own, built from the names Zoho,
Gmail and Outlook actually use for Trash/Junk/Sent/Drafts/All-Mail.

`carpetas` (`BUZON-IMAP-CARPETAS-INCLUIDAS-1`), when given, narrows
`_carpetas_a_examinar` to ONLY folders whose LIST name equals one of its
entries or sits under one of them in the server's own hierarchy --
`entrada + <delimiter> + anything`, the delimiter each LIST response line
carries itself (quoted string, or `NIL` -- no hierarchy -- parsed to
`None`). This is never a bare prefix match: a folder named "Legales" is
never mistaken for a child of an entry "Legal", since it does not start
with `"Legal" + delimiter`. The exclusion rules above still apply first --
`carpetas` can only ever narrow further, never pull in a Trash/Junk/Sent/
Drafts/All-Mail folder. `None` (the default, and every source before this
slice) means today's behaviour exactly: every folder not excluded. The
cursor is pruned to match: a folder whose stored cursor is no longer
included (because `carpetas` changed, or the folder itself became
excluded) is dropped from `cursor_proveedor` the next time `listar_mensajes`
runs, never carried forward silently.

The cursor is now per folder: `(UIDVALIDITY, UID)` for each folder kept,
since UID is only unique within one folder and UIDVALIDITY changing means
the server reset that folder's own UID numbering, never another folder's.
The resume token this provider sets on `graph.MensajeResumen.
cursor_proveedor` is a JSON object mapping folder name to that folder's own
`"<uidvalidity>:<uid>"` pair -- opaque to everything outside this module,
exactly like the single pair was before this slice. `cursor_proveedor_inicial`
also accepts that OLD single-pair format (no folder could use it but
`INBOX`, since that was the only folder this provider ever read before this
slice) and reads it as `{"INBOX": "<uidvalidity>:<uid>"}`, so a source
already synced under `BUZON-FUENTE-IMAP-1` resumes exactly where `INBOX`
left off instead of re-scanning it. A folder whose UIDVALIDITY changes
restarts from the pass's own date cursor, never from UID zero -- the same
`_buscar_uids` fallback as before this slice, now evaluated once per
folder instead of once per connection.

Connecting is LAZY: `__init__` does no I/O at all (mirrors `GraphClient`,
whose `httpx.Client` does not connect until the first request) --
`construir_proveedor` can build this client without risking an exception
outside `sincronizar.py`'s own try/except, so one source's bad credential
never stops another source's pass.

BUZON-IMAP-MENSAJE-AISLADO-1: one folder's own `EXAMINE`/`SEARCH`, or one
message's own FETCH or content (a header, BODYSTRUCTURE or INTERNALDATE
this module's own hand-written parser cannot make sense of), no longer
kills `listar_mensajes` outright. Before this slice, EITHER raised straight
out of this generator, UNCAUGHT, which `sincronizar.py`'s own single
try/except turns into a whole-pass stop -- and since the per-folder cursor
can never advance past a message a pass could not finish (invariant 5), the
SAME folder or message would be hit again, identically, on every future
pass: a source could see its own folders list fine (`carpetas <id>` never
goes through this code path) while forwarding nothing at all, forever, from
one bad folder or one malformed message it happened to reach first. Now
each is caught, skipped and counted (`omitidos_por_error_proveedor`, read by
`cli.py` the same way `GraphClient.reintentos_usados`/`top_lista_usado`
already are) -- every OTHER folder, and every OTHER message, still gets
processed and forwarded in the SAME pass. Never a connection-level failure:
`OSError`/`imaplib.IMAP4.abort` are not in the caught tuple, so those still
propagate and stop the whole pass exactly as before -- only a clean,
protocol- or content-level problem with ONE specific folder or message is
treated as skippable.

BUZON-IMAP-FECHA-DROP-VISIBLE-1: the per-folder UID watermark is the truth
about "new in this folder" -- a message whose UID sits past the stored
watermark is new, whatever its own INTERNALDATE or Date header says. Before
this slice, `listar_mensajes` compared EVERY candidate message's
INTERNALDATE against `desde` and silently dropped (a bare `continue`,
uncounted) anything earlier -- correct for the date-bounded SINCE fallback
(day granularity can return a message from the right day but before the
exact timestamp), but wrong for a genuine UID-resume: a server-side filing
rule (e.g. Zoho moving a message into a different folder) can leave
INTERNALDATE at the message's ORIGINAL received time, long before `desde`,
even though its UID in the destination folder is brand new. That dropped
message was never counted anywhere, and the folder's own watermark never
advanced past it either (the drop happened before `mapa_cursor` was
touched) -- so the SAME uncounted drop repeated on every future pass,
wedging that folder's watermark (and, by extension, the connector's single
global cursor, see `sincronizar.py`) at the same point forever, with no
error anywhere: `BUZON-ZOHO-CURSOR-QUIETO-INV-1`'s own candidate explanation
for a source stuck at `vistos=0` with nothing in any log. Now the date
comparison applies ONLY on the SINCE-fallback path; a genuine UID-resume
never drops on date, full stop. Where a message IS skipped for a date
reason, it is counted (`omitidos_por_fecha_proveedor`, read by `cli.py` the
same way `omitidos_por_error_proveedor` already is) and the watermark still
advances past it, so nothing can wedge on this path again.

BUZON-IMAP-CARPETAS-CASEFOLD-1: `_carpeta_en_lista` now casefolds both
sides, the same as `_carpeta_excluida` already does -- an operator-entered
`carpetas` entry must match a server folder name regardless of case.

BUZON-IMAP-CONEXION-ROTA-1: a genuine connection-level failure
(`OSError`/`imaplib.IMAP4.abort`) at `_listar_carpetas_crudo`/
`_examinar_carpeta`/`_buscar_uids`/`_fetch_uno` is now translated into this
module's own `ClienteImapConexionError` (via `_invocar_conexion`) rather
than propagating as imaplib's raw exception -- the same reason
`_conexion_activa` already translates it for `conectar`/`login`: imaplib's
own exception text can carry the server's own unparsed response bytes,
which invariant 2 forbids printing or logging. The translation changes
nothing about WHICH failures stop the whole pass: `ClienteImapConexionError`
is a `ProveedorErrorTransitorio`, same as before, and is deliberately NOT
one of `_ERRORES_DE_CONTENIDO_AISLABLES` and not a `ClienteImapErrorTransitorio`
either, so neither the per-folder nor the per-message catch below can ever
mistake a broken connection for a problem with just one folder or message.

BUZON-CARPETAS-CONTEO-1: `diagnosticar_carpeta`, for the `carpetas` operator
command only -- never called from `listar_mensajes`. `_examinar_carpeta`'s
own EXAMINE already carries a folder's MESSAGES (EXISTS) count alongside
UIDVALIDITY/UIDNEXT, so this reads it straight off that same response. The
folder's own watermark comes from THIS client's own `_cursor_inicial_mapa`
-- the INITIAL cursor only, exactly what the live pass would have resumed
from, never updated by this diagnostic itself. How many messages carry a UID
past that watermark is counted with one more `UID SEARCH`, the same
"N:*" shape `_buscar_uids` already issues, with the same empty-range guard
-- never a FETCH, so no content is ever read. `nuevos` is `None` whenever
`marca` is `None` (never synced under BUZON-IMAP-FECHA-DROP-Y-SILENCIO-1 or
later) or names a UIDVALIDITY the server no longer has: in both cases a
count against today's UID sequence would mean nothing, since the live pass
itself would fall back to the date cursor rather than compare UIDs.

BUZON-CARPETAS-CONTEO-NO-LEIDAS-1: `diagnosticar_carpeta_no_leida`, for the
`carpetas` operator command only -- never called from `listar_mensajes`.
BUZON-CARPETAS-CONTEO-1 above already answers "is a READ folder stuck", but
had nothing to say about a folder this source was never going to read at
all: before this slice, `carpetas <id>` printed such a folder's name and
flags and stopped there, so an operator staring at every READ folder sitting
at `nuevos=0` could not tell "nothing arrived anywhere" from "mail is piling
up in Spam, which this source never looked at in the first place". Reuses
the exact same read-only EXAMINE `diagnosticar_carpeta` already issues --
MESSAGES and UIDNEXT only, never UIDVALIDITY or a watermark, since this
source has no cursor at all for a folder it has never synced. For a
Junk/Spam folder specifically (`_carpeta_es_spam`, the `\\Junk`-first,
name-fallback-only-when-no-OTHER-SPECIAL-USE-attribute rule
`_carpeta_excluida` already applies, narrowed to Junk/Spam), also counts how
many messages arrived in the last 7 days with one more `UID SEARCH SINCE`
-- never a FETCH, so no content is ever read -- and never guesses: a SEARCH
the server itself refuses is reported as unknown, with its own reason,
rather than silently omitted or assumed zero.

BUZON-IMAP-BODYSTRUCTURE-CACHE-1: before this slice, a message with an
attachment that matched a rule had its own BODYSTRUCTURE fetched THREE
times over the wire for the exact same, unchanged structure -- once inside
`listar_mensajes`'s own combined FETCH (`UID INTERNALDATE BODY.PEEK[...]
BODYSTRUCTURE`), again by `listar_adjuntos_metadata` (`sincronizar.py`
calls it right after, for every message with `tiene_adjuntos`), and a
third time by `obtener_mensaje_completo` (called next, for a message that
matched a rule) -- three IMAP round trips to parse the identical
parenthesized list, on a connector whose own recent history
(BUZON-IMAP-CONEXION-ROTA-1) is about a connection breaking mid-pass: every
extra round trip is one more chance for that to happen on a message this
client had already read successfully. `_obtener_hojas` now reuses the ONE
parse `listar_mensajes` already did (`self._cache_hojas`, a single UID/
parts pair, since the caller always finishes one message -- its metadata
AND its body -- before this generator ever yields another) for both
callers; a UID the cache does not hold (either call used standalone,
outside a `listar_mensajes` loop, as tests already exercise) still fetches
BODYSTRUCTURE fresh, exactly as before this slice. Content fetches
(`BODY.PEEK[<n>]`, the actual bytes) are untouched -- only the redundant
STRUCTURE parse is ever skipped, never a byte of content.
"""

from __future__ import annotations

import datetime
import email
import email.errors
import email.header
import email.utils
import imaplib
import json
import quopri
import re
from base64 import b64decode
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from duna_buzon import temporizadores
from duna_buzon.adjuntos import LIMITE_TAMANO_ARCHIVO_BYTES
from duna_buzon.graph import AdjuntoDescargado, AdjuntoMetadata, MensajeCompleto, MensajeResumen
from duna_buzon.proveedor_errores import ProveedorAutenticacionError, ProveedorErrorTransitorio
from duna_buzon.reglas import nombre_parece_adjunto_financiero

BUZON_PREDETERMINADO = "INBOX"

# RFC 6154 SPECIAL-USE attributes that mean "never read this folder as a
# source of financial mail": the three Microsoft itself names in `graph.py`'s
# own docstring as never containing new mail worth seeing (Sent, Drafts), a
# Trash/Junk folder (never financial mail, and -- for Trash on a server that
# does not purge -- a near-duplicate of whatever moved there from a kept
# folder), and `\All` (a server's own all-mail view, e.g. Gmail's "All Mail",
# which would otherwise re-surface every message a kept folder already
# yields).
_BANDERAS_EXCLUIDAS = frozenset(b.casefold() for b in ("\\Trash", "\\Junk", "\\Sent", "\\Drafts", "\\All"))
_BANDERA_NO_SELECCIONABLE = "\\noselect"

# Every SPECIAL-USE attribute RFC 6154 (plus Gmail's own `\Important`)
# defines, not only the five excluded above -- so that a folder the server
# marks `\Archive` or `\Flagged` is recognised as "SPECIAL-USE IS present,
# just not one of the excluded kinds" and never falls through to the name
# check below, which would otherwise be guessing about a folder the server
# already told this provider the real answer for.
_ATRIBUTOS_SPECIAL_USE_CONOCIDOS = frozenset(
    a.casefold() for a in ("\\All", "\\Archive", "\\Drafts", "\\Flagged", "\\Important", "\\Junk", "\\Sent", "\\Trash")
)

# The SPECIAL-USE fallback: names this provider itself treats as Trash/Junk/
# Sent/Drafts/All-Mail when a folder's LIST response carries none of
# `_BANDERAS_EXCLUIDAS` at all -- NOT mirrored from the Microsoft source,
# which excludes no folder by name (see this module's own docstring). Drawn
# from the default English folder names Zoho (today's one IMAP source),
# Gmail and Outlook/Exchange actually use.
_NOMBRES_EXCLUIDOS = frozenset(
    n.casefold()
    for n in (
        "Trash",
        "Deleted Items",
        "Deleted Messages",
        "Junk",
        "Junk E-mail",
        "Junk Email",
        "Spam",
        "Sent",
        "Sent Items",
        "Sent Messages",
        "Drafts",
        "All Mail",
    )
)

_MESES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MESES_INDICE = {mes: i + 1 for i, mes in enumerate(_MESES)}

_RE_LITERAL_FINAL = re.compile(r"\{\d+\}\s*$")
_RE_UID = re.compile(r"\bUID (\d+)")
_RE_INTERNALDATE = re.compile(
    r'INTERNALDATE "(\d{2})-(\w{3})-(\d{4}) (\d{2}):(\d{2}):(\d{2}) ([+-]\d{4})"'
)


class ClienteImapError(Exception):
    """Base for every failure this client raises. Carries only the step
    and, for a protocol-level problem, the server's own response code --
    never a header, a body, or the password."""

    def __init__(self, paso: str, *, detalle: str | None = None) -> None:
        self.paso = paso
        self.detalle = detalle
        mensaje = f"imap {paso}" + (f" detalle={detalle}" if detalle else "")
        super().__init__(mensaje)


class ClienteImapAutenticacionError(ClienteImapError, ProveedorAutenticacionError):
    """LOGIN failed -- the stored app password is no longer good."""


class ClienteImapErrorTransitorio(ClienteImapError, ProveedorErrorTransitorio):
    """A command the server did not answer `OK` to, or answered with a
    response this client could not make sense of -- the connection itself
    is still up. Treated as transient."""


class ClienteImapConexionError(ClienteImapError, ProveedorErrorTransitorio):
    """A genuine connection-level failure: a broken socket (`OSError`) or
    imaplib's own `abort` (the server closed the connection, or sent
    something imaplib's own parser could not make sense of). A sibling of
    `ClienteImapErrorTransitorio`, never a subclass of it and never one of
    `_ERRORES_DE_CONTENIDO_AISLABLES`: every later folder and message in
    this pass would fail identically, so this must propagate and stop the
    whole pass (invariant 5), exactly as the raw `OSError`/`imaplib.IMAP4.
    abort` it replaces already did -- only the exception TYPE changes, so
    nothing outside this module ever prints or logs the server's own raw,
    unparsed response text."""


# Raised by this module's own hand-written IMAP grammar (`_parsear_valor`
# and everything built on it) or by the stdlib `email` parser against one
# folder's `EXAMINE` response or one message's own FETCH/headers/
# BODYSTRUCTURE -- never a connection-level failure. A broken socket or
# imaplib's own `abort` is translated by `_invocar_conexion` into
# `ClienteImapConexionError` (BUZON-IMAP-CONEXION-ROTA-1), a SIBLING of
# `ClienteImapErrorTransitorio` deliberately left out of this tuple, so it
# still propagates and stops the whole pass exactly as the raw exception it
# replaces already did. `listar_mensajes` catches exactly this tuple to skip
# ONE folder or ONE message rather than let it kill every other one in the
# same pass (BUZON-IMAP-MENSAJE-AISLADO-1) -- the same "one odd entry must
# never stop every other one from being read" principle `_listar_carpetas_crudo`
# already applies to a single unparseable `LIST` line.
_ERRORES_DE_CONTENIDO_AISLABLES = (
    ClienteImapErrorTransitorio,
    ValueError,
    IndexError,
    LookupError,
    UnicodeError,
    email.errors.MessageError,
)


class ConexionImapProtocolo(Protocol):
    """The handful of `imaplib.IMAP4`/`IMAP4_SSL` calls this module makes
    -- the seam tests inject a fake behind, connected to an in-process
    fake server instead of a real one."""

    def login(self, usuario: str, password: str) -> tuple[str, list]: ...

    def list(self, directory: str = '""', pattern: str = "*") -> tuple[str, list]: ...

    def select(self, mailbox: str, readonly: bool) -> tuple[str, list]: ...

    def response(self, name: str) -> tuple[str | None, list]: ...

    def uid(self, command: str, *args: str) -> tuple[str, list]: ...

    def logout(self) -> tuple[str, list]: ...


def _construir_conexion_ssl_real(host: str, puerto: int) -> ConexionImapProtocolo:
    # BUZON-GRAPH-TIMEOUT-1 -- explicit, never imaplib's own default (no
    # timeout at all, i.e. a socket that can block forever).
    return imaplib.IMAP4_SSL(host, puerto, timeout=temporizadores.TIMEOUT_IMAP_SEGUNDOS)


# ---------------------------------------------------------------------------
# Wire-level parsing: IMAP's own parenthesized-list syntax (ENVELOPE-less --
# this module reads headers via BODY.PEEK[HEADER.FIELDS (...)] instead,
# which is plain RFC 822 text, not a structure to parse by hand), plus
# BODYSTRUCTURE and the literal payload a FETCH may carry alongside it.
# ---------------------------------------------------------------------------


def _unir_respuesta_fetch(entradas: Sequence[Any]) -> tuple[str, bytes | None]:
    """One FETCH response, reassembled into one string with any literal's
    `{n}` marker stripped (the structural fields never span across it, so
    this never merges two tokens), plus that literal's own bytes -- a
    header block, or one part's raw content. At most one literal is ever
    requested in a single call this module makes."""
    texto: list[str] = []
    literal: bytes | None = None
    for entrada in entradas:
        if isinstance(entrada, tuple):
            prefijo, datos_literal = entrada
            texto.append(_RE_LITERAL_FINAL.sub("", prefijo.decode("utf-8", errors="replace")))
            literal = datos_literal
        else:
            texto.append(entrada.decode("utf-8", errors="replace"))
    return "".join(texto), literal


def _saltar_espacios(texto: str, pos: int) -> int:
    while pos < len(texto) and texto[pos] == " ":
        pos += 1
    return pos


def _parsear_valor(texto: str, pos: int) -> tuple[Any, int]:
    pos = _saltar_espacios(texto, pos)
    if texto[pos] == "(":
        return _parsear_lista(texto, pos)
    if texto[pos] == '"':
        return _parsear_cadena(texto, pos)
    return _parsear_atomo(texto, pos)


def _parsear_lista(texto: str, pos: int) -> tuple[list, int]:
    pos += 1  # '('
    items: list[Any] = []
    pos = _saltar_espacios(texto, pos)
    while pos < len(texto) and texto[pos] != ")":
        valor, pos = _parsear_valor(texto, pos)
        items.append(valor)
        pos = _saltar_espacios(texto, pos)
    return items, pos + 1  # consume ')'


def _parsear_cadena(texto: str, pos: int) -> tuple[str, int]:
    pos += 1  # '"'
    caracteres: list[str] = []
    while texto[pos] != '"':
        if texto[pos] == "\\":
            pos += 1
        caracteres.append(texto[pos])
        pos += 1
    return "".join(caracteres), pos + 1


def _parsear_atomo(texto: str, pos: int) -> tuple[str | None, int]:
    inicio = pos
    while pos < len(texto) and texto[pos] not in " ()":
        pos += 1
    atomo = texto[inicio:pos]
    return (None if atomo == "NIL" else atomo), pos


def _parsear_linea_list(texto: str) -> tuple[list[str], str | None, str] | None:
    """One `LIST` response line: `(<flags>) "<delimiter>" <name>`, where
    `<name>` (and the delimiter) may be a quoted string or an atom (`NIL`
    for the delimiter on a server that has none, parsed to `None` here).
    Reuses the same parenthesized-list/string/atom grammar `_parsear_valor`
    already speaks for `BODYSTRUCTURE`, since IMAP's flag list is exactly
    that grammar. Returns `None` for a line this provider cannot make sense
    of -- caller skips it rather than failing the whole `LIST`."""
    texto = texto.strip()
    if not texto.startswith("("):
        return None
    try:
        banderas, pos = _parsear_lista(texto, 0)
        pos = _saltar_espacios(texto, pos)
        delimitador, pos = _parsear_valor(texto, pos)
        pos = _saltar_espacios(texto, pos)
        if pos >= len(texto):
            return None
        nombre, _ = _parsear_valor(texto, pos)
    except IndexError:
        return None
    if not isinstance(nombre, str):
        return None
    return (
        [str(b) for b in banderas if b is not None],
        delimitador if isinstance(delimitador, str) else None,
        nombre,
    )


def _carpeta_excluida(banderas: Sequence[str], nombre: str) -> bool:
    banderas_cf = {b.casefold() for b in banderas}
    if _BANDERA_NO_SELECCIONABLE in banderas_cf:
        return True
    if banderas_cf & _BANDERAS_EXCLUIDAS:
        return True
    if banderas_cf & _ATRIBUTOS_SPECIAL_USE_CONOCIDOS:
        # A DIFFERENT known SPECIAL-USE attribute (e.g. `\Archive`) -- the
        # server already answered the question, so this folder is kept
        # regardless of what it happens to be named.
        return False
    return nombre.casefold() in _NOMBRES_EXCLUIDOS


# BUZON-CARPETAS-CONTEO-NO-LEIDAS-1 -- the Junk/Spam subset of
# `_BANDERAS_EXCLUIDAS`/`_NOMBRES_EXCLUIDOS` above, used only to decide
# whether an UNREAD folder's own 7-day arrival count is worth asking the
# server for at all: `carpetas`'s own report has nothing useful to say
# about a Trash, Sent, Drafts or All-Mail folder filling up, only about a
# Junk/Spam one, since that is the one place bank or customer mail could be
# silently piling up unseen.
_BANDERA_JUNK = "\\junk"
_NOMBRES_JUNK = frozenset(n.casefold() for n in ("Junk", "Junk E-mail", "Junk Email", "Spam"))


def _carpeta_es_spam(banderas: Sequence[str], nombre: str) -> bool:
    """Whether `nombre` is a Junk/Spam folder -- `\\Junk` (RFC 6154) first,
    the same flag-first, name-fallback-only-when-no-OTHER-known-SPECIAL-USE
    attribute rule `_carpeta_excluida` already applies above, scoped to
    Junk/Spam only: a folder flagged `\\Trash` (or any other known
    SPECIAL-USE attribute) is never mistaken for Junk by this check, even
    if it happens to be named "Spam"."""
    banderas_cf = {b.casefold() for b in banderas}
    if _BANDERA_JUNK in banderas_cf:
        return True
    if banderas_cf & _ATRIBUTOS_SPECIAL_USE_CONOCIDOS:
        return False
    return nombre.casefold() in _NOMBRES_JUNK


def _carpeta_en_lista(nombre: str, delimitador: str | None, carpetas: Sequence[str]) -> bool:
    """`nombre` matches one of `carpetas`' own entries exactly, or sits
    under one of them in the server's own hierarchy (`entrada +
    delimitador + lo-que-sea`). Never a bare prefix match -- without the
    delimiter boundary, an entry "Legal" would wrongly match a sibling
    folder "Legales". Casefolds both sides (BUZON-IMAP-CARPETAS-CASEFOLD-1),
    the same as `_carpeta_excluida` already does -- an operator-entered
    `carpetas` entry must match a server folder name regardless of case."""
    nombre_cf = nombre.casefold()
    for entrada in carpetas:
        entrada_cf = entrada.casefold()
        if nombre_cf == entrada_cf:
            return True
        if delimitador and nombre_cf.startswith(entrada_cf + delimitador.casefold()):
            return True
    return False


def _entrecomillar_imap(nombre: str) -> str:
    """A mailbox name as an IMAP quoted string, escaping the two characters
    that grammar reserves (`\\` and `"`) -- always quoted, even for a plain
    name like `INBOX`, since quoting a name that needed none is always
    valid and this provider never needs to tell the two cases apart."""
    escapado = nombre.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escapado}"'


def _invocar_conexion(paso: str, llamada: Callable[[], tuple[str, list]]) -> tuple[str, list]:
    """Runs one `ConexionImapProtocolo` call, translating a genuine
    connection-level failure (`OSError`, or imaplib's own `abort`) into this
    module's own `ClienteImapConexionError` -- never imaplib's raw
    exception, which for `abort` can carry the server's own unparsed
    response bytes (content invariant 2 forbids printing or logging).
    `ClienteImapConexionError` still propagates and stops the whole pass
    exactly like the raw exception it replaces (BUZON-IMAP-CONEXION-ROTA-1,
    see this module's own docstring) -- only the exception TYPE changes."""
    try:
        return llamada()
    except (OSError, imaplib.IMAP4.abort) as exc:
        raise ClienteImapConexionError(paso, detalle=type(exc).__name__) from exc


def _parsear_bodystructure(texto: str) -> list:
    idx = texto.index("BODYSTRUCTURE") + len("BODYSTRUCTURE")
    valor, _ = _parsear_valor(texto, idx)
    return valor


def _parametros_a_dict(valor: list | None) -> dict[str, str]:
    if not valor:
        return {}
    it = iter(valor)
    return {str(k).upper(): str(v) for k, v in zip(it, it, strict=False) if k is not None}


@dataclass(frozen=True)
class _ParteHoja:
    numero: str
    tipo: str
    subtipo: str
    nombre: str | None
    tamano: int
    codificacion: str
    charset: str
    es_adjunto: bool
    es_en_linea: bool


def _particionar_bodystructure(valor: list, numero: str = "") -> list[_ParteHoja]:
    """Walks one BODYSTRUCTURE into its leaf parts, numbered the way IMAP
    `FETCH BODY[<n>]` addresses them: a multipart's children are `1`, `2`,
    ...; a nested multipart's own children extend that with another dot
    (`1.1`, `1.2`); a message with no multipart wrapper has exactly one
    leaf, part `1`."""
    es_multipart = isinstance(valor[0], list)
    if es_multipart:
        hojas: list[_ParteHoja] = []
        for i, hijo in enumerate(valor):
            if not isinstance(hijo, list):
                break  # the multipart subtype string, then its own extension fields
            sub_numero = f"{numero}.{i + 1}" if numero else str(i + 1)
            hojas.extend(_particionar_bodystructure(hijo, sub_numero))
        return hojas

    tipo = (valor[0] or "").upper()
    subtipo = (valor[1] or "").upper()
    parametros_tipo = _parametros_a_dict(valor[2] if len(valor) > 2 else None)
    codificacion = (valor[5] or "7BIT").upper() if len(valor) > 5 else "7BIT"
    tamano = int(valor[6]) if len(valor) > 6 and valor[6] is not None else 0

    idx = 7
    if tipo == "TEXT":
        idx += 1  # lines
    elif tipo == "MESSAGE" and subtipo == "RFC822":
        idx += 3  # envelope, bodystructure, lines

    extension = valor[idx:]
    disposicion = extension[1] if len(extension) > 1 else None
    disposicion_tipo = disposicion[0].upper() if disposicion and disposicion[0] else None

    nombre = None
    if disposicion and len(disposicion) > 1:
        nombre = _parametros_a_dict(disposicion[1]).get("FILENAME")
    if not nombre:
        nombre = parametros_tipo.get("NAME")

    es_cuerpo_candidato = (
        tipo == "TEXT" and subtipo in ("PLAIN", "HTML") and disposicion_tipo != "ATTACHMENT"
    )

    return [
        _ParteHoja(
            numero=numero or "1",
            tipo=tipo,
            subtipo=subtipo,
            nombre=nombre,
            tamano=tamano,
            codificacion=codificacion,
            charset=parametros_tipo.get("CHARSET", "utf-8"),
            es_adjunto=not es_cuerpo_candidato,
            es_en_linea=disposicion_tipo == "INLINE",
        )
    ]


def _decodificar_contenido(crudo: bytes, codificacion: str) -> bytes:
    if codificacion == "BASE64":
        try:
            return b64decode(crudo, validate=False)
        except (ValueError, TypeError):
            return b""
    if codificacion == "QUOTED-PRINTABLE":
        return quopri.decodestring(crudo)
    return crudo


def _decodificar_cuerpo_con_resguardo(crudo: bytes, charset: str) -> str:
    """`charset` is the sender's own BODYSTRUCTURE `CHARSET` parameter,
    never validated by the server or by this client's own BODYSTRUCTURE
    parser -- a value that is not a codec Python recognises (a typo, a
    made-up name) raised `LookupError` straight out of `obtener_mensaje_
    completo`, uncaught by `sincronizar.ejecutar_pasada`'s own loop, which
    stopped the WHOLE pass on this one message's body and, because
    nothing ever counted or skipped it, retried and failed identically on
    every future pass. Falls back to UTF-8 (with `errors="replace"`,
    already lossy by design) exactly like every other decode in this
    module that does not depend on a sender-named charset at all."""
    try:
        return crudo.decode(charset, errors="replace")
    except LookupError:
        return crudo.decode("utf-8", errors="replace")


def _formato_fecha_imap(momento: datetime.datetime) -> str:
    momento_utc = (
        momento.astimezone(datetime.UTC) if momento.tzinfo else momento.replace(tzinfo=datetime.UTC)
    )
    return f"{momento_utc.day:02d}-{_MESES[momento_utc.month - 1]}-{momento_utc.year:04d}"


def _parsear_internaldate(texto: str) -> datetime.datetime:
    coincidencia = _RE_INTERNALDATE.search(texto)
    if not coincidencia:
        raise ClienteImapErrorTransitorio("internaldate-ausente")
    dia, mes_str, anio, hora, minuto, segundo, offset = coincidencia.groups()
    mes = _MESES_INDICE.get(mes_str)
    if mes is None:
        raise ClienteImapErrorTransitorio("internaldate-mes-desconocido", detalle=mes_str)
    signo = 1 if offset[0] == "+" else -1
    desplazamiento = datetime.timedelta(hours=int(offset[1:3]), minutes=int(offset[3:5]))
    zona = datetime.timezone(signo * desplazamiento)
    return datetime.datetime(
        int(anio), mes, int(dia), int(hora), int(minuto), int(segundo), tzinfo=zona
    )


def _decodificar_asunto(valor: str | None) -> str | None:
    if valor is None:
        return None
    trozos = []
    for texto, codificacion in email.header.decode_header(valor):
        if isinstance(texto, bytes):
            trozos.append(texto.decode(codificacion or "ascii", errors="replace"))
        else:
            trozos.append(texto)
    return "".join(trozos)


def _parsear_cabeceras(crudo: bytes) -> tuple[str, str | None, str | None]:
    mensaje = email.message_from_bytes(crudo)
    remitente = email.utils.parseaddr(mensaje.get("From", ""))[1]
    asunto = _decodificar_asunto(mensaje.get("Subject"))
    message_id = mensaje.get("Message-Id")
    return remitente, asunto, (message_id.strip() if message_id else None)


def _formato_par(uidvalidity: int, uid: int) -> str:
    return f"{uidvalidity}:{uid}"


def _analizar_par(valor: str) -> tuple[int, int] | None:
    try:
        uidvalidity_str, uid_str = valor.split(":", 1)
        return int(uidvalidity_str), int(uid_str)
    except ValueError:
        return None


def _analizar_cursor_multi(cursor: str | None) -> dict[str, tuple[int, int]]:
    """The provider's own opaque resume token, parsed into one `(UIDVALIDITY,
    UID)` pair per folder. Accepts the JSON object this provider itself
    writes (`_formato_cursor_multi`) and, for a source that synced under
    `BUZON-FUENTE-IMAP-1` before this slice, that earlier single-pair
    `"<uidvalidity>:<uid>"` string too -- read as `INBOX`'s own cursor,
    since `INBOX` was the only folder that format could ever have come
    from. Anything else unreadable is an empty map: every folder falls
    back to the date cursor, exactly like a folder with no prior cursor
    always has."""
    if cursor is None:
        return {}
    try:
        datos = json.loads(cursor)
    except json.JSONDecodeError:
        par = _analizar_par(cursor)
        return {BUZON_PREDETERMINADO: par} if par is not None else {}
    if not isinstance(datos, dict):
        return {}
    resultado: dict[str, tuple[int, int]] = {}
    for carpeta, valor in datos.items():
        if isinstance(valor, str):
            par = _analizar_par(valor)
            if par is not None:
                resultado[str(carpeta)] = par
    return resultado


def _formato_cursor_multi(mapa: dict[str, tuple[int, int]]) -> str:
    return json.dumps({carpeta: _formato_par(*par) for carpeta, par in mapa.items()}, sort_keys=True)


@dataclass(frozen=True)
class DiagnosticoCarpeta:
    """One folder's own numbers for the `carpetas` operator command
    (BUZON-CARPETAS-CONTEO-1) -- counts and UIDs only, never a subject, a
    sender, a date or any message content. `marca` is this client's own
    INITIAL stored watermark for this folder (`None` for a source that has
    never stored one here -- a source synced entirely before
    BUZON-IMAP-FECHA-DROP-Y-SILENCIO-1 introduced it). `nuevos` is how many
    messages carry a UID past that watermark, or `None` whenever `marca`
    is `None` or names a UIDVALIDITY the server no longer has -- in both
    cases there is nothing to count against."""

    mensajes: int
    uidnext: int | None
    uidvalidity: int
    marca: tuple[int, int] | None
    nuevos: int | None


@dataclass(frozen=True)
class DiagnosticoCarpetaNoLeida:
    """One folder THIS source would NOT read today, diagnosed read-only for
    the `carpetas` operator command (BUZON-CARPETAS-CONTEO-NO-LEIDAS-1):
    its own MESSAGES/UIDNEXT, from the same EXAMINE `diagnosticar_carpeta`
    already issues for a read folder -- never UIDVALIDITY or a watermark,
    since this source has no cursor at all for a folder it has never
    synced and never will. `es_spam` is `_carpeta_es_spam`'s own verdict
    for this folder. `ultimos_7_dias` is a Junk/Spam folder's own count of
    messages whose INTERNALDATE falls in the last 7 days (`UID SEARCH
    SINCE`, counts only, never a FETCH) -- `None` for any other folder,
    which has nothing extra to report, OR whenever the server's own SEARCH
    refused to answer (`ultimos_7_dias_error` then carries the reason):
    never a guessed count in its place."""

    mensajes: int
    uidnext: int | None
    es_spam: bool
    ultimos_7_dias: int | None
    ultimos_7_dias_error: str | None


class ClienteImap:
    def __init__(
        self,
        *,
        host: str,
        puerto: int,
        usuario: str,
        password: str,
        cursor_proveedor_inicial: str | None = None,
        carpetas: Sequence[str] | None = None,
        construir_conexion: Callable[[str, int], ConexionImapProtocolo] = _construir_conexion_ssl_real,
    ) -> None:
        self._host = host
        self._puerto = puerto
        self._usuario = usuario
        self._password = password
        self._cursor_inicial = cursor_proveedor_inicial
        self._cursor_inicial_mapa = _analizar_cursor_multi(cursor_proveedor_inicial)
        self._carpetas = tuple(carpetas) if carpetas is not None else None
        # Public, read the same way `GraphClient.reintentos_usados`/
        # `top_lista_usado` are (`cli.py`'s own `getattr(proveedor, ...,
        # 0)`): one folder's own `EXAMINE`, or one message's own FETCH or
        # parse, that this client could not make sense of and skipped
        # rather than let block every other folder or message this pass
        # (BUZON-IMAP-MENSAJE-AISLADO-1).
        self.omitidos_por_error_proveedor: int = 0
        # Public, read the same way -- a message the date-bounded SINCE
        # fallback returned whose own INTERNALDATE is still before `desde`
        # (day granularity): a deliberate, permanent skip, never a message
        # the UID watermark ever called new (BUZON-IMAP-FECHA-DROP-
        # VISIBLE-1). Counted here so it never disappears as a bare
        # `continue`.
        self.omitidos_por_fecha_proveedor: int = 0
        # Public, read the same way (`cli.py`'s own `getattr(proveedor,
        # ...)`) -- every folder THIS pass successfully examined, with its
        # own UIDNEXT as the server just reported it (BUZON-SILENCIO-SIN-
        # CORREO-NUEVO-1). A folder whose own `EXAMINE`/`SEARCH` failed this
        # pass is simply absent here, never a stale or guessed value, so a
        # caller comparing this against an earlier snapshot never mistakes
        # "could not measure" for "unchanged".
        self.carpetas_uidnext: dict[str, int] = {}
        self._construir_conexion = construir_conexion
        self._conexion: ConexionImapProtocolo | None = None
        self._carpeta_actual: str | None = None
        # BUZON-IMAP-BODYSTRUCTURE-CACHE-1 -- the one UID `listar_mensajes`
        # just yielded, with the BODYSTRUCTURE it already parsed from that
        # SAME combined FETCH, so `listar_adjuntos_metadata`/
        # `obtener_mensaje_completo` (always called next, for that exact
        # message, before this generator advances to another one) reuse it
        # instead of issuing a second FETCH BODYSTRUCTURE for a structure
        # already in hand. A UID this cache does not hold (a standalone
        # call, or any other message) simply misses and fetches fresh --
        # see `_obtener_hojas`.
        self._cache_hojas: tuple[int, list[_ParteHoja]] | None = None

    def cerrar(self) -> None:
        if self._conexion is None:
            return
        try:
            self._conexion.logout()
        except Exception:
            pass
        self._conexion = None
        self._carpeta_actual = None

    def _conexion_activa(self) -> ConexionImapProtocolo:
        if self._conexion is not None:
            return self._conexion

        try:
            conexion = self._construir_conexion(self._host, self._puerto)
        except OSError as exc:
            raise ClienteImapErrorTransitorio("conectar", detalle=type(exc).__name__) from exc

        try:
            typ, _ = conexion.login(self._usuario, self._password)
        except Exception as exc:
            raise ClienteImapAutenticacionError("login", detalle=type(exc).__name__) from exc
        if typ != "OK":
            raise ClienteImapAutenticacionError("login", detalle=typ)

        self._conexion = conexion
        return conexion

    def _listar_carpetas_crudo(self) -> list[tuple[list[str], str | None, str]]:
        """The server's own `LIST` of selectable folders, parsed but
        unfiltered -- every line `_parsear_linea_list` can make sense of, in
        the order the server sent them. A line this provider cannot parse is
        skipped, not fatal, since one odd entry from a server must never
        stop every other folder from being read."""
        conexion = self._conexion_activa()
        typ, dat = _invocar_conexion("list", conexion.list)
        if typ != "OK":
            raise ClienteImapErrorTransitorio("list", detalle=typ)
        resultado: list[tuple[list[str], str | None, str]] = []
        for entrada in dat or []:
            if entrada is None:
                continue
            texto = entrada.decode("utf-8", errors="replace") if isinstance(entrada, bytes) else str(entrada)
            analizada = _parsear_linea_list(texto)
            if analizada is None:
                continue
            resultado.append(analizada)
        return resultado

    def _incluida(self, banderas: Sequence[str], delimitador: str | None, nombre: str) -> bool:
        """Whether THIS source would read `nombre`: not excluded (SPECIAL-USE
        or the name fallback), AND -- when `self._carpetas` narrows this
        source -- matched by it."""
        if _carpeta_excluida(banderas, nombre):
            return False
        if self._carpetas is None:
            return True
        return _carpeta_en_lista(nombre, delimitador, self._carpetas)

    def _carpetas_a_examinar(self) -> list[str]:
        """Every folder this pass should `EXAMINE` -- every folder
        `_incluida` keeps, sorted for a deterministic, repeatable order
        across passes."""
        return sorted(
            nombre
            for banderas, delimitador, nombre in self._listar_carpetas_crudo()
            if self._incluida(banderas, delimitador, nombre)
        )

    def listar_carpetas_con_estado(self) -> list[tuple[str, tuple[str, ...], bool]]:
        """For the `carpetas` operator command: every folder the server's
        `LIST` returns -- INCLUDING an excluded one, so the operator can see
        the whole picture before the first sync -- with its own flags and
        whether THIS source would read it. A read-only `LIST` only: no
        `EXAMINE`, no message content, no credential printed anywhere."""
        return sorted(
            (
                (nombre, tuple(banderas), self._incluida(banderas, delimitador, nombre))
                for banderas, delimitador, nombre in self._listar_carpetas_crudo()
            ),
            key=lambda fila: fila[0],
        )

    def diagnosticar_carpeta(self, nombre: str) -> DiagnosticoCarpeta:
        """For the `carpetas` operator command (BUZON-CARPETAS-CONTEO-1):
        EXAMINEs `nombre` (same as a live pass would) and reports its own
        MESSAGES/UIDNEXT/UIDVALIDITY, this client's stored watermark for it,
        and how many messages carry a UID past that watermark -- counted
        with one `UID SEARCH`, never a FETCH, so no content is ever read.
        Read-only: never advances any cursor, since it is diagnostic, not a
        pass."""
        uidvalidity, uidnext, mensajes = self._examinar_carpeta(nombre)
        marca = self._cursor_inicial_mapa.get(nombre)
        nuevos: int | None = None
        if marca is not None and marca[0] == uidvalidity:
            nuevos = self._contar_uids_desde(marca[1] + 1, uidnext)
        return DiagnosticoCarpeta(
            mensajes=mensajes, uidnext=uidnext, uidvalidity=uidvalidity, marca=marca, nuevos=nuevos
        )

    def _contar_uids_desde(self, uid_resumir: int, uidnext: int | None) -> int:
        """How many UIDs the currently-EXAMINEd folder holds at or past
        `uid_resumir` -- counts only, via `UID SEARCH`, never a FETCH.
        Shares `_buscar_uids`'s own empty-range guard: issuing "N:*" with N
        at or past UIDNEXT is the well-known IMAP quirk where some servers
        normalize an empty range by returning the LAST message instead of
        none -- never issued here either."""
        if uidnext is not None and uid_resumir >= uidnext:
            return 0
        conexion = self._conexion_activa()
        typ, dat = _invocar_conexion("buscar", lambda: conexion.uid("SEARCH", "UID", f"{uid_resumir}:*"))
        if typ != "OK":
            raise ClienteImapErrorTransitorio("buscar", detalle=typ)
        cadena = dat[0].decode("ascii", errors="replace") if dat and dat[0] else ""
        return len({int(tok) for tok in cadena.split()})

    def diagnosticar_carpeta_no_leida(
        self, nombre: str, banderas: Sequence[str], *, desde_7_dias: datetime.datetime
    ) -> DiagnosticoCarpetaNoLeida:
        """For the `carpetas` operator command (BUZON-CARPETAS-CONTEO-NO-
        LEIDAS-1): `nombre` is a folder THIS source would NOT read, but is
        EXAMINEd anyway -- the same read-only EXAMINE `diagnosticar_carpeta`
        already issues above -- so an operator can tell a silent source
        (every READ folder stuck at `nuevos=0`) apart from one where mail is
        piling up somewhere this provider was never going to look at all.
        Reports only MESSAGES and UIDNEXT: never UIDVALIDITY or a watermark,
        since this source has no cursor for a folder it has never synced.
        A folder whose own EXAMINE the server refuses raises
        `ClienteImapErrorTransitorio`, exactly like `diagnosticar_carpeta`
        already does, for the SAME caller-side handling (one folder's own
        reason printed, the listing continues). For a Junk/Spam folder
        (`_carpeta_es_spam`), also counts how many messages arrived in the
        last 7 days (`_contar_desde_fecha`, `UID SEARCH SINCE`, counts only,
        never a FETCH) -- that count's OWN failure never kills this folder's
        line, since MESSAGES/UIDNEXT are still good: `ultimos_7_dias_error`
        carries the reason instead, never a guessed count. Read-only: never
        advances any cursor, since it is diagnostic, not a pass."""
        _uidvalidity, uidnext, mensajes = self._examinar_carpeta(nombre)
        es_spam = _carpeta_es_spam(banderas, nombre)
        ultimos_7_dias: int | None = None
        ultimos_7_dias_error: str | None = None
        if es_spam:
            try:
                ultimos_7_dias = self._contar_desde_fecha(desde_7_dias)
            except ClienteImapErrorTransitorio as exc:
                ultimos_7_dias_error = str(exc)
        return DiagnosticoCarpetaNoLeida(
            mensajes=mensajes,
            uidnext=uidnext,
            es_spam=es_spam,
            ultimos_7_dias=ultimos_7_dias,
            ultimos_7_dias_error=ultimos_7_dias_error,
        )

    def _contar_desde_fecha(self, desde: datetime.datetime) -> int:
        """How many messages the currently-EXAMINEd folder holds with an
        INTERNALDATE at or after `desde` -- counts only, via `UID SEARCH
        SINCE`, never a FETCH, for `diagnosticar_carpeta_no_leida`'s own
        Junk/Spam 7-day count."""
        conexion = self._conexion_activa()
        typ, dat = _invocar_conexion(
            "buscar", lambda: conexion.uid("SEARCH", "SINCE", _formato_fecha_imap(desde))
        )
        if typ != "OK":
            raise ClienteImapErrorTransitorio("buscar", detalle=typ)
        cadena = dat[0].decode("ascii", errors="replace") if dat and dat[0] else ""
        return len({int(tok) for tok in cadena.split()})

    def _examinar_carpeta(self, nombre: str) -> tuple[int, int | None, int]:
        conexion = self._conexion_activa()
        typ, _ = _invocar_conexion(
            "examinar", lambda: conexion.select(_entrecomillar_imap(nombre), readonly=True)
        )
        if typ != "OK":
            raise ClienteImapErrorTransitorio("examinar", detalle=typ)

        typ_uv, dat_uv = conexion.response("UIDVALIDITY")
        if typ_uv != "UIDVALIDITY" or not dat_uv or dat_uv[0] is None:
            raise ClienteImapErrorTransitorio("uidvalidity-ausente")
        typ_un, dat_un = conexion.response("UIDNEXT")
        uidnext = int(dat_un[0]) if typ_un == "UIDNEXT" and dat_un and dat_un[0] is not None else None
        # MESSAGES -- the folder's own EXISTS count, already in this same
        # EXAMINE response (BUZON-CARPETAS-CONTEO-1's `diagnosticar_carpeta`
        # reads it; the live sync path below never needs it).
        typ_ex, dat_ex = conexion.response("EXISTS")
        mensajes = int(dat_ex[0]) if typ_ex == "EXISTS" and dat_ex and dat_ex[0] is not None else 0

        self._carpeta_actual = nombre
        return int(dat_uv[0]), uidnext, mensajes

    def _asegurar_carpeta_seleccionada(self) -> None:
        """`listar_adjuntos_metadata`/`obtener_mensaje_completo` are called
        either right after `listar_mensajes` yielded a message (the real
        flow -- the right folder is already selected, so this is a no-op),
        or standalone (tests only), which this defaults to `INBOX` for,
        exactly like this provider only ever read before this slice."""
        if self._carpeta_actual is None:
            self._examinar_carpeta(BUZON_PREDETERMINADO)

    def _fetch_uno(self, uid: int, items: str) -> tuple[str, bytes | None]:
        self._asegurar_carpeta_seleccionada()
        conexion = self._conexion_activa()
        typ, dat = _invocar_conexion("fetch", lambda: conexion.uid("FETCH", str(uid), f"({items})"))
        if typ != "OK" or not dat or dat[0] is None:
            raise ClienteImapErrorTransitorio("fetch", detalle=typ)
        return _unir_respuesta_fetch(dat)

    def _buscar_uids(
        self,
        desde: datetime.datetime,
        *,
        cursor_previo: tuple[int, int] | None,
        uidvalidity: int,
        uidnext: int | None,
    ) -> list[int]:
        conexion = self._conexion_activa()

        if cursor_previo is not None and cursor_previo[0] == uidvalidity:
            uid_resumir = cursor_previo[1] + 1
            if uidnext is not None and uid_resumir >= uidnext:
                # Nothing can be new: issuing "N:*" here, with N at or
                # past UIDNEXT, is the well-known IMAP quirk where some
                # servers normalize an empty range by returning the LAST
                # message instead of none -- never issued.
                return []
            criterio: tuple[str, str] = ("UID", f"{uid_resumir}:*")
        else:
            # No usable cursor for THIS folder -- either it has never been
            # scanned, or its UIDVALIDITY changed -- so it restarts from
            # the pass's own date cursor, never from UID zero.
            criterio = ("SINCE", _formato_fecha_imap(desde))

        typ, dat = _invocar_conexion("buscar", lambda: conexion.uid("SEARCH", *criterio))
        if typ != "OK":
            raise ClienteImapErrorTransitorio("buscar", detalle=typ)
        cadena = dat[0].decode("ascii", errors="replace") if dat and dat[0] else ""
        return sorted({int(tok) for tok in cadena.split()})

    def listar_mensajes(self, desde: datetime.datetime) -> Iterator[MensajeResumen]:
        carpetas_incluidas = self._carpetas_a_examinar()
        # Pruned up front: a folder's stored cursor is dropped the moment
        # that folder is no longer included -- `carpetas` narrowed, or the
        # folder itself became excluded -- never carried forward silently
        # (BUZON-IMAP-CARPETAS-INCLUIDAS-1).
        mapa_cursor = {
            carpeta: par for carpeta, par in self._cursor_inicial_mapa.items() if carpeta in carpetas_incluidas
        }

        for nombre_carpeta in carpetas_incluidas:
            cursor_previo = mapa_cursor.get(nombre_carpeta)
            try:
                uidvalidity, uidnext, _mensajes = self._examinar_carpeta(nombre_carpeta)
                uids = self._buscar_uids(
                    desde, cursor_previo=cursor_previo, uidvalidity=uidvalidity, uidnext=uidnext
                )
            except ClienteImapErrorTransitorio:
                # This ONE folder's own `EXAMINE`/`SEARCH` failed -- a
                # server-side problem with this specific folder, never a
                # connection failure (that raises `OSError`/`imaplib.
                # IMAP4.abort` instead, uncaught here, so it still stops
                # the whole pass exactly as before this slice). Every
                # OTHER folder must still get its own chance
                # (BUZON-IMAP-MENSAJE-AISLADO-1); this folder's own stored
                # cursor is left untouched, so it is retried, not lost,
                # the next time this folder's own problem clears.
                self.omitidos_por_error_proveedor += 1
                continue

            if uidnext is not None:
                self.carpetas_uidnext[nombre_carpeta] = uidnext

            # Whether THIS folder's own search just now resumed from its
            # stored UID watermark (a genuine resume -- every candidate UID
            # it returned is, by construction, already strictly newer than
            # the last one processed) or fell back to the date-bounded
            # SINCE search (no usable watermark for this folder this pass).
            # Only the SECOND can ever return a message whose own
            # INTERNALDATE sits before `desde` (SINCE has day granularity,
            # and a server-side filing rule can leave INTERNALDATE at the
            # message's original received time) -- so only there does
            # comparing against `desde` mean anything. A UID past the
            # watermark is new BY DEFINITION, whatever its own date says
            # (BUZON-IMAP-FECHA-DROP-VISIBLE-1): before this slice this
            # same comparison, applied unconditionally, silently dropped
            # such a message on the resume path too, wedging this folder's
            # watermark against a cursor that could never advance past it.
            usa_resumen_por_uid = cursor_previo is not None and cursor_previo[0] == uidvalidity

            for uid in uids:
                try:
                    texto, literal = self._fetch_uno(
                        uid, "UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)] BODYSTRUCTURE"
                    )
                    recibido_en = _parsear_internaldate(texto)
                    remitente, asunto, message_id = _parsear_cabeceras(literal or b"")
                    hojas = _particionar_bodystructure(_parsear_bodystructure(texto))
                except _ERRORES_DE_CONTENIDO_AISLABLES:
                    # This ONE message's own FETCH, or its own content,
                    # could not be made sense of -- deterministic, and
                    # would otherwise repeat forever on every future pass
                    # since the cursor can never advance past a message
                    # that keeps failing. Skipped and counted instead of
                    # killing the rest of this folder and every folder
                    # after it (BUZON-IMAP-MENSAJE-AISLADO-1): the next
                    # pass's own `UID <n>:*` search still names this UID
                    # again (never advanced past on its own), so it is
                    # retried, and re-skipped, harmlessly -- it never
                    # blocks a genuinely newer message in the same result.
                    self.omitidos_por_error_proveedor += 1
                    continue

                if not usa_resumen_por_uid and recibido_en < desde:
                    # The SINCE fallback's own day granularity caught a
                    # message from the right day but before the exact
                    # `desde` timestamp -- a deliberate, permanent skip
                    # (this same comparison gives the same answer on every
                    # future pass), never a failure, so the watermark still
                    # advances past it here, exactly like a genuinely
                    # forwarded message would, and it is counted rather
                    # than vanishing as a bare `continue`
                    # (BUZON-IMAP-FECHA-DROP-VISIBLE-1).
                    mapa_cursor[nombre_carpeta] = (uidvalidity, uid)
                    self.omitidos_por_fecha_proveedor += 1
                    continue

                tiene_adjuntos = any(hoja.es_adjunto for hoja in hojas)

                mapa_cursor[nombre_carpeta] = (uidvalidity, uid)

                # BUZON-IMAP-BODYSTRUCTURE-CACHE-1 -- the caller (`sincronizar.
                # ejecutar_pasada`) processes this exact message, synchronously,
                # before this generator is ever resumed: `listar_adjuntos_
                # metadata`/`obtener_mensaje_completo` reuse this BODYSTRUCTURE
                # via `_obtener_hojas` instead of fetching it a second (and
                # third) time.
                self._cache_hojas = (uid, hojas)

                yield MensajeResumen(
                    id=str(uid),
                    # Folder-qualified: two different folders can each have
                    # their own UID 1 under the same UIDVALIDITY, so the
                    # bare pair this fallback used before this slice (safe
                    # with only one folder) could collide across folders.
                    internet_message_id=message_id or f"{nombre_carpeta}:{_formato_par(uidvalidity, uid)}",
                    remitente=remitente,
                    asunto=asunto,
                    recibido_en=recibido_en,
                    tiene_adjuntos=tiene_adjuntos,
                    cursor_proveedor=_formato_cursor_multi(mapa_cursor),
                    es_identidad_de_contenido=not message_id,
                )

    def _obtener_hojas(self, uid: int) -> list[_ParteHoja]:
        """This UID's own BODYSTRUCTURE, parsed into leaf parts -- reused
        from `listar_mensajes`'s own combined FETCH when `uid` is the exact
        message that generator just yielded (BUZON-IMAP-BODYSTRUCTURE-
        CACHE-1), fetched fresh otherwise (a standalone call, or any other
        message)."""
        if self._cache_hojas is not None and self._cache_hojas[0] == uid:
            return self._cache_hojas[1]
        texto, _ = self._fetch_uno(uid, "BODYSTRUCTURE")
        return _particionar_bodystructure(_parsear_bodystructure(texto))

    def listar_adjuntos_metadata(self, id_mensaje: str) -> list[AdjuntoMetadata]:
        uid = int(id_mensaje)
        hojas = self._obtener_hojas(uid)
        return [
            AdjuntoMetadata(
                id=hoja.numero,
                nombre=hoja.nombre or "",
                tamano=hoja.tamano,
                es_en_linea=hoja.es_en_linea,
                # Repurposed for this provider: there is no OData type
                # annotation over IMAP, so this carries the part's own
                # MIME type (e.g. "application/pdf") instead -- nothing
                # outside this module's own `obtener_mensaje_completo`
                # reads this field for an IMAP-built `AdjuntoMetadata`.
                tipo_odata=f"{hoja.tipo.lower()}/{hoja.subtipo.lower()}",
                es_mensaje_anidado=hoja.tipo == "MESSAGE" and hoja.subtipo == "RFC822",
            )
            for hoja in hojas
            if hoja.es_adjunto
        ]

    def obtener_mensaje_completo(
        self, id_mensaje: str, metadatos_adjuntos: Sequence[AdjuntoMetadata]
    ) -> MensajeCompleto:
        uid = int(id_mensaje)
        hojas = {hoja.numero: hoja for hoja in self._obtener_hojas(uid)}

        cuerpo_html = ""
        # `cuerpo_elegido.subtipo` is the chosen body leaf's OWN BODYSTRUCTURE
        # subtype -- "HTML" preferred, "PLAIN" only when there is no HTML
        # leaf at all (see the selection below). `MensajeCompleto.es_html`'s
        # own docstring names the one reader this feeds; `True` when there
        # is no body leaf at all (`cuerpo_html` stays `""` either way).
        es_html = True
        candidatos_cuerpo = [h for h in hojas.values() if not h.es_adjunto]
        cuerpo_elegido = next((h for h in candidatos_cuerpo if h.subtipo == "HTML"), None) or (
            candidatos_cuerpo[0] if candidatos_cuerpo else None
        )
        if cuerpo_elegido is not None:
            _, literal = self._fetch_uno(uid, f"BODY.PEEK[{cuerpo_elegido.numero}]")
            crudo = _decodificar_contenido(literal or b"", cuerpo_elegido.codificacion)
            cuerpo_html = _decodificar_cuerpo_con_resguardo(crudo, cuerpo_elegido.charset)
            es_html = cuerpo_elegido.subtipo == "HTML"

        adjuntos: list[AdjuntoDescargado] = []
        en_linea_incluidos = 0
        descartados_por_tamano = 0
        for metadato in metadatos_adjuntos:
            # An INLINE attachment (BODYSTRUCTURE's own disposition
            # extension, `_ParteHoja.es_en_linea`) is almost always a
            # decorative image referenced from the HTML body -- but UNLESS
            # its own name looks PDF/XML/ZIP-shaped (`reglas.nombre_
            # parece_adjunto_financiero`), in which case it is fetched and
            # counted separately (`adjuntos_en_linea_incluidos`) instead of
            # silently dropped (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G):
            # that same name is exactly what made `reglas.coincide` match
            # this message in the first place.
            if metadato.es_en_linea and not nombre_parece_adjunto_financiero(metadato.nombre):
                continue
            hoja = hojas.get(metadato.id)
            if hoja is None:
                continue
            # BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- BODYSTRUCTURE already
            # carries this part's own octet count (`listar_adjuntos_
            # metadata`'s own `tamano`); a file already known to be over
            # `empacar`'s own cap is skipped before the `BODY.PEEK` fetch
            # below, never fetched only to be dropped moments later by
            # `adjuntos.empacar`. A genuinely zero-byte BODYSTRUCTURE size
            # (no real report) can never exceed the cap, so this never
            # changes behaviour for a part IMAP did not report a size for.
            if metadato.tamano > LIMITE_TAMANO_ARCHIVO_BYTES:
                descartados_por_tamano += 1
                continue
            _, literal = self._fetch_uno(uid, f"BODY.PEEK[{hoja.numero}]")
            contenido = _decodificar_contenido(literal or b"", hoja.codificacion)
            adjuntos.append(AdjuntoDescargado(nombre=metadato.nombre or "adjunto", contenido=contenido))
            if metadato.es_en_linea:
                en_linea_incluidos += 1

        return MensajeCompleto(
            cuerpo_html=cuerpo_html,
            adjuntos=tuple(adjuntos),
            adjuntos_en_linea_incluidos=en_linea_incluidos,
            es_html=es_html,
            adjuntos_descartados_por_tamano=descartados_por_tamano,
        )

    def obtener_adjunto_crudo(self, id_mensaje: str, metadato: AdjuntoMetadata) -> bytes | None:
        """BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- raw bytes of ONE
        leaf, for a nested `message/rfc822` forward (`metadato.
        es_mensaje_anidado`) ONLY. `BODY.PEEK[<n>]` on a MESSAGE/RFC822
        leaf's own part number already returns that part's COMPLETE
        content -- the nested message's own headers and body together,
        exactly as RFC 3501 S6.4.5 defines a message/rfc822 part's content
        to be (the entire encapsulated RFC822 message) -- so no
        provider-specific structural parse is needed here at all;
        `reenvio.extraer_origen` reads the SAME raw bytes any other
        reader's fetch of this shape produces. Reuses `_obtener_hojas`'s
        own cache -- no extra BODYSTRUCTURE round trip. Never raises on a
        transient failure: `None` instead (a genuine connection failure
        still raises `ClienteImapConexionError` unchanged, since every
        later folder and message in this pass would fail identically)."""
        uid = int(id_mensaje)
        try:
            hojas = {hoja.numero: hoja for hoja in self._obtener_hojas(uid)}
            hoja = hojas.get(metadato.id)
            if hoja is None:
                return None
            _, literal = self._fetch_uno(uid, f"BODY.PEEK[{hoja.numero}]")
        except _ERRORES_DE_CONTENIDO_AISLABLES:
            return None
        if literal is None:
            return None
        return _decodificar_contenido(literal, hoja.codificacion)
