# duna-buzon

The mailbox connector. It reads mailboxes READ-ONLY -- Carlos's own Hotmail through Microsoft Graph,
plus every source a person connects through Cuenta Duna (Gmail, Microsoft, Zoho, or a private
forwarding address) -- and posts the financial items it finds to Duna Finanzas' inbox, buzon-v1:
`POST http://127.0.0.1:8010/buzon/entradas`. Every source still belongs to the one person configured
by `BUZON_CUENTA_SUB`, posting with that person's own `FINANZAS_BUZON_TOKEN`, UNLESS
`BUZON_VARIAS_PERSONAS` is turned on (`BUZON-VARIAS-PERSONAS-1`, off by default): then a pass also
serves every OTHER Finanzas Personal user Cuenta Duna lists, each posting under their own short-lived
Finanzas assertion, never the configured person's own token -- see `runbooks/varias-personas.md`. It
runs on `duna-prod-1` as `duna`, with nothing exposed to the internet. See `README.md` for the shape
and `deploy/host/README.md` for the operator steps.

## Gate

One command, no network beyond what `uv` itself needs to resolve packages from PyPI. Every test fakes
Graph and Finanzas with `httpx.MockTransport` and fakes MSAL behind a seam (`auth.py`'s
`construir_app`) -- nothing in this suite reaches the internet, a real Microsoft account, or a real
Finanzas instance.

While a slice iterates, run only the tests related to what changed, never the whole suite
(`GATE-CHANGED-ONLY-BUZON-1`, Carlos's go on 8 Dec 2026: *"should every product run only the related
tests while working, and the full suite once before merging? ... Yes, do it."*):

```
uv run python scripts/gate.py related --base main
```

This prints every file changed since `--base` (committed since it diverged, plus anything uncommitted),
the test files it selected, and names by path any changed `src/duna_buzon/` module that selection found
no related test for. Selection is: the module's own `test_<module>*.py` files, any test file whose
imports statically reach that module, and any test file itself changed (the slice's own repro and new
tests). "Reach" is transitive, resolved once per run over an import graph built statically (`ast`, never
importing the code) across this repository's own `src/` and `tests/` packages -- a test that reaches
the changed module only through a local test helper, a conftest fixture (every test under a conftest's
own directory counts, since pytest applies every ancestor conftest implicitly), or a chain of `src/`
modules that import each other is still selected, not just a test's own direct imports
(`GATE-RELATED-TRANSITIVO-BUZON-1`, closing the one-hop gap `GATE-CHANGED-ONLY-BUZON-1` left open). A run
that selects nothing for a changed module is not a pass -- it says so and exits non-zero instead of
silently running everything.

Once, on the final tree, before merge, run the full gate:

```
uv run python scripts/gate.py full --if-not-green-on-this-tree
```

The merge still requires it green. A full gate already green on this exact, clean tree is not re-run --
the runner records `{tree, date, counts}` in `.gate-out/last_green.json` (gitignored) the first time it
passes clean, and `--if-not-green-on-this-tree` exits 0 at once when the current tree matches; a dirty
tree, or a tree that does not match, always runs -- except that a clean tree whose only difference from
the recorded one is `DECISIONS.md` and/or `README.md` (the ledger entry a green gate is always followed
by) still counts as a match, by path, never by content, so a rename of either file still runs
(`GATE-CHANGED-ONLY-LEDGER-PATHS-BUZON-1`). The plain, unconditional full run (equivalent to the
old gate, and what the above falls back to when there is no matching record) is:

```
uv run pytest
```

## Invariants (this repository's own, never relaxed by a later slice)

1. **The mailbox is read-only.** Every call this program makes to Microsoft Graph is a GET --
   `src/duna_buzon/graph.py`'s `GraphClient` has no `post`/`patch`/`delete` method anywhere in it, by
   construction, and `tests/test_graph.py::test_todas_las_llamadas_a_graph_son_get` proves it from the
   outside. No move, delete, flag, mark-read, or send, ever.
2. **Logs say counts, never content.** `src/duna_buzon/registro.py`'s one summary line per pass carries
   only integers. No sender, subject, body, filename, attachment byte, token, cache, or Graph message id
   is ever printed or logged anywhere in this codebase --
   `tests/test_registro_marcador.py::test_el_marcador_no_aparece_en_stdout_ni_en_los_logs` proves it with
   a unique marker planted in all four of those places at once.
3. **Finanzas is reached over loopback only.** `src/duna_buzon/config.py`'s `Config.desde_entorno`
   refuses any `BUZON_FINANZAS_URL` that is not an `http://` URL on `127.0.0.1`/`::1`/`localhost` --
   before this program ever builds an HTTP client.
4. **Which messages get forwarded is DATA, not code.** `src/duna_buzon/reglas.py` holds the matching
   logic; `$BUZON_DATOS/reglas.json` holds every real sender, bank, and employer name. No real address,
   domain, or name belonging to a real person or institution ever appears in this repository's own
   source, tests, or commit history ("template, not tenant") -- `deploy/reglas.example.json` ships only
   generic placeholders.
5. **The token cache and the cursor are the only state on disk, and both are protected.**
   `$BUZON_DATOS/cache.bin` is AES-256-GCM-encrypted under `BUZON_CLAVE_CIFRADO` (`src/duna_buzon/
   cripto.py`), a fresh nonce every write; the data directory is mode 0700 and every file in it is mode
   0600 where the OS supports that (skipped, with a reason, on Windows). The cursor
   (`$BUZON_DATOS/cursor.json`) never advances past a message a pass could not finish because of a
   failure -- only past one that was stored or deliberately, permanently skipped.
6. **A missing environment variable is named, never its value.** `src/duna_buzon/config.py`'s
   `ConfigError` always names the variable; no caught exception anywhere in this codebase prints a
   secret's value.
7. **A `meta` field over its wire cap is never silently sent.** `src/duna_buzon/limites.py` holds
   buzon-v1's three `meta` caps (`id_externo`, `remitente`, `asunto`), mirrored from Finanzas
   (`BUZON-TOPES-META-1`). `asunto` is truncated to its cap, never skipped -- a receipt with a long
   subject is still a receipt. `id_externo` and `remitente` are never truncated, because truncating
   either would break idempotency or attribution; a message over either cap is skipped BEFORE posting,
   counted, and the cursor advances past it, exactly like a 413/422 skip from Finanzas itself.

## Tier 1 (a change here needs the investigation-first discipline)

- `src/duna_buzon/auth.py` -- sign-in and the encrypted token cache.
- `src/duna_buzon/reglas.py` -- the selection rules (which messages get read and forwarded at all).
- `src/duna_buzon/finanzas.py` -- the Finanzas client (the wire is Finanzas' own contract; read it at a
  ref in `../finanzas/duna-finanzas-api` before changing anything here).
- `src/duna_buzon/limites.py` -- the wire's own `meta` field caps, mirrored from Finanzas; read it at a
  ref in `../finanzas/duna-finanzas-api` before changing a cap here.
- `deploy/host/` -- the root-owned entry script and its sudoers fragment.
