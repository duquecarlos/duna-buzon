# duna-buzon-entrada (Email Routing worker)

The Cloudflare Email Routing worker half of `BUZON-REENVIO-RECEPTOR-1`. It
catches every message addressed to `*@entrada.duna.solutions`, checks the
token shape, and writes the raw message to R2 at
`pendientes/<token>/<timestamp>-<random>.eml`. Nothing else: no reply, no
forward, no bounce except a generic reject for an oversized message.

See `../runbooks/reenvio-cloudflare.md` for the operator steps (Email
Routing, the R2 bucket, `wrangler deploy`, the catch-all rule) and
`../contracts/reenvio-entrada-v1.md` for the wire this worker has to hold on
its side.

## Layout

- `src/token.ts` -- pure helpers (token shape, key naming), no Cloudflare
  bindings, unit-testable on their own.
- `src/token.test.ts` -- vitest tests for `token.ts`.
- `src/index.ts` -- the `email()` handler itself.
- `wrangler.toml` -- the R2 binding (`ENTRADA` -> bucket `duna-entrada`).
  No account id, no secrets.

## Running the tests

This repository's own Python gate (`uv run pytest`, run from the repo root)
never touches this directory -- it has no toolchain for TypeScript. These
tests were written and reasoned through carefully, but **have not been run
in this slice**: the dispatched session that built them had no `npm` grant.
Run them by hand once Node/npm are available:

```
cd worker
npm install
npm run typecheck
npm test
```

## Deploying

Handled entirely by the runbook (`../runbooks/reenvio-cloudflare.md`), which
is Carlos's own operator checklist, not something this program runs for
him. In short: `npm install`, then `npx wrangler deploy` from this
directory, signed in to the Cloudflare account that owns
`entrada.duna.solutions`.
