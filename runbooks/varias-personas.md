# Serving more than one Finanzas Personal user (BUZON-VARIAS-PERSONAS-1)

Variable NAMES only -- no secret, no real sub, no address lives in this file. See `CLAUDE.md`'s own
first paragraph for the shape, `cli.py`'s own `_ejecutar_varias_personas` for the mechanics, and this
slice's own `DECISIONS.md` entry for why each choice was made.

## What must already be live

Before this switch is ever turned on:

1. **Finanzas' own `POST /buzon/entradas` route must accept the assertion credential** (header
   `X-Duna-Asercion`, no `Authorization`) alongside the bearer token it already accepts -- Finanzas
   builds its side in parallel; this connector's own code is ready, but posting on behalf of anyone
   but the configured person will fail every time until Finanzas deploys its half.
2. **Cuenta Duna's own `GET /servicio/fuentes` (list every person) and `POST /servicio/aserciones`
   (mint a short-lived assertion) must be live** -- `CUENTA-API-FUENTES-CONECTADAS-1` already shipped
   `GET /servicio/fuentes/{sub}` (one person's own sources, already used today); this switch also
   needs the no-`{sub}` listing and the assertions route.
3. If a `reenvio` source belongs to anyone other than the configured person, the Cloudflare steps in
   `runbooks/reenvio-cloudflare.md` must already be done for that person's own forwarding address
   (Cuenta Duna mints the address; this connector never does).

Turning the switch on before (1) is live is harmless but not useful either: a Finanzas that does not
yet accept `X-Duna-Asercion` most likely ignores the header and answers 401 for the missing bearer
token, which this connector classifies as transient, not `usuario_no_existe` -- the exact line each
pass prints is NOT certain (BUZON-PERSONAS-RESPUESTA-RARA-1's own pre-flight check). Either way the
mail simply waits: it stays in `pendientes/<token>/` or its cursor stays put, nothing is lost, and
nothing decides it belongs to `usuario_no_existe` specifically. Keep the switch off until Finanzas'
route is confirmed live.

## Turning it on

Through the existing host command, the same way `BUZON_ENVIAR_ORIGEN`/`BUZON_ENVIAR_ESTADO_CUENTA`
already are (`deploy/host/README.md`'s own "Setting a non-secret env variable"):

```
sudo -n /usr/local/sbin/duna-deploy-buzon env-set BUZON_VARIAS_PERSONAS 1 --aplicar
```

No flag (dropping `--aplicar`) previews the change without writing it. `BUZON_VARIAS_PERSONAS` is not
a secret -- `env-set`'s own allowlist (`deploy/host/env-permitidas.json`) already carries it, pattern
`^(0|1)$`, the same shape as every other on/off switch there.

`Config.desde_entorno` refuses to even start with `BUZON_VARIAS_PERSONAS=1` unless Cuenta Duna is
already configured (`BUZON_CUENTA_URL`/`BUZON_CUENTA_CLIENT_ID`/`BUZON_CUENTA_CLIENT_SECRET`/
`BUZON_CUENTA_SUB`) -- named in the refusal, never a later crash mid-pass.

The NEXT `duna-buzon.timer` run (or a manual `sincronizar`) picks it up; no restart, no redeploy.

## Turning it off

```
sudo -n /usr/local/sbin/duna-deploy-buzon env-set BUZON_VARIAS_PERSONAS 0 --aplicar
```

Every request, file, line and exit code this connector makes goes back to exactly what it was before
the switch was ever turned on, starting with the NEXT pass. Nothing already written to disk is
touched: every other person's own `fuentes/cuenta-<id>/` directory (its cursor, its rules, its
`fuente.json`) stays exactly where it was, simply un-iterated -- turning the switch back on later
resumes every one of them unchanged, never from scratch.

**What happens to waiting mail while it is off:** nothing is lost. A `reenvio` source's own backlog
stays in R2's `pendientes/<token>/`, untouched and unread, for as long as the switch stays off --
R2's own lifecycle rules (`runbooks/reenvio-cloudflare.md`, step 5) never expire that prefix. A
google/microsoft/zoho source simply is not pulled or read at all while off; the provider's own mailbox
keeps the mail exactly as it always does, read again from this connector's own last-seen cursor the
moment the switch goes back on. The one exception is the 30-day retention cleanup
(`BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1`) for a person Cuenta Duna had already REVOKED before the
switch was ever turned on, or while it is off: that clock is tracked per source regardless of the
switch, and a sufficiently old revoked `reenvio` backlog is still deleted by the ordinary cleanup
sweep that already runs every pass.

## What the count line should show

One line, every pass, ONLY while the switch is on (silent otherwise):

```
personas: listados=<n> fallo_pull=<p> fuentes_corridas=<r> sin_reglas=<s> esperando_finanzas=<w> inactivadas=<i> conflictos=<c>
```

- `listados` -- how many people Cuenta Duna returned this pass (never the configured person, who is
  counted separately, in the existing `cuenta: pull ok fuentes=... inactivadas=...` line above it).
- `fallo_pull` -- how many of those people's own `GET /servicio/fuentes/{sub}` failed this pass; their
  sources are untouched, tried again next pass.
- `fuentes_corridas` -- how many other-person sources actually ran this pass (a `reenvio` source with
  no `reglas.json` included -- it still ran, accepting everything).
- `sin_reglas` -- a whole mailbox (google/microsoft/zoho) with no `reglas.json` on disk: never even
  read this pass, not a failure.
- `esperando_finanzas` -- a source whose person has no Finanzas Personal user yet (Finanzas' own 404
  `usuario_no_existe`, or Cuenta's own `sin_acceso`/`persona_no_encontrada` while signing): tried again
  next pass, not a unit failure.
- `inactivadas` -- sources just marked inactive this pass, because their own person is gone from a
  COMPLETE listing, or their own id was simply no longer returned for a person still listed.
- `conflictos` -- a source id Cuenta Duna returned under a DIFFERENT person than the one it already
  belongs to on disk: refused, never run, never reparented (a bug on Cuenta Duna's own side, or two
  people's data colliding, needs a human, not an automatic switch).

A `cuenta rechazo_cliente` line in stderr (Cuenta refusing the `buzon` client itself -- a
misconfigured client id/secret, or an audience Cuenta no longer allows) stops the REST of this path
for the pass and is the one thing in this list that DOES fail the unit (`duna-buzon.timer`/alerting
notices); every other line above is informational only.
