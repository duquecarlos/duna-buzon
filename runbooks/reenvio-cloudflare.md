# Cloudflare setup for forwarded-mail receipt (BUZON-REENVIO-RECEPTOR-1)

Carlos's own operator checklist. Nothing here runs by itself and nothing here
runs on `duna-prod-1` -- this is Cloudflare dashboard/CLI work, done once by
hand, under the Cloudflare account that owns `duna.solutions`. See
`contracts/reenvio-entrada-v1.md` for the wire this whole thing exists to
feed, and `../worker/README.md` for the worker's own layout.

## 1. Add the subdomain to Email Routing

1. Cloudflare dashboard -> the `duna.solutions` zone -> **Email** -> **Email
   Routing**.
2. If `duna.solutions` itself already routes other mail, add
   `entrada.duna.solutions` as its own destination zone/subdomain instead of
   reusing the root -- this keeps the forwarding address space (`<token>
   @entrada.duna.solutions`) separate from every other mailbox on the
   domain, so a catch-all rule here can never intercept mail meant for
   anything else.
3. Enable Email Routing for that subdomain. Cloudflare adds the MX and
   `TXT` records it needs automatically when the zone's nameservers are
   already Cloudflare's own (true for every zone Duna runs).

## 2. Create the R2 bucket

1. Dashboard -> **R2** -> **Create bucket**. Name it `duna-entrada`
   (matches `worker/wrangler.toml`'s `bucket_name` -- change both together
   if you ever rename it).
2. **Settings** -> **Object lifecycle rules** -> add a rule that expires
   objects after 30 days, applied to the whole bucket. This is the only
   retention policy on raw forwarded mail: `reenvio.py` moves an object out
   of `pendientes/` the moment it is processed (to `procesados/` or
   `descartados/`), so anything still sitting in `pendientes/` past 30 days
   already means buzon has not run a pass in a month, and the lifecycle
   rule is just a backstop against letting that silently become unbounded
   storage.
3. Create an R2 API token (Dashboard -> **R2** -> **Manage R2 API Tokens**
   -> **Create API Token**), scoped to this one bucket, with Object
   Read & Write permission. Copy the Access Key ID and Secret Access Key
   somewhere Carlos's password manager keeps them -- they go into
   `duna-prod-1`'s `.env` as `BUZON_REENVIO_R2_ACCESS_KEY_ID` and
   `BUZON_REENVIO_R2_SECRET_ACCESS_KEY` (`env-set`, never typed into a
   shell history or a commit). The bucket's own S3 API endpoint (shown next
   to the token, shaped like `https://<account-id>.r2.cloudflarestorage.com`)
   goes into `BUZON_REENVIO_R2_ENDPOINT`, and the bucket name into
   `BUZON_REENVIO_R2_BUCKET`.

## 3. Deploy the worker

From `worker/`, signed in to the right Cloudflare account:

```
npm install
npx wrangler deploy
```

`wrangler` prompts for the account if more than one is linked to this
login, and for login itself (`npx wrangler login`) if not already signed
in. `worker/wrangler.toml` already names the R2 binding (`ENTRADA`) and
bucket (`duna-entrada`); nothing account-specific lives in that file, so
nothing needs editing before this step unless the bucket was named
something else in step 2.

## 4. Point the catch-all rule at the worker

1. Dashboard -> **Email** -> **Email Routing** -> **Routing rules**.
2. Under **Catch-all address** for `entrada.duna.solutions`, set the action
   to **Send to a Worker** and pick `duna-buzon-entrada` (the name in
   `worker/wrangler.toml`).
3. Leave every OTHER routing rule on `duna.solutions` (if any) untouched --
   this catch-all is scoped to the `entrada.duna.solutions` subdomain only,
   from step 1.

## 5. Manual test

1. Send a plain email to `test-<anything>@entrada.duna.solutions` from any
   mailbox Carlos controls -- the local part does not need to be a real
   token for this first check, only to see the worker run at all.
2. Dashboard -> **R2** -> `duna-entrada` -> check for a new object under
   `pendientes/<the local part you used>/`. Its presence confirms steps 1-4
   all actually wired together; its absence means Email Routing is not
   reaching the worker, or the worker is not writing to the right bucket --
   check **Workers & Pages** -> `duna-buzon-entrada` -> **Logs** for which.
3. Once Cuenta Duna has issued a real per-person token, repeat with that
   token as the local part and confirm the object lands in the SAME place
   -- this is the first end-to-end proof that a real forwarding address
   works, before Carlos ever tells a bank to use it.

**This step is also the first real test of this slice's own untested
assumption** about the Email Routing `email()` handler (see
`../worker/src/index.ts`'s own docstring and this slice's ledger entry): that
leaving a message unforwarded and unrejected truly drops it with no bounce.
If step 5 instead produces a bounce back to the test mailbox for a message
the worker accepted, that assumption was wrong and the worker needs a second
look before anything real is pointed at this address.
