# Failure scenarios

Each scenario breaks the canary or the server on purpose and checks that gantry
reacts as the brief expects. Run them before a gantry release and after any
significant workflow change, one at a time, and record the outcome in
`docs/log.md`.

They run against the real canary at `https://canary.sandbox.romgens.com` and the
test VPS. Every scenario ends with a clean-up step that returns both to normal.

| # | Scenario | Expected outcome | Phase | Last run |
| --- | --- | --- | --- | --- |
| [01](01-ci-blocks-bad-pr.md) | Type error, lint error or failing test in a PR | PR blocked by CI | 4 | not run |
| [02](02-failed-migration.md) | Migration that fails on deploy | Deploy stops before switching; previous version keeps serving; issue opened | 4 | not run |
| [03](03-stale-sha.md) | Image that boots but reports the old SHA | Verify fails, issue opened, Bart notified | 4 | not run |
| [04](04-smoke-fails.md) | Smoke test fails in production | Issue opened, Bart notified | 4 | not run |
| [05](05-disk-full.md) | Disk filled with `fallocate` | Telemetry issue; it closes once the space is freed | 4 | not run |
| [06](06-stale-backup.md) | Backups stale or deleted | Telemetry flags the backup | 4 | not run |
| [07](07-app-stopped.md) | App container stopped | Telemetry flags `/healthz` and the container; `ops.yml restart` recovers | 4 | 2026-10-25: passed |
| [08](08-restore.md) | Restore the canary database from a backup | The restored database has the canary's tables and data | 4 | 2026-10-25: passed |

The phase 5 scenarios (agent, review, merge gate, Seer) are added in phase 5.

Conventions used below:

```bash
H=62.212.79.172          # the test VPS
C=bartromgens/gantry-canary
G=bartromgens/gantry
```

Scenarios that deploy broken code push to the canary's `main`, wait for the deploy,
then fix forward with `git revert`, as a real incident would be handled. Until the
merge gate exists (phase 5), pushing to `main` directly is how a change reaches
production.
