# After a `deploy` that changes the unit's hardening (BUZON-SYSTEMD-ENDURECIMIENTO-1)

`deploy/systemd/duna-buzon.service` now runs under `NoNewPrivileges=`/`ProtectSystem=strict`/
`ReadWritePaths=/srv/duna/data/buzon` and the rest of the directives named in this slice's own
`DECISIONS.md` entry. `deploy` installs the new unit and reloads it like any other change
(`deploy/host/README.md`'s own "Update" section); nothing here needs a separate step.

## Confirming the exposure dropped (read-only)

After `sudo -n /usr/local/sbin/duna-deploy-buzon deploy` reports `duna-buzon.service: actualizada`:

```
sudo systemd-analyze security duna-buzon.service
```

Read-only, changes nothing on the host. Compare the printed `OVERALL EXPOSURE LEVEL` (and the per-check
table above it) against a run taken BEFORE this slice's unit landed, if one was saved -- the exposure
score should drop, and the lines for `ProtectSystem=`, `ReadWritePaths=`, `NoNewPrivileges=`,
`ProtectHome=` and the kernel/cgroup/SUID/personality/address-family checks should each flip from their
old warning to `OK`/a lower weight. Lines `systemd-analyze` itself still flags (it has no directive for
`EnvironmentFile=` secrecy, `TimeoutStartSec=`, or anything this slice did not touch) are expected and
not this check's job.

Then run the usual status check:

```
sudo -n /usr/local/sbin/duna-deploy-buzon status
```

Confirm the timer is `active`, the drift line for `duna-buzon.service` reads `coincide`, and the health
run (`python -m duna_buzon estado` under `systemd-run`) still passes -- that call is a SEPARATE transient
unit (`systemd-run --uid=duna --gid=duna ...`), not `duna-buzon.service` itself. BUZON-SYSTEMD-RUN-
ENDURECIMIENTO-1 (below) now sandboxes this transient unit too, with the same directives, so a failure
here after THAT slice's own deploy is checked the same way its own section says.

## If a scheduled pass starts failing with a permission error

A `Read-only file system` or `Permission denied` from this connector's own writers (never from Python's
own import machinery -- a read-only `/srv/duna/repos/duna-buzon` is expected and harmless: it only means
this process cannot write a `.pyc` bytecode cache, which it does not need to run) means the sandbox is
narrower than this connector's own real write set. Check the failing path with:

```
sudo -n /usr/local/sbin/duna-deploy-buzon registros duna-buzon.service
```

If the failing path is NOT under `/srv/duna/data/buzon`, that is a real bug in this slice's own census
(`DECISIONS.md`'s write-set table) -- file it, do not just widen `ReadWritePaths=` to paper over it. Until
it is fixed, or if the sandbox itself needs to come off entirely while that is worked out, roll back the
unit with the wrapper's own rollback path:

```
sudo -n /usr/local/sbin/duna-deploy-buzon rollback-script
```

`rollback-script` restores the ENTRY SCRIPT and its sudoers fragment from their `.prev` copies -- it does
not touch `/etc/systemd/system/duna-buzon.service` directly. To revert the UNIT itself to the version
before this slice, `git revert` this slice's own commit on `main` (naming the unit file alone) and run
`deploy` again; `deploy`'s own unit-diff step (`deploy/host/README.md`'s "Update" section) installs the
reverted file and reloads it the same way it installed the hardened one. Report the exact failing path
from `registros` either way, so the write-set census in `DECISIONS.md` can be corrected rather than just
widened.

## After a `deploy` that hardens the operator commands (BUZON-SYSTEMD-RUN-ENDURECIMIENTO-1)

`deploy/host/duna-deploy-buzon`'s own six `systemd-run` call sites (`estado`, `alertas`, `carpetas`/
`carpetas-graph`, `fijar-carpetas`, `rebobinar-cursor`) now carry the same sandbox directives
`duna-buzon.service` carries, via one shared array in the wrapper (`PROPIEDADES_SANDBOX_COMUNES`) --
`ReadOnlyPaths=/srv/duna/data/buzon` for the four read-only ones, `ReadWritePaths=/srv/duna/data/buzon`
for `fijar-carpetas` and `rebobinar-cursor`. `deploy` installs the new entry script like any other change
(`autoactualizar`, `deploy/host/README.md`'s own "Update" section); nothing here needs a separate step.

After `sudo -n /usr/local/sbin/duna-deploy-buzon deploy` reports the entry script updated, run the two
read-only checks:

```
sudo -n /usr/local/sbin/duna-deploy-buzon estado
sudo -n /usr/local/sbin/duna-deploy-buzon alertas
```

Both must answer exactly as before this slice -- `estado`'s own per-source lines (or `cursor=none` on a
fresh install), `alertas`' own JSON list (`[]` when nothing is in alerta). If either exits non-zero with a
`Permission denied` or `Read-only file system` message, the sandbox is narrower than that command's own
real read/write set -- roll back immediately with the wrapper's own rollback path:

```
sudo -n /usr/local/sbin/duna-deploy-buzon rollback-script
```

and report the exact failing command and message, so the write-set census in this slice's own
`DECISIONS.md` entry can be corrected rather than just widened. `rollback-script` restores the entry
script (and so this hardening) from its `.prev` copy; it never touches `duna-buzon.service` or any file
under `/srv/duna/data/buzon` itself.
