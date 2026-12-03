# Cloudflare setup for forwarded-mail receipt (BUZON-REENVIO-RECEPTOR-1)

Carlos's own operator checklist, done once by hand in the Cloudflare dashboard/CLI for
`duna.solutions`. Nothing here runs on `duna-prod-1`. See `contracts/reenvio-entrada-v1.md` for the
wire this feeds and `../worker/README.md` for the worker's own layout. Tick each step in order.

## Email Routing

1. Dashboard -> **Email** -> **Email Routing**, zone `duna.solutions`.
2. Add `entrada.duna.solutions` as its own destination subdomain -- never reuse the root, so this
   catch-all can never intercept mail meant for anything else.
3. Enable Email Routing for that subdomain -- Cloudflare adds its own MX/TXT records automatically.

## R2 bucket

4. Dashboard -> **R2** -> **Create bucket**, named `duna-entrada` (must match `worker/wrangler.toml`'s
   `bucket_name`; change both together if ever renamed).
5. **Settings** -> **Object lifecycle rules** -> add TWO rules: prefix `procesados/` expires after 30
   days, prefix `descartados/` expires after 30 days. Add NO rule for `pendientes/` -- it holds unread
   mail, and expiring it would silently destroy a bank message during exactly the kind of outage that
   makes it matter most.
6. **R2** -> **Manage R2 API Tokens** -> **Create API Token**, scoped to this one bucket, Object
   Read & Write. Note the endpoint shown beside it (`https://<account-id>.r2.cloudflarestorage.com`).
7. On `duna-prod-1`, as `duna`, add all four values straight into `/srv/duna/env/buzon.env` by hand
   (mode 0600) -- the SAME technique the first deploy already uses for `BUZON_CLAVE_CIFRADO`
   (`deploy/host/README.md`'s "Operator steps"). `env-set` does NOT apply: it only writes the two keys
   `deploy/host/env-permitidas.json` allows (`BUZON_ENVIAR_ORIGEN`, `BUZON_ENVIAR_ESTADO_CUENTA`), and
   its own hard denylist refuses any key shaped like a secret's name regardless. This host has no
   `secreto-pegar`-style verb either (unlike `CUENTA-HOST-ENV-SET-1`), so all four go in by hand:
   - `BUZON_REENVIO_R2_ENDPOINT`, `BUZON_REENVIO_R2_BUCKET` -- not secret, type them normally.
   - `BUZON_REENVIO_R2_ACCESS_KEY_ID`, `BUZON_REENVIO_R2_SECRET_ACCESS_KEY` -- secrets: paste them
     straight into the open file, never into a shell command or a terminal history.

## Deploy the worker

8. From `worker/`, signed in to the right Cloudflare account: `npm install`, then `npx wrangler deploy`.
   `worker/wrangler.toml` already names the binding and bucket; nothing else needs editing.

## Catch-all rule

9. Dashboard -> **Email** -> **Email Routing** -> **Routing rules** -> **Catch-all address** for
   `entrada.duna.solutions` -> action **Send to a Worker** -> `duna-buzon-entrada`.
10. Leave every OTHER routing rule on `duna.solutions` untouched -- this catch-all is scoped to the
    subdomain from step 2 only.

## Manual test

11. Send a plain email to `test0000000000000000000000@entrada.duna.solutions` from any mailbox Carlos
    controls -- a FIXED, reserved 26-character token (`reenvio.TOKEN_PRUEBA_RESERVADO`), shaped like a
    real one so the worker's own check (`worker/src/token.ts`) accepts it, but buzon refuses to ever
    forward whatever lands under it to Finanzas -- safe to reuse for this test indefinitely.
12. Dashboard -> **R2** -> `duna-entrada` -> confirm a new object under
    `pendientes/test0000000000000000000000/`. Its absence means Email Routing is not reaching the
    worker, or the worker is not writing to the right bucket -- check **Workers & Pages** ->
    `duna-buzon-entrada` -> **Logs**.
13. Confirm NO bounce reached the sending mailbox. This is also the first real test of the worker's own
    untested assumption that leaving a message unforwarded and unrejected truly drops it with no bounce
    (see `../worker/src/index.ts`'s own docstring and this slice's ledger entry) -- a bounce means that
    assumption was wrong and the worker needs a second look before anything real is pointed at this
    address.
14. Once Cuenta Duna has issued a real per-person token, repeat with that token as the local part and
    confirm the object lands in `pendientes/<that token>/` -- the first end-to-end proof a real
    forwarding address works, before Carlos ever gives it to a bank.
