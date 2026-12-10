# duna-buzon

The mailbox connector: it reads one or more mailboxes -- today Carlos's Hotmail via Microsoft Graph, read-only --
and posts the financial items it finds to Duna Finanzas' inbox (buzon-v1, `POST http://127.0.0.1:8010/buzon/entradas`).
Runs on duna-prod-1 as `duna`. Nothing is exposed to the internet.

Created by Main (dev-protocol) on 2026-11-06, ORCH-BUZON-REPO-1. Built end to end by BUZON-CONECTOR-1; made
multi-source by BUZON-FUENTES-ESQUEMA-1; gained a generic IMAP provider by BUZON-FUENTE-IMAP-1, widened from
that provider's own `INBOX`-only start to every folder by BUZON-FUENTE-IMAP-CARPETAS-1, then narrowed back down
to a named allow-list for the shared-mailbox case by BUZON-IMAP-CARPETAS-INCLUIDAS-1; gained sources Carlos
(or, eventually, any user) connects through Cuenta Duna's own OAuth -- Gmail and Microsoft alike, with a
fresh token pulled every pass, never stored here -- by BUZON-FUENTES-PULL-1; the Graph LIST call gained
explicit outbound timeouts and in-pass retries for a transport failure or 429/503 by BUZON-GRAPH-TIMEOUT-1,
then 500/502/504 joined that retried class and a persistently failing page degrades its own `$top` (and the
same `carpetas` narrowing IMAP already had, extended to this provider) by BUZON-GRAPH-502-1; gained a CLI for
reading and setting that field on a microsoft source (`carpetas-graph`, `fijar-carpetas`) by
BUZON-CARPETAS-MICROSOFT-CLI-1; `estado` gained a bounded per-source pass history, so a pass that forwarded
nothing, or failed, no longer hides what the ones before it did, by BUZON-ESTADO-HISTORIAL-PASADAS-1; a source
whose credential has died (app password revoked, OAuth refresh token expired or revoked) becomes VISIBLE --
an ALERTA in `estado`, in the journal, and in a machine-readable `alertas` subcommand -- by
BUZON-ALERTA-AUTH-1; an IMAP source's own `listar_mensajes` no longer lets one broken folder or one
unparseable message kill the whole pass -- each is skipped and counted
(`omitidos_por_error_proveedor`) instead, by BUZON-IMAP-MENSAJE-AISLADO-1. An IMAP source's own UID
watermark, never a message's date, is now the truth about "new in this folder" -- a date-based skip is
counted (`omitidos_por_fecha_proveedor`) and still advances the watermark instead of silently wedging it
forever, `carpetas` narrowing matches a folder name regardless of case, and a source that used to see mail
and has gone quiet becomes an ALERTA too (`"silencio"`, alongside `"auth"`) -- all three by
BUZON-IMAP-FECHA-DROP-Y-SILENCIO-1. A genuine IMAP connection break (a broken socket, or imaplib's own
`abort`) now stops a pass as this provider's own `ClienteImapConexionError`, never imaplib's raw exception,
by BUZON-IMAP-CONEXION-ROTA-1. `carpetas <id>` now prints each read folder's own MESSAGES/UIDNEXT/
UIDVALIDITY, this source's own stored UID watermark and how many messages sit past it, telling "no mail
arrived" apart from "mail is there and we are not seeing it"; the silence alert's own marker now has a
fallback (`primera_pasada.json`) so a source that has NEVER once seen mail can still raise it, instead of
staying invisible forever -- both by BUZON-CARPETAS-CONTEO-1. Gained a fourth source kind, `"reenvio"`:
a private forwarding address (`<token>@entrada.duna.solutions`) that lets ANY bank email reach Finanzas by
forwarding alone, with no OAuth connection at all, by BUZON-REENVIO-RECEPTOR-1. `carpetas <id>`/
`carpetas-graph <id>` now also report MESSAGES/UIDNEXT (and, for a Junk/Spam folder, a 7-day arrival count)
for every folder a source would NOT read, so a mailbox stuck at `nuevos=0` on every READ folder can be told
apart from one where mail is piling up somewhere this connector was never going to look, by
BUZON-CARPETAS-CONTEO-NO-LEIDAS-1. Every HTML body converted to `cuerpo_texto`, across every provider, now
forces a word-boundary space at each block-level tag (table cell, paragraph, line break, ...), so a bank's
own table-based layout -- which routinely carries no literal whitespace at all between `</td><td>` -- no
longer glues a label, an amount and the next field into one unparseable token, by
BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-C. A rule-skip that carried a PDF/XML/ZIP attachment anyway -- the
shape a real bank or employer receipt almost always has -- now counts separately
(`omitidos_por_reglas_con_adjunto_financiero`), so a bank that changed its sending address or subject
wording, or one Carlos has not configured a rule for at all, no longer drops silently indistinguishable
from ordinary non-financial mail, by BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-E. A fresh census of the whole wire to Finanzas found that an
attachment Finanzas itself drops from an entry it still stores -- its own `adjuntos_omitidos` field on a
`200`/`201` response -- was parsed and then discarded: an email could be marked forwarded with the one
attachment that made it a receipt silently gone on Finanzas' own side and nothing anywhere saying so, now
fixed and counted (`adjuntos_omitidos_por_finanzas`) by BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N.
`carpetas-graph <id>`'s own Junk Email row reported only a running total (`total_junk`), never the actual
Microsoft twin of the IMAP report's own 7-day ARRIVAL count the way `carpetas <id>` already had --
now fixed, with `ultimos_7_dias`, by BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Q. A fresh look at what happens
when Finanzas itself is down or slow found the POST to it had no in-pass retry at all, unlike Graph's own LIST
call -- one momentary blip (one dropped packet, one slow GC pause) stopped a source's whole pass, every time,
even though the very next attempt would very likely have succeeded; `enviar_entrada` now retries that same
transient class in-pass, with Graph's own retry budget and backoff, before this still stops the pass exactly as
before, by BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R. A fresh census of what actually reaches Finanzas -- HTML
statements, plain-text ones, forwarded chains, inline images, non-UTF-8 charsets, calendar invites, bounces --
found one message shape whose `cuerpo_texto` was corrupted before it was ever sent: a genuine plain-text body
(no HTML part at all) still went through the HTML parser meant for HTML bodies, which reads a bare
`<cuenta@banco.com>` or an account marker like `<1234-5678>` as a tag and silently drops it; `ejecutar_pasada`'s
own main path now reads `MensajeCompleto.es_html` (already computed correctly by every provider, already used
for the forwarded-message quoted-block reader) and sends a genuinely plain body as is, by
BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-S. A walk of every way a mailbox gets connected found that
`agregar-fuente imap --carpeta <nombre>` plus `entrar` never checked a configured `carpetas` value
against the server's own folder list -- a typo signed in cleanly and then read nothing, forever, with no
signal before the 24-hour silence alert; `entrar` now checks this itself, at connect time, by
BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-W. See
`CLAUDE.md` for the gate and the invariants, `DECISIONS.md` for the ledger, and `deploy/host/README.md`
for the operator steps.

## Shape

A `uv`-managed Python 3.13 package, `duna_buzon`, run as `uv run python -m duna_buzon <comando>`.

Every mailbox this connector reads is a SOURCE, independent of every other: its own credential (or, for a
Cuenta Duna-connected source, no stored credential at all), its own sync cursor, its own matching rules,
under `$BUZON_DATOS/fuentes/<id>/`:

```
fuentes/<id>/fuente.json           -- {id, proveedor, direccion, etiqueta, token_finanzas_ref, activa, host, port, origen,
                                       carpetas, id_fuente_conectada}
                                       `id_fuente_conectada` (CUENTA-BUZON-FUENTE-ID-ECO-2) is the exact Cuenta Duna
                                       `id` this mailbox was pulled under -- set only for origen="cuenta", written
                                       by `_pull_fuentes_cuenta` from `GET /servicio/fuentes/{sub}`'s own `id`.
                                       `null` for a local source, and also `null` on a `fuente.json` written before
                                       this slice -- `fuentes.id_fuente_conectada_efectiva` recovers that case from
                                       the `cuenta-` id prefix instead.
fuentes/<id>/credencial.bin        -- the signed-in account's own credential, AES-256-GCM encrypted (an MSAL token
                                       cache for "microsoft"; the app password itself for "imap") -- ABSENT for
                                       origen="cuenta" (see below): that source's token is never written to disk.
fuentes/<id>/cursor.json           -- this source's own sync cursor (a timestamp)
fuentes/<id>/cursor_proveedor.json -- this source's own provider-defined resume token, if it has one (IMAP's
                                       JSON object mapping folder name to that folder's own
                                       "<uidvalidity>:<uid>" pair; absent for Microsoft and Google)
fuentes/<id>/reglas.json           -- this source's own matching rules (never committed; see `reglas.py`).
                                       A `remitentes` entry without `@` is a domain and matches that domain
                                       AND any of its subdomains (`hetzner.com` also matches
                                       `mail.hetzner.com`), never a look-alike like `nothetzner.com`; an
                                       entry with `@` stays an exact address match
                                       (`BUZON-REMITENTE-SUBDOMINIO-1`). Readable and settable without a
                                       sudo password via the host entry script's `reglas-ver`/`reglas`
                                       subcommands (`BUZON-REGLAS-ENTRADA-1`; see `deploy/host/README.md`).
fuentes/<id>/estado.json           -- this source's own last-pass summary line: counts, when that pass
                                       finished, how many Graph retries it used, and -- for a Microsoft
                                       source -- the `$top` the LIST call was last using
fuentes/<id>/historial.jsonl        -- this source's own last 20 pass summaries (one JSON object per line,
                                       oldest first), so `estado` can still show a pass before the latest one
                                       even after a pass that forwarded nothing or failed overwrote
                                       estado.json -- see `historial.py` and BUZON-ESTADO-HISTORIAL-PASADAS-1
fuentes/<id>/total_diario.json     -- this source's own running total (vistos/reenviados/duplicados/
                                       ya_enviados/omitidos/pasadas) for ONE America/Bogota calendar date (never UTC's --
                                       BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP), surviving `historial.jsonl`'s
                                       own 20-pass window (at the timer's 10-minute cadence, roughly 3 hours) --
                                       see `historial.py` and BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-H
fuentes/<id>/alerta.json            -- ABSENT unless this source's own auth is currently failing: the UTC
                                       instant the FIRST failure of the current unbroken run happened. Set on
                                       that first failure, kept while auth keeps failing, cleared the moment a
                                       pass authenticates again -- see `alerta.py` and BUZON-ALERTA-AUTH-1
fuentes/<id>/visto.json             -- ABSENT if this source has never once seen a message: the UTC instant
                                       of the MOST RECENT pass that saw at least one (`vistos > 0`). Moves
                                       forward on every such pass -- see `alerta.py` and BUZON-ALERTA-SILENCIO-1
fuentes/<id>/primera_pasada.json    -- the UTC instant of the FIRST pass this connector ever attempted for
                                       this source, set once and kept forever after -- the silence alert's own
                                       fallback for a source that has NEVER once seen mail, so it still raises
                                       past the threshold instead of staying invisible forever -- see
                                       `alerta.py` and BUZON-CARPETAS-CONTEO-1
fuentes/<id>/carpetas_actual.json  -- ABSENT for a source with no IMAP folder concept, until its first pass
                                       with folder data, or whenever a pass could not read ANY included
                                       folder at all: `{carpeta: uidnext}` as of the MOST RECENT pass that
                                       measured at least one, overwritten every such pass -- deleted, never
                                       left stale, by a pass that measured none. See `alerta.py` and
                                       BUZON-SILENCIO-SIN-CORREO-NUEVO-1/
                                       BUZON-SIGUIENTE-SEGUIMIENTO-2026-11-28-B
fuentes/<id>/carpetas_base.json    -- same shape, frozen at the START of the current silence window:
                                       overwritten when a pass sees mail, or once when no map existed yet.
                                       Compared against the one above to tell "the provider has nothing
                                       new" apart from "something is wrong" -- see `alerta.py` and
                                       BUZON-SILENCIO-SIN-CORREO-NUEVO-1
```

`host`/`port` are only set for `proveedor == "imap"` (`None` otherwise).

`proveedor` is `"microsoft"` (Microsoft Graph), `"imap"` (a generic read-only IMAP mailbox over SSL, app-password
sign-in -- first used for `legal@duna.solutions` on Zoho), `"google"` (Gmail, read through the Gmail API --
`gmail.py`) or `"reenvio"` (a private forwarding address, read through R2 instead of any mailbox API at all --
see "Receiving forwarded mail" below). `origen` is `"local"` (the default -- Carlos ran `entrar`, this connector
holds its own credential: `microsoft` or `imap` only) or `"cuenta"` (the source is one Carlos connected through
Cuenta Duna's own OAuth -- `microsoft`, `google` or `reenvio`; see "Cuenta Duna sources" below). An IMAP source reads
every selectable folder, not only `INBOX` -- it skips a folder the server marks `\Trash`/`\Junk`/`\Sent`/`\Drafts`/
`\All`, or, when the server says nothing about it, a folder named like one of those (`cliente_imap.py`), the same
parity with the Microsoft source (which already reaches every folder via `/me/messages`) that
`BUZON-FUENTE-IMAP-CARPETAS-1` closed. An IMAP source can also be narrowed to only ONE of those folders, or a
named few -- `carpetas` below. Every entry every source
posts to Finanzas carries the wire's `fuente` field as the one constant value `"correo"` -- it is the CHANNEL, not
a source's own identity, and Finanzas rejects anything else (`Literal["correo", "sms", "notificacion"]`,
`src/duna_finanzas/web/buzon/schemas.py:37`). A source's own identity (`"<proveedor>:<id>"`,
`FuenteConfig.etiqueta_registro`) stays local to this connector's own logs and status output
(`BUZON-FUENTE-WIRE-CORREO-1`, correcting `BUZON-FUENTES-ESQUEMA-1`, which briefly sent it over the wire and would
have had every entry rejected with a `422`).

### Cuenta Duna sources (BUZON-FUENTES-PULL-1)

Carlos (or, eventually, any Duna user) can connect a mailbox through Cuenta Duna's own screen instead of running
`entrar` here -- Cuenta Duna owns that OAuth round trip end to end (`CUENTA-API-FUENTES-CONECTADAS-1`); this
connector never sees a refresh token or talks to Google/Microsoft's own OAuth endpoints for these sources. Every
`sincronizar` pass starts with ONE pull, `GET /servicio/fuentes/{sub}` (HTTP Basic, client `buzon`) against Cuenta
Duna, which returns every source still connected, each with a FRESH, short-lived access token --
`src/duna_buzon/cuenta.py`'s `CuentaClient`. That token lives in memory for the one pass that pulled it and is
NEVER written to disk anywhere, by invariant.

Each Cuenta-connected source is kept under `fuentes/cuenta-<id>/`, `<id>` being Cuenta Duna's own id for it --
`fuente.json` is rewritten on every successful pull (never a `credencial.bin`); `cursor.json`/`cursor_proveedor.json`/
`reglas.json` persist exactly like any local source's. The moment Cuenta Duna stops listing a source (revoked, or
the pull itself failed), that source is simply not run that pass -- a successful pull additionally marks it
INACTIVE, without touching its cursor or its rules, so a later reconnect resumes it unchanged. A failed or
unconfigured pull never stops the LOCAL sources: they run exactly as if Cuenta Duna did not exist.

**The same real mailbox can be configured TWICE at once** -- once as a `cuenta-<id>` source and once as a
LOCAL source (`BUZON-DEDUPE-CUENTA-Y-LOCAL-1`, the overlap Cuenta's own "Conectalo tu desde aqui" for a
stopped Buzon-managed mailbox can create). Both sources keep their own cursor, own rules and own
`fuentes/<id>/` directory, and run as two fully independent passes within the same `sincronizar` run --
but every ordinary provider (Graph, Gmail, IMAP) sets `id_externo` to the message's own real RFC822
`Message-ID` header, never to anything naming the source or provider that read it, and every pass in a run
shares the ONE `FinanzasClient`, so Finanzas' own `id_externo` dedup (see "Re-forwarding mail already
sent" below) catches the SAME message arriving through both, in either order: one source posts it
(`reenviados`), the other gets Finanzas' own `200 duplicated` back (`duplicados`) and still advances its
own cursor past it, exactly as it would for any other duplicate. Proven end to end (Graph through Cuenta
against IMAP read locally, the realistic Hotmail-mailbox case) by `tests/test_dedupe_cuenta_y_local.py`.

**A message with no real `Message-ID` header at all** used to have no shared key: each of those three
providers' own fallback (Graph's own message id, Gmail's own message id, IMAP's own
`folder:uidvalidity:uid`) is specific to THAT provider's own row, never shared with a different provider
reading the same mailbox, so the same physical message posted twice. `BUZON-DEDUPE-SIN-MESSAGE-ID-1` fixes
this: `graph.py`/`gmail.py`/`cliente_imap.py` each set `MensajeResumen.es_identidad_de_contenido` whenever
THEIR OWN row carried no such header, and `sincronizar.ejecutar_pasada` reads that flag to replace
`id_externo`, for that message only, with `src/duna_buzon/identidad.py`'s `identidad_de_contenido` -- a
SHA-256 hash of the From address, the received date/time (`recibido_en`, already normalised to UTC from
whichever provider-specific date field each one reports: Graph's `receivedDateTime`, Gmail's
`internalDate`, IMAP's `INTERNALDATE`), the Subject and the attachment (name, size) pairs, sorted and
case-folded so attachment order or incidental case never changes the hash. These four fields, never a
provider's own row id, are what every reader of the SAME mailbox sees identically for the SAME physical
message -- the attachment names/sizes are folded in (not just From/date/Subject) because that triple alone
can genuinely repeat for two distinct real notifications (a daily digest, two charges the same minute)
while the attached file's own name or byte size almost never does. Proven both ways by
`tests/test_dedupe_cuenta_y_local.py` (the SAME header-less message, with and without a matching
attachment, dedupes across the Graph/IMAP overlap; two header-less messages sharing From/date/Subject but
carrying a DIFFERENT attachment do NOT get wrongly folded together) and in isolation by
`tests/test_identidad.py`. Out of scope on purpose: Zoho's own `messages/view` endpoint never returns a
real `Message-ID` for ANY message (not only the rare header-less one), so giving it this same flag would
replace its `id_externo` wholesale rather than fixing a narrow gap -- a separate question, not touched
here.

`"google"` sources are read through a new Gmail API provider (`src/duna_buzon/gmail.py`), behind the same
provider interface `proveedor.py` already names for Graph/IMAP; `id_externo` is the RFC 822 `Message-ID` header,
exactly like the IMAP provider. `"microsoft"` sources pulled this way use the SAME `GraphClient` a local Microsoft
source uses, just with a Cuenta Duna-pulled token instead of this connector's own device-code sign-in.

The commands:

- `agregar-fuente imap --id <id> --direccion <direccion> --host <host> --token-finanzas <ref> [--port <puerto>]
  [--etiqueta <etiqueta>] [--carpeta <nombre> ...]` -- writes a new IMAP source's `fuente.json` (`--port` defaults to
  993). `--carpeta` is repeatable and sets `carpetas` (see below); omitted, the source reads every selectable folder,
  today's behaviour exactly. Never signs in -- `entrar --fuente <id>` is the separate next step.
- `entrar [--fuente <id>]` -- signs in to ONE LOCAL source. For a Microsoft source, by device code, in Carlos's own
  browser -- no password ever passes through this program. For an IMAP source, by reading its app password from
  STDIN with no echo (`getpass`, never a command-line argument) and verifying it with a real `LOGIN` before ever
  storing it, encrypted, in that source's own `credencial.bin`. `--fuente` can be omitted while exactly one source
  is configured. Refuses a `origen="cuenta"` source with a one-line error -- connect or reconnect those at Cuenta
  Duna's own screen, never here.
- `sincronizar` -- first pulls every Cuenta Duna-connected source (see above), then one pass over every ACTIVE
  source, independently: pulls new mail, decides which messages match that source's own rules, builds and POSTs
  the matches to Finanzas, advances that source's own cursor past whatever finished. One source failing (expired
  auth, a network error, or anything else unanticipated -- rules loading, a cursor read, a token-cache read,
  building the provider -- caught by `comando_sincronizar`'s own per-source boundary, `BUZON-CLI-PER-SOURCE-
  CATCHALL-1`) logs its id and stop reason (an unanticipated one as `error inesperado=<ClassName>`, never the
  exception's own message) and does not stop the others. The pass exits non-zero UNLESS every stopped source
  stopped on a kind already alerted elsewhere with its own remedy -- an auth stop that needs `entrar`, or a
  permanent Finanzas rejection (BUZON-ESTADO-UNIDAD-HONESTA-1): a pass where that is the only kind of trouble still
  prints and alerts exactly as before, but exits 0, so `duna-buzon.service` does not read as "Failed" for a
  condition Carlos already has a remedy for in `alertas --json`/the Cuenta heartbeat. Any other failure -- a
  transient Finanzas/network error, a `reglas.json`/R2-config bug, an unanticipated exception -- still exits 1.
  Meant to run every 10 minutes under `duna-buzon.timer` on the host. Every outbound call (Graph,
  Gmail, Finanzas, Cuenta Duna, IMAP) carries an explicit timeout (`temporizadores.py`) instead of relying on a
  library default; a Graph call that times out, or Graph answering 429/500/502/503/504, is retried up to twice
  inside the same pass (1s then 4s backoff, honouring `Retry-After` up to 30s) before the pass stops the way it
  always has (BUZON-GRAPH-TIMEOUT-1, widened to the whole 5xx transient class by BUZON-GRAPH-502-1). If the LIST
  call keeps failing even after that, BUZON-GRAPH-502-1 retries the same page once at `$top=10`, then once more at
  `$top=1`, before finally giving up -- the same messages, in the same order, just fewer per page; see "When Graph
  can't list the whole mailbox" below. The POST to Finanzas itself gets the identical in-pass retry now too
  (`finanzas.FinanzasClient.enviar_entrada`, BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R): a transport failure, a
  timeout, 408, 429 or any 5xx from Finanzas is retried up to twice, same backoff, same `Retry-After` honouring,
  before this pass stops exactly as it always has (cursor unmoved, stop reason recorded, service exits non-zero) --
  a single momentary blip no longer throws away the rest of a source's backlog for a whole 10-minute cycle. Safe to
  resend: the attachments posted are already plain bytes, never a stream a first attempt could exhaust, and a retry
  Finanzas already processed the first time (the response was lost, not the request) comes back `200 duplicated` --
  the same `id_externo` dedup this connector already relies on for the cuenta/local overlap (see "The same real
  mailbox can be configured TWICE at once" above) -- never a second stored entry. A source stuck on the SAME
  message failing this way on every pass (as opposed to a one-off blip a retry already clears) still has no
  dedicated `ALERTA` of its own -- unlike an auth failure or a permanent rejection, it is visible only in
  `historial.jsonl`'s own `errors` field and in the exit code, a named follow-up below, not built by this slice.
- `estado [--pasadas <n>]` -- prints every source's own cursor and last-pass counts, when that pass finished,
  how many Graph retries it used, and -- for a Microsoft source -- the `$top` it was last using. Always among
  those counts, right beside `reenviados`/`duplicados` (never hidden, even at 0): `ya_enviados` -- how many
  messages this pass skipped LOCALLY because the 10-minute overlap window re-read one this SAME source had
  already finished in an earlier pass, never posted and never answered by Finanzas at all
  (`BUZON-YA-ENVIADOS-CONTADOR-1`). `duplicados` itself means ONLY a real Finanzas `200 duplicated` answer to
  an entry this pass actually posted (before this counter existed, the two read identically: a desk reading
  `duplicados=2` could not tell "Finanzas said duplicated twice" from "this source skipped its own overlap
  twice without ever asking Finanzas"). `omitidos_por_error_proveedor` also appears, but only when not zero: how many folders, messages or LIST
  rows this pass's own provider skipped because it could not make sense of them -- an IMAP source's own
  broken folder or unparseable message (`BUZON-IMAP-MENSAJE-AISLADO-1`), a Gmail message this client could
  not fetch or parse, or a malformed Graph LIST row (both `BUZON-GMAIL-MENSAJE-AISLADO-1`; see "One broken
  folder or message never blocks the rest" below). For an IMAP source, `omitidos_por_fecha_proveedor` also
  appears the same way: how many messages its own date-bounded fallback deliberately skipped
  (`BUZON-IMAP-FECHA-DROP-Y-SILENCIO-1`, see "A UID past the watermark is new, whatever its date says"
  below). For a Gmail or Microsoft source, `marca_buzon_fallo` appears the same way too (only when it is
  1): that pass's own dedicated mail-silence marker call failed
  (`BUZON-SILENCIO-INFO-GMAIL-GRAPH-1`, see below). `omitidos_por_reglas_con_adjunto_financiero` also
  appears the same way, only when not zero: a SUBSET of `omitidos_por_reglas`, never a second total --
  how many of this pass's own rule-skips carried a PDF/XML/ZIP attachment anyway, the shape a real bank
  or employer receipt almost always has (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-E`, see "Telling a rule
  gap apart from ordinary mail" below). For a Graph/Gmail/IMAP source, `coincididos_por_remitente_original`
  also appears the same way, only when not zero: a SUBSET of `reenviados`, how many of this pass's own
  forwards were matched on their ORIGINAL (bank) sender rather than the outer, forwarding one
  (`BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1`, see "How an ordinary source now recovers the original
  sender" below). Nothing personal. Below that, a
  compact table of up to 5 PREVIOUS passes (`finalizado_en`, `vistos`, `reenviados`,
  `duplicados`, `ya_enviados`, `omitidos`, `errors`), most recent first, read from that source's own `historial.jsonl`
  (`BUZON-ESTADO-HISTORIAL-PASADAS-1`) -- so a pass that forwarded nothing, or failed, no longer hides what
  the ones before it did; `--pasadas <n>` widens the table up to the 20 passes `historial.jsonl` itself keeps.
  A corrupt history line is skipped and noted once, by count, never raised. A source with no cursor yet also
  gets the next command to run: `entrar --fuente <id>` when a `local`-origen source never even signed in, or
  `sincronizar` when it has (or is `origen="cuenta"`, which has no `entrar` step at all) but has never
  completed a pass (`BUZON-ESTADO-FUENTE-NUEVA-NUDGE-1`). A source whose own credential has been failing to
  authenticate for more than `BUZON_ALERTA_AUTH_HORAS` (default 24) also gets an `ALERTA` line naming when
  the failing run started, how many hours ago, and how to reconnect it (`BUZON-ALERTA-AUTH-1`, see below).
  A source that is not already in an auth alert but has gone quiet for more than
  `BUZON_ALERTA_SILENCIO_HORAS` (default 24) gets its own `ALERTA silencio` line the same way
  (`BUZON-ESTADO-ALERTA-SILENCIO-1`, see below) -- before this, only the machine-readable `alertas --json`
  ever showed a silence alert, so the exact command `duna-deploy-buzon status` already runs (`estado`)
  could read clean while a source had quietly stopped seeing mail. Also prints one `permisos` line per
  source -- its own directory's mode and owner, and a count of files under it NOT at 0600
  (`BUZON-ESTADO-UNIDAD-HONESTA-1`) -- so read-only (invariant 5) can be confirmed on the host without a
  hand `stat`; never a path, never which file. `-`/`-` on Windows, where POSIX mode bits are meaningless.
- `fuentes` -- lists every configured source (id, provider, address, label, active/inactive). No secrets. One
  source whose own `fuente.json` is broken is reported by id and reason (never its contents) on its own line,
  without stopping the rest of the list from printing (`BUZON-FUENTES-LISTAR-RESILIENTE-1`); every other command
  that enumerates sources skips a broken one the same way, so a healthy, named source keeps working.
- `carpetas <id>` -- read-only, for ONE imap source: signs in with its already-stored app password and prints
  every folder the server's `LIST` returns, with its flags and whether this source would read it today. For
  every folder it would read, also prints that folder's own MESSAGES, UIDNEXT and UIDVALIDITY, this source's
  own stored UID watermark (`marca`, or "sin marca" when none is stored yet), and how many messages carry a
  UID past it (`nuevos`) -- counts and UIDs only, via one more `UID SEARCH`, never a FETCH
  (`BUZON-CARPETAS-CONTEO-1`; see "Telling apart no mail from mail we are not seeing" below). For every
  folder it would NOT read, also prints that folder's own MESSAGES and UIDNEXT (never UIDVALIDITY or a
  watermark -- this source has none for a folder it has never synced), and, for a Junk/Spam folder among
  them, how many messages arrived in the last 7 days (`ultimos_7_dias`, one more read-only `UID SEARCH
  SINCE`) or `ultimos_7_dias=desconocido` with the server's own reason when that count itself cannot be
  measured (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`; see "Telling apart no mail from mail piling up somewhere
  we never look" below). Never prints message content or the credential itself -- see "Narrowing an IMAP
  source to specific folders" below.
- `carpetas-graph <id>` -- read-only, for ONE microsoft source (`BUZON-CARPETAS-MICROSOFT-CLI-1`): the
  imap `carpetas <id>`'s own twin, listing every top-level Graph mail folder's display name, id, and
  well-known name (`inbox`, `archive`, ...) where one applies. The Junk Email row also prints its own
  `totalItemCount` as `total_junk` (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`), read off the same GET, never an
  extra call, and now the actual Microsoft twin of the imap report's own 7-day ARRIVAL count as
  `ultimos_7_dias` (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1`, one extra `$filter=receivedDateTime
  ge ...` GET, paginated) or `ultimos_7_dias=desconocido` with the server's own reason when that count
  itself cannot be measured -- `total_junk`/the rest of the row stay good either way. Never prints
  message content.
- `fijar-carpetas <id> [--carpeta <nombre> ...] [--todas]` -- sets (or, with `--todas`, removes) an
  EXISTING imap or microsoft source's `carpetas` setting (same slice), for when a source was created
  without `--carpeta` or needs it changed later. Validates the id exists, writes `fuente.json`
  atomically, prints the before and after lists, and never touches `credencial.bin` or the cursor.
- `rebobinar-cursor <fuente> <fecha ISO> [--aplicar]` -- rewinds one source's own cursor to an earlier
  date, so its next `sincronizar` pass re-reads what the provider still has from that date on
  (`BUZON-CURSOR-REBOBINAR-CLI-1`) -- the only way to re-read a source after a bad pass; otherwise that
  means hand-editing `cursor.json` on the server. DRY-RUN BY DEFAULT: prints the current cursor and the
  computed new one, writes nothing. `--aplicar` writes `cursor.json` atomically (same temp-file-then-
  `os.replace` technique `fijar-carpetas` uses for `fuente.json` -- every normal `sincronizar` pass writes
  its own cursor the same atomic way now too, never a truncate-in-place write, so a crash or kill
  mid-write leaves the PREVIOUS cursor intact rather than a file the next pass cannot parse) and also
  clears `cursor_proveedor.json` -- an IMAP source's own per-folder UID watermark otherwise overrides the
  rewound date on the very next pass; a safe no-op for Microsoft and Gmail, which never read that file.
  Refuses an unknown source, an invalid or future date, and a date more than 90 days back. Re-forwarding
  mail already sent is prevented by `sincronizar`'s own duplicate guard on `id_externo` (Finanzas
  answers a re-seen message `200`, not `201`, counted as `duplicados`, never `reenviados`), never by
  this command itself.
- `validar-reglas` -- reads a `reglas.json` candidate from stdin and validates it with
  `reglas.parsear_reglas`, printing the loader's own error and exiting 1 on anything it refuses
  (`BUZON-REGLAS-ENTRADA-1`). The ONE command that never builds `Config`, so it needs no environment
  variable at all -- the host entry script's `reglas`/`reglas-ver` subcommands run it, as `duna`, with
  no env file sourced (see `deploy/host/README.md`).
- `alertas [--json]` -- read-only, machine-readable: every source currently past its own auth-failure
  threshold (`"tipo": "auth"`, `BUZON-ALERTA-AUTH-1`), OR -- when it is not already an auth alert -- stuck
  on a permanent Finanzas rejection (`"tipo": "rechazo_permanente"`, no threshold,
  `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A`, see below), OR -- when neither of those explains it -- past
  its own mail-silence threshold (`"tipo": "silencio"` or `"silencio_info"`, `BUZON-ALERTA-SILENCIO-1`/
  `BUZON-SILENCIO-SIN-CORREO-NUEVO-1`, see below), as a JSON
  list, `[]` when none, exit 0 either way. Each entry is
  `{"fuente": <id>, "tipo": "auth"|"rechazo_permanente"|"silencio"|"silencio_info", "desde": <ts>,
  "horas": <n, absent for "rechazo_permanente">, "remedio": <how|null>}`
  -- never a token, password or address beyond the source's own id. The host entry script's own `alertas`
  subcommand runs this, as `duna`, the same way `status` runs `estado`; Main's own session-start hub check
  reads it over `sudo -n` to relay a dead credential, a source stuck on a permanent rejection, or a
  genuinely gone-quiet source to the desk (a console line for the admin UI is a named follow-up, not built
  by this slice).

### A dead credential becomes visible (BUZON-ALERTA-AUTH-1)

An app password that gets revoked, or an OAuth refresh token that expires or is revoked, used to leave
`sincronizar` printing `parada=auth error=...` (or `parada=graph listar http=401`) to the journal on every
pass, forever, with nobody told. Now each source's own run of consecutive auth failures is tracked
(`fuentes/<id>/alerta.json` above): the first failure's own UTC timestamp is kept, across passes, until one
authenticates again, and the run becomes an ALERTA the moment it passes `BUZON_ALERTA_AUTH_HORAS` (default
24) hours. A transient failure (a timeout, a 5xx) never sets or clears it -- only an actual authentication
failure does, whether caught before a provider is even built (`SinCuentaError`/`SinCredencialError`/
`ClaveInvalidaError`) or mid-pass (`ProveedorAutenticacionError`, or Finanzas answering `unauthorized`).

Once in alerta, it surfaces three ways: `estado` prints a line per affected source; `sincronizar`'s own
journal line for a pass that stops on auth gains `alerta=si` once past the threshold, so it greps; and
`alertas --json` (above) lists it for a script to read. The remedy named is specific to the source: the
exact host command (`sudo -n /usr/local/sbin/duna-deploy-buzon entrar <id>`) with a short why -- the
sign-in expired for a `local`-origen microsoft source, the password changed for a `local`-origen imap
source (generate a new app password first) -- and "reconnect in Cuenta Duna" for a `origen="cuenta"`
source -- Cuenta Duna owns that reconnect, never this connector. One shared `_remedio_credencial` builds
every one of these from the same `_comando_entrar_host` helper (`BUZON-REMEDIO-COMANDO-HOST-1`), so the
command named is always the one that can actually be typed on the host, never python's own unreachable
`entrar --fuente <id>`. Main relays an `alertas --json` result to Carlos's own desk at session start; a
console line surfacing the same thing in the admin UI needs a Buzón-to-console read that does not exist
yet, named as a follow-up rather than built here.

### A source stuck on a permanent Finanzas rejection becomes visible too (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A)

`finanzas.py`'s `"rechazo_permanente"` (a 400/403/404/405 response, `BUZON-MOTIVO-DE-PARADA-1`) stops the
whole pass with the cursor UNMOVED -- on purpose, since the next pass retries the exact same message, and a
message Finanzas keeps rejecting outright is almost always a connector bug worth fixing rather than a bad
message worth skipping (`BUZON-GRAPH-ADJUNTOS-1` is the real-world story: a `$expand` bug 400'd on every
matching message, and stopping rather than silently skipping is what let Carlos notice and fix it). The
same applies to `reenvio`'s own per-object loop, which also treats Finanzas answering `unauthorized` this
way (that source kind has no credential that can die, so a 401 there is not an auth problem either) and
simply leaves the object in `pendientes/`, never moved.

Before this slice, this was visible only in `sincronizar`'s own `parada: finanzas enviar http=...` line on
stderr and in `estado.json`'s matching `parada=...` field -- read by hand, every pass, forever. It never
reached `alertas --json` (what Main's own hub check actually relays to Carlos's desk) or the Cuenta
heartbeat, because it looks like neither an auth failure (no credential is involved) nor a quiet mailbox
(the source keeps "seeing" the one stuck message every pass, so `ultimo_visto_en` keeps moving and the
silence alert above never fires) -- a source genuinely wedged forever could read as perfectly healthy on
every automated surface.

Now `historial.jsonl`'s own `rechazo_permanente` field (set directly, the same way `leyo_buzon` already
is, never inferred from `errors`' own text) drives `estado`'s own `ALERTA rechazo permanente` line,
`alertas --json`'s `"tipo": "rechazo_permanente"` entry, and the Cuenta heartbeat's `alerta="error"` (the
contract's own OTHER already-agreed value, `BUZON-CLI-PER-SOURCE-CATCHALL-1`, never a new one) -- read from
this source's own MOST RECENT retained pass only, so a source that then clears on a later pass stops
alerting on its own, with no separate marker to reset by hand. Deliberately NO time threshold, unlike the
auth or silence alert above: a permanent rejection never resolves itself just by waiting, so the very first
occurrence already means every message or object queued behind it in this source is blocked.

### A mailbox gone quiet becomes visible (BUZON-ALERTA-SILENCIO-1)

The auth alert above only catches a credential that stops working outright. A source can also run cleanly,
pass after pass, authenticating fine and finding nothing wrong -- `vistos=0`, no error, nothing in any log
-- because of a problem that is never an authentication failure at all: a mailbox-side rule silently moving
everything into a folder this source does not read, a `reglas.json` that now excludes everything, or (before
this same slice) the per-folder watermark bug below. Before this slice there was nothing in this connector
that ever looked at a RUN of empty passes and called it worth a flag.

Now each source keeps its own `ultimo_visto_en` marker (`fuentes/<id>/visto.json` above): the UTC instant of
the most recent pass that saw at least one message, moved forward every time one does, REGARDLESS of
whether that pass went on to forward it, skip it by rule, or stop partway through on a transient error --
the mailbox had mail, so it is not silent, whatever happened to that mail afterwards. Once a source's own
marker is older than `BUZON_ALERTA_SILENCIO_HORAS` (default 24 -- see below) hours, `alertas --json` lists
it with `"tipo": "silencio"`, the marker's own timestamp as `desde`, and a remedy that names only the
source id, never a credential (check the mailbox is still receiving mail, check `reglas.json` is not
excluding everything). A source already in an auth alert never also gets a redundant silencio entry for the
same pass -- the auth alert already explains it. The alert clears the instant a pass sees mail again, since
the marker simply moves forward past the threshold; there is no separate "clear" step to call.

`estado` prints the same `ALERTA silencio` line per affected source now too (`BUZON-ESTADO-ALERTA-SILENCIO-1`),
the same priority as above (only when that source is not already showing the auth alert). Until this, the
auth alert was visible both in `estado` and in `alertas --json`, but the silence alert was visible only in
`alertas --json` -- `duna-deploy-buzon status`, which runs `estado`, could read entirely clean for a source
that had quietly stopped seeing mail, exactly the blind spot this whole alert exists to close.

A source that has NEVER once seen a message has no `visto.json` marker at all. Before
BUZON-CARPETAS-CONTEO-1, that meant it could never be called silent either, however many empty passes it
ran -- there has to have been mail before there can be a drought, so a mailbox that produced nothing from
the very first pass stayed invisible forever, exactly the blind spot this alert was meant to close. Now
`_estado_silencio` falls back to `fuentes/<id>/primera_pasada.json` (above): the UTC instant of the FIRST
pass this connector ever attempted for this source, set once and kept forever after. A source with neither
marker has never even attempted a pass yet, and stays un-alerted -- there is nothing to measure silence
from.

#### Telling "nothing to check" apart from "something is wrong" (BUZON-SILENCIO-SIN-CORREO-NUEVO-1)

The silence alert above is TRUE the moment a source's marker is old enough, whether or not there is
anything to actually go check: a low-volume mailbox with nothing arriving for a couple of days raises it
exactly the same way a mailbox-side rule or an excluding `reglas.json` would, and an alert that cries wolf
on an ordinary quiet mailbox stops being read.

Every pass now also records, per source, a marker the server just reported -- for IMAP, each read folder's
own UIDNEXT (`fuentes/<id>/carpetas_actual.json`, `ClienteImap.carpetas_uidnext`), a free byproduct of the
`EXAMINE` call `listar_mensajes` already makes; for Gmail and Graph, the SAME file and attribute, but under
one sentinel key instead of real folder names, from their own dedicated `medir_marca_buzon` call
(`BUZON-SILENCIO-INFO-GMAIL-GRAPH-1` -- see below). A second file, `fuentes/<id>/carpetas_base.json`, holds
the same shape but frozen at the START of the current silence window: it is overwritten whenever a pass
sees mail (the window restarts) or, once, the very first time any marker map at all becomes available for
this source. `estado`/`alertas --json` compare the two:

- Equal (same folders, same UIDNEXTs; or, for Gmail/Graph, the same one marker) -- nothing has reached the
  provider since the window started, so there is nothing in Buzón's own reach to check. `estado` prints an
  INFO line (`fuente=<id> sin correo nuevo en el proveedor desde <fecha> (<n> h): nada que revisar en
  Buzon`, never `ALERTA`), and `alertas --json` lists it as `"tipo": "silencio_info"` with `"remedio":
  null`.
- Different, or either map missing at all (no pass has recorded one yet, or that pass's own marker call
  failed) -- the provider moved while Buzón forwarded nothing, or this cannot be measured at all; either
  way this keeps today's `ALERTA silencio` / `"tipo": "silencio"`, with its own remedy, exactly as before
  this slice. This never claims "nothing to check" without the measurement to back it.

A pass whose own marker map comes back EMPTY -- every included IMAP folder's own `EXAMINE`/`SEARCH` failed
this specific pass (`BUZON-IMAP-MENSAJE-AISLADO-1`), none is included at all, or (for Gmail/Graph) the
dedicated marker call itself failed this pass (`BUZON-SILENCIO-INFO-GMAIL-GRAPH-1`) -- deletes
`carpetas_actual.json` rather than leaving an earlier pass's map in place
(`BUZON-SIGUIENTE-SEGUIMIENTO-2026-11-28-B`): a stale map that happens to still equal `carpetas_base.json`
would otherwise read as "the provider has nothing new" when this pass never actually measured anything,
turning a measurement fault into a false INFO line instead of the ALERTA it should raise.

### Narrowing an IMAP source to specific folders (BUZON-IMAP-CARPETAS-INCLUIDAS-1)

A `fuente.json` for `proveedor == "imap"` can carry an optional `carpetas` list: when present, this source reads
ONLY folders whose LIST name equals one of its entries or sits under one of them in the server's own hierarchy
(`entrada` + the server's own delimiter + anything) -- still minus Trash/Junk/Sent/Drafts/All-Mail, which are
never read regardless. Absent (the default, and every `fuente.json` written before this slice) means today's
behaviour exactly: every selectable folder. A non-list or an empty list is rejected as an invalid source when it
is loaded, not discovered later mid-sync.

A `carpetas` entry matches a server folder name regardless of case (`BUZON-IMAP-CARPETAS-CASEFOLD-1`) --
"legal" in `fuente.json` matches a server folder named "Legal", including as the parent of a nested folder
like "Legal/Facturas".

This exists for the shared-mailbox case: `legal@duna.solutions`, `hola@duna.solutions` and
`soporte@duna.solutions` are not separate logins on Zoho -- they are SHARED MAILBOXES inside Carlos's own
`carlos@duna.solutions` login. Reading them means signing in as `carlos@` over IMAP, and `carlos@`'s own personal
folders (`INBOX`, `Sent`, whatever Carlos files privately) must never be read into the COMPANY's Finanzas just
because the same login happens to see them too. Setting `carpetas` to the shared mailbox's own top folder keeps
this source to exactly that:

```
agregar-fuente imap --id legal-duna --direccion carlos@duna.solutions --host imap.zoho.com \
  --token-finanzas carlos --carpeta "Legal"
```

Before the first sync (or after changing `carpetas`), `carpetas legal-duna` shows exactly what Zoho exposes and
under what name, without touching the cursor or sending anything to Finanzas:

```
$ uv run python -m duna_buzon carpetas legal-duna
carpeta='INBOX' banderas=- leida=no mensajes=3 uidnext=200
carpeta='Legal' banderas=- leida=si mensajes=42 uidnext=1500 uidvalidity=1000 marca=1000:1480 nuevos=12
carpeta='Legal/Facturas' banderas=- leida=si mensajes=7 uidnext=9 uidvalidity=1000 marca=sin marca nuevos=sin marca
carpeta='Sent' banderas=\Sent leida=no mensajes=58 uidnext=61
carpeta='Spam' banderas=\Junk leida=no mensajes=4 uidnext=19 ultimos_7_dias=1
```

Changing `carpetas` on an existing source takes effect the next `sincronizar` pass: a folder's own stored cursor
(`cursor_proveedor.json`) is kept exactly where it was while that folder stays included, and dropped the moment it
is not -- never carried forward silently for a folder this source no longer reads.

### A typo'd `--carpeta` now fails `entrar`, not the silence alert a day later (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-W)

`agregar-fuente imap --carpeta <nombre>` writes `carpetas` with no network call at all -- it never signs
in -- and, before this slice, `entrar` only ever verified the LOGIN, never that any of those entries
actually narrows to a real folder on the server. A typo (`"Lega"` for `"Legal"`), or a folder since renamed
or deleted server-side, signed in cleanly and then read ZERO folders, every pass, forever: `vistos=0`, no
error anywhere, and the only signal was the generic `ALERTA silencio` (`BUZON-ALERTA-SILENCIO-1`) after
`BUZON_ALERTA_SILENCIO_HORAS` (default 24) hours -- a remedy that talks about the mailbox going quiet or
`reglas.json`, never about `carpetas`.

Now, right after a successful login, `entrar` also checks -- only when `fuente.carpetas` is set -- that at
least one entry matches a folder the server's own `LIST` returns (the same check `carpetas <id>` already
makes, reused). Zero matches prints one error naming the source, the configured `carpetas`, and the next
two commands (`carpetas <id>` to see the real names, `fijar-carpetas <id> --carpeta <nombre>` to fix it),
and `entrar` exits `1` for that source -- at connect time, immediately, rather than a day later. The login
itself was still genuinely valid, so the credential is written and stored exactly as before this check
runs; only the exit code and the stderr line change. The check is best-effort, never a second way `entrar`
can fail on its own: a connection-level hiccup on this second, diagnostic connection is swallowed silently,
and an already-successful login still reports success. `fuente.carpetas is None` (every source that reads
every folder, the default) skips the check entirely -- today's behaviour, unchanged.

### Telling apart no mail from mail we are not seeing (BUZON-CARPETAS-CONTEO-1)

`sincronizar` reporting `vistos=0` is ambiguous on its own: it means either "this mailbox genuinely had
nothing new" or "something is stopping this connector from seeing mail that is actually there" (a stuck
watermark, folders excluded by mistake, `carpetas` narrowed wrong). `carpetas <id>` (above) now answers
that directly, per folder, without touching the cursor or sending anything to Finanzas: `nuevos` is the
one field to read. `nuevos=0` on every included folder means no mail arrived -- the watermark is caught up
with the server's own UIDNEXT, so there is nothing left to see. `nuevos` > 0 on any included folder, while
`sincronizar`'s own `vistos` keeps reading `0`, means mail IS there and this connector is not seeing it --
worth investigating (an excluded folder that should be included, a `carpetas` entry that no longer matches,
a stuck connection). `marca=sin marca` on a folder means this source has never stored a watermark for it
yet -- its next pass falls back to the date cursor (`cursor.json`), never to `nuevos`, so that field reads
"sin marca" too: there is nothing stored to count against.

### Telling apart no mail from mail piling up somewhere we never look (BUZON-CARPETAS-CONTEO-NO-LEIDAS-1)

The counts above only ever cover a folder this source WOULD read. Before this slice, `carpetas <id>` had
nothing to say about every OTHER folder beyond its own name and flags -- so an operator looking at a Zoho
source where every read folder sits at `nuevos=0` had no way to tell "this mailbox genuinely got nothing"
from "a bank or customer email is piling up in Spam, which this source was never going to look at in the
first place". Every unread folder (`leida=no`) now also prints its own MESSAGES and UIDNEXT, from the same
read-only EXAMINE the read folders already get -- never UIDVALIDITY or a watermark, since this source has
no cursor at all for a folder it has never synced and never will. A Junk/Spam folder among them (`\Junk`,
or the provider's own name for it, e.g. Zoho's "Spam") also gets `ultimos_7_dias`: how many messages arrived
there in the last 7 days, one more read-only `UID SEARCH SINCE`. Whenever the server itself refuses that
one SEARCH, this prints `ultimos_7_dias=desconocido` with the reason -- never a guessed count -- while
MESSAGES and UIDNEXT, already known from the EXAMINE, are still printed. `carpetas-graph <id>`'s own Junk
Email row carries the same idea for a Microsoft source: `total_junk` (that folder's own `totalItemCount`,
read off the GET this command already issues, never an extra call) AND, now
(`BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1`), the actual `ultimos_7_dias` ARRIVAL count -- one extra
paginated `$filter=receivedDateTime ge ...` GET, the same request shape the sync path already proves,
never a new, unconfirmed `$count` query -- or `ultimos_7_dias=desconocido` with the reason when that
extra call itself fails; `total_junk` was a running total and was never actually comparable to the IMAP
side's own arrival count, a gap this closes.

### One broken folder or message never blocks the rest (BUZON-IMAP-MENSAJE-AISLADO-1)

Before this slice, an IMAP source's own `EXAMINE` failing for ONE folder, or one message's own FETCH or
content (a header, `BODYSTRUCTURE` or `INTERNALDATE` this provider's hand-written parser could not make
sense of), raised straight out of `listar_mensajes` and stopped the whole pass -- and since the cursor
never advances past a message a pass could not finish, the SAME folder or message would be hit again,
identically, on every future pass. A source could see its own folders list fine (`carpetas <id>` never
goes through this code path at all) while forwarding nothing, from any folder, forever.

Now each is caught, skipped and counted instead -- never a connection-level failure (a broken socket still
stops the whole pass, exactly as before): every OTHER folder, and every OTHER message, still gets
processed and forwarded in the SAME pass. The count surfaces as `omitidos_por_error_proveedor` in
`estado`'s own line (only when it is not zero) and is folded into `historial.jsonl`'s own `omitidos`
total. The one broken folder or message is retried, and re-skipped, on every future pass too -- harmless,
since it never blocks a genuinely newer message or folder.

### Gmail and Graph get the same isolation, and a cursor-safety fix neither needed before (BUZON-GMAIL-MENSAJE-AISLADO-1)

Gmail's own `listar_mensajes` had the identical gap: one message's own `format=full` fetch, or this
client's own parse of what came back, raised straight out of the generator and stopped the whole pass for
every OTHER message too. Censusing Graph for the same shape found it structurally different -- its
listing never makes a separate per-message call at all, every summary field comes straight off the SAME
LIST page's own JSON, so there is no "one message's own TRANSIENT fetch fails while its neighbours
succeed" case to isolate there -- but it DID turn up a real sibling gap: a single malformed LIST row (a
missing or unreadable `id`/`receivedDateTime`) raised the same way, out of the same page. Both are now
caught, skipped and counted the same way IMAP's already are (`omitidos_por_error_proveedor`, now exposed
by every provider) -- never `GmailAutenticacionError`/`GraphAutenticacionError` (401): a dead token still
stops the whole source, unchanged.

Neither Gmail nor Graph has IMAP's own per-folder UID watermark to resume from -- their only cursor is the
plain datetime one, built as the newest `recibido_en` seen across every message THIS pass actually
processed. A skipped message's own date is never learned (that is exactly what the failed fetch or
malformed row would have told it), so if a LATER, chronologically newer message this pass pushed that
datetime cursor forward, the skipped one could fall outside even the next pass's own 10-minute overlap
window -- lost for good, never retried. `sincronizar.ejecutar_pasada` now caps the persisted cursor at
`cursor_inicial` (never advancing it at all this pass) whenever the provider reports any skip at all --
for IMAP this costs nothing beyond a wider, harmless re-scan (its own UID watermark already governs the
real resume), and for Gmail/Graph it is the only bound this pass can prove safe.

### A first sync of thousands of messages no longer holds every one in memory (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B)

`GmailClient`'s own per-message cache (`_mensaje_completo_crudo`, read by `listar_mensajes`,
`listar_adjuntos_metadata` and `obtener_mensaje_completo` alike, so a message's own `format=full` fetch is
never repeated for the same message) used to grow for the whole pass: every message's full parsed body --
including any attachment Gmail embedded directly in that same fetch (`BUZON-GMAIL-ADJUNTO-SIN-ID-1`) --
stayed cached until the source's own provider was closed at the very end. A first sync of a mailbox with
thousands of messages held every one of them in memory at once, for as long as the whole pass took,
unlike `ClienteImap`'s own equivalent cache, which already only ever holds the ONE message most recently
parsed.

`listar_mensajes` now evicts a message's own cache entry the moment it is done with it -- right after
yielding it (by the time this generator is asked for the next message, `sincronizar.ejecutar_pasada`'s own
per-message loop has already finished every use of the one just yielded: the rule check, `listar_adjuntos_
metadata`, `obtener_mensaje_completo`, the Finanzas POST), or immediately on every path that skips a
message without ever yielding it (a parse failure, or the day-granularity `after:` fallback's own
earlier-than-`desde` filter). The cache now never holds more than the one message THIS pass is currently
on, the same bound `ClienteImap`'s own cache already kept -- never a cache of the whole pass.

### Gmail and Graph get `"silencio_info"` too, from their own dedicated marker call (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1)

The prior slice measured, but did not wire in, the signal that would let `"silencio_info"` work for Gmail
and Graph the same way it already does for IMAP: Gmail's `users.getProfile` (its own `historyId`, which
moves on ANY mailbox change) and Graph's `$top=1&$orderby=receivedDateTime desc` (the mailbox's own single
newest message, snapshotted as `receivedDateTime` plus its `id` so two messages a second apart never
collide). It flagged ONE EXTRA, mandatory network call on every single `listar_mensajes` pass as the cost,
and named several Graph/Gmail tests that pin that generator's own request shape byte for byte.

This slice adds the call WITHOUT touching `listar_mensajes` at all: `GmailClient.medir_marca_buzon`/
`GraphClient.medir_marca_buzon` are SEPARATE, dedicated methods, called once per pass by `cli.py`'s own
`_ejecutar_una_fuente` -- right after `ejecutar_pasada` returns and before `proveedor.cerrar()` -- never
from inside the listing generator itself. Every test that pins `listar_mensajes`'s own exact request shape
or call count is therefore untouched; only a new, separate set of tests exercises `medir_marca_buzon`
directly. The result is stored in the SAME `carpetas_uidnext` attribute, and read by the SAME `cli.py`/
`alerta.py` machinery, IMAP's own per-folder UIDNEXT already uses -- under one sentinel key (`"_buzon"`)
since neither provider has a folder concept of its own.

Its own failure (any HTTP status, a malformed body, a transport error) never fails the pass: cleared to
`{}`, read as "could not measure" by the SAME fallback an IMAP folder whose own `EXAMINE` failed already
gets -- the alert's louder, honest default, never a guess that nothing changed. Counted in `self.marca_
buzon_fallo` (1 or 0), surfaced as `marca_buzon_fallo=1` in `estado`'s own line only when it is not zero,
the same way every other optional per-provider counter already is -- never an address, id or token. An
empty mailbox (no message at all) still gets a stable, empty-string marker rather than no marker at all, so
"nothing has ever arrived" reads as unchanging too, not as "could not measure".

### A small Gmail attachment embedded in the same fetch is no longer silently dropped (BUZON-GMAIL-ADJUNTO-SIN-ID-1)

The Gmail API's own contract for `users.messages.get` (`format=full`) is explicit: an attachment's own
`attachmentId` is present only when its content must be fetched separately; when it is NOT present, the
attachment's bytes are already embedded in the same response, under `body.data` -- Gmail's own threshold
for "small enough", not this connector's. Before this slice, `obtener_mensaje_completo` only ever knew how
to fetch an attachment by `attachmentId`: one with none at all was reported with an empty id and silently
skipped, never counted anywhere -- a real financial attachment small enough to be embedded was forwarded
missing, with no error and no sign in any log that anything was dropped.

Every such attachment is now included using the bytes Gmail already sent, with no extra network call (there
is no id to fetch with, and trying one would just 404). Two such attachments in the same message are kept
distinct internally so neither one's content overwrites the other's. An attachment Gmail genuinely did not
embed (the normal, larger case) is still fetched via `attachments.get` exactly as before.

### A UID past the watermark is new, whatever its date says (BUZON-IMAP-FECHA-DROP-Y-SILENCIO-1)

An IMAP folder's own stored watermark (`(UIDVALIDITY, UID)`) is the truth about "new in this folder": a
message whose UID sits past it is new, by definition, however old its own `INTERNALDATE` or `Date` header
is. Before this slice, `listar_mensajes` compared EVERY candidate message's `INTERNALDATE` against the
pass's own date cursor and silently dropped (uncounted) anything earlier -- correct for a never-before-seen
folder's own date-bounded `SINCE` search, which has only day granularity, but wrong for a genuine UID
resume: a server-side filing rule (Zoho moving a message between folders, for instance) can leave
`INTERNALDATE` at the message's ORIGINAL received time, long before that date cursor, even though its UID
in the folder it landed in is brand new. That dropped message was never counted anywhere, and -- because
the drop happened before this provider's own watermark was ever updated for it -- the watermark never
advanced past it either, so the exact same drop repeated, identically, on every future pass: this folder
wedged at `vistos=0` forever, with no error anywhere to explain why.

Now the date comparison applies ONLY on the date-bounded fallback path; a genuine UID resume never drops a
message on its date, full stop. Where the fallback DOES skip a message on date, it is counted
(`omitidos_por_fecha_proveedor`, same shape as `omitidos_por_error_proveedor` above) and the watermark still
advances past it, exactly like a forwarded message would -- nothing on this path can wedge a folder's
watermark again.

### When Graph can't list the whole mailbox (BUZON-GRAPH-502-1)

The retry and `$top`-degrade above handle a mailbox that is merely slow or momentarily unavailable. If a
Microsoft source keeps failing even at `$top=1` -- Graph genuinely cannot answer `/me/messages` as a
whole for it -- the same `carpetas` field `fuente.json` already supports for `imap` is now also read for
`proveedor == "microsoft"`: a non-empty list of folder names (well-known, like `inbox`, or Graph folder
ids). Set, this source reads each named folder on its own, in the order given, via `/me/mailFolders/
{carpeta}/messages` instead of one `/me/messages` call across the whole mailbox -- a much cheaper query
for Graph to answer, at the cost of never seeing mail outside those folders. Absent (the default, and
every Microsoft `fuente.json` before this slice) means today's behaviour exactly: `/me/messages`, every
folder in one call. `carpetas-graph <id>` lists the mailbox's own folders to choose from, and
`fijar-carpetas <id> <nombre>...` sets this field on an existing source without hand-editing
`fuente.json` (`BUZON-CARPETAS-MICROSOFT-CLI-1`) -- see `deploy/host/README.md` for the operator steps,
including the root-owned wrapper's own two verbs.

The FIRST time any command runs against a data directory still in the single-mailbox layout
(`cache.bin`/`cursor.json`/`reglas.json`/`estado.json` directly under `$BUZON_DATOS`), it migrates itself
automatically and idempotently into `fuentes/hotmail-carlos/`, preserving the exact same cursor -- no mail is
re-sent, none is skipped. See `deploy/host/README.md` for what this means operationally.

Configuration comes from the environment only: `BUZON_GRAPH_CLIENT_ID`, `BUZON_CLAVE_CIFRADO`,
`FINANZAS_BUZON_TOKEN`, `BUZON_DATOS` (default `/srv/duna/data/buzon`), `BUZON_FINANZAS_URL` (default
`http://127.0.0.1:8010`, refused if it is not loopback). These stay global: `FINANZAS_BUZON_TOKEN` is the
CONFIGURED person's own bearer token, shared by every one of THEIR sources (`token_finanzas_ref` in each
`fuente.json` names which one). With `BUZON_VARIAS_PERSONAS` on (see below), another person's own source posts
with a short-lived Finanzas assertion instead -- never this bearer token.

Four more, for Cuenta Duna sources (`BUZON-FUENTES-PULL-1`), OPTIONAL AS A GROUP -- a deployment that has not
connected any source through Cuenta Duna yet sets none of them, and this connector works exactly as before, pulling
nothing: `BUZON_CUENTA_URL` (Cuenta Duna's own base URL -- `http://` or `https://`, no loopback requirement, since
Cuenta Duna is a separate service, not this connector's own loopback peer like Finanzas), `BUZON_CUENTA_CLIENT_ID` /
`BUZON_CUENTA_CLIENT_SECRET` (this connector's own HTTP Basic credentials for Cuenta Duna's `servicio` client,
product `buzon`), `BUZON_CUENTA_SUB` (the person's own Cuenta Duna `sub`). The moment ANY one of these four is set,
all four are required -- a half-configured group is refused by name at startup, never silently treated as "not
configured".

One more, `BUZON_ALERTA_AUTH_HORAS` (`BUZON-ALERTA-AUTH-1`, default `24`) -- how many hours a source's own
unbroken run of auth failures must last before `estado`/`alertas`/the journal call it an ALERTA. Must be a
positive integer; anything else is refused by name, the variable never its value. See "A dead credential
becomes visible" above.

One more, `BUZON_ALERTA_SILENCIO_HORAS` (`BUZON-ALERTA-SILENCIO-1`, default `24`) -- how many hours a
source's own `ultimo_visto_en` marker can go without moving before `alertas` calls it a silent source.
Same validation as `BUZON_ALERTA_AUTH_HORAS` above. See "A mailbox gone quiet becomes visible" above.

One more, `BUZON_ENVIAR_ORIGEN` (`BUZON-ORIGEN-WIRE-1`) -- **turn on only after Finanzas Release 37 is live.** Off
unless set to exactly `1` or `true`. On, every entry's `meta` carries an `origen` field: the source's own identity
(`fuentes.FuenteConfig.etiqueta_registro`, `"<proveedor>:<id>"`, e.g. `imap:legal-duna` or
`google:cuenta-<uuid>`) -- never a credential, and distinct from the wire's `fuente` field, which stays `"correo"`
regardless. Off (the default), the request is byte-identical to today's. Finanzas merged the `origen` field
(`FIN-API-BUZON-ORIGEN-1`) but its `EntradaBuzonMeta` schema is `extra="forbid"`, so sending it before Release 37
deploys gets every entry refused with a `422` -- hence off by default. A manual (`agregar-fuente`) source id over
48 characters is refused at add time; any label that still exceeds the wire's own 64-character cap at send time
(only possible for a Cuenta-pulled source, never one this connector adds itself) is logged and sent without
`origen`, rather than losing the entry.

One more, `BUZON_ENVIAR_ESTADO_CUENTA` (`BUZON-ESTADO-A-CUENTA-1`) -- **turn on only after Cuenta Duna's own
receiver (`CUENTA-API-BUZON-ESTADO-RECEPTOR-1`) is live.** Off unless set to exactly `1` or `true`. On, and only
when Cuenta Duna is configured (the four `BUZON_CUENTA_*` variables above), `sincronizar` ends every pass with one
heartbeat, `POST {BUZON_CUENTA_URL}/servicio/buzon/estado/{BUZON_CUENTA_SUB}`, carrying the FULL current set of
this connector's own sources -- local and Cuenta-sourced alike, per `../dev-protocol/contracts/buzon-estado-a-
cuenta-v1.md`: each source's own id, provider, a MASKED address (`c***@hotmail.com`, never the real one), its
label, who holds the connection (`"buzon"` for a `local`-origen source, `"cuenta"` for one Cuenta Duna connected),
the finish time and vistos/reenviados of the LATEST pass that actually reached the mailbox (`BUZON-ESTADO-REAL-1`
-- never the latest attempt regardless of outcome, so a source stuck failing on auth never shows a fresh-looking
"último paso" for a pass that never read anything), and `"reingreso_requerido"` when that source needs
reconnecting: an `origen="cuenta"` source Cuenta Duna no longer returns, or ANY source (local or Cuenta-sourced)
whose own auth is failing RIGHT NOW. Unlike the operator-facing `estado`/`alertas` ALERTA, this reads with NO
`BUZON_ALERTA_AUTH_HORAS` threshold at all (`BUZON-ESTADO-REAL-1`) -- that threshold stays exactly as it was for
the operator's own console, but the person looking at Cuenta's screen is never told their mail is flowing when
it has in fact been failing to sign in since the very first failed pass. The contract's other alerta value,
`"error"`, is sent (`BUZON-CLI-PER-SOURCE-CATCHALL-1`) when that source's most recent retained pass stopped on
something `comando_sincronizar`'s own per-source boundary caught instead -- rules loading, a cursor read, a
token-cache read, building the provider -- never an auth problem (checked first, and never both at once by
construction). A source never vanishes from the
heartbeat while it is failing (`BUZON-ESTADO-REAL-2`): when the retained window (the most recent
`historial.CAPACIDAD`, 20) holds no pass that reached the mailbox, the finish time/vistos/reenviados fall back
to the latest one that DID, persisted outside that bound (`$BUZON_DATOS/fuentes/<id>/ultimo_exito.json`) --
however long the failing streak has run since. A source that has NEVER once reached the mailbox but is failing
on auth RIGHT NOW is still sent, WITH the alert: `ultimo_paso_en` names the one real instant this connector can,
the moment its current unbroken run of auth failures began, with `vistos`/`reenviados` both `0` (true, never
fabricated, since nothing has ever been read). Only a source with no success anywhere AND not currently failing
on auth either has nothing true to report at all, and stays out of that pass's heartbeat, same as one that has
never completed a single pass yet; it joins the next heartbeat the moment a pass of its own reaches the mailbox,
or starts failing on auth, again. And -- for an `origen="cuenta"` source only, `null` for a local one --
`fuente_conectada_id` (`CUENTA-BUZON-FUENTE-ID-ECO-2`): the exact Cuenta Duna `id` this mailbox was pulled
under, echoed back per `buzon-estado-a-cuenta-v1.md` so Cuenta can link this row to the `fuente_conectada` it
already knows about. Never a subject, a sender, a token, or the unmasked address. A value that fails a local
uuid check is sent as `null` instead (never itself -- Cuenta would reject the whole heartbeat with a 422 over
one bad field) and logged as one count-only line (`cuenta: fuente_conectada_id invalido omitidos=<n>`), never
the id itself. A failed or unconfigured push is never an error for the pass: logged as one count-only line
(`cuenta: cuenta estado http=...` / `error=...`) and the pass's own exit code is unaffected.

One more, `BUZON_VARIAS_PERSONAS` (`BUZON-VARIAS-PERSONAS-1`) -- **off by default; see
`runbooks/varias-personas.md` for what must be live first.** Off unless set to exactly `1` or `true`,
and refused at startup unless Cuenta Duna is already configured (the four `BUZON_CUENTA_*` variables
above). Off, every request, file, line and exit code is exactly what it is today. On, a pass also
serves every OTHER Finanzas Personal user Cuenta Duna lists (`GET /servicio/fuentes`), besides the one
configured by `BUZON_CUENTA_SUB` -- who keeps running on today's path completely, unchanged. Each
other person's own sources are pulled the same way (`GET /servicio/fuentes/{sub}`), run the same
matcher (`reglas.coincide`), and post through the same `FinanzasClient.enviar_entrada` -- but with a
FRESH, single-use Finanzas assertion (`POST /servicio/aserciones`, header `X-Duna-Asercion`, never
`Authorization`) minted right before EVERY post attempt, never cached, stored or logged. A `reenvio`
source with no `reglas.json` accepts every email its person forwarded (forwarding it there IS the
choice); any OTHER source kind with no `reglas.json` is never even read. A person with no Finanzas
user yet, or no active Finanzas access, is retried next pass -- never a unit failure. Cuenta Duna
refusing the `buzon` client itself (never one person's own access) stops this path for the rest of
the pass and does fail the unit. One count-only line per pass names how many people were listed, how
many pulls failed, how many sources ran, how many had no rules, and how many are waiting for a
Finanzas user -- see the runbook for the exact shape.

### Receiving forwarded mail instead of an OAuth connection (BUZON-REENVIO-RECEPTOR-1)

Every source above needs either this connector's own stored credential or an OAuth connection through Cuenta
Duna -- fine for Hotmail, Gmail or a company Zoho mailbox, but no bank or employer will ever grant either one.
`"reenvio"` is a fourth way in: Carlos (through Cuenta Duna's own screen) gets a private forwarding address,
`<token>@entrada.duna.solutions`, and tells a bank to forward its notifications there instead -- an ordinary
mail-client "forward" rule, nothing bank-specific. A Cloudflare Email Routing worker (`worker/`, deployed by
hand per `runbooks/reenvio-cloudflare.md` -- Cloudflare setup is Carlos's own operator work, never run by this
program) catches every message addressed there, checks the token's shape, and writes the raw message straight
to an R2 bucket at `pendientes/<token>/<timestamp>-<random>.eml`. It never replies, forwards, or bounces
anything except a generic reject for an over-10MB message -- see that directory's own `README.md`.

A `"reenvio"` source is always `origen="cuenta"` (there is nothing local to sign in to) and carries no
`access_token`/`expira_en_segundos` at all -- Cuenta Duna's own row for it has neither, per
`contracts/reenvio-entrada-v1.md`. Its own pass (`reenvio.ejecutar_pasada_reenvio`, dispatched from
`cli.py` instead of through `construir_proveedor`/`ejecutar_pasada`: there is no datetime cursor or
credential for this source kind to manage, so it is not a `Proveedor` at all) reads this R2 bucket directly
through a small hand-rolled AWS SigV4 client (`src/duna_buzon/r2.py` -- R2's S3-compatible API, no extra
dependency), lists everything under `pendientes/<token>/`, and for each object:

- A Gmail "confirm this forwarding address" email (from `forwarding-noreply@google.com`) has its confirmation
  code extracted and POSTed to Cuenta Duna's own confirmation route, then discarded either way -- it is never
  a financial entry.
- Every other message goes through the SAME matching rules (`reglas.json`) every other source already uses,
  matched on the FORWARDED message's own ORIGINAL sender (the bank's address, not Gmail's or Outlook's own
  forwarding headers) -- see `extraer_origen`'s own docstring in `reenvio.py` for the three ways that original
  sender gets found, depending on how the mail client did the forwarding.
- A match then has to clear a second gate before it ever reaches Finanzas (BUZON-REENVIO-REMITENTE-1,
  `contracts/reenvio-entrada-v1.md`'s own "who may post" rule): the message's own FORWARDING mailbox --
  never the bank inside it -- checked against Cuenta Duna (`POST /servicio/fuentes/{sub}/reenvio/remitente`).
  `extraer_remitente_reenvio`'s own docstring names the three headers checked, in order, and why. A
  `"confirmado"` answer (this is the forwarding mailbox already on file, or the first ever seen) lets the
  message through to Finanzas and `procesados/`, exactly as before this gate existed. A `"por_confirmar"`
  answer (a DIFFERENT forwarding mailbox), an unidentifiable forwarding mailbox, or Cuenta Duna itself being
  unreachable all hold the message the SAME way -- nothing posted, the object left exactly where it was in
  `pendientes/` for a later pass to retry once the person confirms the new mailbox in Cuenta Duna's own
  screen, counted in `Contadores.omitidos_por_confirmar` (shown in `estado`'s own line only when nonzero).
  A pass never discards a held message by moving it to `descartados/`: unlike a rules mismatch, "not yet
  confirmed" is not a permanent verdict.
- A match that clears both gates is posted to Finanzas and moved to `procesados/`; a rules mismatch is moved
  to `descartados/`. There is no separate cursor to advance: the object's own LOCATION in the bucket is the
  only state this source keeps, so re-running a pass that was interrupted mid-way (a crash, a transient R2,
  Cuenta Duna, or Finanzas failure) is safe -- whatever already moved stays moved, and Finanzas' own
  `id_externo` dedup catches anything re-sent.

`reenvio.TOKEN_PRUEBA_RESERVADO` is a fixed, reserved 26-character token, shaped like a real one so the
worker's own check accepts it: `ejecutar_pasada_reenvio` refuses to ever post whatever lands under it to
Finanzas, so `runbooks/reenvio-cloudflare.md`'s own manual wiring test can reuse it indefinitely with no
risk of a test message ever reaching a real financial record.

Four more environment variables, OPTIONAL AS A GROUP exactly like the four `BUZON_CUENTA_*` ones above -- unset,
this connector never builds an R2 client and no `"reenvio"` source can run: `BUZON_REENVIO_R2_ENDPOINT` (the
bucket's own S3-compatible endpoint), `BUZON_REENVIO_R2_BUCKET`, `BUZON_REENVIO_R2_ACCESS_KEY_ID`,
`BUZON_REENVIO_R2_SECRET_ACCESS_KEY` -- see `runbooks/reenvio-cloudflare.md` for where each one comes from.

A `"reenvio"` source never appears in the `BUZON_ENVIAR_ESTADO_CUENTA` heartbeat above: extending that wire's
`proveedor` field to a fourth value would be a cross-repo contract change, out of this slice's own scope, and
is named as a follow-up instead.

### What Finanzas' own parser actually reads, and one bug this slice found in it (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-C)

`MetaEntrada` (`finanzas.py`) carries exactly six fields -- `fuente`, `id_externo`, `remitente`, `asunto`,
`recibido_en`, `cuerpo_texto` -- and NONE of them is an amount, a currency, a merchant, a bank, or a
direction (in/out). This connector never parses a bank email's own financial content at all; it forwards
the subject and body text AS TEXT, and Finanzas' own parser (`duna-finanzas-api`) is what turns that text
into a movement. Censused field by field, against what a real bank email actually says:

| Field sent | Built from | Checked against | Found |
|---|---|---|---|
| `id_externo` | provider's own message id (`Message-ID`, Graph `id`, Gmail `id`, Zoho `messageId`, or the R2 object key) | n/a -- an opaque id, never a number | No mismatch |
| `remitente` | `email.utils.parseaddr` on the `From` header, every provider alike | the bank's own address | No mismatch |
| `asunto` | subject header, RFC 2047-decoded, truncated (never skipped) to the wire's 998-character cap (`limites.truncar_asunto`) | the subject line | No mismatch |
| `recibido_en` | provider-specific: IMAP's own `INTERNALDATE` offset (kept, never assumed UTC); Graph/Gmail/Zoho all parse an explicit UTC source (`receivedDateTime`'s own `Z`, or an epoch in milliseconds with `tz=UTC` passed explicitly, never the host's local clock) | a message near midnight in America/Bogota vs UTC | No mismatch -- every provider is already timezone-aware and explicit; a date near midnight shifts the CALENDAR day between Bogota and UTC, which is exactly what an aware datetime is for, and Finanzas receives the full offset, never a naive local wall-clock time |
| `cuerpo_texto` | plain text, truncated; or `texto.html_a_texto` for an HTML body | the bank's own number format (`1.234.567,89`), COP with no decimals, two movements in one email, a reversal, a promo email that reads like a movement | **Found and fixed here**: `html_a_texto` joined every HTML element's own text with NO separator at all. A bank's own table-based layout -- `<tr><td>Monto</td><td>$150.000</td></tr>` with no literal whitespace in the source between adjacent cells -- came out as `Monto$150.000Fecha01/12/2026`, gluing a label, an amount and the next field into one token no parser can read correctly. Every block-level tag (`td`, `tr`, `p`, `div`, `br`, ...) now forces a word-boundary space; an inline tag (`span`, `b`, ...) still never does, so a currency symbol split across two inline tags (`<span>$</span><span>150.000</span>`) still reads as `$150.000`, exactly as a browser would render it |

Every OTHER mismatch this census looked for -- the Colombian decimal-comma number format itself, COP
carrying no decimal places, one email reporting two separate movements, telling a reversal/refund apart
from a new charge, and a promotional email that uses the same wording a real movement would -- has no
field, no code path, and no matching rule in THIS repository that could fix it: `reglas.py` matches on
sender address and attachment type only, by design ("DATA, never code"), never on a message's own content,
and `cuerpo_texto` is sent as the bank's own words, verbatim, for Finanzas to interpret. Fixing any of those
means changing how Finanzas' own parser reads a number or classifies a message, not how this connector
builds or forwards one -- named as the follow-up below, for `duna-finanzas-api`, not built here.

### Telling a rule gap apart from ordinary mail (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-E)

A fresh census of `reglas.py` -- the matching logic itself, never the real `reglas.json` any deployment
holds, per invariant 4 -- against the failure that matters most, a real bank movement silently dropped by
a rule:

| Scenario censused | What happens today | Found |
|---|---|---|
| Sender/subject case and accents | `_normalizar` casefolds and strips combining accents before every `palabras` comparison; `_remitente_coincide` casefolds the address and its domain | No mismatch |
| A bank that changes its sender address, or widens to a new subdomain | A `remitentes` domain entry already matches any subdomain (`hetzner.com` also matches `mail.hetzner.com`); a genuinely NEW address or domain has no rule and is correctly skipped -- this is `reglas.json` needing an update, which no code change can substitute for | No mismatch -- a data problem, not a code one |
| A forwarded email whose sender is the forwarder | For the dedicated `reenvio` source kind, `extraer_origen` already reads the ORIGINAL sender out of a nested `message/rfc822` attachment or a quoted plain-text block, never the forwarding mailbox. An ordinary source (Microsoft/IMAP/Gmail) has no such extraction at all -- its `remitente` is always the `From` header Graph/IMAP/Gmail itself reports, so a bank email a THIRD PARTY auto-forwarded into one of Carlos's own mailboxes (rather than through the dedicated forwarding address) matches on the forwarder's own address, not the bank's | **Fixed here (BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1)** for the quoted-plain-text-block shape (the common "hit Forward in Gmail/Outlook" case); the nested `message/rfc822` "forward as attachment" shape stays a named follow-up -- see below |
| A new bank Carlos has not configured at all | Rule (c) already matches ANY XML/ZIP attachment unconditionally, regardless of sender -- a safe default for that shape. A PDF-only receipt from an unconfigured sender has no such default: rule (b) needs a `palabras` hit too, so it is skipped, correctly, until `reglas.json` is updated | A real gap, addressed by the fix below -- not by loosening the rule (which would also forward every unrelated PDF -- invoices, attachments, scanned forms -- a much louder failure than the one being fixed), but by making the skip itself visible |
| Can the operator see WHAT was dropped and why, in counts, never content? | Before this slice: `omitidos_por_reglas` was a single total -- indistinguishable from the overwhelming majority of ordinary, correctly-skipped mail (newsletters, personal correspondence, anything with no financial shape at all) | **Fixed here** |

**The fix.** `reglas.parece_financiero_sin_coincidir` is a new, pure, diagnostic-only predicate (never part
of the matching decision `coincide` makes): does a message `coincide` already said `False` for carry a
PDF/XML/ZIP attachment anyway -- the same extension set rule (b) already checks. An XML/ZIP attachment can
never make this `True` in practice (rule (c) would have already matched it first), so this only ever fires
on a PDF -- exactly the "new or changed bank, no matching rule yet" case the census above found. `sincronizar.
ejecutar_pasada` and `reenvio.ejecutar_pasada_reenvio` both call it the moment they count a rule-skip, into a
new `Contadores.omitidos_por_reglas_con_adjunto_financiero` -- a SUBSET of `omitidos_por_reglas`, never a
second total, so `historial.jsonl`'s own `omitidos` sum is unchanged. `registro.linea_resumen` prints it,
only when nonzero, in `estado`'s own per-source line and in `estado.json` -- the same "only shown when it
found something" rule every other optional counter here already follows. A run of passes where this number
keeps climbing is the signal to go look at `reglas.json`, with no content ever read or logged to find it.

### How an ordinary source now recovers the original sender (BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1)

Closes the first follow-up this census named, for the quoted-block shape: `sincronizar.ejecutar_pasada`'s
own per-message loop, for Graph/Gmail/IMAP, now checks a SECOND time when the message's own outer
sender/subject failed every rule. Gated by `reenvio.asunto_parece_reenviado` (a `Fwd:`/`FW:`/`RV:`/
`Reenviado:` prefix on the subject -- the one signal already in hand from `listar_mensajes` itself, no
extra fetch) so a message that is plainly not a forward costs nothing beyond today's `omitidos_por_reglas`
skip and behaves byte for byte as it always has -- the existing rule tests pin exactly that.

Only when the subject looks forwarded does `sincronizar._candidato_por_remitente_original` fetch that
ONE message's own body -- `proveedor.obtener_mensaje_completo` called with an EMPTY attachment list, so no
attachment is EVER fetched for this check -- builds a synthetic single-part message from the outer
sender/subject plus that body, and hands it to `reenvio.extraer_origen` UNCHANGED (never a second parser):
its own quoted "From: ... Subject: ..." block recovers the ORIGINAL (bank) sender/subject; its own
fallback, when no such block is found, returns the outer sender/subject again, which can never newly match
(it already failed moments ago) -- so a forward of unrelated or non-bank mail still ends up
`omitidos_por_reglas`, exactly as today. A rule that matches EITHER the outer or the original
sender/subject matches -- never "original only" -- so a rule written for the forwarding mailbox itself
(a real, if unusual, case) keeps working unchanged.

The body conversion needed its own `texto.html_a_texto_con_saltos`: the existing `html_a_texto` collapses
every line break to one space, which would erase the very "From:"/"Subject:" line structure the quoted-
block regex depends on. The new function keeps real line breaks at block-tag boundaries instead -- used
ONLY for this check; the `cuerpo_texto` actually posted to Finanzas is untouched, still `html_a_texto`'s own
single-line form. `MensajeCompleto` carries a new `es_html` field (Graph's own `body.contentType`, Gmail's
chosen leaf's own MIME type, IMAP's chosen leaf's own BODYSTRUCTURE subtype -- all already known, no new
fetch) so an already-plain-text body is used as is rather than run through an HTML parser, which would
read a bank's own `<address@banco.com>` as a bogus tag and silently drop it.

A message matched this way is counted in the new `Contadores.coincididos_por_remitente_original` -- a
SUBSET of `reenviados`, never a second total -- shown by `registro.linea_resumen`, hence `estado`/
`estado.json`, only when nonzero.

**Per-pass cost**, exactly what point 3 of this slice asked to be said plainly: Gmail pays nothing extra at
all -- its own `listar_mensajes` already fetches `format=full` for every candidate message regardless of
this slice, so the body-only re-check is a cache hit. Graph pays one extra `$select=body` GET for every
rule-skipped message whose subject looks forwarded (and, if it then matches via the original sender, a
SECOND `$select=body` GET for the real post that follows -- `GraphClient` caches nothing across calls).
IMAP pays one extra `BODY.PEEK[<n>]` FETCH the same way, and a second one on a real match, for the same
reason. None of the three ever fetches an attachment for this check.

Deliberately NOT covered here: a forward built the OTHER way reenvio's own extractor also recognises -- a
real nested `message/rfc822` MIME part ("forward as attachment", rather than a quoted plain-text block).
Recognising that shape for Graph/Gmail/IMAP without ever fetching a real attachment's own bytes needs a
provider-specific peek (Graph's own item-attachment `$expand`, Gmail's own nested-payload walk, IMAP's own
`MESSAGE/RFC822` BODYSTRUCTURE leaf) whose cost model differs enough per provider to deserve its own slice
-- **closed by `BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1`, see below.**

### The OTHER forwarded shape: "forward as attachment" (BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1)

The gap the section above named and declined: Outlook's own "Reenviar como adjunto" command (and Gmail's
equivalent) wraps the ORIGINAL bank email whole, as a nested `message/rfc822` attachment, rather than
quoting it as text. The outer message Graph/Gmail/IMAP actually see carries Carlos's own address as its
`From`, often an empty or near-empty body, and exactly one attachment that is not a PDF/XML/ZIP at all --
it IS the bank's own original email, headers, body and real attachment together.

| Reader | Does it already SEE this shape, from metadata already in hand? | Can it fetch the nested message's own raw bytes? |
|---|---|---|
| IMAP (`cliente_imap.py`) | Yes, for free: `_particionar_bodystructure` already treats a `MESSAGE`/`RFC822` BODYSTRUCTURE leaf as an ordinary attachment leaf (it only ever skipped past the type-specific ENVELOPE/BODYSTRUCTURE/LINES fields, never refused to parse them) | Yes -- `BODY.PEEK[<n>]` on that leaf's own part number already returns that part's COMPLETE content, which for a `MESSAGE/RFC822` part is, by MIME's own definition (RFC 2046 S5.2.1), the entire encapsulated RFC822 message: headers, body and its own real attachment together, in one fetch |
| Gmail (`gmail.py`) | Yes, from `format=full`'s own leaf list, once that leaf's `mimeType` is checked for `"message/rfc822"` | Yes, via the SAME generic per-leaf fetch every other attachment already uses (`body.data` already embedded, BUZON-GMAIL-ADJUNTO-SIN-ID-1, or `attachments.get`) -- those bytes are, again by MIME's own definition, the complete nested message |
| Microsoft Graph (`graph.py`) | Only once `$select` is widened to ask for `contentType` too (the base `attachment` resource's own documented MIME-type field) -- `@odata.type` alone cannot tell a message `itemAttachment` apart from an event or contact one | **Two different shapes, UNCONFIRMED against a real mailbox for the second:** a `fileAttachment` (the original saved as a raw `.eml` FILE, then attached) already has `contentBytes` -- the same raw-message case as the other two readers. An `itemAttachment` (Outlook's own "Forward as Attachment" command specifically) has NO `contentBytes` at all; Graph's documented way to read it is `$expand=microsoft.graph.itemAttachment/item`, nested once more (`$expand=attachments`) for the attached message's own attachments |

**The fix.** Each reader gets a new `AdjuntoMetadata.es_mensaje_anidado` flag, set from metadata it already
fetches whenever a message carries any attachment at all -- never an extra call just to find out. A new,
optional provider method, `obtener_adjunto_crudo(id_mensaje, metadato)`, reached through `getattr` (so
`reenvio`'s own dedicated source, and Zoho, which implements neither this method nor this census, are
untouched), returns that ONE attachment's raw bytes or `None` -- IMAP and Gmail hand back the complete
nested RFC822 message directly; Graph's `fileAttachment` case does too, and its `itemAttachment` case
builds a SYNTHETIC raw message (`graph._mensaje_item_a_rfc822`, a plain `email.message.EmailMessage`) from
the expanded structured JSON, so every reader feeds the exact same, already-proven stdlib parser --
`reenvio.extraer_origen`, the dedicated `reenvio` source's own tier-1 extractor, reused UNCHANGED -- rather
than a second parser for this shape. `sincronizar._candidato_por_mensaje_anidado` is the new caller: tried
FIRST, before the quoted-block tier above (mirroring `reenvio.py`'s own tier order), gated purely on
`es_mensaje_anidado` already being `True` somewhere in that message's own attachment list -- a message
with no such attachment never calls `obtener_adjunto_crudo` at all. A match replaces BOTH the sender/
subject AND the attachments/body used to build the Finanzas entry with the NESTED message's own --
`sincronizar.ejecutar_pasada` no longer calls `obtener_mensaje_completo` on the outer message for a match
found this way, since the real statement lives one level down, never on the outer wrapper (which
`adjuntos.sniff_tipo_contenido` would not even recognise as a file in the first place). A nested message
whose own sender is not a bank is skipped exactly like `omitidos_por_reglas` -- never posted, counted in
the new `Contadores.coincididos_por_mensaje_anidado` only on a MATCH, a subset of `reenviados`, mutually
exclusive with `coincididos_por_remitente_original` (the quoted-block tier) per message.

`obtener_adjunto_crudo` never raises on its own provider-specific failure -- a 401 still propagates
(`GraphAutenticacionError`/`GmailAutenticacionError`, a dead token stops every other call this pass would
make too), but any other failure, including Graph's own UNCONFIRMED `itemAttachment` expand returning an
unexpected shape, returns `None` instead: the caller then treats it exactly like "no such shape here,"
falling through to the quoted-block tier or the plain omit, never a whole-pass stop over one unverified
wire detail. Synthetic fixtures, built from each provider's own documented wire shape, prove every path in
this repository's own test suite (`tests/test_graph.py`, `tests/test_gmail.py`,
`tests/test_cliente_imap.py`, `tests/test_sincronizar_remitente_original_adjunto_rfc822.py`) -- never a
live mailbox, per this slice's own scope. Graph's `itemAttachment` expand path stays UNCONFIRMED against a
real mailbox; its safe-failure design above means a wrong assumption there degrades to "not recognised,"
never a stop, so the risk is bounded to missing a real match, not breaking one.

### Zoho gets the quoted-block match too (BUZON-ZOHO-REMITENTE-ORIGINAL-1)

The follow-up the section above named (and DECISIONS.md's own "Open follow-ups" #2): `ZohoMailClient`'s
own shape was "never verified against this mechanism." Checked here, against the real client (not a
stub): `ZohoMailClient` already satisfies `proveedor.Proveedor` structurally -- `obtener_mensaje_completo`
is its own `GET .../content` call -- so `sincronizar._candidato_por_remitente_original`, the SAME generic
function Graph/Gmail/IMAP already use, was already running for a Zoho source every time this connector
calls `sincronizar.ejecutar_pasada` for one, unchanged since `BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1`
landed. This was a gap in test coverage, never in code: nothing in `zoho.py` needed to change.
`tests/test_sincronizar_remitente_original.py` gained a Zoho section, built against a real `ZohoMailClient`
and `httpx.MockTransport` exactly like the Graph/Gmail/IMAP sections beside it, proving: a forward with a
quoted "From: ... Subject: ..." block matches on the bank's own address inside it (`coincididos_por_
remitente_original`); an ordinary (non-forward) message never even reaches `.../content`; a forward of a
non-bank sender still ends up `omitidos_por_reglas`, exactly like every other reader's own fallback.

The ONE tier that genuinely does not reach Zoho is the nested `message/rfc822` "forward as attachment"
shape (`BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1`, above): `sincronizar._candidato_por_mensaje_anidado`
reaches `obtener_adjunto_crudo` through `getattr`, and `ZohoMailClient` has no such method -- Zoho's own
`attachmentinfo` rows (`attachmentId`/`attachmentName`/`attachmentSize`/`isInline`) carry no content-type
field to even recognise the shape from in the first place, the same gap the section above's own table
already names for why this needed a provider-specific peek per reader. That tier declines for Zoho exactly
as it would for any provider with no such method -- `getattr(..., None)` returning `None`, never a crash,
never attempted -- and stays a named follow-up, never built here.

### Recovering from a long outage: what a first pass after a multi-day gap actually does (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F)

A fresh census, prompted by `hotmail-carlos` sitting auth-stopped for days: does a first pass after a long
stop read every message from the gap, or silently skip some (a stuck cursor, an IMAP `UIDVALIDITY` change,
Gmail's `historyId` expiring after about 7 days, a Microsoft Graph delta token expiring)?

| Reader | Resume mechanism | Found |
|---|---|---|
| IMAP (`cliente_imap.py`) | Per-folder `(UIDVALIDITY, UID)` watermark; a UID past it is new BY DEFINITION, whatever its own date says (`BUZON-IMAP-FECHA-DROP-Y-SILENCIO-1`). A changed `UIDVALIDITY` is detected and falls back to the date-bounded `SINCE` search for that folder alone, never silently trusting a watermark the server itself invalidated | No mismatch -- a UID resume has no expiry, however long the gap |
| Gmail (`gmail.py`) | A plain datetime cursor plus a one-day-earlier `after:` search, filtered exactly in Python -- `historyId` is read ONLY by `medir_marca_buzon`'s own dedicated silence-detection call, never by `listar_mensajes` itself | No mismatch -- `historyId`'s own ~7-day retention cannot affect what mail this provider actually fetches, only the separate "did anything change at all" signal `alertas --json`'s `silencio_info` reads, whose own failure already degrades to "could not measure" (BUZON-SILENCIO-INFO-GMAIL-GRAPH-1), never a guess |
| Microsoft Graph (`graph.py`) | A plain datetime cursor plus `$filter=receivedDateTime ge <cursor>`, paginated to exhaustion via `@odata.nextLink` -- this provider has no delta-token concept anywhere in its own sync path (`listar_mensajes`); a delta token would need an entirely different endpoint (`/me/mailFolders/.../messages/delta`) this client never calls | No mismatch -- there is no delta token here to expire |

Every provider's own per-row/per-message isolation (`BUZON-IMAP-MENSAJE-AISLADO-1`/`BUZON-GMAIL-MENSAJE-
AISLADO-1`) already means one unparseable row never hides the rest of a large backlog, and a MATCHED
message's attachments are always fetched regardless of how old the message is -- nothing here is bounded
by the message's own age. **The real gap this census found is not in what gets fetched, but in what
survives an interruption of THAT fetch.**

**The fix.** Before this slice, `cli.py` wrote `cursor.json`/`cursor_proveedor.json` exactly ONCE, after
`sincronizar.ejecutar_pasada`'s own per-message generator was fully exhausted or stopped on a HANDLED
condition (auth, a permanent or transient Finanzas rejection). A large backlog recovered in this ONE
unbounded pass (there is no batching -- see "Open follow-ups" below for the separate, deploy-side
`TimeoutStartSec` risk this does not fix) that is then interrupted by anything that ends the process
WITHOUT `ejecutar_pasada` ever returning -- an unanticipated exception from a provider's own listing
generator, a crash, `kill -9`, systemd killing a `oneshot` unit past its own start timeout -- threw away
every byte of progress that pass had made, however many messages it had already safely forwarded, because
nothing was ever persisted until the very end. The next run started the identical scan over again from the
SAME pre-outage cursor; a fault that recurs partway through on every attempt (an intermittent network blip,
Finanzas briefly flapping) could keep the connector re-scanning the same prefix forever without ever
reaching the newer mail behind it.

`ejecutar_pasada` now takes an optional `punto_de_control` callback, called every time a message is fully
finished with (forwarded, duplicated, rejected, or skipped by rule/limit -- never one left mid-flight),
with the exact same two cursor values this function would return if it stopped right there -- including
the SAME safety cap an unparsed provider row already forces on the final return (`cursor_inicial` for as
long as `omitidos_por_error_proveedor` stays nonzero), so a checkpoint can never advance past a message
whose own date this pass never learned. `cli.py` wires this to persist both files immediately. A pass that
runs to completion, or stops on a condition already handled today, ends by writing the exact value this
module always computed -- byte for byte unchanged from before this slice. The only new effect is on an
interruption NOTHING here caught before: the cursor on disk now reflects progress up to the LAST checkpoint
rather than staying frozen at the start of the whole pass, so a recovery that keeps getting interrupted
makes bounded, monotonic progress across attempts instead of restarting from the same point forever.

### Attachments: what gets fetched, what gets dropped, and one silent drop fixed (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G)

A fresh census, by reader, against the failure that matters most for an attachment: a real bank
statement or receipt silently never reaching Finanzas, or an attachment kept on disk longer or more
openly than it needs to be.

| Area censused | Found |
|---|---|
| Which attachment types are fetched/forwarded, per reader | Graph/Gmail/IMAP all fetch every non-inline `fileAttachment`-shaped part regardless of its own content-type -- what actually gets KEPT is decided once, downstream, by `adjuntos.sniff_tipo_contenido` (PDF/JPEG/PNG/WEBP/XML/ZIP by magic bytes), never by this connector guessing from a filename or a declared MIME type. Graph also skips an `itemAttachment`/`referenceAttachment` (no `contentBytes` to fetch at all) -- counted, never raised. |
| Size limits, and what happens above them | `adjuntos.py`: 10 MiB per file (`LIMITE_TAMANO_ARCHIVO_BYTES`), the whole multipart REQUEST capped at 12,582,912 bytes (`LIMITE_CUERPO_BYTES`, Finanzas' own ceiling), 10 attachments per entry (`LIMITE_ADJUNTOS_POR_ENTRADA`). Every cap is checked against the body `empacar` actually MEASURES (`httpx.Request.read()`), never estimated. Over any cap: counted (`adjuntos_descartados`), never raised -- the body and every attachment that DOES fit are still sent, and packing keeps trying the rest of the candidates rather than giving up at the first one that doesn't fit. No mismatch. |
| An encrypted (password-protected) PDF | Its own file STILL starts with the plain `%PDF-` signature `sniff_tipo_contenido` checks -- encryption in the PDF format applies to the document's own internal streams, never its header -- so this connector forwards it exactly like any other PDF. Whether Finanzas' own parser can read TEXT out of an encrypted PDF is a separate, cross-repo question this connector has no way to answer or fix (named below). |
| Inline image vs a real attachment | **Found and fixed here, for Graph/Gmail/IMAP; fixed for Zoho too by `BUZON-ZOHO-ADJUNTO-EN-LINEA-FINANCIERO-1`.** All four drop EVERY `Content-Disposition: inline`/`isInline` attachment unconditionally, regardless of what it actually is -- correct for a signature or logo image referenced by `cid:` from the HTML body, but a sender that marks a real PDF/XML/ZIP statement that way too (some banks' own export tooling does) had it dropped SILENTLY, never even counted, even though that exact filename is what made `reglas.coincide` match the message in the first place -- `sincronizar.py`'s own `nombres_adjuntos` already reads every attachment's name, inline or not, through `listar_adjuntos_metadata`, so the message's TEXT still posts to Finanzas with no error at all, missing the one attachment that was the whole reason it matched. |
| A filename with accents or slashes | Graph/Gmail carry the sender's own `name`/`filename` field verbatim, already Unicode-decoded by each API. IMAP's own BODYSTRUCTURE `FILENAME` parameter is read LITERALLY, with no RFC 2231 (`filename*=UTF-8''...`) continuation decoding -- a sender that encodes an accented name that way (rather than inside the plain `FILENAME` value, which most IMAP servers already decode before reporting it) falls back to the Content-Type `NAME` parameter or, failing that, to the literal string `"adjunto"`. The attachment's own BYTES are never lost either way -- only its real name can be, a cosmetic gap, never a silent drop (named below, not built here: lower value than the inline-drop fix above). A slash in a name is passed through unchanged; this connector never builds a filesystem path from it anywhere -- it is held in memory and handed straight to `httpx`'s multipart encoder, never written to disk (see below). Whether Finanzas' own storage layer sanitises a slash before using it in a path is a separate, cross-repo question (named below). |
| A duplicate attachment across two emails | Each email is its own Finanzas entry; the existing `id_externo` dedup (BUZON-DEDUPE-CUENTA-Y-LOCAL-1) is per MESSAGE, never per attachment, so identical bytes attached to two DIFFERENT emails are sent as two different entries' own attachments -- correct, since they are two different financial events. No mismatch in this connector's own scope. |
| Storage permissions and retention of anything written to disk | No provider here (Graph/Gmail/IMAP/Zoho) ever writes an attachment's own bytes to disk at all: every one is held in memory for the one pass that fetches it, then handed straight to `httpx` for the POST, never persisted. The ONLY attachment-shaped bytes this connector ever keeps on disk are the dedicated `reenvio` source's own raw `.eml` objects in R2 (`pendientes/`/`procesados/`/`descartados/`) -- already covered by invariant 5 (the data directory and every file in it, 0700/0600) and BUZON-REENVIO-RECEPTOR-1's own retention story. No mismatch found. |

**The fix.** `reglas.nombre_parece_adjunto_financiero` is a new, pure, public function (the SAME
PDF/XML/ZIP extension set rule (b) already checks, `_EXTENSIONES_REGLA_B` -- one source of truth, never
a second one risking drift): whether an attachment's own NAME looks like the shape a real bank or
employer receipt almost always has, by extension alone, before any content is read -- exactly like
`coincide` itself. `graph.py`/`gmail.py`/`cliente_imap.py`'s own `obtener_mensaje_completo` now call it
the moment they would otherwise skip an inline attachment: skipped only when it does NOT look financial
(the ordinary signature-image case, unchanged byte for byte), fetched and forwarded like any other
attachment when it DOES. Counted separately, never folded into `adjuntos_descartados` (this attachment
is INCLUDED, not dropped): `MensajeCompleto.adjuntos_en_linea_incluidos` -> `Contadores.
adjuntos_en_linea_incluidos` -> `registro.linea_resumen`'s own `adjuntos_en_linea_incluidos=<n>`, shown
only when nonzero, the same "only shown when it found something" rule every other optional counter here
already follows. Nothing personal -- a count only, never a filename.

`zoho.py`'s own `obtener_mensaje_completo` had the identical gap (`if metadato.es_en_linea or not
metadato.id: continue`, no name-based rescue at all) -- left open by the slice above because Zoho was
outside its own fresh lens and `touches:` test scope. `BUZON-ZOHO-ADJUNTO-EN-LINEA-FINANCIERO-1` closes
it: the SAME `reglas.nombre_parece_adjunto_financiero` check, the SAME `MensajeCompleto.adjuntos_en_
linea_incluidos` counter (already read generically by `sincronizar.ejecutar_pasada` for every provider,
so nothing outside `zoho.py` itself needed to change), no new behaviour invented for this provider.

### The operator's own view: `status`, `registros`, the alerts (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-H)

A fresh census of what Carlos and the desk actually see -- `duna-deploy-buzon status` (`comando_estado`),
`registros` (the systemd journal, read-only) and `alertas` (`comando_alertas`, read by Main's own hub
check) -- against what an operator needs at a glance: per source, the last good read, the unread backlog,
what was forwarded and skipped TODAY, why a source stopped and the one command that fixes it, and whether
a warning repeats forever or ages out.

| Area censused | Found |
|---|---|
| Per source, the last good read | Already true and durable: `historial.cargar_ultimo_exito`/`alerta.cargar_auth_fallando_desde` (BUZON-ESTADO-REAL-1/-2) keep answering "when did this source last actually sync" for the Cuenta heartbeat even once every retained pass has failed. The console path (`estado`'s own per-source loop) never needed a separate fix: its ALERTA line already names the instant the CURRENT failure streak began, which is the same fact stated the other way round. No mismatch. |
| Unread backlog | `carpetas`/`carpetas-graph` (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`) already answer this precisely -- but only on demand, as a SEPARATE command an operator has to think to run; `status` itself never surfaces it. Left as a named follow-up below (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1` already covers Graph/Gmail's own remaining gap in that same command), not rebuilt here -- folding a second EXAMINE/SEARCH round trip into every `status` call would slow down the one command run most often, for a number that changes far more slowly than a 10-minute pass. |
| What was forwarded and skipped TODAY | **Found and fixed here.** The timer runs every 10 minutes (`deploy/systemd/duna-buzon.timer`) -- 144 passes a day against `historial.jsonl`'s own `CAPACIDAD` of 20 (`historial.py`), so by the time an operator looks, the detailed per-pass table has already rolled the start of the day off the end: there was no way to answer "what did this source do today" without manually summing a window that does not even reach back a full day. `total_diario.json` (below) fixes this. |
| Why a source stopped, and the one command that fixes it | Already solid: an auth failure names `_remedio_credencial`'s own exact host command (`_comando_entrar_host`, BUZON-REMEDIO-COMANDO-HOST-1); a permanent Finanzas rejection names its own HTTP status (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A`); a silent mailbox names its own remedy (`BUZON-ALERTA-SILENCIO-1`). No mismatch. |
| Whether a warning repeats forever or ages out | Every ALERTA line is recomputed LIVE on each `estado`/`alertas` call from the CURRENT condition (`_estado_alerta`/`_entrada_rechazo_permanente`/`_entrada_silencio`), never from a fact logged once and replayed -- it clears the instant the condition genuinely resolves (auth succeeds again, the rejection is fixed, mail arrives), and a permanent rejection correctly keeps showing "forever" because the underlying problem (a blocked message queued behind a cursor that cannot advance) really does persist until something changes. No stale-forever alert defect found. |

**The fix.** `historial.acumular_total_diario`/`cargar_total_diario` (`historial.py`) keep one running total
per source -- `vistos`/`reenviados`/`duplicados`/`omitidos` (the same four `historial.jsonl` already
carries per pass) plus `pasadas` -- in a new `total_diario.json`, keyed by its own calendar date (originally
UTC's own date; corrected to `cli.ZONA_NEGOCIO` -- America/Bogota -- by
BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AP, below, since Carlos reads `estado` on Bogota time and UTC's date
already reads as tomorrow from 19:00 Bogota onward). Every pass, through the single choke point every
source's own pass already goes through (`cli._agregar_historial`),
folds its own counts in: a new day never inherits the one before it (the date simply does not match, so the
next pass starts fresh), and a pass that saw nothing or failed outright still truthfully adds
`vistos=0 reenviados=0 duplicados=0 omitidos=0`, exactly like every other counter here. `estado` prints it
right under the latest pass's own line, as `hoy(<fecha>) vistos=<n> reenviados=<n> duplicados=<n>
omitidos=<n> pasadas=<n>` -- but ONLY when the stored `fecha` matches `estado`'s own clock: a source stuck
for days keeps a stale date on disk (correctly, by design -- see `historial.py`'s own module docstring),
and printing that labelled "hoy" would claim activity that never happened, so this line stays silent for
that source and lets the ALERTA/silence line above it explain why there is nothing to add up today. Counts
only, never a sender, a subject or an address.

### What Finanzas receives: the wire censused end to end, and one silent drop fixed (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N)

A fresh census of the whole wire to Finanzas (`finanzas.py`, `limites.py`), against the failure that
matters most: an email marked forwarded that Finanzas never actually stored, or stored with less than
this connector believes it sent.

| Area censused | Found |
|---|---|
| Fields posted per entry | The `meta` form part (`MetaEntrada.como_json`) carries exactly `fuente` (always `"correo"`), `id_externo`, `remitente`, `asunto`, `recibido_en`, `cuerpo_texto`, and `origen` only when `Config.enviar_origen` is set -- these six-or-seven keys, verbatim from `finanzas.py`'s own module docstring, which was itself read from `../finanzas/duna-finanzas-api`'s `EntradaBuzonMeta` (`extra="forbid"`: an eighth key gets a `422`, never silently dropped). No mismatch: this connector never builds or sends a field Finanzas does not declare. |
| `id_externo` stability | The real RFC822 `Message-ID` header for Graph/Gmail/IMAP, falling back to a SHA-256 content hash (`identidad.identidad_de_contenido`) only when a provider's own row sets `es_identidad_de_contenido` (`BUZON-DEDUPE-SIN-MESSAGE-ID-1`) -- stable across passes and across the `cuenta`/local overlap (`BUZON-DEDUPE-CUENTA-Y-LOCAL-1`). Zoho's own `messages/view` never returns a real `Message-ID` for ANY message, so it now sets that same flag unconditionally too, behind a one-time migration boundary that keeps a message already forwarded under its OLD identity from being re-sent (`BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1`, closed, see below). |
| A retry after Finanzas answers 5xx or times out | `enviar_entrada` converts a transport failure, 408, 429 or any 5xx into `estado="retry"` (`finanzas.py:139-141`); `sincronizar.ejecutar_pasada`/`reenvio.ejecutar_pasada_reenvio` stop the WHOLE pass on it with the cursor left exactly where it was before this message (`debe_persistir_cursor` is `False`) -- the next 10-minute timer run re-reads and re-posts the SAME message. **An email is marked `reenviados`/`duplicados` -- the one state this connector persists as "done" -- ONLY on a definitive `200`/`201` answer from Finanzas**, never on a guess; no path sets that counter, advances the cursor, or (for `reenvio`) moves the object to `procesados/` on a transient response. The failure named by this slice's own spec (forwarded-but-never-stored) does not exist in this code today. |
| A 4xx from Finanzas (validation) | `413`/`422` -> `estado="rejected"`, counted (`omitidos_por_413_422`), cursor advances past it permanently -- Finanzas itself refused this exact entry, re-sending it every pass would only repeat the same rejection. Any OTHER 4xx (`400`/`403`/`404`/`405`) -> `estado="rechazo_permanente"`: the pass STOPS, cursor UNMOVED, so the same message is retried, and rejected again, on every future pass -- deliberately never silently skipped, because a 400 is almost always a connector bug worth Carlos noticing (the `BUZON-GRAPH-ADJUNTOS-1` story, `README.md` above) rather than a bad message worth discarding. Both are already surfaced to the operator -- `estado`'s own `ALERTA rechazo permanente` line and `alertas --json`'s `"tipo": "rechazo_permanente"` (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-A`). No mismatch. |
| The size of what is posted | `adjuntos.empacar` MEASURES the real encoded multipart body before sending (`httpx.Request.read()`), never estimates it, against Finanzas' own 12,582,912-byte ceiling, 10 MiB per file and 10 attachments per entry -- already covered above ("Attachments: what gets fetched..."). No new finding. |
| **What happens to an attachment Finanzas refuses** | **Found and fixed here.** Finanzas' own `200`/`201` response body carries `adjuntos_omitidos`: how many of the attachments THIS entry's multipart POST included were themselves dropped on Finanzas' own side, even for an entry it otherwise stored. `finanzas.enviar_entrada` already parsed this into `ResultadoEnvio.adjuntos_omitidos` -- but nothing downstream ever read it. An email could be marked `reenviados`, cursor advanced, everything this connector's own records call success, while the one attachment that made it a receipt was silently gone on Finanzas' own side, with nothing anywhere -- not a log line, not `estado`, not `alertas --json` -- ever saying so. |

**The fix.** `Contadores` gains `adjuntos_omitidos_por_finanzas` (`sincronizar.py`): accumulated from
`resultado.adjuntos_omitidos` on both the `"forwarded"` and `"duplicated"` branches, in
`sincronizar.ejecutar_pasada` and `reenvio.ejecutar_pasada_reenvio` alike (the dedicated `reenvio` source
posts through the same `FinanzasClient`, so it can report the identical thing). `registro.linea_resumen`
prints it as `adjuntos_omitidos_por_finanzas=<n>`, only when nonzero -- the same "only shown when it found
something" rule every other optional counter here already follows, so a pass where every posted
attachment survived has a byte-identical line to before this slice. A SUM across this pass's own entries,
never a filename, an entry id or which attachment -- the same content-free discipline every counter here
already keeps.

**Named, not built here (ranked):**

1. **The reason Finanzas dropped it.** The wire's own `adjuntos_omitidos` is an integer with no reason
   attached (`docs/buzon.md`/`EntradaBuzonMeta`'s own response shape, read from the client code, never
   guessed) -- this connector cannot tell "Finanzas' own dedup already had this exact file" apart from "a
   type or size rule Finanzas enforces independently of this connector's own" from that count alone.
   Telling them apart needs Finanzas to say more on the wire -- a cross-repo change, outside this
   repository's own `touches:`, and a question for whoever owns `duna-finanzas-api`'s own response shape.
2. **`adjuntos_descartados` conflates four different reasons.** `adjuntos.empacar` drops an attachment
   for being over 10 MiB, for not sniffing as a known type, for being the 11th in one entry, or for
   pushing the whole body over the 12,582,912-byte ceiling -- all four fold into the ONE count
   `adjuntos_descartados` already carries (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G`'s own module, unchanged
   by this slice). An operator who sees that count rise has no way to tell which of the four happened
   without reading a real attachment's own bytes by hand -- a reporting-shape question (whether this is
   worth four new counters, or a different field entirely) rather than a mechanical reuse of this slice's
   own fix, so left as a RULING for whoever next touches `adjuntos.py`. **Closed by `BUZON-ADJUNTO-
   DESCARTADO-RAZON-1` (2026-12-04): the ruling landed on four new counters, see this file's own section
   below.**

### Provider rate limits and quotas: Gmail/Zoho now retry in-pass, like Graph already did (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J)

A fresh census, re-confirming `BUZON-ZOHO-GMAIL-429-RETRY-1` (named by `BUZON-SIGUIENTE-SEGUIMIENTO-
2026-12-04-B`, re-weighed and set aside, unchanged, by four slices in a row): does a pass that hits a
provider's rate limit or quota (Gmail's `userRateLimitExceeded` 429 or a 403 quota error, Graph's own 429
with `Retry-After`, IMAP throttling or a dropped connection) back off and keep the cursor, or fail the
whole pass and make the operator wait for the next timer run?

| Provider | Before this slice | After this slice |
|---|---|---|
| Graph (`graph.py`) | Already retries a transport failure or 429/500/502/503/504 in-pass, up to twice, honouring the response's own `Retry-After` (`BUZON-GRAPH-TIMEOUT-1`/`BUZON-GRAPH-502-1`). | Unchanged -- this slice's own fix widens the SAME shape to the other two HTTP-based providers rather than touching Graph's own already-tested code. |
| Gmail (`gmail.py`) | `_get` had NO retry at all: any non-200/401 status, a 429 throttle included, raised `GmailErrorTransitorio` on the FIRST attempt, ending the whole pass for that source. | **Fixed.** `_get` now retries exactly like `GraphClient._get`, importing the same `_CODIGOS_REINTENTABLES`/`_ESPERAS_BASE_SEGUNDOS`/`_REINTENTOS_MAXIMOS`/`_espera_retry_after` from `graph.py` -- one shared definition of "what Graph itself documents, or is observed in production, as transient," never a second one risking drift. |
| Zoho (`zoho.py`) | Same gap, same shape: `_get` had no retry, and a 429 at the HTTP level raised `ZohoErrorTransitorio` immediately. | **Fixed**, the same way, at the HTTP level in `_get` -- before Zoho's own JSON envelope (`status.code`) is ever parsed, since a 429 never carries that envelope anyway. |
| IMAP (`cliente_imap.py`) | A connection-level failure (`OSError`/`imaplib.IMAP4.abort`) or a transient `NO` response stops the pass on the first failure, with no in-pass retry. | **Fixed by `BUZON-IMAP-REINTENTO-TRANSITORIO-1` (2026-12-04), see this file's own section below** -- IMAP's own transient class (a reset, EOF, timeout, BYE, or `NO`/`BAD [UNAVAILABLE]`/`[INUSE]`), the same backoff budget, imported, never a second copy. |

**Why this is not "retry hot" in the dangerous sense.** `cli.py` makes no immediate re-attempt of a whole
source either way -- a pass that exhausts its own in-pass retry budget still stops exactly as before this
slice: cursor unchanged (deferred, never lost), stop reason recorded, the next scheduled 10-minute timer
run tries again. The fix only changes whether a SINGLE transient throttle inside one pass is ridden out
rather than ending that entire pass's progress; it never changes what happens once a provider is
genuinely, persistently down.

**The fix.** `GmailClient`/`ZohoMailClient` each gained a `dormir` constructor parameter (default
`time.sleep`, exactly like `GraphClient`'s own) and a `reintentos_usados` counter, and their own `_get`
now runs the identical retry loop `GraphClient._get` already had: a transport failure or a response whose
status is in `_CODIGOS_REINTENTABLES` (429/500/502/503/504) is retried at most twice, honouring the
response's own `Retry-After` when present (capped at 30s) and falling back to the same 1s/4s backoff
otherwise. `cli.py`'s own `estado.json` wiring needed NO change at all: `reintentos_usados` was already
read through `getattr(proveedor, "reintentos_usados", 0)`, the same generic fallback every other
provider-specific counter here already uses, so Gmail/Zoho sources now report real retry counts the
instant they have any, with zero new wiring.

### The host runtime, fresh: every write this connector makes now survives a kill mid-write (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-K)

Carlos, through the desk, asked again for every queue to keep moving, with a FRESH lens this time: the
HOST RUNTIME itself -- the systemd timer firing every 10 minutes, and what a kill mid-pass
(`TimeoutStartSec`, the OOM killer, a crash, a power loss) actually does to the state this connector keeps
on disk.

| Surface censused | Found |
|---|---|
| Two passes overlapping | `duna-buzon.service` is `Type=oneshot`, started only by its own timer -- systemd does not start a second instance of a unit still active, so the TIMER itself cannot produce two concurrent passes of the same source (already named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B`'s own census). That guarantee is about the unit, never about this program: an operator running `python -m duna_buzon sincronizar` directly on the host, bypassing `systemctl`, while the timer-triggered instance is still active, is a second process systemd knows nothing about. **No lock existed anywhere in this codebase for that case -- found and fixed by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA`, see that section below.** |
| A pass longer than `TimeoutStartSec` | Built by `BUZON-PASE-LARGO-RECUPERACION-1`, see that section below. |
| A full disk / an unwritable state directory -- does it fail loudly, or corrupt a state file? | `cursor.json`/`cursor_proveedor.json`/`historial.jsonl`/`ultimo_exito.json`/`total_diario.json`/`fuente.json` already write via a temp file plus `os.replace`, so a write that cannot complete leaves the PREVIOUS file in place. But `cache.bin`/`credencial.bin` (`auth.py`/`credencial_imap.py`), `alerta.json`/`visto.json`/`primera_pasada.json`/`carpetas_actual.json`/`carpetas_base.json` (`alerta.py`), and `estado.json` (`cli.py`) -- every one of them written through `cripto.escribir_archivo_sensible` -- were the one remaining truncate-in-place writer: `O_TRUNC`, write, done. A kill mid-write there left the file truncated. **Found and fixed below.** |
| Clock skew | `_ahora()` (`cli.py`) is the one clock every pass reads, for `total_diario.json`'s own `ZONA_NEGOCIO` (America/Bogota) calendar date and the auth/silence alert thresholds -- a skewed host clock could misfile a day's totals or misjudge a threshold, but nothing on this host corrects a clock from software; outside what a code change here can fix. |
| Log volume and rotation | The systemd journal owns rotation; this connector's own one-line-per-pass summary (invariant 2) is already as small as a useful log line can be. No code-level lever here. |
| The unit's hardening (`ProtectSystem`, `NoNewPrivileges`, `ReadWritePaths`) | `duna-buzon.service` already runs as `User=duna` (never root) but sets none of these -- a real defense-in-depth gap, smaller and less urgent than the write-corruption gap above. Named as a follow-up below, not built here. **Built by `BUZON-SYSTEMD-ENDURECIMIENTO-1`, see that section below.** |

**The one real, buildable defect this census found, and the one this slice fixes.** `primera_pasada.json`
is read with a RAW `json.loads`, no `try`/`except` anywhere, at the very FIRST line of every single pass
this connector runs for every source (`alerta.cargar_primera_pasada_en`, called from
`alerta.marcar_primera_pasada`, called from `cli._ejecutar_una_fuente` before anything else -- including
before the token/credential is even read). A kill mid-write to it, during ANY earlier pass, leaves that one
file truncated; the very next pass for that source then raises a `json.JSONDecodeError` on its own first
line, caught only by `comando_sincronizar`'s own generic per-source catchall
(`BUZON-CLI-PER-SOURCE-CATCHALL-1`) -- which reports it as `error inesperado=...` and moves on to the next
source, but never repairs the corrupt file. That one source then fails, identically, on EVERY future pass
-- reading nothing, forwarding nothing -- forever, until an operator manually finds and deletes the file.
`alerta.json`/`visto.json`/`carpetas_actual.json`/`carpetas_base.json` share the identical unwrapped-`json.
loads` shape. `cache.bin`/`credencial.bin` corrupting the same way is caught more gracefully
(`cripto.ClaveInvalidaError`, already an explicit `except` in `_ejecutar_una_fuente`) but still forces an
unnecessary `entrar`/app-password-regeneration cycle for an account whose actual credential was fine all
along. `estado.json` is read back as plain text, never parsed, so its own corruption is merely cosmetic
(one garbled `status` line) and self-heals the next successful pass -- the real risk was always the five
`alerta.py` markers plus the two credential stores.

**The fix.** `cripto.escribir_archivo_sensible` -- the one write path every file above still shared -- now
writes via a temp file in the SAME directory (mode 0600 from `tempfile.mkstemp`'s own default) followed by
`os.replace`, the exact pattern `cursor.py`/`historial.py`/`fuentes.py` already use for every other state
file. Every caller gets this for free, with no change to its own code: the JSON/bytes written, the file's
final mode (0600), and the directory it lands in are all unchanged -- the only difference is that a write
which does not complete now leaves the PREVIOUS valid file in place instead of a truncated one.

### The unit itself, sandboxed to its own data directory (BUZON-SYSTEMD-ENDURECIMIENTO-1)

Named as a follow-up by the census above: `duna-buzon.service` already ran as `User=duna`, never root,
but set none of the directives that would stop that process writing anywhere `duna` can write, not only
its own state. Every write and every mutable read this connector's own code makes was already confined
to `$BUZON_DATOS` (`/srv/duna/data/buzon` by default) -- censused by file:line in this slice's own ledger
entry (`DECISIONS.md`) -- so the unit is now told the same thing explicitly: `NoNewPrivileges=yes`,
`PrivateTmp=yes` (safe because every temp file this codebase writes is already created beside its own
final file, under `ReadWritePaths=`, never the system temp directory), `ProtectSystem=strict` with
`ReadWritePaths=/srv/duna/data/buzon` -- exactly that one directory, never the code directory or the env
directory -- `ProtectHome=yes` (the app and its venv live under `/srv/duna/repos`, never `/home`),
`ProtectKernelTunables=`/`ProtectKernelModules=`/`ProtectControlGroups=yes`, `RestrictSUIDSGID=yes`,
`LockPersonality=yes`, `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`, and `UMask=0077` (consistent
with the existing 0700/0600 permission discipline, `BUZON-PERMISOS-EXISTENTES-1`). `tests/
test_systemd_endurecimiento.py` parses the unit as text (the same way `tests/
test_host_deploy_entry_script.py` already checks the wrapper, never a real systemd) and asserts every one
of those directives is set, that `ReadWritePaths=` matches the wrapper's own `$DATOS_DIR` exactly, and
that it covers every path this codebase's own writers use and nothing wider.

The wrapper's own `estado`/`alertas`/`carpetas`/`fijar-carpetas`/`rebobinar-cursor` calls run through
`systemd-run` as a SEPARATE transient unit, not through `duna-buzon.service` itself -- they carried their
own `--property=EnvironmentFile=`/`--property=WorkingDirectory=` but never inherited this unit's own
sandbox directives, so they ran LESS sandboxed than the scheduled pass. **Closed by
`BUZON-SYSTEMD-RUN-ENDURECIMIENTO-1`, see that section below.** See `runbooks/systemd-endurecimiento.md`
for the desk's own after-deploy checks (`systemd-analyze security`, and now `estado`/`alertas`) and what
to do if a pass or an operator command starts failing with a permission error.

### The operator commands, sandboxed to match the unit (BUZON-SYSTEMD-RUN-ENDURECIMIENTO-1)

Named as a follow-up by `BUZON-SYSTEMD-ENDURECIMIENTO-1`'s own section above: the scheduled pass was
sandboxed, but the wrapper's own six `systemd-run` call sites (`estado`'s own health check, `alertas`,
`carpetas`/`carpetas-graph`, `fijar-carpetas`, `rebobinar-cursor`) started their own transient units with
only `--property=EnvironmentFile=`/`--property=WorkingDirectory=`, so they ran with NONE of
`duna-buzon.service`'s own sandbox. One shared array in the wrapper, `PROPIEDADES_SANDBOX_COMUNES`,
defines `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=strict`, `ProtectHome=yes`,
`ProtectKernelTunables=`/`ProtectKernelModules=`/`ProtectControlGroups=yes`, `RestrictSUIDSGID=yes` and
`LockPersonality=yes` -- exactly the unit's own values for those same directives, never a second,
independently-maintained copy -- and every one of the six call sites now passes it, plus the one
directive that legitimately differs per call: `ReadOnlyPaths=$DATOS_DIR` for the four read-only commands
(`estado`, `alertas`, `carpetas`/`carpetas-graph`), `ReadWritePaths=$DATOS_DIR` for the two that write
(`fijar-carpetas`, `rebobinar-cursor`). `_desc_estado_health`'s own `--dry-run` descriptor, and
`fijar-carpetas --dry-run`'s own preview line, describe the same sandbox the real calls now carry, so
neither preview goes stale. `tests/test_wrapper_systemd_run_endurecimiento.py` parses the wrapper and the
unit as text and asserts the shared array's values equal the unit's own values for those directives (so
the two can never drift apart), that every one of the six call sites uses the shared array, and that
each grants exactly `ReadOnlyPaths=$DATOS_DIR` or `ReadWritePaths=$DATOS_DIR` and nothing else. Reversible
with the wrapper's own `rollback-script` (it restores the entry script, where this hardening lives, from
its `.prev` copy); see `runbooks/systemd-endurecimiento.md` for the desk's own after-deploy check.

### A long recovery pass: `TimeoutStartSec` and operator progress (BUZON-PASE-LARGO-RECUPERACION-1)

Two follow-ups named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N`, both about the SAME situation --
a long recovery pass after the mailbox was stopped or fell behind -- closed together.

**`BUZON-TIMER-TIMEOUTSTARTSEC-1`.** `deploy/systemd/duna-buzon.service` set no `TimeoutStartSec=` at
all, so a `oneshot` pass recovering a genuine backlog inherited systemd's own short, unrelated,
system-wide start timeout. Now `TimeoutStartSec=14400` (4 hours, 24x the timer's own 10-minute
`OnCalendar=*:0/10`), chosen against the one thing that actually bounds a single message's own worst
case: every network call this connector makes already carries an explicit, bounded timeout
(`temporizadores.TIMEOUT_HTTPX`, a 60-second read ceiling) and `GraphClient`'s own retry ladder caps at
2 retries with a 30-second-capped backoff (`graph.py`'s `_REINTENTOS_MAXIMOS`/`_ESPERA_MAXIMA_SEGUNDOS`)
-- so one message either succeeds, is skipped and counted, or the whole pass stops on a reported
transient error, all within a few minutes, never unbounded. 14400s leaves roughly three orders of
magnitude of margin over that per-message worst case even across a multi-thousand-message backlog,
while staying a bounded number, not `infinity`: a pass that is genuinely wedged (a bug, not backlog
size) for longer than 4 hours is still killed and reported failed by systemd, the same safety net
`BUZON-SYSTEMD-ENDURECIMIENTO-1`'s own hardening already relies on. Never risks two passes overlapping:
a `Type=oneshot` unit's own timer-triggered start while it is still active is already a no-op, not a
second instance (this README's own "Two passes overlapping" census, `BUZON-SIGUIENTE-SEGUIMIENTO-
2026-12-04-B`) -- re-confirmed unchanged by this slice, and kept that way by never adding a `Restart=`
directive. `tests/test_systemd_endurecimiento.py` gains `test_timeout_start_sec_permite_una_pasada_de_
recuperacion` (asserts the value is at least an hour) and `test_no_restart_sigue_ausente_junto_al_
nuevo_timeout` (the two must never be paired).

**`BUZON-SINCRONIZAR-PROGRESO-OPERADOR-1`.** A long recovery pass printed nothing at all until it
finished or stopped (`cli.py` only ever printed its ONE summary line after `ejecutar_pasada` returned),
so an operator reading `registros` while one was still running had no way to tell "working through a
big backlog" from "hung". `sincronizar.ejecutar_pasada` gains an optional `progreso` callback (`None`
by every caller before this slice and every test that does not pass it -- today's behaviour exactly),
called from the SAME per-message checkpoint point `punto_de_control` already uses (`_avanzar`, sweep
F/`fa41fbf`), whichever of two thresholds the pass crosses FIRST since the last call: every
`PROGRESO_CADA_N_MENSAJES` (200) messages, or every `PROGRESO_CADA_M_SEGUNDOS` (60) seconds -- both
well inside the timer's own 10-minute interval. `cli.py`'s `_ejecutar_una_fuente` wires it to one print,
`fuente=<id> progreso vistos=<n> reenviados=<n> duplicados=<n>` -- counts and the source label only,
same discipline invariant 2 already holds everywhere else in this connector; never a sender, subject,
body or address. An ordinary short pass (most of them) never prints one at all -- byte-identical
stdout to before this slice. Scoped to `ejecutar_pasada` only (Graph/Gmail/IMAP/Zoho, the ordinary
sources), matching the checkpoint mechanism it piggybacks on -- the `reenvio` source has no datetime
cursor or per-message checkpoint of its own either (see `reenvio.py`'s own module docstring), so it is
untouched here, left as `BUZON-REENVIO-PROGRESO-OPERADOR-1` below if Carlos wants the same visibility
there. `tests/test_sincronizar.py` gains 4 tests proving: no call on a short pass, a call at the
message-count threshold with real `(vistos, reenviados, duplicados)`, a call at the time threshold
(an injectable `reloj`, defaulting to `time.monotonic`, so a test never really sleeps 60 seconds), and
that a marker planted in every message's own sender and subject never reaches anything the callback
prints. `tests/test_cli.py` gains one test proving `_ejecutar_una_fuente` actually wires `progreso`
into `ejecutar_pasada` and prints exactly the counts-only line above.

### Zoho gets the content-hash fallback too, without re-sending anything already forwarded (BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1)

The RULING named just above (`BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1`, by `BUZON-SIGUIENTE-SEGUIMIENTO-
2026-12-04-I`): Carlos's own delegation (`ORCH-CARLOS-DELEGATES-TIER-1-1`) decided it -- build Zoho's own
dedupe parity with `BUZON-DEDUPE-SIN-MESSAGE-ID-1`'s content hash.

**Checked first, before building anything**: whether Zoho's REST API offers a headers/original-message
endpoint that DOES carry a real RFC822 `Message-ID`, which this slice would have preferred over a content
hash. No network access in this slice to look further than what this repository had already confirmed
(`BUZON-ZOHO-DOCS-CONFIRMADOS-1`, against Zoho's own official docs: `get-all-users-accounts`,
`get-emails-list`, `get-email-content`, `get-attach-info`) -- nothing in those four pages, nor anywhere
else in this repository's own Zoho research trail, names such an endpoint. `zoho.py`'s own module
docstring already states `messages/view` carries no RFC822 `Message-Id` header at all, for ANY message
(unlike IMAP/Gmail/Graph, where it is missing only on a rare message). Absent a confirmed alternative,
this reuses `identidad.identidad_de_contenido` unchanged -- `_mensaje_resumen_desde_fila` now sets
`MensajeResumen.es_identidad_de_contenido = True` UNCONDITIONALLY (every other provider sets it only for
the rare header-less row). `tests/test_zoho.py::test_listar_mensajes_simple` pins it.

**The re-send risk, and the fix.** Flipping that flag alone would switch EVERY Zoho message's `id_externo`
from Zoho's own internal `messageId` to the content hash -- including a message this source had ALREADY
forwarded under the old `messageId`-based one before this slice existed. The ordinary 10-minute overlap
window (`cursor.SOLAPE`) re-scans recent messages on every pass, so the very first pass after this change
deploys would compute a brand-new `id_externo` for whatever fell in that window -- a real duplicate at
Finanzas, not an idempotent re-send. `sincronizar.ejecutar_pasada` gains an optional `corte_identidad_
contenido` parameter (`None` for every caller before this slice and every provider but Zoho -- today's
behaviour exactly): a message received BEFORE this FIXED boundary keeps its provider's OLD identity even
when `es_identidad_de_contenido` is set. The boundary is deliberately NOT the ordinary, moving `cursor_
inicial` compared fresh on every pass -- that would flip the SAME message from "new" (content hash, the
pass that first sees it) to "old" (its own `messageId`, the very next pass's ordinary overlap re-scan of
that same message), manufacturing a duplicate out of the overlap mechanism itself. Instead, `cursor.py`
gains `cargar_corte_identidad_zoho`/`guardar_corte_identidad_zoho` (`corte_identidad_zoho.json`, same
0600/atomic-write protection as `cursor.json`): `cli.py`'s `_ejecutar_una_fuente` fixes it to that Zoho
source's own `cursor_inicial` the FIRST pass this code ever runs for it (`cargar_corte_identidad_zoho`
returns `None` exactly then), and only ever reads it back, unchanged, on every pass after. A message from
before that one fixed moment keeps the old identity forever; everything from it on -- which this source
could never have forwarded under the old formula in the first place -- safely gets the new content hash,
and now folds onto the SAME `id_externo` any other reader of the same mailbox (another provider, or a
forward) already derives for it.

This is one more piece of per-source state beyond `cache.bin`/`cursor.json` -- the literal text of
invariant 5 ("the token cache and the cursor are the only state on disk") was already not exhaustive
before this slice (`historial.jsonl`, `total_diario.json`, `ultimo_exito.json`, `estado.json`,
`fuente.json`, `reglas.json`, `cursor_proveedor.json` all predate it). What that invariant actually
enforces, and what `corte_identidad_zoho.json` follows exactly, is the PROTECTION every one of those
already gets -- mode 0700 directory, mode 0600 file, atomic writes, counts/timestamps only.

**Tests.** `tests/test_cursor.py` gains 5 (round-trip, missing-file, a second write overwriting, mode
0600, no leftover temp file -- mirroring `cursor.json`'s own existing tests exactly).
`tests/test_dedupe_cuenta_y_local.py` gains 3, extending its own "two readers, one identity" pattern to
Zoho: the same physical message read once through Zoho and once through Graph's header-less path folds to
ONE `id_externo`; a message simulated as already sent under the old `messageId`-based `id_externo`
(`FinanzasClient.enviar_entrada` called directly, standing in for the pre-slice send this repository no
longer has code to reproduce) is NOT sent again when the new code's first pass re-scans it inside the
overlap window, with the boundary fixed just after it; and a message received AT OR AFTER the boundary
safely gets the new content hash instead. `tests/test_cli.py` gains 2, proving `_ejecutar_una_fuente`
itself: the first-ever pass for a Zoho source fixes the boundary to that pass's own `cursor_inicial` and
persists it, and a later pass reads the already-fixed boundary back unchanged, however far `cursor.json`
has since moved past it.

Deliberately NOT touched: Graph/Gmail/IMAP's own `es_identidad_de_contenido` decision (still exactly "set
only when THIS row's own header is missing," per `BUZON-DEDUPE-SIN-MESSAGE-ID-1`) and their own call to
`ejecutar_pasada` (still passing no `corte_identidad_contenido` at all, so the new parameter is a pure
no-op for them) -- this is dedupe parity for the one reader named, never a wider identity change.

### Open follow-ups, ranked

5. `BUZON-STATUS-BACKLOG-AUTOMATICO-1` (named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-H`, unchanged):
   `status` (`comando_estado`) never folds the unread-backlog count `carpetas`/`carpetas-graph` already
   know how to compute into its own output; an operator has to think to run a second, separate command to
   see it. A cadence/opt-in design question, not a plain reuse.
6. `BUZON-IMAP-REINTENTO-TRANSITORIO-1` (named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J`). **Closed
   2026-12-04, see this file's own section below:** IMAP now has the same in-pass retry Gmail/Zoho already
   had, for its own transient class (a reset, EOF, timeout, BYE, or `NO`/`BAD [UNAVAILABLE]`/`[INUSE]`).
7. `FIN-API-BUZON-PARSER-CENSO-FORMATO-1` (named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-C`, unchanged):
   cross-repo, outside this repository's own `touches:`.
8. `BUZON-CARPETAS-CONTEO-NO-LEIDAS-GRAPH-7-DIAS-1` (named by `BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`).
   **Closed 2026-12-04, see "Telling apart no mail from mail piling up somewhere we never look" above:**
   `carpetas-graph <id>`'s Junk Email row now also prints the actual `ultimos_7_dias` ARRIVAL count (one
   extra, paginated `$filter=receivedDateTime ge ...` GET, the exact shape the sync path already proves),
   never just `total_junk`'s own running total. The Gmail-and-Zoho `carpetas` gap (also named by
   `BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`) stays open, untouched by this slice: neither provider has a
   `carpetas`-style operator diagnostic at all yet, read or unread.
9. `BUZON-ADJUNTO-TAMANO-PREFILTRO-1` (named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B`, unchanged):
   untouched by this slice. **Closed 2026-12-04, see this file's own section below.**
10. `BUZON-ALERTA-CONSOLE-LINE-1` / the cuenta-ui half / `CUENTA-BUZON-FUENTE-MATCH-KEY-INV-1` /
    `BUZON-REENVIO-WORKER-TEST-VERIFY-1`/`-TEST-RUN-1` / `BUZON-REENVIO-REMITENTE-VERIFICAR-1` (all named by
    earlier entries, unchanged): cross-repo, untested-toolchain or needs-a-live-forward gaps this slice's
    own diff does not touch.
11. `BUZON-ZOHO-REMITENTE-ORIGINAL-1` -- **Closed:** was a test-coverage gap, not a code one -- see "Zoho
    gets the quoted-block match too" above. The nested `message/rfc822` tier still does not reach Zoho
    (`ZohoMailClient` has no `obtener_adjunto_crudo`), same as `BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1`
    above, and stays a named follow-up.
13. `BUZON-IMAP-FILENAME-RFC2231-1` (named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G`, unchanged):
    `cliente_imap.py`'s own BODYSTRUCTURE parsing has no RFC 2231 filename-continuation decoding -- a
    cosmetic, name-only gap.
14. `FIN-API-BUZON-ADJUNTO-NOMBRE-SANEAMIENTO-CENSO-1` (named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G`,
    unchanged): cross-repo, whether Finanzas' own storage layer sanitises an attachment name before using
    it in a path it writes -- outside this repository's own `touches:`.
16. **New, named here**: `BUZON-GRAPH-ITEMATTACHMENT-EXPAND-CONFIRMAR-1` -- `graph.obtener_adjunto_crudo`'s
    `itemAttachment` path (`$expand=microsoft.graph.itemAttachment/item($expand=attachments)`) is built from
    Graph's own documented pattern, UNCONFIRMED against a real mailbox (this slice had no live Microsoft
    account to verify against, same constraint `BUZON-REENVIO-REMITENTE-1`'s own `Return-Path` guess
    named). The safe-failure design bounds the risk to "this one forward-as-attachment shape is not
    recognised," never a stop, so this is a follow-up to VERIFY, not a known defect.
17. `BUZON-GMAIL-RFC822-SIN-FILENAME-1` -- `gmail.listar_adjuntos_metadata` filters out any leaf with no
    `filename` at all (`if hoja.nombre`, unchanged by this slice); a `message/rfc822` leaf Gmail's API
    happens to return with no filename would never even be OFFERED to `_candidato_por_mensaje_anidado`'s
    own gate. Not built here: this slice found no evidence Gmail ever omits a filename for an attached
    `.eml` specifically (unlike a tiny embedded inline image, which commonly has none), so narrowing the
    existing filter would be guessed, not measured.
18. **New, named here**: `FIN-API-BUZON-ADJUNTO-OMITIDO-RAZON-1` -- Finanzas' own `adjuntos_omitidos` is an
    integer with no reason attached; this connector cannot tell its own dedup apart from a type/size rule
    Finanzas enforces independently from that count alone. Cross-repo, outside this repository's own
    `touches:` -- a question for whoever owns `duna-finanzas-api`'s own response shape.
19. `BUZON-ADJUNTO-DESCARTADO-RAZON-1` -- `adjuntos.empacar`'s own `adjuntos_descartados` folded four
    different drop reasons (over 10 MiB, unrecognised type, 11th-plus attachment, over the whole-body
    ceiling) into one count; an operator could not tell which happened without reading the attachment's
    own bytes by hand. **Closed 2026-12-04, see this file's own section below.**
20. `BUZON-REENVIO-PROGRESO-OPERADOR-1` -- `BUZON-PASE-LARGO-RECUPERACION-1`'s own progress line was
    wired only into `sincronizar.ejecutar_pasada` (Graph/Gmail/IMAP/Zoho); the `reenvio` source had no
    progress line of its own, so a long `reenvio` backlog printed nothing until it finished. **Closed
    2026-12-04, see this file's own section below.**
21. `BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1` -- a live, mid-pass checkpoint could silently skip an older
    message forever on an interrupted Zoho/Gmail pass, with no counter anywhere ever naming it. **Closed
    2026-12-04, see this file's own section below.**
22. **New, named here**: `gmail.py`'s own listing order was never confirmed either way (ascending,
    descending, or unspecified) -- this slice treats it conservatively (the same checkpoint cap as
    Zoho's confirmed-unsafe order) rather than guessing. Confirming it with a live account could let
    Gmail regain `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F`'s own incremental-checkpoint benefit, or
    simply confirm the conservative cap is the right permanent answer.
23. `BUZON-IMAP-CARPETAS-SIN-COINCIDENCIA-AL-ENTRAR-1` (named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-W`).
    **Closed 2026-12-04, see "A typo'd `--carpeta` now fails `entrar`, not the silence alert a day later"
    above:** `entrar` now refuses a configured `carpetas` that matches nothing on the server, at connect
    time, instead of the 24-hour silence alert being the first and only signal.
24. **New, named here**: `BUZON-CUENTA-CONNECT-FAILURE-CENSO-1` -- whether Cuenta Duna's own OAuth round
    trip (Gmail, Microsoft, and the `reenvio` address it provisions) catches a declined consent or an
    already-connected mailbox at ITS OWN connect time is cross-repo, outside this repository's own
    `touches:`: this repository never sees that flow at all, only the sources it later lists as connected.
25. `BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1` -- a `reenvio` fuente that `_pull_fuentes_cuenta` marks
    inactive left whatever was already sitting under that token's own `pendientes/<token>/` in R2
    untouched FOREVER, since nothing ever ran `ejecutar_pasada_reenvio` for an inactive fuente again.
    **Closed 2026-12-05, see `DECISIONS.md`'s own `BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1` entry:** the
    ruling given in that dispatch -- keep it 30 days after revocation (a named constant, so a mistaken
    revocation can still be undone), then delete it on the next ordinary pass -- is now built:
    `alerta.marcar_revocada`/`cargar_revocada_desde`/`limpiar_revocada` track each source's own revocation
    instant, and `cli._limpiar_reenvio_revocados` runs the 30-day sweep every pass.
26. **New, named here**: `BUZON-SINCRONIZAR-SIN-ACTIVAS-BLOQUEA-LIMPIEZA-1` -- `_comando_sincronizar_
    pasada`'s own "no active sources configured" early return ran BEFORE the cleanup sweep item 25 above
    just built, so an install whose ONLY ever-configured source was a now-revoked `reenvio` one would
    never reach the 30-day cleanup at all and its R2 backlog would stay forever -- the exact outcome item
    25 was built to end. **Closed 2026-12-05, see `DECISIONS.md`'s own
    `BUZON-SINCRONIZAR-SIN-ACTIVAS-BLOQUEA-LIMPIEZA-1` entry:** the cleanup now runs on every pass,
    including one with no active source, before that same "no active sources" line is printed.

### Attachment drops get a reason, and oversized files stop being fetched at all (BUZON-ADJUNTO-DESCARTADO-RAZON-1 / BUZON-ADJUNTO-TAMANO-PREFILTRO-1, 2026-12-04)

Both follow-ups named by `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-N`: (a) `adjuntos.empacar`'s own
`adjuntos_descartados` folded four different drop reasons into one number, so an operator reading the
pass summary could not tell an oversized invoice PDF from a skipped image; (b) no provider checked
`AdjuntoMetadata.tamano` before downloading an attachment's full bytes, so a file already known (from its
own metadata) to be over `adjuntos.LIMITE_TAMANO_ARCHIVO_BYTES` was still fully fetched before `empacar`
discarded it.

**What changed.** `adjuntos.ResultadoEmpaque` gains `descartados_por_tamano`/`_por_tipo`/`_por_cantidad`/
`_por_cuerpo`, one per reason `empacar` already distinguished internally; `descartados` is now a
`@property` summing the four, so every existing reader (`sincronizar.py`, `reenvio.py`, every test that
checked `.descartados`) stays correct unchanged. `Contadores` (`sincronizar.py`) gains the same four
fields as a breakdown of its own `adjuntos_descartados` (never a second total), fed from `empaque.
descartados_por_*` in both `sincronizar.ejecutar_pasada` and `reenvio.ejecutar_pasada_reenvio`.
`registro.linea_resumen` prints each only when nonzero, the same "only shown when it found something"
rule every other optional counter here already follows -- a pass where nothing was dropped for a given
reason has a byte-identical line to before this slice.

For the prefilter: `graph.py`/`gmail.py`/`zoho.py`/`cliente_imap.py`'s own `obtener_mensaje_completo` now
check `metadato.tamano > adjuntos.LIMITE_TAMANO_ARCHIVO_BYTES` (the ONE limit constant, imported from
`adjuntos.py`, never a second copy) before the per-attachment fetch (Graph's/Zoho's own per-attachment
GET, Gmail's `attachments.get` call, IMAP's `BODY.PEEK[<n>]`) -- skipped and counted under a new
`MensajeCompleto.adjuntos_descartados_por_tamano` field instead, which `sincronizar.py` folds into both
`Contadores.adjuntos_descartados` (the existing total) and `Contadores.adjuntos_descartados_por_tamano`
(the new breakdown), alongside whatever `empacar` itself still catches on a provider's attachments that
report no size. A `tamano` of `0` (no size reported, or genuinely empty) can never exceed the cap, so a
provider with no size on an attachment keeps fetching it first and letting `empacar` judge the real
bytes -- unchanged from before this slice. The wire to Finanzas does not change: the same attachments
that would have reached it before this slice still do.

Never a filename or a sender in any of the above -- every new field is a count only, the same discipline
every counter here already keeps (invariant 2).

### The `reenvio` source gets the same operator progress line every other source already has (BUZON-REENVIO-PROGRESO-OPERADOR-1, 2026-12-04)

`BUZON-PASE-LARGO-RECUPERACION-1` gave `sincronizar.ejecutar_pasada` (Graph/Gmail/IMAP/Zoho) a progress
line an operator watching `registros` sees every `PROGRESO_CADA_N_MENSAJES` (200) messages or
`PROGRESO_CADA_M_SEGUNDOS` (60) seconds, whichever comes first, during a long recovery pass. The
`reenvio` source (`reenvio.ejecutar_pasada_reenvio`, objects pulled from R2's own `pendientes/<token>/`)
had no such line at all -- a slow pass through its own 200-object-per-pass ceiling
(`LIMITE_OBJETOS_POR_PASADA`) printed nothing until it finished.

**What changed.** `ejecutar_pasada_reenvio` gains the identical `progreso`/`reloj` pair
`sincronizar.ejecutar_pasada` already has, importing the SAME two threshold constants rather than
copying them, so the two sources can never drift out of step. The callback fires once per object this
pass has ALREADY finished with -- forwarded, duplicated, rejected, held pending confirmation, skipped by
rule, or discarded as unparseable -- never on an object left mid-flight, and never on one of the five
stop conditions that end the pass early (those print the final summary line next anyway). `cli.py`
wires it into `_ejecutar_una_fuente_reenvio` with the exact same message shape
`_ejecutar_una_fuente`'s own `_progreso` already prints for every other source: the source label and
three counts (`vistos`/`reenviados`/`duplicados`), never an object key or anything from its content
(invariant 2). `None` (every caller before this slice) means today's behaviour exactly: no progress
line, ever.

### IMAP gets its own in-pass retry, the follow-up BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J left open (BUZON-IMAP-REINTENTO-TRANSITORIO-1, 2026-12-04)

Sweep J gave Gmail and Zoho an in-pass retry on a 429/5xx, same shape as Graph already had, but left IMAP
open: it has no HTTP status code or `Retry-After` header to retry against, so widening that SAME shape to
it needed its own answer to "what counts as transient, and what backoff makes sense with no server-
supplied wait hint." This slice answers it: IMAP's own transient class is a connection reset or EOF, a
socket timeout, an unsolicited BYE (imaplib surfaces all three as a raw `OSError` or its own `abort`), or
a `NO`/`BAD` carrying RFC 5530's `[UNAVAILABLE]`/`[INUSE]` -- and the backoff is the SAME one Graph/Gmail/
Zoho already share (`graph._ESPERAS_BASE_SEGUNDOS`/`_REINTENTOS_MAXIMOS`, imported, never a second copy),
since there is no server-supplied wait hint to prefer over it.

**What changed.** `ClienteImap._invocar_con_reintento` wraps every command this provider sends (`LIST`,
`EXAMINE`, `UID SEARCH`, `UID FETCH`) with the retry: a connection-level failure or a transient `NO`/`BAD`
is retried at most twice, and on each retry the connection is rebuilt from scratch (a best-effort
`logout` first, the same defensive shape `cerrar` already uses) and whichever folder was selected before
the failing call is re-`EXAMINE`d before the SAME command is retried -- a fresh connection starts with
nothing selected. `self.reintentos_usados` counts them the same way `GraphClient`/`GmailClient`/
`ZohoMailClient` already do, read by `cli.py` through the same `getattr(..., 0)` fallback, so no wiring
change was needed there at all.

Exhausting the budget changes nothing about which failures stop the whole pass: a connection-level one
still raises `ClienteImapConexionError` and stops the whole source (`BUZON-IMAP-CONEXION-ROTA-1`,
unchanged), and a persistently-transient `NO`/`BAD` still isolates to one folder or message
(`BUZON-IMAP-MENSAJE-AISLADO-1`, unchanged) -- only a SINGLE blip now rides out rather than ending the
pass or wedging a folder for the next 10-minute timer run. Authentication is never retried: `LOGIN` is
outside `_invocar_con_reintento` entirely. The per-folder UID watermark (`BUZON-IMAP-FECHA-DROP-
VISIBLE-1`) only ever advances AFTER a message's FETCH actually succeeds, so a FETCH that fails and is
retried, or succeeds on the first try, is yielded (and its cursor advanced) exactly once -- a retry this
slice recovers from never re-sends anything already forwarded this pass.

Never a second retry helper: `_ESPERAS_BASE_SEGUNDOS`/`_REINTENTOS_MAXIMOS` are imported straight from
`graph.py`, the same ones Gmail/Zoho already reuse.

### A live, mid-pass checkpoint can silently skip an older message forever on Zoho/Gmail (BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1, 2026-12-04)

Named by this dispatch's own "fresh lens": for each source kind, does a kill or a handled stop mid-pass
ever make a restart forward a message twice, or never? Every source relies on `sincronizar.
ejecutar_pasada`'s per-message checkpoint (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F`), which assumed
`listar_mensajes` always yields in non-decreasing `recibido_en` order -- true for `graph.py` (`$orderby=
receivedDateTime asc`, explicit) and irrelevant for `cliente_imap.py` (its own per-folder UID watermark
resumes correctly regardless of date order), but Zoho's own `listar_mensajes` requests `sortorder=false`
-- DOCUMENTED, CONFIRMED newest-first (`BUZON-ZOHO-SORT-ORDER-CONFIRM-1`) -- and `gmail.py`'s own order
was never confirmed either way.

**The defect, proven end to end against a real `ZohoMailClient`** (`test_zoho_checkpoint_no_pierde_un_
mensaje_mas_viejo_tras_un_fallo_transitorio_a_mitad_de_pasada`, `tests/test_sincronizar.py`): a pass sees
a newer message first (Zoho's own confirmed order), forwards it, and the live checkpoint advances to ITS
date. An older message, 30 minutes behind, then hits a transient Finanzas failure -- the pass stops, but
the checkpoint already written to disk sits 30 minutes past the older message, well outside the
10-minute `SOLAPE`. The next pass's own overlap window starts AFTER it: the older message is skipped
forever, with no counter anywhere ever naming it -- unlike `omitidos_por_error_proveedor`'s own gap,
which at least increments a count. No actual DUPLICATE was found for any of Graph/Zoho/IMAP/Gmail: every
source checkpoints strictly AFTER Finanzas confirms a message (`_avanzar` is only ever called once a
message's fate for this pass is already decided), and a message re-sent across the ordinary overlap
window is absorbed by Finanzas' own idempotency on `id_externo`, never posted twice.

**What changed.** `Proveedor.orden_fecha_ascendente_confirmado` (`getattr` default `True`, so every
provider and every test fake that does not set it keeps today's behaviour byte for byte) lets
`sincronizar.ejecutar_pasada`'s own `_avanzar` cap the LIVE checkpoint at `cursor_inicial` for the WHOLE
pass, the same way an `omitidos_por_error_proveedor` gap already does -- `zoho.py` and `gmail.py` set it
`False`; `graph.py` and `cliente_imap.py` leave it unset. This costs Zoho/Gmail only the INCREMENTAL part
of `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-F`'s own benefit (an interrupted pass re-scans its whole
backlog next time, exactly as every provider already did before that slice existed) -- it never changes
what a pass that finishes NORMALLY persists, since by then every message in range was already seen.

**Open follow-up, named here**: `gmail.py`'s own listing order was never confirmed either way (no network
access in this slice to check it against a real account or Google's own docs) -- treated conservatively
(the same cap as Zoho's confirmed-unsafe order) rather than guessed safe. Confirming it one way or the
other, with a live account, could let Gmail regain the full incremental-checkpoint benefit if it turns
out to be ascending -- or would simply confirm today's conservative cap is the correct permanent answer.

### A hostile email's own MIME nesting could permanently wedge a whole IMAP mailbox (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-T, 2026-12-04)

Named by this dispatch's own "fresh lens": one crafted, hostile email per source kind -- a zip bomb, a
50 MB body, malformed MIME boundaries, a header with CRLF injection, a path-separator attachment name,
HTML with scripts and tracking pixels. Of the six, five were already safe by construction or by a
library this connector already depends on (see `DECISIONS.md`'s own entry for the full census: no
decompression ever happens here, `httpx`'s own multipart encoder already percent-escapes a hostile
filename's quotes and control characters, no attachment name is ever turned into a local path, no HTML
is ever rendered or its resources fetched). The sixth -- malformed MIME nesting -- found a real one.

`cliente_imap.py`'s own hand-written BODYSTRUCTURE parser (`_parsear_valor`/`_parsear_lista`,
`_particionar_bodystructure`) recurses once per level of parenthesized/multipart nesting, with no depth
cap. A message whose MIME structure nests `multipart/mixed` a few hundred levels deep -- nothing a real
mail client would send, but nothing IMAP's own grammar forbids a server from reporting -- raised
`RecursionError` straight out of that parser, and `RecursionError` was not one of the content-level
errors `listar_mensajes`'s own per-message isolation (`BUZON-IMAP-MENSAJE-AISLADO-1`) already caught.
It escaped uncaught past every generic `except Exception:` this codebase otherwise relies on (those all
sit AFTER a message is already known-good), stopping this IMAP source's whole pass -- and because the
UID watermark can only advance past a message that finished, one hostile email would wedge EVERY message
behind it, in that folder and every folder after it, identically on every future pass, forever, with no
counter anywhere ever naming why.

**Fixed here**: `RecursionError` joins `_ERRORES_DE_CONTENIDO_AISLABLES`, so this one hostile message is
now skipped and counted (`omitidos_por_error_proveedor`) exactly like any other unparseable message or
folder, and the rest of the mailbox keeps flowing. Proven end to end against the real `ClienteImap`
(`test_bodystructure_con_anidamiento_extremo_se_omite_y_no_bloquea_el_resto`, `tests/
test_cliente_imap.py`): a folder with three messages, the middle one hostile, now yields the third
(newer, ordinary) message with the hostile one counted, never blocking it -- confirmed failing with the
exact uncaught `RecursionError` before this slice's own one-line fix.

**Open follow-up, named here**: a 50 MB body is never capped before this connector fetches and decodes
it -- reasoned to be a bandwidth/memory cost rather than a crash (`html.parser` is linear-time, never
recursive), but never actually measured end to end against this connector's own code. Worth a real
measurement, not a guess, before being called safe outright.

### A manually-forwarded email could be posted to Finanzas twice (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Y, 2026-12-04)

Named by this dispatch's own fresh lens on `reenvio` end to end: unknown/revoked token, a forward from
someone other than the owner, the same email forwarded twice, an R2 object that never finishes
uploading, and cleanup of processed objects. Four of the five were already correct or not applicable,
confirmed by reading the code rather than guessed:

- **Unknown/revoked token** -- `cli.py`'s own `_pull_fuentes_cuenta` already marks a `reenvio` fuente
  Cuenta Duna no longer returns as inactive, and `comando_sincronizar` only ever iterates `fuentes_
  activas`, so a revoked token simply stops being read, the next pull after it is revoked.
- **A forward from someone other than the owner** -- already gated by `BUZON-REENVIO-REMITENTE-1`
  (`cuenta.consultar_remitente_reenvio`, scoped by `sub`): an unconfirmed forwarding mailbox is held in
  `pendientes/`, never posted.
- **An R2 object that never finishes uploading** -- not applicable: `worker/src/index.ts` writes each
  message with exactly one `env.ENTRADA.put(...)` call, R2's own atomic single-object write, never a
  multi-step or streamed upload this connector could observe half-finished.
- **Cleanup of processed objects** -- already handled by the two R2 lifecycle rules
  `runbooks/reenvio-cloudflare.md` has Carlos add (`procesados/`, `descartados/`, 30 days each),
  confirmed still in place. The one real gap this left (an abandoned, revoked token's own leftover
  `pendientes/` backlog) is a product ruling, not a bug -- named above as `BUZON-REENVIO-TOKEN-
  REVOCADO-LIMPIEZA-1`.

**The real defect: the same email forwarded twice.** `reenvio.extraer_origen`'s "tier 2" path (no
`message/rfc822` attachment, no preserved original headers -- a manual "Forward" with the original
quoted as plain text, Gmail's "---------- Forwarded message ---------" shape) used the OUTER wrapper
message's own `Message-ID` as `OrigenExtraido.id_externo` whenever that wrapper carried one -- which
every real send through a real mail server does, a FRESH value assigned to that one send, never the
original bank email's own identity. Forwarding the exact same original a second time ("not sure the
first one worked", forwarding to a second address) produces a second wrapper `Message-ID`, so Finanzas'
own idempotency on `id_externo` -- the only thing this module relies on to absorb a repeat, already
leaned on for the R2-move-crash case its own docstring describes -- never caught it: both sends posted
as `"forwarded"`, a real duplicate financial entry, never `"duplicated"`.

**What changed.** `_PATRON_BLOQUE_REENVIADO`'s own quoted-block match is now also searched
(`_PATRON_FECHA_BLOQUE`) for the ORIGINAL's own `Date:` (Gmail)/`Sent:` (Outlook) line sitting inside
that same block, so `extraer_origen` uses the original's real send time for this tier instead of the
wrapper's. The wrapper's own `Message-ID` is explicitly cleared for this tier before `id_externo` is
ever chosen -- it is never the original's identity. When no real `Message-ID` is available,
`extraer_origen` now falls back to `identidad.identidad_de_contenido` (the SAME content hash
`BUZON-DEDUPE-SIN-MESSAGE-ID-1` already proved for the ordinary sources), built from the original's own
remitente/date/subject/attachments -- which a second forward of the identical original reproduces
byte-for-byte -- rather than to the R2 object's own per-upload key (`clave_objeto`), which is exactly as
unstable across repeat forwards as the wrapper's `Message-ID` was. This only activates when a real date
is actually in hand (the original's own header, nested or preserved, or this tier's own quoted line);
the one case with no date signal anywhere keeps today's `clave_objeto` fallback, unchanged.

No wire or schema change: `MetaEntrada.id_externo` (`finanzas.py`) is untouched -- only WHICH string
`reenvio.py` computes for this one tier changes, the same category `BUZON-DEDUPE-SIN-MESSAGE-ID-1` was.

Proven with five new tests in `tests/test_reenvio.py`: the original's own quoted date wins over the
wrapper's; the wrapper's own `Message-ID` is never used; two separate sends (different wrapper
`Message-ID`, different wrapper `Date`) of the same quoted original now resolve to the same
`id_externo`; two REAL, distinct bank emails (a different original date) never collide onto the same
one; and an end-to-end pass against a Finanzas simulator that genuinely enforces idempotency on
`id_externo` (the same pattern `tests/test_sincronizar.py`'s own `finanzas_real_simulada` already uses)
now reports the second send `duplicated` instead of posting the charge twice.

### A throttled Microsoft token refresh could tell Carlos to reconnect an account that was never broken (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-Z, 2026-12-04)

Named by this dispatch's own fresh lens: token lifecycle, across Graph (device-code and Cuenta-managed),
Gmail and Zoho OAuth -- a token expiring mid-pass, a refresh token rotated by the provider, a refresh
failing transiently versus a grant actually being revoked, two passes refreshing at once, and the cache
file written while another pass reads it.

Four of the five, confirmed against the code:

- **Two passes refreshing at once** -- not possible for the SAME source: the systemd `duna-buzon.timer`
  drives a `Type=oneshot` unit with no `Restart=`, and a timer-triggered start while that unit is still
  active is a no-op, not a second instance (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B`'s own comment in
  `deploy/systemd/duna-buzon.timer`, re-confirmed unchanged by this slice).
- **The cache file written while another pass reads it** -- already safe: `cripto.escribir_archivo_
  sensible` writes to a temp file in the same directory, mode 0600 from `tempfile.mkstemp` itself, then
  `os.replace`s it over `credencial.bin` -- a reader (`entrar`, run by hand, overlapping a scheduled
  pass) always sees either the old or the new complete content, never a half-written file.
- **Gmail and Zoho never cache a token at all** -- `cuenta.py`'s own docstring and `gmail.py`/`zoho.py`'s
  own module docstrings confirm: Cuenta Duna owns BOTH providers' refresh tokens entirely, pulling a
  fresh, short-lived access token for `buzon` once per pass and never handing this connector a refresh
  token to persist. Their own token lifecycle -- rotation, revocation, refresh failure -- lives entirely
  in `duna-cuenta-api`, outside this repository's own `touches:`; a 401 mid-pass from either already
  stops cleanly and the next pass pulls a fresh token, unchanged by this slice.
- **An access token expiring mid-pass** -- bounded the same way `BUZON-PASE-LARGO-RECUPERACION-1`'s own
  `TimeoutStartSec=14400` reasoning already bounds every other per-message worst case: a 401 mid-pass
  from Graph still stops the pass and marks the SAME auth signal a pre-pass failure does, which is an
  existing, deliberate design (`cli.py`'s own `_estado_wire_para` docstring: no hour threshold on
  Carlos's own Cuenta screen, "never a reason to tell the person ... their mail is flowing when it is
  not") -- not a new gap this slice found.

**The real defect: a transient Microsoft refresh failure read exactly like a revoked account.**
`auth.obtener_token` called MSAL's plain `acquire_token_silent`, whose own docs say outright it
"combine[s] the cache empty and refresh error into one return value, `None`" -- so Microsoft's token
endpoint merely throttling or erroring on THIS one refresh call (the cached refresh token itself still
good; MSAL's own `obtain_token_by_refresh_token` only discards a cached refresh token on
`error == "invalid_grant"`, confirmed by reading `msal/oauth2cli/oauth2.py`) looked identical to a
genuinely expired or revoked refresh token. Both raised `SinCuentaError`, which `cli.py` turns into "run
entrar" AND flips Carlos's own Cuenta `reingreso_requerido` alert -- with no hour threshold at all, by
the same deliberate design named above. A source whose Microsoft account was never actually broken
could tell Carlos, on Cuenta's own screen, to reconnect it.

**What changed.** `auth.obtener_token` now calls `acquire_token_silent_with_error` instead, the lower-
level MSAL method that keeps the "error" key on a failed refresh rather than collapsing it to `None`.
`error == "invalid_grant"` (the one case MSAL itself treats as the refresh token being dead) still
raises `SinCuentaError("token refresh failed: run entrar")`, unchanged. Any OTHER error -- throttling, a
transient server error, anything else AAD's token endpoint can report -- now raises a new
`auth.RenovacionTransitoriaError` instead, which `cli.py` never classifies as an auth failure: it reaches
`comando_sincronizar`'s own existing per-source catch-all (`BUZON-CLI-PER-SOURCE-CATCHALL-1`) exactly
like any other unclassified exception, logged as `error inesperado=RenovacionTransitoriaError`, the pass
still exits non-zero, but `alerta.json` is never written and `reingreso_requerido` never fires. No wire
or schema change: `auth.py`'s own cache file and MSAL's own cache format are untouched -- only which
exception a specific MSAL error shape raises.

Proven with three new tests: `tests/test_auth.py` pins `invalid_grant` to `SinCuentaError` and every
other MSAL error shape (`temporarily_unavailable`, Microsoft's own AADSTS90033) to
`RenovacionTransitoriaError`; `tests/test_cli.py::test_renovacion_transitoria_de_microsoft_no_marca_la_
alerta_de_auth` proves the fix end to end through `comando_sincronizar` -- the pass still fails (exit 1,
an unexpected stop is not alerted elsewhere) but `alerta.json` is never written.

### Overlapping runs of `sincronizar` had no lock at all (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA, 2026-12-04)

Named by this dispatch's own fresh lens: the systemd timer firing while a long pass is still running, an
operator running a manual pass while a timer pass is active, and a deploy restart mid-pass. Censused
against the code, not guessed:

- **Two timer-triggered starts of the same unit** -- already safe, confirmed unchanged:
  `duna-buzon.service` is `Type=oneshot`; systemd does not start a second instance of a unit still active
  (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-B`'s own census, re-confirmed by this slice).
- **A deploy restart mid-pass** -- `systemctl restart` stops the running instance before starting a new
  one, so this can never produce TWO live processes either; and every write this connector makes
  (`cripto.escribir_archivo_sensible`, `cursor.guardar_cursor`/`guardar_cursor_atomico`,
  `historial.agregar_pasada`) is already temp-file-then-`os.replace`, so a kill mid-write during the stop
  leaves the previous, still-valid file in place -- never a half-written one.
- **The real gap: nothing in this codebase ever serialised two overlapping PROCESSES of
  `sincronizar`.** The systemd guarantee above is about the UNIT, never about this program: `duna-buzon`
  (`deploy/host/duna-deploy-buzon`) exposes no subcommand that runs a pass by hand at all today, but
  nothing stops the `duna` account from invoking
  `/srv/duna/repos/duna-buzon/.venv/bin/python -m duna_buzon sincronizar` directly, bypassing
  `systemctl` entirely, while the timer-triggered instance is still active -- or from running it twice in
  a row by hand. Two such processes each load the SAME on-disk `cursor.json`/`historial.jsonl`/
  `estado.json`/`alerta.json`/`total_diario.json`/`ultimo_exito.json` at their own start and each do their
  own independent read-modify-write of them at their own end: whichever process finishes LAST overwrites
  the OTHER's own write outright -- a silent lost update (a dropped historial entry, a cursor advance
  undone), never merely a slower pass. Finanzas' own idempotency on `id_externo` already absorbs either
  process re-POSTing the SAME message (`200 duplicated`, never a second stored entry -- unchanged,
  untouched by this slice), but it protects the WIRE, never a FILE two processes both read then write
  independently of each other.

**What changed.** A new module, `bloqueo.py`: `adquirir_bloqueo_pasada`/`liberar_bloqueo_pasada` (and a
`bloqueo_pasada` context-manager form) around a single lock file, `sincronizar.lock`, directly under
`$BUZON_DATOS` -- ONE lock for the whole pass, covering every source kind at once (local or cuenta,
imap/microsoft/gmail/zoho/reenvio alike), since `comando_sincronizar` is the one command that loops over
all of them. Created with `O_EXCL` (atomic: no window for a second caller to also believe it won),
holding this process's own pid in plain text -- never a path, a source id, or anything else invariant 2
would forbid. `comando_sincronizar` now acquires it as the very first thing it does and releases it in a
`finally` wrapping the entire pass (the renamed `_comando_sincronizar_pasada`); finding it already held by
a genuinely live process, it prints the same kind of one-line, content-free `error:` this command already
prints for "no active sources" (naming only the holder's pid) and returns 1 -- never blocks, never
crashes, never races.

**The stale-lock risk, closed the same slice.** A lock is a PID file, not a dead marker: the spec's own
"a stale lock that blocks every future pass" risk is real the moment a holder is killed without releasing
(the OOM killer, systemd's own `TimeoutStartSec`, a host crash) -- `adquirir_bloqueo_pasada` reads the
existing lock's pid and checks whether a process by that id is still actually running
(`_proceso_vivo`, dispatched per-platform: `os.kill(pid, 0)` on POSIX, `OpenProcess` on Windows for this
dev box's own test run). Not live -- or the file's own content is not even a pid, the same corruption
class this README's own census above already names for every other state file -- and the lock is
reclaimed: removed and recreated under the same `O_EXCL` guarantee, never left blocking every future pass
forever. `liberar_bloqueo_pasada` only ever removes a lock that still names the CALLING process's own pid,
closing the one reclaim race this module's own docstring names: a slow former holder, wrongly reclaimed
as dead, must never release a live successor's lock out from under it the moment it finally returns.

No wire or schema change, no new outward-facing channel: the lock is a local file, never sent anywhere;
`comando_sincronizar`'s own public behaviour (every exit code it already returned) is unchanged except for
the one new case this slice adds.

Proven by 14 new tests in `tests/test_bloqueo.py` (acquire/release, a live holder blocking a second
acquire, a dead or corrupt holder being reclaimed, the reclaim-race case, and the real per-platform
`_proceso_vivo` check against this test process's own pid and an impossible one) and 3 new tests in
`tests/test_cli.py`: `comando_sincronizar` refused by a live lock never touches any source at all; the
lock is released once a pass finishes, so a second, sequential pass is never blocked by it; and a stale
lock (a dead pid) is reclaimed, letting the pass run exactly as if no lock had ever existed.

### A message moved, archived or deleted mid-pass no longer stops the whole source (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AB, 2026-12-04)

Named by this dispatch's own fresh lens: the account's own owner reads, moves, archives, deletes or
relabels a message in the SAME mailbox a scheduled pass is reading right now (Outlook rules, Gmail
filters, a phone client marking something read, a folder renamed). Censused against the code, per
source kind, not guessed:

- **An already-read or relabelled message is still forwarded exactly once** -- already safe, confirmed
  unchanged: IMAP opens every folder with `EXAMINE` and fetches every part with `BODY.PEEK[...]`, never
  `BODY[...]`, so nothing this connector reads is ever marked `\Seen`; `listar_mensajes` never filters on
  read status at all (`UID SEARCH SINCE`/`UID <n>:*`, never `UNSEEN`). Microsoft/Gmail read every message
  their own `/me/messages`/`messages.list` call returns the same way, with no read-status filter either.
- **A message moved from one watched IMAP folder to another** -- already safe: the destination folder's
  own per-UID watermark picks it up as a genuinely new UID there, regardless of its `INTERNALDATE`
  (`BUZON-IMAP-FECHA-DROP-VISIBLE-1`); the source folder's watermark, if it already passed that message,
  is untouched.
- **The real gap, fixed by this slice: a message vanishing between `listar_mensajes` and the LATER fetch
  of its own content.** `sincronizar.ejecutar_pasada` calls `listar_adjuntos_metadata`/
  `obtener_mensaje_completo` for a message strictly AFTER `listar_mensajes` already yielded it -- a real
  window, especially on a long recovery pass, in which the account's own owner can act on that exact
  message. Over Microsoft Graph, that later per-id `GET /me/messages/{id}` (or its `/attachments`
  sibling) now answers `404`; over IMAP, the later `UID FETCH` now answers `OK` with no data at all for
  that UID. BEFORE this slice, BOTH raised their provider's existing TRANSIENT type
  (`GraphErrorTransitorio`/`ClienteImapErrorTransitorio`) -- which `sincronizar.py`'s own per-message
  `try` explicitly RE-RAISES rather than isolates, since that type exists for a genuine, possibly-
  recurring protocol problem. So one email the owner simply moved while a pass was reading it stopped the
  WHOLE pass right there, mid-folder, leaving every OTHER message in that same run -- a different,
  perfectly healthy message listed right behind it -- unprocessed until the next scheduled run.

  Now `graph.py`'s `GraphMensajeAusenteError` and `cliente_imap.py`'s `ClienteImapMensajeAusenteError`
  cover exactly this: a command that reached the server fine, answering "there is nothing here any more"
  for one specific message or attachment id -- deliberately NOT a `ProveedorErrorTransitorio`, unlike
  their existing siblings. Graph's version is scoped to the three message/attachment-keyed steps
  (`"mensaje"`, `"adjuntos"`, `"adjunto"`) -- never the mailbox-wide `"listar"` collection query, where a
  404 still means a real configuration problem, not "one message is gone", and stays exactly what it
  already was. Both new types fall straight through to `sincronizar.py`'s EXISTING generic per-message
  `except Exception` (`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-03-D`, built for exactly this shape) -- no
  change needed there at all. The vanished message is skipped and counted
  (`omitidos_por_413_422`), the cursor advances past it, and every later message and folder in the same
  pass still gets its own chance, exactly like any other provider-specific content problem this
  connector already isolates.

  `ClienteImapMensajeAusenteError` also joins `_ERRORES_DE_CONTENIDO_AISLABLES`, so the SAME vanish,
  happening instead between `listar_mensajes`'s own `UID SEARCH` and its own FIRST combined fetch (before
  a message is ever yielded), is isolated exactly as it already was -- unchanged behaviour, now routed
  through the correctly-named type. `obtener_adjunto_crudo` (both providers, the nested `message/rfc822`
  forward path) keeps its own existing "never raises, `None` instead" promise for this case too.

  No wire or schema change, no cross-repo contract change: both new exception types are internal to
  this connector, never sent to Finanzas or logged (invariant 2 -- a step name and an HTTP status only,
  the same as every existing `GraphError`/`ClienteImapError`).

  Proven by 2 new tests in `tests/test_cliente_imap.py` (the exact vanish, confirmed NOT an instance of
  either provider's own transient type, and the same proven end to end through a REAL `sincronizar.
  ejecutar_pasada`: the vanished message is skipped, the second message right behind it still gets
  forwarded, the pass never reports `detenida_por_error_transitorio`), 3 new tests in `tests/test_graph.py`
  (the 404 on each of the three message-keyed steps, confirmed the `"listar"` 404 is UNCHANGED, and
  `obtener_adjunto_crudo`'s own "never raises" promise still holds), and 1 new end-to-end test in
  `tests/test_sincronizar.py` against a REAL `GraphClient`.

### Open follow-ups, ranked

1. `BUZON-CARPETAS-RENOMBRADA-TRAS-SYNC-1` -- **a watched IMAP `carpetas` folder renamed or deleted AFTER
   the source already synced successfully is never detected.** `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-W`
   only checks this ONCE, at `entrar` time
   (`_verificar_carpetas_tras_entrar`) -- `cliente_imap.py`'s own `_carpetas_a_examinar` silently narrows
   to fewer folders on every LATER pass with no signal at all, and the generic whole-source silence alert
   (`BUZON-ALERTA-SILENCIO-1`) never engages as long as ANY other folder of the same source keeps seeing
   mail (`vistos > 0` resets the silence timer every pass). A shared mailbox with several watched
   `carpetas` entries (`legal@duna.solutions`'s own `Legal`/`Legal/Facturas`) loses coverage of ONE
   renamed folder forever, invisibly, the moment even one of its siblings stays active. Not built this
   round: the existing `_verificar_carpetas_tras_entrar` check (reused by `carpetas <id>`) already has the
   right logic -- the fix is running it once per `sincronizar` pass too and surfacing a loud, per-pass
   warning, which is a second, separate change from this slice's own one-defect budget.
2. `BUZON-GMAIL-ZOHO-MENSAJE-AUSENTE-1` -- Gmail and Zoho were not censused against this round's own
   fresh lens (a message vanishing between listing and a later fetch) -- only Microsoft Graph and IMAP
   were. `gmail.py`/`zoho.py` each have their
   own `_ERRORES_DE_CONTENIDO_AISLABLES`-shaped isolation for a ROW this client cannot parse
   (`BUZON-GMAIL-MENSAJE-AISLADO-1`), but whether either one's own per-id fetch (`messages.get`/Zoho's
   `viewMail`) also misclassifies a 404-shaped "message not found" as that SAME client's transient type
   -- the identical defect this slice fixes for Graph/IMAP -- was never checked.
3. `BUZON-REBOBINAR-CURSOR-BLOQUEO-1` -- `rebobinar-cursor --aplicar` writes `cursor.json`/
   `cursor_proveedor.json` directly, outside `comando_sincronizar`'s own lock entirely: an operator
   rewinding a source's cursor by hand while a `sincronizar` pass for that SAME source is mid-flight could
   still race it. Not built: `rebobinar-cursor` is deliberately rare and explicit, and widening the lock
   to cover it was judged outside `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA`'s own one-defect budget --
   a straightforward follow-up, not a ruling.
4. `duna-deploy-buzon` (the host entry script) exposes no subcommand to run a `sincronizar` pass by hand
   at all today -- outside `touches:` for the slice that named it (`deploy/host/` is listed, but adding a
   new operator-facing subcommand is a larger, separate change); named here so whoever next touches that
   script knows the lock `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA` added already covers it for free, the
   moment such a subcommand exists.
5. `BUZON-ZOHO-GMAIL-429-RETRY-1`, `BUZON-ADJUNTO-TAMANO-PREFILTRO-1` (named by `BUZON-SIGUIENTE-
   SEGUIMIENTO-2026-12-04-B`, unchanged): still open, hygiene/widening rather than correctness.
6. Every cross-repo follow-up this dispatch's own spec already excludes (`BUZON-REENVIO-WORKER-TEST-
   VERIFY-1`/`BUZON-REENVIO-WORKER-TEST-RUN-1`, `BUZON-REENVIO-REMITENTE-VERIFICAR-1`, the cuenta-ui half
   of any Cuenta-facing alert): unchanged, not attempted.

### A renamed or deleted watched folder now warns every pass, not just at `entrar` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AC, 2026-12-04)

Closes item 1 above (`BUZON-CARPETAS-RENOMBRADA-TRAS-SYNC-1`). `ClienteImap` now caches the raw `LIST`
response `_carpetas_a_examinar` already issues at the top of every `listar_mensajes` pass -- a free
byproduct, no second round trip -- and a new method, `carpetas_configuradas_sin_coincidencia()`, checks
EACH configured `carpetas` entry against it on its own, reusing the same `_carpeta_en_lista` matching
`_incluida` already applies the other way around. This catches a rename that drops only ONE of several
watched folders (the real-world shape this follow-up named: a shared mailbox like `legal@duna.solutions`
watching both `Legal` and `Legal/Facturas`, one of which gets renamed while the other keeps seeing mail),
not only the degenerate all-or-nothing case `entrar`'s own one-time check already covered.

`_ejecutar_una_fuente` calls it once per pass, right after `ejecutar_pasada` returns (via `getattr`, so a
provider with no `carpetas` concept is skipped), and prints one loud, content-free warning to stderr naming
the source id, the missing folder names and the same `fijar-carpetas` remedy `entrar`'s own check already
prints -- never stopping or failing the pass. The signal is read fresh from the last pass's own `LIST`
every time, so it clears itself the moment the folder is back or `fijar-carpetas` corrects the filter.

Proven by 5 new tests in `tests/test_cliente_imap.py` (before any pass; no filter configured; every entry
matching; the exact two-folder rename scenario, returning only the renamed entry; and the signal clearing
on a later pass once the folder reappears) and 3 new tests in `tests/test_cli.py` (the warning's exact
text and exit code 0 on a real stop-free pass; nothing printed when nothing is missing; nothing printed and
nothing raised for a provider with no such concept at all).

#### Open follow-ups, ranked

1. **New, named here**: `carpetas_configuradas_sin_coincidencia` matches a configured entry against every
   RAW folder name the server's `LIST` returns -- it does not re-check EXCLUSION. A folder that keeps its
   exact name but gains an excluded SPECIAL-USE flag (or an excluded literal name) after being legitimately
   watched would still silently narrow `_carpetas_a_examinar`'s own result, with this new warning staying
   quiet, because the name still "matches" at the raw `LIST` level. Narrower and rarer than the
   renamed-or-deleted case this slice closes; needs a second signal (comparing INCLUSION against the last
   pass that DID include it), not built here.
2. `BUZON-GMAIL-ZOHO-MENSAJE-AUSENTE-1` (unchanged, item 2 above): whether Gmail's/Zoho's own "message not
   found" response is also misclassified as that client's transient type.
3. Every other follow-up listed above (items 3-6): unchanged by this slice -- none touch
   `cliente_imap.py`'s `_carpetas_a_examinar`/new method or `cli.py`'s `_ejecutar_una_fuente`.

### Gmail's own attachment-vanish 404 no longer stops the whole pass (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AD, 2026-12-04)

Closes the GMAIL half of item 2 above (`BUZON-GMAIL-ZOHO-MENSAJE-AUSENTE-1`). Unlike Graph/IMAP, Gmail's own
`format=full` message fetch happens EAGERLY during `listar_mensajes` and stays cached for the rest of that
message's processing, so there is no live network window for a 404 on the message fetch itself after
listing. The one call that CAN still hit the network later is `obtener_mensaje_completo`'s own per-attachment
loop (`users.messages.attachments.get`), issued only for an attachment Gmail did not already embed, after a
rule has already matched -- the identical shape `-AB` fixed for Graph's own `"adjunto"` step. A 404 there
raised `GmailErrorTransitorio` (a `ProveedorErrorTransitorio`, re-raised unchanged by `sincronizar.py`'s own
per-message `try`), so one attachment the account's owner deleted, or one message moved away, between the
cached fetch and this later call stopped the WHOLE pass, every other message queued behind it in the same
run left unprocessed until the next scheduled run.

A new `GmailMensajeAusenteError(GmailError)`, deliberately NOT a `ProveedorErrorTransitorio`, now covers
exactly this -- scoped to `paso="adjunto"` only (never `"listar"`, a mailbox-wide query, and never
`"mensaje"`, which is always served from cache once a message is yielded). Falls straight through to
`sincronizar.py`'s existing generic per-message `except Exception` -- no change needed there. `obtener_
adjunto_crudo` (the nested `message/rfc822` forward path) keeps its own existing "never raises, `None`
instead" promise for this case too.

**Zoho's own half stays open, narrower than before.** `zoho.py` has the identical later-call vanish-window
shape, but its own documented envelope gives only ONE generic failure code for a bad id (`status.code: 400`,
"Invalid Input") -- no docs page shows a distinct code for "valid id, now gone" versus "never valid." Carving
out an isolation on an assumed distinction would be a guess this repository's own standing practice with Zoho
refuses to make. A new, Zoho-only follow-up (`BUZON-ZOHO-MENSAJE-AUSENTE-1`) replaces the Zoho half of item 2
above.

Proven by 3 new tests in `tests/test_gmail.py` (the 404 on `paso="adjunto"` confirmed NOT an instance of
either `GmailErrorTransitorio` or `ProveedorErrorTransitorio`; the `"listar"` 404 confirmed UNCHANGED; and
`obtener_adjunto_crudo`'s own "never raises" promise confirmed to hold for this case too) and 1 new
end-to-end test in `tests/test_sincronizar.py` against a REAL `GmailClient`: the vanished attachment's own
message is skipped, a second, healthy message right behind it still gets forwarded, and the pass never
reports `detenida_por_error_transitorio`.

#### Open follow-ups, ranked

1. **`BUZON-ZOHO-MENSAJE-AUSENTE-1`, new, narrower than before** -- `zoho.py`'s own later per-id calls have
   the identical vanish-window shape, but no documented, distinct failure code to isolate it on. Not
   buildable without guessing -- needs either a live Zoho source's own observed response, or a docs page
   this slice did not find.
2. `carpetas_configuradas_sin_coincidencia`'s own EXCLUSION gap (named by `-AC`, unchanged by this slice).
3. Every other follow-up listed above (items 3-6 under `-AB`'s own section): unchanged by this slice --
   none touch `gmail.py`'s `_exigir_ok`/`obtener_adjunto_crudo`/`obtener_mensaje_completo`.

### `carpetas_configuradas_sin_coincidencia` now catches an EXCLUSION change too, not just a rename (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AE, 2026-12-04)

Closes item 2 above, named by `-AC`: the per-entry check `-AC` built matched a configured entry against the
server's raw folder NAMES only, so a folder that keeps its exact name but gains an excluded SPECIAL-USE flag
(`\Trash`/`\Junk`/etc.) after being legitimately watched still "matched" at the `LIST` level even though
`_incluida` would now reject it -- the warning stayed quiet while `_carpetas_a_examinar` silently dropped the
folder from every later pass. `carpetas_configuradas_sin_coincidencia` now reuses the SAME cached flags
`_incluida` already reads (`_carpeta_excluida`, no second `LIST` call) alongside the existing name match, so an
entry is reported whenever NO raw folder both matches its name AND is actually included -- one signal covering
both the original rename/delete case and this narrower exclusion-flag case. `cli.py`'s own warning text widened
to match ("no longer match an included folder on the server -- renamed, deleted, or now carrying an excluded
flag", replacing the previous wording, which was literally false for this case: the folder's name is still
right there in the `LIST`).

Proven by 1 new test in `tests/test_cliente_imap.py` (two configured entries: one name-match-fails as before,
the other -- "Bancos" -- keeps its exact name but now carries `("\Trash",)`; `carpetas_configuradas_sin_
coincidencia()` still returns it) and the existing `test_cli.py` assertion updated for the widened wording.

**Correction to this file's own ranked list, found while re-verifying every 2026-12-04 follow-up against the
code rather than the sentence (this slice's own mandate).** `BUZON-ZOHO-GMAIL-429-RETRY-1` and
`BUZON-ADJUNTO-TAMANO-PREFILTRO-1` (item 5 several sections above, carried forward unchanged through `-AB`,
`-AC` and `-AD`) are BOTH already closed: `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-J` (`2689660`) gave Gmail and
Zoho the identical in-pass 429/5xx retry Graph already had (confirmed: `zoho.py` and `gmail.py` both apply
`_CODIGOS_REINTENTABLES`, honour `Retry-After`, and count `reintentos_usados`), and
`BUZON-ADJUNTOS-RAZON-Y-PREFILTRO-1` (`5187aa2`) made every one of the four providers (`graph.py:911`,
`gmail.py:677`, `zoho.py:539`, `cliente_imap.py:1502`) check `metadato.tamano > LIMITE_TAMANO_ARCHIVO_BYTES`
before fetching an attachment's own bytes. Neither slice's own ledger entry corrected this file's ranked list
when it closed its own item, and several straight sweeps since copied the stale line forward without
re-opening either file to check. Removed from the ranked list below.

#### Open follow-ups, ranked

1. `BUZON-ZOHO-MENSAJE-AUSENTE-1` (unchanged, item 1 under `-AD`'s own section): not buildable without a
   confirmed error code from a live Zoho source or its own docs.
2. Every other follow-up `-AD`'s own section carried forward (its own item 3), minus the two closed above,
   re-verified unchanged by this slice's own diff (none touch `cliente_imap.py`'s matching logic or `cli.py`'s
   warning text): `BUZON-REBOBINAR-CURSOR-BLOQUEO-1` (re-verified: `comando_rebobinar_cursor` still never calls
   `modulo_bloqueo.adquirir_bloqueo_pasada`), `duna-deploy-buzon`'s missing manual-pass subcommand, the hand-run
   `entrar` vs scheduled `sincronizar` race on `credencial.bin` (`-AA`, not a corruption risk),
   `BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1` (a ruling), `BUZON-CUENTA-CONNECT-FAILURE-CENSO-1` (cross-repo), a
   message retried forever with no threshold (`-T`, re-verified: `alerta.py` still has no such entry),
   `total_diario.json`'s UTC-midnight label (`-U`, a ruling), a far-past `Date` header trusted without bound
   (`-U`), a source stuck on the same transient Finanzas failure with no dedicated alert (`-R`, re-verified:
   `alerta.py` untouched), `gmail.py`'s listing order unconfirmed (`BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1`),
   `zoho.py` never setting `es_html` (`-S`), the Gmail-and-Zoho `carpetas` gap
   (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`), `BUZON-GRAPH-ITEMATTACHMENT-EXPAND-CONFIRMAR-1` /
   `BUZON-GMAIL-RFC822-SIN-FILENAME-1`, `BUZON-STATUS-BACKLOG-AUTOMATICO-1`, the nested `message/rfc822` gap
   for Zoho, `BUZON-IMAP-FILENAME-RFC2231-1` (cosmetic), a 50 MB body never capped before `html.parser` (`-T`),
   `BUZON-REENVIO-R2-ENDPOINT-SIN-ESQUEMA-1` (`-X`, consistency-only).
3. Every cross-repo follow-up this file already carries (`FIN-API-BUZON-ADJUNTO-NOMBRE-SANEAMIENTO-CENSO-1`,
   `FIN-API-BUZON-PARSER-CENSO-FORMATO-1`, `FIN-API-BUZON-ADJUNTO-OMITIDO-RAZON-1`,
   `BUZON-ALERTA-CONSOLE-LINE-1` and siblings): unchanged, outside this repository's own `touches:`.

### `rebobinar-cursor --aplicar` now takes the pass lock (BUZON-REBOBINAR-CURSOR-BLOQUEO-1, 2026-12-04)

Closes the follow-up named above (item 2's own `BUZON-REBOBINAR-CURSOR-BLOQUEO-1`). `comando_rebobinar_
cursor` in `cli.py` wrote `cursor.json`/`cursor_proveedor.json` directly, outside `bloqueo.py`'s own
pass-level lock entirely -- an operator rewinding a source's cursor by hand while a `sincronizar` pass for
that SAME source was mid-flight could race that pass's own read-modify-write of the same files, and
whichever of the two finished last would silently overwrite the other's: mail then gets skipped (the
pass's own advance lost under the rewind) or re-read and re-counted (the rewind lost under the pass's own
advance).

The `--aplicar` write path now calls `bloqueo.adquirir_bloqueo_pasada`/`liberar_bloqueo_pasada` around its
two writes, the same lock `comando_sincronizar` already holds for the whole pass
(`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AA`) -- refusing with the identical one-line, content-free
`error:` and non-zero exit when a live pass already holds it, never blocking. The dry-run path (the
default) still never touches the lock, since it writes nothing.

Proven by 3 new tests in `tests/test_cli.py`: `--aplicar` against a genuinely held lock (a real, live pid --
this test process's own) leaves `cursor.json` completely untouched and prints the same refusal
`sincronizar` itself prints; a normal `--aplicar` run releases the lock so a later pass is never blocked by
it; and the dry-run path still succeeds while a pass holds the lock, since it never needs it.

No schema or migration change (the lock file's own shape is unchanged; this slice only widens WHO takes
it). No cross-repo contract change (Finanzas, Cuenta Duna and the R2 wire are untouched). No customer-facing
bytes (Carlos is this system's own administrator running this CLI by hand).

#### Open follow-ups, ranked

1. **`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-T`'s "message retried forever"** -- a message a provider
   isolates (`omitidos_por_error_proveedor`) is retried, and re-skipped, on every later pass with no
   threshold or escalation: `alerta.py` still has no such entry, re-verified by reading the file directly.
   Ranked first of what remains: unlike every item below it, this one is a message that keeps getting
   silently retried forever with no operator-visible signal, the same "silent, ongoing" shape that made
   `BUZON-REBOBINAR-CURSOR-BLOQUEO-1` worth taking first. Not built this round: a correct fix needs new
   per-message-or-per-source retry-count state (`alerta.py` has no such concept today) and a new `ALERTA`
   type surfaced through `alertas --json` -- a second, separate change from this slice's own one-defect
   budget, not a same-sized widening of code already in hand the way this slice's own fix was.
2. `BUZON-ZOHO-MENSAJE-AUSENTE-1` (unchanged): not buildable without a confirmed error code from a live
   Zoho source or its own docs.
3. Every other follow-up this file already carried (item 2 above, minus `BUZON-REBOBINAR-CURSOR-BLOQUEO-1`
   itself, now closed): `duna-deploy-buzon`'s missing manual-pass subcommand, the hand-run `entrar` vs
   scheduled `sincronizar` race on `credencial.bin` (`-AA`, not a corruption risk),
   `BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1` (a ruling), `BUZON-CUENTA-CONNECT-FAILURE-CENSO-1`
   (cross-repo), `total_diario.json`'s UTC-midnight label (`-U`, a ruling), a far-past `Date` header trusted
   without bound (`-U`), a source stuck on the same transient Finanzas failure with no dedicated alert
   (`-R`, `alerta.py` untouched), `gmail.py`'s listing order unconfirmed
   (`BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1`), `zoho.py` never setting `es_html` (`-S`), the Gmail-and-Zoho
   `carpetas` gap (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`), `BUZON-GRAPH-ITEMATTACHMENT-EXPAND-CONFIRMAR-1` /
   `BUZON-GMAIL-RFC822-SIN-FILENAME-1`, `BUZON-STATUS-BACKLOG-AUTOMATICO-1`, the nested `message/rfc822`
   gap for Zoho, `BUZON-IMAP-FILENAME-RFC2231-1` (cosmetic), a 50 MB body never capped before `html.parser`
   (`-T`), `BUZON-REENVIO-R2-ENDPOINT-SIN-ESQUEMA-1` (`-X`, consistency-only).
4. Every cross-repo follow-up this file already carries (`FIN-API-BUZON-ADJUNTO-NOMBRE-SANEAMIENTO-CENSO-1`,
   `FIN-API-BUZON-PARSER-CENSO-FORMATO-1`, `FIN-API-BUZON-ADJUNTO-OMITIDO-RAZON-1`,
   `BUZON-ALERTA-CONSOLE-LINE-1` and siblings): unchanged, outside this repository's own `touches:`.

### A message a provider isolates is retried and re-skipped forever, now with an alert (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG, 2026-12-04)

Closes the follow-up the section above named first (item 1's own `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-T`'s
"message retried forever", re-verified open by this slice's own census and named identically, across many
rounds back to `-W`, in every section since). `omitidos_por_error_proveedor` (`BUZON-IMAP-MENSAJE-AISLADO-1`
/ `BUZON-GMAIL-MENSAJE-AISLADO-1`) was already printed in `estado`'s own line and folded into
`historial.jsonl`'s `omitidos` total, but nothing ever escalated it: the SAME message a provider could not
make sense of (a malformed FETCH, an unparseable row) is retried, and re-skipped, on every later pass
forever, since the cursor can never advance past one that keeps failing -- yet this stayed invisible to
`alertas --json` (what Main's own hub check reads) and the Cuenta heartbeat alike, however many passes that
ran for.

`alerta.py` gets one new marker, `aislados.json` (`cargar_aislados_consecutivos`/`marcar_aislados_
consecutivos`): the number of CONSECUTIVE passes, ending with the most recent one, where this source's own
`omitidos_por_error_proveedor` was nonzero. `cli.py`'s `_ejecutar_una_fuente` writes it every pass --
one more than before when this pass isolated anything, back to `0` (which deletes the marker, same as
`marcar_auth_fallando`'s own clear) the moment a pass has nothing isolated at all: a success clears the
count. `UMBRAL_AISLADOS_CONSECUTIVOS` (3, a named constant: one pass is plausibly a one-off blip, three in a
row is long past that) drives a new `_entrada_mensaje_aislado`, wired in at the same priority
`_entrada_rechazo_permanente` already has -- checked after auth, before silence, since a source stuck
retrying one isolated message is not "silent" either (every OTHER message still flows, so `ultimo_visto_en`
keeps moving). It reaches a new `estado` ALERTA line, a new `"tipo": "mensaje_aislado"` entry in `alertas
--json`, and -- reusing the SAME already-agreed `alerta="error"` value `rechazo_permanente` already sends,
never a new wire member -- the Cuenta heartbeat too. The message itself keeps being retried exactly as
before this slice; this only makes the fact that it is stuck visible to a person, as the follow-up asked.

Scope measured against the build instructions' own three guardrails: this needed no database (the count
lives in the same per-source JSON-marker shape `alerta.py` already uses for every other alert, never a
table), no cross-repo wire change (the Cuenta heartbeat gains a new REASON to send its own already-agreed
`alerta="error"` value, never a new member), and no new outward channel (`alertas --json` and the Cuenta
heartbeat both already exist and already carry this exact wire value for a different reason). Tracking is
per SOURCE, not per literal message identity: no provider today exposes which specific UID or row was
isolated (only a count), and adding that would be a second, separate change (a new field each of four
providers would have to populate) outside this slice's own one-defect budget -- in the common case this
repository's own invariant already describes (the cursor frozen on exactly one stuck message per source),
a per-source streak and a per-message streak are the same number.

Proven by 5 new tests in `tests/test_alerta.py` (the marker's own load/clear/overwrite shape, matching
`marcar_auth_fallando`'s own test shape) and 15 new tests in `tests/test_cli.py`: below the threshold
neither `estado` nor `alertas --json` shows anything; at the threshold both do, with the auth and rechazo-
permanente alerts still taking priority over it exactly like they already do over silence; the Cuenta
heartbeat sends `alerta="error"` for it, unless auth is already failing; and one end-to-end test drives
`comando_sincronizar` through `UMBRAL_AISLADOS_CONSECUTIVOS - 1` isolating passes (no alert), a further
isolating pass that reaches the threshold (exactly one alert, `pasadas_consecutivas` equal to the
threshold), then a pass with nothing isolated (the count, and the alert, both clear).

No schema or migration change (one more JSON marker file, the same shape every other `alerta.py` marker
already is). No cross-repo contract or DTO change (the Cuenta heartbeat sends an already-agreed wire value
for a new reason, nothing new on the wire itself). No customer-facing bytes (Carlos is this system's own
administrator running this CLI by hand, the same precedent every earlier slice here has used).

#### Open follow-ups, ranked

1. `BUZON-ZOHO-MENSAJE-AUSENTE-1` (unchanged): not buildable without a confirmed error code from a live
   Zoho source or its own docs.
2. Per-message (rather than per-source) isolation tracking: today's fix counts consecutive PASSES where a
   source isolated at least one message, not a specific message's own identity, because no provider exposes
   which UID or row was isolated -- only a count. Two SEPARATE messages isolated in alternating passes (one
   clears, the other appears) would read as one continuous streak rather than two separate one-off events.
   Would need a new field on each of the four providers' own listing calls -- a second, separate change, not
   builtable inside this slice's own one-defect budget.
3. Every other follow-up the section above carried forward (its own item 3, unaffected by this slice's own
   diff -- none of it touches `alerta.py`'s new marker or `cli.py`'s new alert path): `duna-deploy-buzon`'s
   missing manual-pass subcommand, the hand-run `entrar` vs scheduled `sincronizar` race on `credencial.bin`
   (`-AA`, not a corruption risk), `BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1` (a ruling),
   `BUZON-CUENTA-CONNECT-FAILURE-CENSO-1` (cross-repo), `total_diario.json`'s UTC-midnight label (`-U`, a
   ruling), a far-past `Date` header trusted without bound (`-U`), a source stuck on the same transient
   Finanzas failure with no dedicated alert (`-R`, `alerta.py`'s OTHER markers untouched by this slice),
   `gmail.py`'s listing order unconfirmed (`BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1`), `zoho.py` never setting
   `es_html` (`-S`), the Gmail-and-Zoho `carpetas` gap (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`),
   `BUZON-GRAPH-ITEMATTACHMENT-EXPAND-CONFIRMAR-1` / `BUZON-GMAIL-RFC822-SIN-FILENAME-1`,
   `BUZON-STATUS-BACKLOG-AUTOMATICO-1`, the nested `message/rfc822` gap for Zoho,
   `BUZON-IMAP-FILENAME-RFC2231-1` (cosmetic), a 50 MB body never capped before `html.parser` (`-T`),
   `BUZON-REENVIO-R2-ENDPOINT-SIN-ESQUEMA-1` (`-X`, consistency-only).
4. Every cross-repo follow-up this file already carries (`FIN-API-BUZON-ADJUNTO-NOMBRE-SANEAMIENTO-CENSO-1`,
   `FIN-API-BUZON-PARSER-CENSO-FORMATO-1`, `FIN-API-BUZON-ADJUNTO-OMITIDO-RAZON-1`,
   `BUZON-ALERTA-CONSOLE-LINE-1` and siblings): unchanged, outside this repository's own `touches:`.

### A source wedged on the SAME Finanzas transient failure gets its own alert (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH, 2026-12-04)

Closes the follow-up the section above carried forward (item 3's own `-R`), first named by
`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-R` itself and carried unbuilt across five later sweeps.
`finanzas.FinanzasClient.enviar_entrada` already retries a transient Finanzas reply (a transport failure,
408, 429, or any 5xx) in-pass, with the same budget and backoff shape `graph.py`'s own LIST call already
has -- but once that budget is exhausted the pass still simply stops, with no escalation anywhere else: a
source that keeps losing to the SAME transient condition, pass after pass, read identically to one that hit
it once and recovered on the very next run.

`sincronizar.ResultadoPasada` and `reenvio.ResultadoPasadaReenvio` each gain one new field,
`detenida_por_error_transitorio_finanzas` -- a SUBSET of the existing `detenida_por_error_transitorio`,
`True` only when the stop is Finanzas returning `estado="retry"`, never a provider-side transient failure,
an R2 problem, or Cuenta Duna being unreachable while confirming a `reenvio` sender (each of those already
stops the pass the same way, for a reason a Finanzas-side remedy would not fix). `alerta.py` gets one new
marker, `finanzas_transitorio.json` (`cargar_finanzas_transitorio_consecutivas`/`marcar_finanzas_
transitorio_consecutivas`), the exact same shape `aislados.json` already set. `cli.py`'s `_ejecutar_una_
fuente` AND `_ejecutar_una_fuente_reenvio` (a `reenvio` source calls the identical `enviar_entrada` and can
get stuck on the identical condition) each write it every pass -- a success, or a stop for any OTHER
reason, both clear the count. `UMBRAL_FINANZAS_TRANSITORIO_CONSECUTIVAS` (3, the same reasoning
`UMBRAL_AISLADOS_CONSECUTIVOS` already uses) drives a new `_entrada_finanzas_transitorio`, wired in at the
same priority as `mensaje_aislado` -- checked after rechazo-permanente and mensaje-aislado, before silence --
reaching a new `estado` ALERTA line, a new `"tipo": "finanzas_transitorio"` entry in `alertas --json`, and --
reusing the SAME already-agreed `alerta="error"` value, never a new wire member, for an ordinary source only
(a `reenvio` source has no heartbeat row at all, unchanged) -- the Cuenta heartbeat too. The remedy text
deliberately points at FINANZAS, never at this mailbox, since that is the one side actually stuck.

Scope measured against the build instructions' own three guardrails: no database (the same per-source
JSON-marker shape), no cross-repo wire change (Finanzas' own fields are read, never written; the Cuenta
heartbeat reuses its own already-agreed value), no new outward channel (`alertas --json` and the Cuenta
heartbeat both already exist). Proven by 5 new tests in `tests/test_alerta.py` and 11 new tests in
`tests/test_cli.py`, the same shapes `-AG`'s own tests already set, plus extended assertions (no new test
functions) on `tests/test_sincronizar.py`'s and `tests/test_reenvio.py`'s own existing transient-stop tests,
proving the new flag is `True` for a Finanzas-side stop and stays `False` for a provider- or Cuenta-side one.

No schema or migration change. No cross-repo contract or DTO change. No customer-facing bytes. All three
clear, so this slice merged on green without waiting, inside the standing deploy go.

#### Open follow-ups, ranked

1. `BUZON-ZOHO-MENSAJE-AUSENTE-1` (unchanged): not buildable without a confirmed error code from a live
   Zoho source or its own docs.
2. Per-message (rather than per-source) isolation tracking (unchanged): would need a new field on each of
   the four providers' own listing calls -- a second, separate change.
3. A 50 MB message body never capped before `html.parser` parses it (`-T`, unchanged): the one item in this
   list that could plausibly cost a PASS, not only a message, if a pathological body ever arrived.
4. `FinanzasClient.reintentos_usados` not surfaced in `estado`/`historial.jsonl` (named twice by `-R`,
   unchanged, small): an observability nicety -- how many retries, not whether to alert, which this slice
   already answers.
5. `gmail.py`'s own listing order, still unconfirmed (`BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1`, unchanged):
   the highest-value remaining item needing a real account this slice has no access to.
6. `zoho.py` never sets `MensajeCompleto.es_html` at all (`-S`, unchanged), the Gmail-and-Zoho `carpetas`
   gap (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`), `BUZON-GRAPH-ITEMATTACHMENT-EXPAND-CONFIRMAR-1` /
   `BUZON-GMAIL-RFC822-SIN-FILENAME-1`, `BUZON-STATUS-BACKLOG-AUTOMATICO-1`, the nested `message/rfc822`
   gap for Zoho, `BUZON-IMAP-FILENAME-RFC2231-1` (cosmetic), `BUZON-REENVIO-R2-ENDPOINT-SIN-ESQUEMA-1`
   (`-X`, consistency-only).
7. `duna-deploy-buzon`'s missing manual-pass subcommand, the hand-run `entrar` vs scheduled `sincronizar`
   race on `credencial.bin` (`-AA`, not a corruption risk), `BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1` (a
   ruling), `BUZON-CUENTA-CONNECT-FAILURE-CENSO-1` (cross-repo), `total_diario.json`'s UTC-midnight label
   (`-U`, a ruling), a far-past `Date` header trusted without bound (`-U`, a ruling).
8. Every cross-repo follow-up this file already carries (`FIN-API-BUZON-ADJUNTO-NOMBRE-SANEAMIENTO-CENSO-1`,
   `FIN-API-BUZON-PARSER-CENSO-FORMATO-1`, `FIN-API-BUZON-ADJUNTO-OMITIDO-RAZON-1`,
   `BUZON-ALERTA-CONSOLE-LINE-1` and siblings): unchanged, outside this repository's own `touches:`.

### A 50 MB body is now capped before it ever reaches `html.parser` (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AI, 2026-12-04)

Closes the follow-up carried forward, unchanged, across twelve sweeps since it was first named by
`-T`'s own census: no provider caps a body's own size before fetching or decoding it, so a hostile or
merely huge message (tens of MB) was held in memory and fed to `texto.html_a_texto`/`html_a_texto_
con_saltos` WHOLE, before either function's own existing truncation to `LIMITE_CARACTERES` (20,000
characters) -- which only runs AFTER the parse. Reasoned there as a bandwidth/memory cost, never a
crash (`html.parser` is linear-time, non-recursive), but never actually measured end to end.

**Fixed here**: `texto.LIMITE_CARACTERES_ENTRADA` (2,000,000 characters -- generous for any real
bank/employer email this connector has ever seen, which run to the tens of KB) caps the INPUT to both
`html_a_texto` and `html_a_texto_con_saltos`, applied before `HTMLParser.feed`, so the parser's own CPU
and the fragment list it builds are bounded regardless of how large the fetched body already was. A new
`texto.entrada_excede_limite` lets a caller check the SAME cap cheaply (a `len` only) to count a
truncation without re-running the parse. `sincronizar.ejecutar_pasada`'s own main conversion path (the
one that actually posts `cuerpo_texto` to Finanzas) counts every truncation under a new `Contadores.
cuerpos_truncados_por_tamano`, surfaced in `registro.linea_resumen` as `cuerpos_truncados_por_tamano=<n>`
only when nonzero -- the same "only shown when it found something" rule every other optional counter
here already follows. The message is never dropped: `cuerpo_texto` still carries a real, truncated
prefix of the body, attachments are fetched and forwarded exactly as before, and `reenviados` still
counts it. Nothing personal -- a count only, never a sender, a subject or a byte of the body.

No schema or migration change (no new on-disk state shape; `Contadores` is in-memory only). No
cross-repo contract or DTO change (the Finanzas wire is unchanged in shape and content: this only bounds
what THIS connector itself parses before building the same `cuerpo_texto` field it always sent). No
customer-facing bytes. All three clear, so this slice merges on green without waiting, inside the
standing deploy go.

Proven by 6 new tests: `tests/test_texto.py` (the input cap distinguishes a normal body from an
oversized one, an oversized body is capped before the parse and finishes in well under 5 seconds for a
20,000,000-character input, a normal body is byte-for-byte unaffected, and `html_a_texto_con_saltos`
applies the same cap) and `tests/test_sincronizar.py` (end to end through a real `GraphClient`: an
oversized HTML body is counted and the message still forwards with its truncated text; an ordinary body
leaves the new counter at 0) and `tests/test_registro.py` (the new counter is absent when zero, shown
when not).

#### Open follow-ups, ranked

1. `FinanzasClient.reintentos_usados` not surfaced in `estado`/`historial.jsonl` (named twice by `-R`,
   unchanged, re-verified against `finanzas.py`/`cli.py` this slice: still tracked, still never read):
   an observability nicety -- how many retries, not whether to alert, which this connector already
   answers.
2. `gmail.py`'s own listing order, still unconfirmed (`BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1`,
   unchanged): the highest-value remaining item needing a real account this slice has no access to.
3. `BUZON-ZOHO-MENSAJE-AUSENTE-1` (unchanged): not buildable without a confirmed error code from a live
   Zoho source or its own docs.
4. Per-message (rather than per-source) isolation tracking (unchanged): would need a new field on each
   of the four providers' own listing calls -- a second, separate change.
5. `zoho.py` never sets `MensajeCompleto.es_html` at all (`-S`, unchanged), the Gmail-and-Zoho `carpetas`
   gap (`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`), `BUZON-GRAPH-ITEMATTACHMENT-EXPAND-CONFIRMAR-1` /
   `BUZON-GMAIL-RFC822-SIN-FILENAME-1`, `BUZON-STATUS-BACKLOG-AUTOMATICO-1`, the nested `message/rfc822`
   gap for Zoho, `BUZON-IMAP-FILENAME-RFC2231-1` (cosmetic), `BUZON-REENVIO-R2-ENDPOINT-SIN-ESQUEMA-1`
   (`-X`, consistency-only).
6. `duna-deploy-buzon`'s missing manual-pass subcommand, the hand-run `entrar` vs scheduled
   `sincronizar` race on `credencial.bin` (`-AA`, not a corruption risk), `BUZON-REENVIO-TOKEN-REVOCADO-
   LIMPIEZA-1` (a ruling), `BUZON-CUENTA-CONNECT-FAILURE-CENSO-1` (cross-repo), `total_diario.json`'s
   UTC-midnight label (`-U`, a ruling), a far-past `Date` header trusted without bound (`-U`, a ruling).
7. Every cross-repo follow-up this file already carries (`FIN-API-BUZON-ADJUNTO-NOMBRE-SANEAMIENTO-
   CENSO-1`, `FIN-API-BUZON-PARSER-CENSO-FORMATO-1`, `FIN-API-BUZON-ADJUNTO-OMITIDO-RAZON-1`,
   `BUZON-ALERTA-CONSOLE-LINE-1` and siblings): unchanged, outside this repository's own `touches:`.

### The Gmail-and-Zoho `carpetas` gap, advanced for Zoho without guessing its API (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS, 2026-12-04)

Carlos, live through the desk, 5 Dec: duna-zoho's own `status` read a long `silencio_info` for
`hola@duna.solutions`, and nobody could tell whether that mailbox was genuinely quiet or this connector
was not seeing its mail, because `zoho.listar_mensajes` calls `messages/view` with no `folderId` at all.

**What this repository's own code, tests, fixtures and notes say about that parameter's effect when
omitted: nothing.** Read end to end -- `zoho.py`, `tests/test_zoho.py`, every docs citation this module
already makes, and this file's own `BUZON-CARPETAS-CONTEO-NO-LEIDAS-1`/`BUZON-ZOHO-DOCS-CONFIRMADOS-1`
entries -- no test here ever exercises more than one folder's worth of rows in one response, and this
client has never implemented, tested or cited any folder-LISTING endpoint (`folderId` is learned only
PER ROW, from `messages/view`'s own response). This is stated plainly rather than guessed, as asked.

Building the literal fuller ask -- enumerate every folder on the account and flag one that is neither
read nor excluded yet holds mail newer than the cursor, `cliente_imap.py`'s own `carpetas_configuradas_
sin_coincidencia` for IMAP -- would require inventing a folder-listing endpoint this repository has never
confirmed exists in any shape, with no network access and no live Zoho mailbox to check it against: the
exact guess the live report asked this slice not to make. **Not built**, named below instead.

**What IS already reachable, at zero extra cost, and is built here:** every row `messages/view` already
returns carries its own `folderId` and `receivedTime`; `ZohoMailClient.carpetas_vistas` now tracks the
newest `receivedTime` seen so far per DISTINCT `folderId`, across the SAME loop that already learns
`folderId` per row. Read generically by `cli.py` (`getattr`, so every other provider -- none has this
concept -- is skipped) and folded into the pass summary / `estado` line (the literal same string, since
`estado.json` persists exactly what the pass summary prints) as `zoho_carpetas_vistas=<n>`, ONLY when `n`
is more than 1 -- the one thing this data can prove outright (this call reaches more than a single
default folder, at least sometimes); seeing exactly one folder proves nothing either way, so this never
raises a false "all clear" and stays silent on the ordinary, ambiguous case. Separately,
`_obtener_account_id` already calls `GET /api/accounts` and silently keeps only `cuentas[0]`;
`ZohoMailClient.cuentas_totales` now records the real length of that list, surfaced the same way as
`zoho_cuentas_totales=<n>` only when more than 1 -- directly answering the live report's second question
("also report how many accounts `/api/accounts` returned whenever it is more than one") without any new
call. A single-folder, single-account mailbox -- the ordinary case -- has a byte-identical pass summary
to before this slice.

No schema or migration (no on-disk shape changes; both new fields are in-memory provider attributes,
read generically the same way `reintentos_usados`/`carpetas_uidnext` already are). No cross-repo contract
or DTO change (the Finanzas wire is untouched; these two counts are internal, printed and persisted only
in this connector's own operator-facing `estado`/journal text). No customer-facing bytes in the
cross-repo sense -- this repository has no product or UI; this is the same operator-console-text category
`BUZON-CARPETAS-CONTEO-NO-LEIDAS-1` and `-AI`'s own counters already were. All three clear, so this slice
merges on green without waiting, inside the standing deploy go (`ORCH-CARLOS-DELEGATES-TIER-1-1`).

Proven by 14 new tests: `tests/test_zoho.py` (6 -- `cuentas_totales` for one account, for more than one
without changing WHICH account is read, and `None` before any pass runs; `carpetas_vistas` holding the
newest time for one folder across several rows, holding more than one folder when rows actually carry
different `folderId`s, and never counting a folder whose only row was older than `desde`),
`tests/test_registro.py` (5 -- both new fields absent at 0 or 1, present and correctly ordered above
`reintentos=` when more than 1), `tests/test_cli.py` (3 -- end to end through `_ejecutar_una_fuente`
with a fake Zoho-shaped provider: either field alone, and neither field for the ordinary one-folder,
one-account case).

### A malformed R2 endpoint now fails at config load, not deep inside a pass (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AT, 2026-12-05)

Carlos, through the desk: keep every queue moving. This dispatch's own census re-verified every item on
`-AS`'s own ranked list against the code, item by item: the Zoho folder-enumeration item was explicitly
off limits (needs a scope this connector's token does not hold); `gmail.py`'s listing order, `zoho.py`'s
missing `es_html`, and `BUZON-ZOHO-MENSAJE-AUSENTE-1` all still need a live account or confirmed docs
this worker has no access to; the no-trusted-key `Date`-header gap is a ruling outside this repository's
own `touches:`. **None of the mail-loss or silent-stop tier was buildable this round** -- the first time
that tier has been genuinely empty rather than merely unpicked.

One item from the operator-clarity/consistency tier was real and buildable with no live account, no
cross-repo change and no schema: `config.py`'s `_reenvio_r2_desde_entorno` validated every other
URL-shaped group member by SHAPE (`BUZON_CUENTA_URL`'s own `_validar_url_cuenta`, `BUZON_FINANZAS_URL`'s
own loopback check) except `BUZON_REENVIO_R2_ENDPOINT` itself -- named as a real, if low-value, gap by
four separate sweeps (`-X`, `-AE`, `-AF`, `-AG` and others) without ever being picked up. A malformed
value was never silent (`r2.py`'s own first real HTTP call still fails loudly), but only once a
`reenvio` source's own pass actually reached it -- later, and inside a run, rather than at startup where
every other URL-shaped setting here already fails.

**What changed:** `_validar_url_cuenta`'s own scheme/hostname check (http:// or https://, a real
hostname -- R2 is a separate service, not this connector's own loopback peer, so no loopback requirement
either) is now shared as `_validar_url_http_o_https`, and `_reenvio_r2_desde_entorno` applies it to
`BUZON_REENVIO_R2_ENDPOINT` the same way `_cuenta_desde_entorno` already applies it to
`BUZON_CUENTA_URL`. A deployment with a working endpoint sees no change at all; one with a typo'd or
schemeless endpoint now learns that by name at `Config.desde_entorno`, before any pass ever starts,
instead of from a `reenvio` source's own mid-pass failure.

No schema or migration (no on-disk shape changes). No cross-repo contract or DTO change (`finanzas.py`,
`cuenta.py` and the Finanzas wire are untouched; this validates a setting this connector already reads
for itself). No customer-facing bytes in the cross-repo sense -- this repository has no product or UI;
the new `ConfigError` message is the same operator-facing category every other named variable error here
already is. All three clear, so this slice merges on green without waiting, inside the standing deploy
go (`ORCH-CARLOS-DELEGATES-TIER-1-1`).

Proven by 2 new tests in `tests/test_config.py`: `test_reenvio_r2_endpoint_con_esquema_invalido_se_
rechaza` (an `ftp://` URL, a bare string with no scheme, and an empty string, each rejected by name) and
`test_reenvio_r2_endpoint_https_es_aceptado` (a real `https://` endpoint still builds unchanged).

Separately, re-verified against the code: the "`duna-deploy-buzon`'s missing manual-pass subcommand"
line several earlier censuses carried forward was stale -- `BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AK`
already added `pasada [--aplicar]` to `deploy/host/duna-deploy-buzon` (confirmed: `grep pasada
deploy/host/duna-deploy-buzon` finds the subcommand, its usage line and its dispatch entry), and
`-AR`'s own list -- taken right after `-AK` merged -- had already dropped it correctly. It is removed
from the list below rather than carried forward a further time.

### An IMAP attachment's real name, lost under RFC 2231, is no longer "adjunto" (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-C, 2026-12-09)

`BUZON-IMAP-FILENAME-RFC2231-1` (named by `-G`, carried forward unpicked across a dozen censuses as
merely cosmetic): `cliente_imap.py`'s own BODYSTRUCTURE `FILENAME`/`NAME` read matched only the plain,
unencoded parameter key -- an RFC 2231 extended value (`FILENAME*`) or continuation (`FILENAME*0*`,
`FILENAME*1*`, ...), the real shape a sender uses for a non-ASCII attachment name (a `ñ`, a `ç`, a `€`,
the ordinary case for a Spanish-language bank or employer statement), was never matched at all -- the
bytes were always fetched and forwarded, but the real name was silently replaced by the generic
`"adjunto"`. `_parametro_rfc2231` now reads all three shapes (plain, single extended, continuation),
reused for both the Content-Disposition `FILENAME` and the Content-Type `NAME` fallback. No schema
change, no cross-repo change, no live account needed.

### This census itself was stale: the Zoho RFC 2231 item above was already disproven, never corrected here (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-E, 2026-12-09)

Item 6 immediately above (`-C`'s own closing census, "New, named here: `zoho.py`'s own `obtener_mensaje_
completo` has the identical RFC 2231 filename gap...") was disproven the very next slice,
`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-D`: `zoho.py`/`gmail.py`/`graph.py` all read an already-decoded
JSON field for an attachment's name (`attachmentName`/`filename`/`name`), never a raw MIME header, so
there is no RFC 2231 parameter anywhere in them to decode in the first place -- a regression test
(`tests/test_zoho.py::test_attachment_name_pasa_intacto_nunca_tratado_como_parametro_rfc2231`) now locks
that invariant in. `-D`'s own `DECISIONS.md` entry corrected its ranked list accordingly, but this file's
copy of that list (added by `-C`'s own ledger commit, `2f6a858`) was never touched by `-D` and was left
naming a non-bug as "new, buildable" -- exactly the risk `-D` built that regression test to guard
against, just one level up: a future worker reading ONLY this file, not `DECISIONS.md`'s full history,
would have been sent after the same non-existent gap. Fixed here by rewriting the list below from
`DECISIONS.md`'s own current, most-recent census (`-D`'s own tail) rather than patching this file's
stale copy in place -- the same four cross-repo items `-D` carries (`BUZON-VARIAS-PERSONAS-1`'s #1/#2/#4,
`BUZON-RELEE-ULTIMO-1`'s #2, `GATE-RELATED-TRANSITIVO-BUZON-1`'s #2) were never in this file's own list
at all before now. No code changed; this is a documentation-accuracy fix only, verified against the
source files it names (`zoho.py`, `gmail.py`, `graph.py`, `cursor.py`, `scripts/gate.py`) and against
`DECISIONS.md`'s own tail, not transcribed from any single sentence.

#### Open follow-ups, ranked

1. `BUZON-VARIAS-PERSONAS-1`'s own follow-up #1 (Finanzas must accept `X-Duna-Asercion` before the switch
   is useful at all) and #2 (the Cuenta Duna JSON shapes are unverified against `../cuenta/duna-cuenta-
   api`'s own merged code): cross-repo, outside this repository's own filesystem access either way.
2. `BUZON-RELEE-ULTIMO-1`'s own follow-up #2 (Finanzas' own `id_externo` dedupe reliability is unverified
   from this repository): cross-repo, outside this repository's own filesystem access.
3. `BUZON-VARIAS-PERSONAS-1`'s own follow-up #4 (the per-person Cuenta heartbeat sends one POST per other
   person per pass, no batching): a scale question with no evidence yet it matters.
4. `GATE-RELATED-TRANSITIVO-BUZON-1`'s own follow-up #2 (`scripts/gate.py` itself is not a graph node in
   its own `related` selection): dev-tooling hygiene, and `scripts/` is not in most slices' own `touches:`.
5. The Gmail-and-Zoho `carpetas` gap's own FULLER ask -- enumerate every Zoho folder (not only the ones a
   pass's own rows happen to mention) and flag one neither read nor excluded that holds mail newer than
   the cursor: needs a folder-listing capability this client has never had and this repository has never
   confirmed exists in any particular shape. Needs either a live Zoho mailbox or a docs-confirmed
   endpoint before it can be built without guessing; the Gmail half of this same gap is unchanged too.
6. `gmail.py`'s own listing order, still unconfirmed (`BUZON-CHECKPOINT-ORDEN-NO-ASCENDENTE-1`,
   unchanged): the highest-value remaining item needing a real account this repository has no access to;
   the live, mid-pass checkpoint that follow-up already built bounds the cost of a wrong guess either way.
7. `zoho.py` never sets `MensajeCompleto.es_html` at all (`-S`, unchanged, re-confirmed absent by `grep -n
   es_html src/duna_buzon/zoho.py` returning nothing): whether Zoho's own REST API ever returns
   genuinely plain, un-normalised content still needs its own documentation-confirmed answer, never guessed.
8. `BUZON-ZOHO-MENSAJE-AUSENTE-1` (unchanged): not buildable without a confirmed error code from a live
   Zoho source or its own docs.
9. A `Date` header whose object key carries no trusted timestamp to bound against at all (the one piece
   of the far-past-bound follow-up still real after `-AL`'s own fix): rare (needs a forward whose own
   storage key is itself malformed), a ruling outside this repository's own `touches:`, unchanged.
10. `BUZON-GRAPH-ITEMATTACHMENT-EXPAND-CONFIRMAR-1` / `BUZON-GMAIL-RFC822-SIN-FILENAME-1` /
    `BUZON-STATUS-BACKLOG-AUTOMATICO-1` / the nested `message/rfc822` gap for Zoho / the
    `duna-deploy-buzon status` systemctl/file-drift line-prefix ambiguity named by `-AM` (cosmetic) (all
    unchanged): need a live account, a real forward, or are cosmetic.
11. The hand-run `entrar` vs scheduled `sincronizar` race on `credencial.bin` (`-AA`, not a corruption
    risk), `BUZON-CUENTA-CONNECT-FAILURE-CENSO-1` (cross-repo) (both unchanged).
12. Every cross-repo follow-up this file already carries (`FIN-API-BUZON-ADJUNTO-NOMBRE-SANEAMIENTO-
    CENSO-1`, `FIN-API-BUZON-PARSER-CENSO-FORMATO-1`, `FIN-API-BUZON-ADJUNTO-OMITIDO-RAZON-1`,
    `BUZON-ALERTA-CONSOLE-LINE-1` and siblings): unchanged, outside this repository's own `touches:`.

**Closed, disproven, not carried forward from this file's own prior copy of this list**: "`zoho.py`'s own
`obtener_mensaje_completo` has the identical RFC 2231 filename gap `-C` closed for IMAP" -- see the
dated section immediately above this list. `BUZON-IMAP-FILENAME-RFC2231-1` stays removed, closed by
`BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-09-C`.

## Gate

```
uv run pytest
```
