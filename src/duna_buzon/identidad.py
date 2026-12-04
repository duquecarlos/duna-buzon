"""BUZON-DEDUPE-SIN-MESSAGE-ID-1 -- a stable fallback identity for a message
with NO real RFC822 `Message-ID` header, built only from what every
provider reading the SAME mailbox reports IDENTICALLY for the SAME physical
message: the From address, the date/time this connector already parses
every provider's own date field into (`recibido_en` -- Graph's
`receivedDateTime`, Gmail's `internalDate`, IMAP's `INTERNALDATE`, each
already normalised to a UTC `datetime` long before this function ever sees
it), the Subject, and the attachment (name, size) pairs -- NEVER a
provider's own row id, UID or folder name, which is exactly what made the
SAME real message produce two different `id_externo` values across two
sources before this module existed
(`tests/test_dedupe_cuenta_y_local.py::
test_correo_sin_message_id_header_no_desduplica_entre_fuentes`).

Attachment names and sizes are folded in (never just the from/date/subject
triple) because that triple alone can genuinely repeat for two real,
distinct notifications from the same sender on the same day with the same
subject line -- a daily digest, two charges the same minute -- while the
attached file (its name, or at least its byte size) almost never does.

A SORTED, case-folded join rather than the raw tuple, so the two sources
hash identically regardless of attachment ORDER (a provider's own listing
order is not part of a message's identity) or incidental case differences
a mail server's own header folding can introduce. The `PREFIJO` makes a
content-derived id visibly distinct from a real `Message-ID` (which always
looks like `<...@...>`) in a log line's counts or a Finanzas row, should
anyone ever need to tell the two apart."""

from __future__ import annotations

import datetime
import hashlib
from collections.abc import Iterable

PREFIJO = "sin-message-id:"


def identidad_de_contenido(
    *,
    remitente: str,
    recibido_en: datetime.datetime,
    asunto: str | None,
    adjuntos: Iterable[tuple[str, int]],
) -> str:
    momento_utc = (
        recibido_en.astimezone(datetime.UTC)
        if recibido_en.tzinfo
        else recibido_en.replace(tzinfo=datetime.UTC)
    )
    adjuntos_normalizados = sorted(
        f"{nombre.strip().casefold()}:{tamano}" for nombre, tamano in adjuntos
    )
    partes = [
        remitente.strip().casefold(),
        momento_utc.isoformat(),
        (asunto or "").strip().casefold(),
        ",".join(adjuntos_normalizados),
    ]
    digest = hashlib.sha256("\n".join(partes).encode("utf-8")).hexdigest()
    return f"{PREFIJO}{digest}"
