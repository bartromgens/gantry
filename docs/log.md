# Gantry log

Running log of decisions and problems. Newest entries at the bottom.

## 2026-10-25

- **One combined image per project.** Django serves the Angular build through whitenoise, so each project runs as one container with one health check and one Caddy route. Chosen to keep things simple; splitting into separate backend and frontend images later is a change instruction.
- **Docker Compose + Caddy instead of Kamal.** Zero-downtime deploys and automatic rollback are not needed. Compose is one familiar tool for local, e2e and production; a failed deploy is fixed forward.
- **Migrations run in a one-off container before `docker compose up -d`.** A failed migration stops the deploy while the old container keeps serving.
- **GitHub account `bartromgens`; `gantry` and `gantry-canary` private for now.**

## 2026-10-25 — Phase 1: skeleton

- **`spec.md` is the former `docs/django-drf-angular.plan.md`**, moved rather than copied so there is one source.
- **Contract items have IDs** (L1, M1, R2, …). `conformance/check.py` reports failures by ID, and `contract.md` marks each item as checked or reviewed.
- **New `.gantry.yml` key `frontend`.** The spec already asks whether a project needs a frontend; the key lets conformance skip the frontend items for backend-only projects.
- **Python 3.14** for gantry; 3.15 is still in beta.
- **Ruff runs in pre-commit as a local hook through `uv run`**, so pre-commit and CI use the version locked in `uv.lock`. actionlint and shellcheck come from their pre-commit hook repos, pinned to commit SHAs.
- **Directories for later phases are created when they get content**, not as empty placeholders. The README lists which phase fills each.
- **Renovate needs the Renovate GitHub App installed on `bartromgens/gantry`** (Bart). Whether Renovate updates SHA-pinned pre-commit revs with version comments is still to be verified once it runs.
- **Problem:** pre-commit downloads actionlint (built with Go) and shellcheck on first run, so the first `pre-commit run` needs network access and takes a minute.

## 2026-10-25 — Phase 2: canary

- **Generated `gantry-canary` from `spec.md`**: names `canary` / `canary` / Sentry slug `gantry-canary`, with a frontend. Conformance, `make check` and `make test` pass.
- **`make e2e` not run yet:** Docker is not available in Claude's sandbox. Instead the Playwright suite ran against a production-like local server (Angular build served by gunicorn, Postgres 18) and passed. Bart runs `make e2e`.
- **Spec gaps found and fixed in `spec.md`:**
  - `node --version` writes `v22.x.y`, which breaks the `node:<version>-slim` image tag; `.nvmrc` now holds the major version only.
  - Angular 22 with TypeScript 6 no longer writes `strict` and `strictTemplates`; the spec now sets them explicitly, as contract item Q2 requires.
  - `npm --prefix … exec` keeps the current directory, so the Makefile now `cd`s into `frontend/` and `e2e/`.
  - diff-cover cannot mix Cobertura and lcov, and lcov paths are relative to `frontend/`; the Makefile runs it per report and rewrites the lcov paths. Verified on a branch with an untested change.
  - Login is part of the skeleton, because DRF defaults to `IsAuthenticated`: auth endpoints, `Auth` service, guard and login page.
  - ng-openapi-gen chosen for the API client. DRF is JSON-only so the client has one content type; the schema is written with `manage.py spectacular`, without a running server.
  - Smaller items: `uv init` writes a second `.python-version`; `dj_database_url.config()` warns when `DATABASE_URL` is unset; whitenoise warns about missing directories in tests; factory_boy has no type hints; Vitest coverage needs `@vitest/coverage-v8` and `coverageInclude`; `npm init playwright --no-examples` creates no `tests/` directory.
- **Smoke account:** Playwright reads `SMOKE_USER` as `username:password`. The e2e Compose stack creates the account with `createsuperuser --noinput`; in production it must be created once on the server (phase 3).
- **Placeholder domain** `canary.sandbox.invalid` in the canary's `Caddyfile` and `.gantry.yml` until the sandbox domain is known (phase 3).
- **Node 22** for the canary, the version installed locally; it satisfies Angular 22. Node 24 is the newer LTS; switch with a change instruction later if wanted.
- **`make e2e` failed on Bart's machine**: a local Postgres already holds port 5432. The Compose `db` service now publishes `127.0.0.1:55432` (overridable with `DB_PORT`; 5433 was taken by a second local cluster too), and `web` binds to `127.0.0.1` only.
- **`make e2e` passes** against the full Compose stack on Bart's machine. The image runs as the non-root `app` user, contains no source maps, and has `GIT_SHA` set. Phase 2 exit criteria met.

## 2026-10-25 — Phase 3: pipeline

- **Test VPS** is a Leaseweb VPS at `62.212.79.172` (Ubuntu 24.04, 4 cores, 6 GB). The sandbox domain is `*.sandbox.romgens.com`.
- **Provisioning is a re-runnable script** (`server/provision.sh`, run as root through `server/provision-remote.sh`), not cloud-init, because the VPS already exists. It turns off root and password login only after the admin user has a sudo password, so a run cannot lock Bart out.
- **Public keys are committed** in `server/keys/`: the admin key (Bart's `bart@bart-ultrabook`, taken from the old `server-setup.sh`) and the `gantry-deploy` key.
- **Project Caddyfiles live in `/srv/caddy/sites/`**, not `/srv/<project>/`, so the Caddy container never mounts the projects' `.env` files.
- **The shared Caddy is deployed separately** with `server/deploy-shared.sh` as the deploy user.
- **Workflows read project settings from the project's files**: the deploy takes the project name from the `name` in `docker-compose.prod.yml` (now contract item P1) and the domain and Sentry project from `.gantry.yml`, so callers pass only the host.
- **Source maps go to Sentry by release name** (`--url-prefix '~/'`), not debug IDs: injecting debug IDs would change the JavaScript after it is already in the image.
- **The deploy creates or updates the smoke account** after migrating, from the `SMOKE_USER` secret, so no manual step is needed on a new server.
- **The VPS host key is pinned** through the `DEPLOY_KNOWN_HOSTS` repository variable instead of trusting it on first use in every run.
- **No composite actions yet** (`actions/setup-python`, `actions/setup-node` in the brief's layout): `setup-uv` and `setup-node` are one step each, so a wrapper adds nothing for now.
- **One Postgres container per project instead of a shared instance** (Bart's decision). Each project picks its own Postgres version and extensions, a database failure stays within one project, production matches the e2e Compose stack, and removing a project is `docker compose down -v`. The cost is one Postgres process per project (tens of MB idle). The database joins only the project's network, never `gantry`; the deploy builds `DATABASE_URL` from the `POSTGRES_PASSWORD` secret, so `server/postgres/` and `create-db.sh` are gone. Backups find the databases by the `gantry.backup: postgres` label.
- **First real deploy failed twice.** (1) The frontend source-map export needs both `PYTHON_VERSION` and `NODE_VERSION` build args, because BuildKit parses every `FROM` line even when building one target. (2) The remote deploy script is sent through `ssh … bash -s`, so `docker compose run` swallowed the rest of it from stdin after the migration: no web container, no Caddy reload, and the step still passed. Docker commands now redirect stdin from `/dev/null`, and the step fails unless the script prints its last line.
- **Pushing gantry before the canary matters**: the canary's workflows reference a gantry commit by SHA, and a workflow that references a commit GitHub does not have yet fails with "a workflow file issue".
- **First deploy works end to end** (canary `2f4cbd2`): build, Sentry release, deploy, `/healthz` on the new SHA, production smoke tests, Sentry deploy marker, all green, live at `https://canary.sandbox.romgens.com`.
- **Rebuild test deferred (Bart's decision).** The phase 3 exit criterion "the VPS can be rebuilt from scratch" is not tested: reinstall Ubuntu, run `server/provision-remote.sh` (twice, with `passwd bart` in between), update the `DEPLOY_KNOWN_HOSTS` variable because the host key changes, run `server/deploy-shared.sh`, re-run the deploy workflow. Partial evidence: `provision.sh` ran twice on the live server (setup, then hardening) without problems. Watch the Let's Encrypt limit of 5 identical certificates per week when rebuilding. Do the rebuild when it is needed, or before relying on the server for a real project (phase 8).
- **A manual `caddy reload` on the VPS** while debugging the first deploy meant Caddy already knew the canary's site, so that first successful run did not prove the certificate flow on a clean server.

## 2026-10-25 — Phase 4: break it

- **Backups stay on the VPS for now (Bart's decision)**, in `/srv/backups/<project>/`, mode 700. They cover bad migrations and accidental deletes, but not the loss of the VPS, and a reinstall of the VPS (as in the rebuild test) wipes them. `BACKUP_HOOK` in `backup.sh` is the place for an off-box copy later. The EU-only storage condition I first proposed came from Samotics' policies and does not apply to these personal projects.
- **Backups are found by label, not by name:** every container with `gantry.backup=postgres` is dumped (custom format, checked with `pg_restore --list` before it is renamed into place), so a new project is covered without changing the script. Retention is 14 days, and the newest dump is never deleted.
- **`restore.sh` restores into a scratch database `<db>_restore` by default**; replacing the live database needs `--overwrite-live`.
- **Scripts tested locally** against a throwaway Postgres container: backup, restore into scratch and over live after deleting rows, retention, the refusal without `--overwrite-live`, and the missing-container cases.
- **Notifications: GitHub issues and notifications only (Bart's decision).** Failed deploys already open an assigned issue; telemetry will do the same.
- **Telemetry splits collection from checking.** `server/telemetry/collect.py` (standard library only, for the server's Python 3.12) prints a read-only JSON snapshot; the thresholds live in `scripts/telemetry/telemetry.py` in gantry, where they are unit-tested and change without touching the server. The telemetry SSH key is authorized on the deploy user with `restrict,command=…/collect.py`, so it can run that script and nothing else.
- **Projects are discovered on the server** from `/srv/caddy/sites/*.Caddyfile` (name and domain) and from container labels, so adding a project needs no telemetry configuration.
- **Telemetry issues open in the gantry repo for now**, with the workflow's own `GITHUB_TOKEN`. Issues in each project's repo and the Dependabot alerts check need a GitHub App with access to every repo, which phase 5's merge-gate App can provide.
- **Telemetry runs every 3 hours**, not hourly: the repos are private, so every run costs Actions minutes (about 1 minute per run, roughly 240 minutes a month).
- **A new database is not flagged for a missing backup until it is 30 hours old**, so a new project does not raise an issue before its first nightly backup.
- **Scenario 05 corrected:** `ops.yml prune-images` frees space taken by unused images; it cannot remove a `fallocate` file. The issue closes once the file is removed. Scenario 08 (restore) is added for phase 4's restore exit criterion.
- **Dry runs against the live server:** the collector ran once from `/tmp` (then removed), and the checks on its snapshot found nothing; the live certificate has 89.9 days left.
- **Incident: the telemetry installer deleted the deploy key from the VPS.** `server/deploy-telemetry.sh` passed the public key to the remote shell as an unquoted argument. `ssh` joins its arguments into one string, so the remote shell split the key at its spaces and `$1` was only `ssh-ed25519`. The empty key blob made `grep -vF ""` match every line, so the deploy user's `authorized_keys` ended up holding one broken line. My earlier scratch test missed it because it called bash directly, without the remote shell's word splitting. Effects: deploys, ops and telemetry cannot SSH in until the deploy key is put back with `sudo` as `bart`. The backup cron entry and scripts, installed just before, were not affected. Fix: the key is quoted with `printf '%q'`, the script refuses a key shorter than 40 characters, keeps a `.bak` copy, and aborts if the number of other keys would change. It is now tested through the same word splitting, twice and with a truncated key. Lesson: test scripts that go through ssh with a harness that joins the arguments the way sshd does.
- **`restore.sh` swallowed a piped script's stdin** (found when running it from an `ssh … bash -s` session): its `psql` helper used `docker exec -i`, and docker read the rest of the session. Fixed with no `-i` and `</dev/null` on its other docker calls. `backup.sh` was already safe, checked with two projects in one run from a piped script. Same class of bug as the deploy script; rule of thumb: any `docker` command in a script that can be piped into a shell gets `</dev/null` unless it needs stdin.
- **First real backup and restore on the VPS:** the canary's dump is 31 KB and restores into a scratch database with 11 tables. The scratch database was dropped afterwards.

## 2026-10-25 — Phase 5: agent

- **No branch protection (Bart's decision).** The account has no GitHub Pro, and GitHub refuses branch protection and rulesets on private repos without it. Instead of protection, the merge gate checks every condition in code, and `deploy.yml` now refuses to deploy unless the push to `main` came from Bart or the merge-gate App. That closes the most direct gap: the author agent pushing to `main` and reaching production. What stays open: any identity with write access can still merge or push to `main`; it just will not deploy.
- **`claude-code-action` v1.0.262, in agent mode.** Facts checked against its docs and source: Claude commits and pushes but deliberately does not open PRs; the Claude App cannot change workflow files; agent mode is chosen whenever a `prompt` is given, for any event; bots are refused unless named in `allowed_bots`, and on `workflow_run` the upstream actor is checked too. `--max-turns` and `--max-budget-usd` are both accepted by the CLI (2.1.267).
- **Claude cannot push.** Its tools allow `git add` and `git commit` but not `git push`; the workflow pushes the agent's branch (never the default branch) and opens the PR with the Claude App token from the action's `github_token` output, so CI runs on it.
- **`github.job_workflow_sha` does not exist** (the brief assumed it; actionlint confirms, and `job.workflow_sha` is not defined either). Jobs that need gantry's scripts read the `job_workflow_ref` and `job_workflow_sha` claims from their own OIDC token. Since gantry is private, the checkout uses the merge-gate App token, so the App must be installed on gantry too.
- **The review verdict is enforced in code.** `scripts/agent/review_verdict.py` derives the verdict from the findings (blocking means request_changes, none means approve), so a model that says "request changes" over nits, or "approve" with a blocking finding, does not decide. A missing or malformed verdict sets `ai-review` to error.
- **Only allowed authors are reviewed**, so Renovate PRs (which the gate never merges) cost no API money.
- **Models:** Sonnet 5.5 for the author, Opus 5.5 for the reviewer.
- **A Claude subscription token, not an API key (Bart's decision, because it is cheaper).** The workflows pass `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) and still accept `ANTHROPIC_API_KEY`. Trade-offs: agent runs share the subscription's usage limits with Bart's interactive use, and `--max-budget-usd` does not cap subscription usage, so it is only passed when a budget input is set; turn limits and job timeouts remain the safety nets.
- **Local tests before any run (before the first real run):** 108 unit tests (the verdict rules, round counting, fork and author checks, protected paths, a forged `ai-review` status), and the agent workflow's gate decision, comment filter and PR text, tested with sample events.
- **First agent run (canary issue #9) failed at the push, on a revoked token.** `claude-code-action` revokes its Claude App token in a post step as soon as it finishes, so the workflow's own "push and open the PR" step failed with `Authentication failed`. The fix: Claude pushes (allowed only as `git push origin HEAD:<branch>`) and opens the PR (`gh pr create`) during its run, and the following step only checks the result. The cost is that the App token is in the agent's environment while it runs; see the brief's residual-risk note. Everything before the push worked: the label gate, the checkout, the task files, `make install`, the prompt and Claude's own run.
- **Second agent run: the agent worked, my check failed.** Claude implemented issue #9, pushed `agent/issue-9` and opened PR #12 (authored by the Claude App) in about 3 minutes. The workflow's "Check the result" step then failed because it ran `git fetch`, and the checkout keeps no git credentials (`persist-credentials: false`). It now reads the branch head through the API instead.
- **The first CI run on a clean runner found a bug in the canary and the spec:** `mypy` failed with `import-not-found` for `config.settings_local`, because that file is gitignored. Local `make check` had passed only because the file existed in the working copy. The agent's PR #12 failed CI because of it, not because of anything the agent wrote. Fixed with a mypy override for that one module, in the canary and `spec.md`, and verified with `make check` and `make test` in a clean clone. Lesson, added to the spec: check a new project on a clean clone, as CI sees it.
