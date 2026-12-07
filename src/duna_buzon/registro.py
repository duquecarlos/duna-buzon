"""The one line a pass ever prints: counts, the pass's own finish time,
retry count (BUZON-GRAPH-TIMEOUT-1), for a Graph source the `$top` the LIST
call was last using (BUZON-GRAPH-502-1), `ya_enviados` right beside
`reenviados`/`duplicados` -- always shown, never hidden when zero, unlike
every optional counter below -- how many messages this pass skipped LOCALLY
because the overlap re-read one it already finished in an earlier pass,
never posted and never answered by Finanzas at all (BUZON-YA-ENVIADOS-
CONTADOR-1; `duplicados` itself means ONLY a real Finanzas `200 duplicated`
answer, same as before BUZON-RELEE-ULTIMO-1 ever existed), and -- only when
nonzero, for a
provider that has one -- how many folders/messages that provider itself
skipped rather than let block the rest of the pass (BUZON-IMAP-MENSAJE-
AISLADO-1), plus how many messages an IMAP source's own date fallback
deliberately skipped (BUZON-IMAP-FECHA-DROP-VISIBLE-1), plus -- only when
it is 1, for Gmail/Graph -- whether that pass's own dedicated mail-silence
marker call failed (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1), plus -- only when
nonzero, for a `reenvio` source -- how many messages its own "who may
post" gate held rather than forward (BUZON-REENVIO-REMITENTE-1), plus --
only when nonzero -- how many of this pass's own rule-skips carried a
PDF/XML/ZIP attachment anyway (`omitidos_por_reglas_con_adjunto_financiero`,
a subset of `omitidos_por_reglas`, never a second total), plus -- only
when nonzero, for an ordinary source (Graph/Gmail/IMAP) -- how many of
this pass's own `reenviados` were matched on a forwarded message's
ORIGINAL sender rather than its outer one
(`coincididos_por_remitente_original`, a subset of `reenviados`, never a
second total, BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1), plus -- only
when nonzero -- how many INLINE attachments were fetched and forwarded
anyway because their own name looked PDF/XML/ZIP-shaped
(`adjuntos_en_linea_incluidos`, BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G),
plus -- only when nonzero -- how many attachments FINANZAS ITSELF dropped
from an entry it otherwise stored, read straight off its own 200/201
response body (`adjuntos_omitidos_por_finanzas`,
BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N), plus -- only for whichever
reasons actually fired -- a breakdown of `adjuntos_descartados` by WHY:
size, type, count or whole-body budget (`adjuntos_descartados_por_tamano`/
`_por_tipo`/`_por_cantidad`/`_por_cuerpo`, BUZON-ADJUNTO-DESCARTADO-RAZON-1)
plus -- only when nonzero -- how many matched messages had their own HTML
body truncated before being parsed, because it was over `texto.
LIMITE_CARACTERES_ENTRADA` (`cuerpos_truncados_por_tamano`,
BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AI), plus -- only when nonzero -- how
many in-pass retries `FinanzasClient` itself used posting THIS source's own
entries this pass (`reintentos_finanzas`, a delta the caller computes from
`FinanzasClient.reintentos_usados`, never that client's own running total
across every source, BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ), plus -- only
when it is more than 1, for a Zoho source -- how many DISTINCT folders this
pass's own `messages/view` rows actually came from (`zoho_carpetas_vistas`),
and how many accounts Zoho's own `/api/accounts` actually returned on this
mailbox (`zoho_cuentas_totales`, BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS)
-- never a sender, a subject, a body, a filename, a token, a cache or a
Graph message id."""

from __future__ import annotations

import datetime

from duna_buzon.sincronizar import Contadores


def formato_fecha_utc(momento: datetime.datetime) -> str:
    """Public so `historial.py` can stamp a pass record with the exact same
    format `linea_resumen` itself uses for `finalizado_en`."""
    momento_utc = (
        momento.astimezone(datetime.UTC) if momento.tzinfo else momento.replace(tzinfo=datetime.UTC)
    )
    return momento_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def linea_resumen(
    contadores: Contadores,
    motivo: str | None = None,
    *,
    finalizado_en: datetime.datetime | None = None,
    reintentos: int | None = None,
    top: int | None = None,
    omitidos_por_error_proveedor: int = 0,
    omitidos_por_fecha_proveedor: int = 0,
    marca_buzon_fallo: int = 0,
    reintentos_finanzas: int = 0,
    zoho_carpetas_vistas: int = 0,
    zoho_cuentas_totales: int = 0,
) -> str:
    partes = [
        f"vistos={contadores.vistos}",
        f"reenviados={contadores.reenviados}",
        f"duplicados={contadores.duplicados}",
        f"ya_enviados={contadores.ya_enviados}",
        f"omitidos_por_reglas={contadores.omitidos_por_reglas}",
        f"omitidos_por_413_422={contadores.omitidos_por_413_422}",
        f"adjuntos_descartados={contadores.adjuntos_descartados}",
    ]
    # BUZON-ADJUNTO-DESCARTADO-RAZON-1 -- a breakdown of `adjuntos_
    # descartados` above by WHY, never a second total: only the reasons
    # that actually fired this pass are shown, the same "only shown when
    # nonzero" rule every other optional counter here already follows. A
    # pass with nothing dropped, or whose provider reports no size at all,
    # has a byte-identical line to before this slice.
    if contadores.adjuntos_descartados_por_tamano:
        partes.append(f"adjuntos_descartados_por_tamano={contadores.adjuntos_descartados_por_tamano}")
    if contadores.adjuntos_descartados_por_tipo:
        partes.append(f"adjuntos_descartados_por_tipo={contadores.adjuntos_descartados_por_tipo}")
    if contadores.adjuntos_descartados_por_cantidad:
        partes.append(f"adjuntos_descartados_por_cantidad={contadores.adjuntos_descartados_por_cantidad}")
    if contadores.adjuntos_descartados_por_cuerpo:
        partes.append(f"adjuntos_descartados_por_cuerpo={contadores.adjuntos_descartados_por_cuerpo}")
    # A SUBSET of `omitidos_por_reglas` above (`reglas.
    # parece_financiero_sin_coincidir`), only shown when it actually found
    # one -- the same "only shown when nonzero" rule every other optional
    # counter in this function already follows.
    if contadores.omitidos_por_reglas_con_adjunto_financiero:
        partes.append(
            f"omitidos_por_reglas_con_adjunto_financiero="
            f"{contadores.omitidos_por_reglas_con_adjunto_financiero}"
        )
    # Same shape as `omitidos_por_error_proveedor` below -- only shown for a
    # `reenvio` source that actually held something (BUZON-REENVIO-
    # REMITENTE-1); every other source's `Contadores.omitidos_por_confirmar`
    # stays 0 and never appears here.
    if contadores.omitidos_por_confirmar:
        partes.append(f"omitidos_por_confirmar={contadores.omitidos_por_confirmar}")
    # A SUBSET of `reenviados` above (never a second total), only shown
    # when it actually fired -- the same "only shown when nonzero" rule
    # every other optional counter here already follows
    # (BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1).
    if contadores.coincididos_por_remitente_original:
        partes.append(
            f"coincididos_por_remitente_original={contadores.coincididos_por_remitente_original}"
        )
    # Only shown when a provider actually fetched an INLINE attachment
    # anyway because its own name looked financial
    # (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G) -- a plain pass where
    # every inline part was a decorative image never had anything to show
    # here, so no existing line changes.
    if contadores.adjuntos_en_linea_incluidos:
        partes.append(f"adjuntos_en_linea_incluidos={contadores.adjuntos_en_linea_incluidos}")
    # Only shown when Finanzas' own response actually reported dropping
    # something from an entry it otherwise stored -- a plain pass where
    # every posted attachment survived never had anything to show here, so
    # no existing line changes (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N).
    if contadores.adjuntos_omitidos_por_finanzas:
        partes.append(f"adjuntos_omitidos_por_finanzas={contadores.adjuntos_omitidos_por_finanzas}")
    # Only shown when a matched message's own HTML body was over `texto.
    # LIMITE_CARACTERES_ENTRADA` before being parsed -- a plain pass where
    # every body was ordinary-sized never had anything to show here, so no
    # existing line changes (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AI).
    if contadores.cuerpos_truncados_por_tamano:
        partes.append(f"cuerpos_truncados_por_tamano={contadores.cuerpos_truncados_por_tamano}")
    # Only shown when a provider actually skipped something -- a plain
    # Microsoft/Gmail pass, and every IMAP pass before this one ever
    # existed, never had anything to show here, so no existing line
    # changes (BUZON-IMAP-MENSAJE-AISLADO-1).
    if omitidos_por_error_proveedor:
        partes.append(f"omitidos_por_error_proveedor={omitidos_por_error_proveedor}")
    # Same shape, for `ClienteImap.omitidos_por_fecha_proveedor`
    # (BUZON-IMAP-FECHA-DROP-VISIBLE-1): a message the SINCE-date fallback
    # deliberately skipped, never a provider that has nothing to report.
    if omitidos_por_fecha_proveedor:
        partes.append(f"omitidos_por_fecha_proveedor={omitidos_por_fecha_proveedor}")
    # Same shape, for `GmailClient.marca_buzon_fallo`/`GraphClient.marca_
    # buzon_fallo` (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1): their own dedicated
    # per-pass mail-silence marker call failed, never a provider (or a
    # pass) with nothing to report.
    if marca_buzon_fallo:
        partes.append(f"marca_buzon_fallo={marca_buzon_fallo}")
    # Only shown when `FinanzasClient` actually retried posting one of THIS
    # source's own entries this pass -- a plain pass, and every pass before
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ, never had anything to show
    # here, so no existing line changes.
    if reintentos_finanzas:
        partes.append(f"reintentos_finanzas={reintentos_finanzas}")
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS -- only shown when a Zoho
    # pass's own rows actually came from MORE than one folder: this is the
    # one thing `carpetas_vistas` can prove outright (this call reaches more
    # than a single default folder, at least sometimes); seeing exactly one
    # folder proves nothing either way, so a plain Zoho pass, and every pass
    # for every other provider, never has anything to show here -- no
    # existing line changes.
    if zoho_carpetas_vistas > 1:
        partes.append(f"zoho_carpetas_vistas={zoho_carpetas_vistas}")
    # Same shape, for `ZohoMailClient.cuentas_totales`: only shown when
    # Zoho's own `/api/accounts` actually returned more than the ONE this
    # client has ever read (`cuentas[0]`) -- a plain single-account mailbox
    # never has anything to show here either.
    if zoho_cuentas_totales > 1:
        partes.append(f"zoho_cuentas_totales={zoho_cuentas_totales}")
    if reintentos is not None:
        partes.append(f"reintentos={reintentos}")
    if top is not None:
        partes.append(f"top={top}")
    if finalizado_en is not None:
        partes.append(f"finalizado_en={formato_fecha_utc(finalizado_en)}")
    linea = " ".join(partes)
    if motivo is None:
        return linea
    return f"{linea} parada={motivo}"
