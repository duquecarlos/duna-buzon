"""Which messages get forwarded -- DATA, never code. No sender, bank or
employer name lives in this module or anywhere else in this repository
("template, not tenant"): every real value lives in `reglas.json`, which is
never committed; `deploy/reglas.example.json` ships only placeholder
senders and generic Spanish terms.

A message matches when ANY of:
  (a) its sender address is in `remitentes`, or its sender's domain is a
      `remitentes` domain entry OR one of that domain's subdomains (an
      entry `hetzner.com` also matches `mail.hetzner.com` and
      `billing.hetzner.com`, but never `nothetzner.com` or
      `hetzner.com.evil.io`);
  (b) it carries a PDF/XML/ZIP attachment (by name before download; the
      real recognition, by bytes, happens once the content is in hand) AND
      its subject or sender matches one of `palabras`;
  (c) it carries a ZIP or XML attachment at all.

Matching text is accent- and case-insensitive throughout, since Spanish
financial mail mixes "nómina"/"nomina" freely.
"""

from __future__ import annotations

import datetime
import json
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_EXTENSIONES_REGLA_B = frozenset({".pdf", ".xml", ".zip"})
_EXTENSIONES_REGLA_C = frozenset({".xml", ".zip"})


class ReglasInvalidasError(Exception):
    """`reglas.json` is missing, malformed, or missing a required field."""


def _normalizar(texto: str) -> str:
    """Casefold plus a strip of combining accents, so "NÓMINA" ==
    "nomina"."""
    sin_acentos = unicodedata.normalize("NFKD", texto)
    sin_acentos = "".join(c for c in sin_acentos if not unicodedata.combining(c))
    return sin_acentos.casefold()


@dataclass(frozen=True)
class Reglas:
    desde: datetime.datetime
    remitentes: tuple[str, ...]
    palabras: tuple[str, ...]
    # BUZON-VARIAS-PERSONAS-1 -- an EXPLICIT "match everything", never
    # expressed as empty `remitentes`/`palabras` (which already means
    # "only a ZIP or XML attachment, unconditionally" via rule (c) below --
    # a real, narrower rule). Only ever `True` for a `reenvio` source
    # belonging to another person with no `reglas.json` on disk at all:
    # that person already chose what reaches this forwarding address by
    # forwarding it there, so this connector never applies a second filter
    # on top. `False` for every `Reglas` loaded from an actual file, today
    # and always -- `parsear_reglas`/`cargar_reglas` never set it.
    aceptar_todo: bool = False


@dataclass(frozen=True)
class MensajeCandidato:
    """The lone fields a rule needs -- never a message's body, which this
    module never reads."""

    remitente: str
    asunto: str | None
    nombres_adjuntos: Sequence[str]


def parsear_reglas(texto: str) -> Reglas:
    """The same validation `cargar_reglas` runs on a file's content, but on
    an in-memory string -- so a candidate `reglas.json` can be validated
    from stdin (BUZON-REGLAS-ENTRADA-1's `validar-reglas`, and the entry
    script's `reglas`/`reglas-ver` subcommands behind it) without ever
    writing it to disk or touching `Config`/any secret."""
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise ReglasInvalidasError("rules text is not valid JSON") from exc

    try:
        desde_str = datos["desde"]
        remitentes = datos["remitentes"]
        palabras = datos["palabras"]
    except KeyError as exc:
        raise ReglasInvalidasError(f"rules text is missing required field: {exc.args[0]}") from exc

    try:
        desde = datetime.datetime.fromisoformat(desde_str)
    except ValueError as exc:
        raise ReglasInvalidasError("rules text field 'desde' is not a valid ISO date") from exc
    if desde.tzinfo is None:
        desde = desde.replace(tzinfo=datetime.UTC)

    return Reglas(
        desde=desde,
        remitentes=tuple(str(r) for r in remitentes),
        palabras=tuple(str(p) for p in palabras),
    )


def reglas_aceptar_todo() -> Reglas:
    """BUZON-VARIAS-PERSONAS-1 -- the explicit "accept everything" `Reglas`
    for a `reenvio` source belonging to another person with no
    `reglas.json` on disk. `desde` is never read for a `reenvio` source
    (`reenvio.py`'s own docstring: no datetime cursor at all for this
    provider kind), so it carries a fixed epoch value, never a guess."""
    return Reglas(desde=datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC), remitentes=(), palabras=(), aceptar_todo=True)


def cargar_reglas(ruta: Path) -> Reglas:
    if not ruta.is_file():
        raise ReglasInvalidasError(f"rules file not found: {ruta}")
    return parsear_reglas(ruta.read_text(encoding="utf-8"))


def _remitente_coincide(remitente: str, remitentes_regla: tuple[str, ...]) -> bool:
    remitente_norm = remitente.strip().casefold()
    _, _, dominio_remitente = remitente_norm.rpartition("@")
    for entrada in remitentes_regla:
        entrada_norm = entrada.strip().casefold().lstrip("@")
        if "@" in entrada_norm:
            if remitente_norm == entrada_norm:
                return True
        elif dominio_remitente == entrada_norm or dominio_remitente.endswith("." + entrada_norm):
            return True
    return False


def _extension(nombre: str) -> str:
    return Path(nombre).suffix.lower()


def _tiene_adjunto_con_extension(nombres_adjuntos: Sequence[str], extensiones: frozenset[str]) -> bool:
    return any(_extension(nombre) in extensiones for nombre in nombres_adjuntos)


def nombre_parece_adjunto_financiero(nombre: str) -> bool:
    """Whether `nombre`'s own extension is one rule (b) already treats as
    attachment-shaped (PDF/XML/ZIP, `_EXTENSIONES_REGLA_B`) -- by name
    only, before any content is read, exactly like `coincide` itself.

    `graph.py`/`gmail.py`/`cliente_imap.py`'s own `obtener_mensaje_completo`
    is the one caller, outside this module: Content-Disposition: inline is
    almost always a decorative image (a signature, a logo) referenced from
    the HTML body and never worth fetching, but a sender that marks a real
    PDF/XML/ZIP receipt as inline too would otherwise have that attachment
    silently dropped -- uncounted, unlike every other skip this connector
    makes -- even though its own name is exactly why the message matched a
    rule in the first place (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G)."""
    return _extension(nombre) in _EXTENSIONES_REGLA_B


def _palabra_coincide(texto: str | None, palabras: tuple[str, ...]) -> bool:
    if texto is None:
        return False
    texto_norm = _normalizar(texto)
    return any(_normalizar(palabra) in texto_norm for palabra in palabras)


def coincide(mensaje: MensajeCandidato, reglas: Reglas) -> bool:
    if reglas.aceptar_todo:
        return True

    if _remitente_coincide(mensaje.remitente, reglas.remitentes):
        return True

    if _tiene_adjunto_con_extension(mensaje.nombres_adjuntos, _EXTENSIONES_REGLA_B) and (
        _palabra_coincide(mensaje.asunto, reglas.palabras)
        or _palabra_coincide(mensaje.remitente, reglas.palabras)
    ):
        return True

    if _tiene_adjunto_con_extension(mensaje.nombres_adjuntos, _EXTENSIONES_REGLA_C):
        return True

    return False


def parece_financiero_sin_coincidir(mensaje: MensajeCandidato) -> bool:
    """A diagnostic, never part of the matching decision itself: does this
    message carry a PDF/XML/ZIP attachment (`_EXTENSIONES_REGLA_B`, the same
    set rule (b) already checks) -- the shape a real bank or employer
    receipt almost always has? Meant to be called ONLY on a message `coincide`
    already returned `False` for, so a caller can count, without ever
    reading a sender or subject, how many of its rule-skips looked
    financial anyway: a bank that changed its sending address or subject
    wording, or a new bank Carlos has not configured a rule for yet, still
    sends a PDF attachment -- this is the one thing about it `reglas.json`
    was never asked about. An XML or ZIP attachment can never make this
    `True` in practice, since rule (c) already matches either one
    unconditionally -- `coincide` would have already returned `True` first
    -- so this only ever fires on a PDF; the broader set is kept so it stays
    true if rule (c) ever narrows."""
    return _tiene_adjunto_con_extension(mensaje.nombres_adjuntos, _EXTENSIONES_REGLA_B)
