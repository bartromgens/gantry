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

- **Backups stay on the VPS for now (Bart's decision)**, in `/srv/backups/<project>/`, mode 700. They cover bad migrations and accidental deletes, but not the loss of the VPS, and a reinstall of the VPS (as in the rebuild test) wipes them. `BACKUP_HOOK` in `backup.sh` is the place for an off-box copy later.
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
- **Phase 4 merged** (PR #8). Telemetry runs every 3 hours from the gantry repo.
- **Scenario 08 (restore) passed:** the canary's dump restores into a scratch database with 11 tables and the same data as the live database (one user, no notes).
- **Scenario 07 (app stopped) passed, about 3 minutes of downtime:** stopping `canary-web-1` made the site return 502; one telemetry run opened #9 (`/healthz` failing) and #10 (container exited); the canary's `ops.yml restart` brought the app back on the same version (`/healthz` 200); the next telemetry run closed both issues with "Resolved". This also exercised the `ops.yml` caller, the restricted telemetry key, and the open-and-close issue logic against the real server.
- **Scenarios 01–06 not run (Bart's decision: not all are needed).** Phase 4's exit criterion "every scenario produces its expected outcome" is therefore only partly met. The pieces they would test are covered in part by the first real deploy, the unit tests, and the failures that actually happened (the deploy-script and `restore.sh` stdin bugs, and the telemetry installer incident). The runbooks stay in `scenarios/` for when a change to the pipeline needs them. Scenarios 02–04 (broken deploys) are the most valuable to run before relying on the pipeline for a real project.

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
- **Review run on PR #12, first attempt:** the OIDC trick for finding gantry's own commit, the merge-gate App token, and the checkout of gantry's private scripts all worked. Two bugs: the review job ran `git fetch` without credentials (the checkout keeps none), and the publish job's checkout of `.gantry.yml` used a default token that has no repository access in that job. Both failed closed: no `ai-review` status was set, so nothing could merge. Fixed by using the history the checkout already fetched, and the App token for the second checkout.
- **GitHub's merge preview was stale after `main` moved:** PR #12's CI kept testing the old `main` after I fixed it, even after closing and reopening the PR. `gh pr update-branch` (a merge commit on the PR branch) forces a fresh preview. This only happens when `main` changes while a PR is open.
- **First end-to-end run: eval ticket 01 reached production.** Label (18:16 UTC) to a verified deploy (18:41): the agent opened PR #12 in 3m21s (23 turns, $0.20 at API rates), CI passed, the Opus review approved in 50 seconds (round 1, one minor and one nit finding, not blocking), the merge gate squash-merged it as `gantry-merge-gate`, and the deploy's guard, `/healthz` check and smoke tests passed on `claude[bot]`'s commit `6e2b457`. Five pipeline fixes were needed along the way; none were the agent's mistakes. Recorded in `evals/results.csv`.
- **First rework dispatch (canary PR #13, the planted-bug PR):** the review caught the planted `AllowAny` leak in round 1 (two blocking findings: the leak, and tests that lock it in), set `ai-review` to failure as the merge-gate App, and dispatched the agent, whose gate accepted the App as the actor. The rework run then failed in its prep step because `gh api --paginate --slurp` cannot be combined with `--jq`. Fixed by slurping into a file and selecting the review in Python, and the agent now reads only review comments written by the merge-gate App. The bias to avoid: the PR description must not tell the reviewer it is a test (it did for a few minutes, before any review ran, and was removed).
- **Rework loop tested end to end (canary PR #13, scenario "planted bug the reviewer should catch").** Bart's PR added `GET /api/notes/stats/` with `AllowAny` and tests that only called it logged out. Round 1: the reviewer, with no hint, requested changes with two blocking findings (the leak, and tests that lock it in) plus a minor and a nit, and `ai-review` went to failure. The review dispatched the author agent as the merge-gate App; its rework run (2m40s, after the prep-step fix) fixed all four findings, changed the existing tests on purpose and said why, and replied on the PR. Round 2: CI passed, the reviewer approved, the merge gate squash-merged as `gantry-merge-gate`, the deploy verified, and an anonymous request to the endpoint now gets 403 in production. Verified: the dispatch actor check, the review-comment selection, the round counting (round 2 of 3), and the stale-preview-free CI on the agent's push.
- **Phase 5 status:** the agent, review, rework and merge-gate paths all ran for real; one eval ticket (01) is recorded. Not run: ticket set 02-10 for timing, and the protections test (Bart: not needed). Not covered without branch protection: another identity merging or pushing to `main` (it would not deploy).
- **The verdict is now a formal GitHub review (Bart's request).** `review_verdict.py` submits it as the merge-gate App with `APPROVE` or `REQUEST_CHANGES`, an inline comment for each finding whose file and line fall inside the diff (found by parsing each file's patch, tested on a real GitHub patch), and the full table in the review body; a refused review falls back to a plain comment. Round counting reads reviews and fallback comments, and the agent's rework step takes the newest of either from the App. The `ai-review` status is unchanged and still what the merge gate trusts. A later review by the App replaces its earlier one in GitHub's review state.
- **The gate now honours formal reviews (Bart: a PR must not merge while "changes requested" is set).** Checked first: all three PRs the gate has merged had `ai-review` success on their final commit, and on canary PR #14 (the only one with formal reviews) the latest review was APPROVED, with the earlier CHANGES_REQUESTED still visible in the timeline on the old commit. The real gap was that the gate looked only at the `ai-review` status, so a person's "Request changes" would not have stopped a merge. `reviewers_requesting_changes` takes each reviewer's latest approval, dismissal or request (comments and pending reviews do not count, as on GitHub) and blocks while any is a request. Tested with synthetic reviews and with PR #14's real review history.
- **A second label cancelled the agent (canary issue #19).** Bart added `bug` and then `agent` one second apart. Every label fires its own `issues: labeled` run, all in the concurrency group `agent-<issue>` with cancel-in-progress, so the later `bug` run (which the gate correctly skips) cancelled the earlier `agent` run, and the issue was left with a green run that did nothing. The caller's concurrency group now ends in `run` only for the `agent` label and for dispatches, and in the run id for any other label, so a stray label gets a group of its own. Fixed in the canary caller and in `templates/caller-workflows/agent.yml`. The issue's own bug is real: `/admin` without a trailing slash is caught by the SPA route, because the catch-all only excludes `admin/`.

## 2026-10-25 — Low-risk Renovate PRs merge themselves

- **Through the merge gate, not Renovate's automerge.** Without branch protection, `deploy.yml` only deploys pushes by Bart and the merge-gate App, so a merge by `renovate[bot]` would not deploy.
- **Classified by code, no model** (no API cost, and changelog text never reaches a model). `renovate.json` labels PRs: `update-low-risk` for patch, minor, digest, pin and lockfile maintenance; `update-risky` for a major or a 0.x version (a grouped PR can carry both, and risky wins). `review.yml` gets a `renovate` job (`renovate_risk.py`) that sets the `renovate-low-risk` status once CI is green; the gate then merges when the label, the changed files (dependency manifests and lockfiles only, nothing under `.github/` or in a Dockerfile) and that status all hold, plus every existing check. The gate re-derives the classification itself; the status is its trigger.
- **Stays with a person:** majors, 0.x updates, Docker image and workflow changes (including gantry SHA bumps, which touch `.github/`).
- `minimumReleaseAge: 3 days` in the shared preset, so a compromised release has time to be pulled before it is merged.
- **Open:** a merged bump deploys automatically. Fine for the canary; for real projects consider a pause.
- **Not yet run for real:** unit tests, mypy and actionlint pass; the first live Renovate PR will show whether the labels and the status arrive as expected. Projects pick this up by bumping their gantry SHA and keeping `renovate.json` on the shared preset.

## 2026-11-20 — Projects can pass their own variables to the deploy (`PROJECT_ENV`)

- **Why:** spitsrit needs an NS API key at runtime. `deploy.yml` names its secrets statically, so a project had no way to add one; a secret on the project's repo never reached the server's `.env`.
- **One optional secret instead of named ones.** `PROJECT_ENV` holds `NAME=value` lines; `deploy.yml` appends them to `.env`. No gantry change per project or per key, and projects without it are unchanged.
- **Filtered before anything is sent.** Names the deploy sets itself (`GIT_SHA`, `DATABASE_URL`, `POSTGRES_PASSWORD`, `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, the Sentry names, `SMOKE_USER`) are dropped with a warning, so a project cannot override what the contract guarantees. A line that is not `NAME=value` fails the deploy, and the message names the line number, never its content.
- **Limits:** one line per variable (no multi-line values); a value containing `$` needs single quotes, because Compose interpolates `env_file` values.
- **Rollout:** projects pick it up by bumping their gantry SHA and adding `PROJECT_ENV: ${{ secrets.PROJECT_ENV }}` to their deploy caller.
- **Checked:** pre-commit (actionlint, shellcheck) and the conformance tests pass; the filter ran locally on valid, reserved, malformed and empty input. Not yet run in a real deploy.

## 2026-11-20 — The merge gate lets pure gantry bumps through

- **Why (Bart's decision):** every gantry bump touches `.github/`, so the gate parked all of them as `needs-attention`. In gantry-canary nine Renovate PRs sat open for weeks and the callers drifted onto different gantry commits.
- **The exception is narrow and checked by code.** For a Renovate PR (same-repo branch, author `renovate[bot]`) a changed file is exempt from the protected-path rule only if it is `.github/workflows/<name>.yml`, modified in place, and every changed line is a `uses: bartromgens/gantry/.github/workflows/<x>.yml@<40-hex> # main` line whose counterpart differs only in the SHA (same indent, same workflow, same repo). A new line, a new secret, another action or any other edit parks the PR as before.
- **The new SHA must be on gantry's `main`.** GitHub resolves fork commits by SHA in the parent repo's network, so a SHA alone proves nothing; the gate asks `compare/main...<sha>` and wants `behind` or `identical`.
- **Everything else still applies:** the Renovate low-risk label and status, green CI (the bump PR's CI runs the new gantry version), no changes requested, `--match-head-commit`. `renovate_risk.py` uses the same classification.
- **Rollout is automatic for the gate itself**, but a project only gets it when its own pin reaches a gantry commit that has this change, which is one bump PR to merge by hand.
- **Still with a person:** a bump that also changes a caller file (such as adding `PROJECT_ENV`), and any change to a non-gantry action, Dockerfile, Compose file, Caddyfile or Makefile.
- **The risk Bart accepted:** a merged bump deploys, and gantry's workflows run with the project's secrets. Safety now rests on gantry's own review and `main` history, not on a second look in each project.
- **Checked:** 22 new unit tests (accepted pins, rejected look-alikes and edits, off-main SHAs, mixed PRs); a real canary diff (PR #35, six files) classifies as a pure bump, and a nonexistent SHA is refused. Not yet run in a live merge.

## 2026-11-20 — `new_project.py setup` creates the `agent` label

- **Why:** the author agent starts when an allowed user labels an issue `agent`, but a new repo has no such label, and neither the script nor the spec created it. Found on spitsrit, where the label was created by hand.
- **Change:** `setup` runs `gh label create agent --force` right after the repo exists, so it also fixes existing repos when re-run. Listed in spec.md's repository setup.
- **Checked:** two new tests (new repo, existing repo); 189 tests, ruff and mypy pass. A dry run only logs the step.

## 2026-11-20 — Renovate PRs in subdirectories were never classified low risk

- **Symptom:** spitsrit's four Renovate PRs were green and labelled `update-low-risk`, but none merged. `renovate_risk.py` printed "it changes files beyond dependency manifests: frontend/package-lock.json" and set no status.
- **Cause:** `RENOVATE_FILES` was matched against the full path (`fnmatch("frontend/package-lock.json", "package-lock.json")` is false), so only manifests at the repository root counted. Gantry projects keep them in `backend/`, `frontend/` and `e2e/`, so no project's Renovate PR could ever qualify. The canary's open Renovate PRs show the same.
- **Fix:** match the file name, in any directory. A directory called `package.json` does not make the files inside it dependency files; the test covers that.
- **Checked:** new tests for nested manifests and the directory trick; all tests, ruff and mypy pass. Not yet seen merging a real PR.

## 2026-11-20 — The author agent checks migrations before it finishes

- **Symptom (spitsrit PR #19):** CI failed with "Conflicting migrations detected: 0002_commute_trip_filters, 0002_googleaccount". The Google-login PR (#12) merged while the agent was still working on #19, and both added a `0002` migration. Red CI means no AI review and no merge, and nothing retries, so the PR sat there.
- **Change:** both agent prompts (implement and rework) now say: merge the default branch, run `makemigrations --check --dry-run`, and on a conflict delete your own migration and generate it again on the merged branch (never `--merge`). `git fetch` and `git merge` are allowed for the agent. The same rule is in `templates/AGENTS.md`, and the spec's `make check` runs the migration check, which also catches a missing migration.
- **Checked on spitsrit:** the command exits 0 on a clean graph, without a database and without `settings_local.py`, and exits 1 on two `0002` leaves. Workflow lint and all tests pass.
- **Not checked:** that `git fetch` works inside the agent run. The checkout keeps no git credentials; the action sets up its own token for the push, and fetching should use it, but only a real agent run will show. The prompt tells the agent to say so in the PR description if the fetch fails.
- **Does not reach existing projects by itself:** the prompts do, with a gantry bump. `AGENTS.md` and the Makefile are copies in each project (the Makefile is a protected path), so they need the new line added by hand.
- **Still open:** when CI fails on an agent PR nothing dispatches a rework. A rework on CI failure would close that gap.

## 2026-11-20 — Agent PRs that fail CI or stop merging are repaired, within a budget

- **Why (Bart's request):** a red CI run on an agent PR ended the pipeline (the review only starts after green CI), and a PR with a textual merge conflict gets no CI at all. Both sat there until someone noticed, and nothing could retry them. First seen on spitsrit PR #19.
- **Two triggers, one script (`scripts/agent/repair.py`, plain code):** `review.yml` gets a `repair` job (CI failed on a PR: `workflow_run` conclusion `failure`) and a `conflicts` job (a push to the default branch: look at every open agent PR for one that no longer merges). Both post a repair comment by the merge-gate App and dispatch the author agent. The agent reads that comment as its task, the same way it reads a review: the failing jobs and the end of their logs for a CI failure, a request to merge the default branch for a conflict.
- **Bounded, with no state to lose:** every attempt is one comment starting with `<!-- gantry-repair`, and only comments by the App count, so nobody can forge or erase the count. After `max_repairs` attempts (default 2, per PR, never reset) the PR is labelled `needs-attention`, assigned to Bart and left alone. With the review's `review_rounds`, the whole loop is bounded however often CI fails or main moves.
- **No restarts of a working agent:** a PR whose head has not moved since the last repair comment is skipped, so a push to main cannot cancel a repair in progress (the agent's concurrency group would).
- **Only the agent's own PRs** (`repair_authors`, default `claude[bot]`): Renovate and human PRs are never touched.
- **Untrusted text:** the log goes into the comment inside a code block and the prompt calls it data, like the review and the issue.
- **Rollout:** the `repair` job needs only a gantry bump. The `conflicts` job also needs the new `push: branches: [main]` trigger in the project's `review.yml` caller (updated in the template), which is a protected path, so a person merges it.
- **Checked:** unit tests for the decision (first failure, budget, forged comments, skipped PRs, not-pushed-yet, parking only once), the log trimming, the comment format, and the conflict scan against a fake `gh`; actionlint and all 214 tests pass.
- **Not checked:** a live run. In particular that the merge-gate App may read PRs and dispatch the agent for repairs (it already does both for reviews), and that the agent resolves a real conflict well.
- **Not done:** telling a flaky CI run (a network blip) from a real failure. A repair attempt is spent on both; a plain re-run of the failed jobs first would save the attempt.

## 2026-11-20 — The author agent opens an issue for manual steps

- **Why (Bart):** the Google login PR on spitsrit was merged and deployed, but the button never appeared, because it needs `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in production and nobody was told. The agent had built the flow so that it hides itself when unconfigured, which is sensible, but silent.
- **Change:** the implement prompt has a step before the PR: work out what a person must still do outside the repository (a secret or variable, third-party setup, DNS, an App to install, data), and if there is anything, create one issue "Manual step needed: ..." assigned to the first allowed user, with exact steps and what stays broken until they are done. The PR description has a new "Manual steps" section that links the issue or says `None`. The prompt tells the agent how variables reach production (`PROJECT_ENV`, whose `gh secret set` replaces the whole value) and never to write a value into the issue or the PR. The same rule is in `templates/AGENTS.md`; the PR template has the new section.
- **Permissions:** `Bash(gh issue create:*)`, in implement mode only. No labels are added to the issue; an `agent` label from the agent's token would not start a run anyway, since the gate only accepts allowlisted users as the sender.
- **Checked:** the rendered prompt has every placeholder substituted (assignee `bartromgens`, issue number, branch); actionlint and all 214 tests pass.
- **Not checked:** a live run, and whether the agent's judgement of "what needs a person" is good. Rework and repair runs do not create issues; a new manual step found late has to be raised by the reviewer.

## 2026-11-20 — Denied tool calls are named, and the agent may `git rm` and `git mv`

- **Symptom (spitsrit issue #21, "Create a new favicon and remove the current one"):** the agent run ended with "the agent made no commits". The action log only said `permission_denials_count: 8` after 17 turns, never which calls were refused, so the cause could not be read from the run.
- **Most likely cause (not proven):** the allowlist has no way to delete or move a tracked file, and the ticket asked to remove one. `git rm` and `git mv` are now allowed, as ordinary git operations in the checkout.
- **Diagnostics:** a step after the agent reads the action's saved execution file and lists the refused calls (tool name, plus the command or file path, cut to 120 characters; file contents are never printed). They go into a warning in the log and into the "run failed" comment on the issue, so the next refusal names itself and the allowlist can be fixed from facts.
- **Checked:** the parser on a synthetic execution file (duplicates collapsed, file contents not printed, missing file harmless); actionlint and all 214 tests pass.
- **Not checked:** the real shape of `claude-execution-output.json`; the parser searches it for any `permission_denials` list, which the action's summary line suggests exists. If it prints nothing on the next failure, look at the file's shape first.

## 2026-11-21 — Caller workflows name their runs

- **Why (Bart):** runs started by `status`, `workflow_run` and `workflow_dispatch` all showed only the workflow name, so the Actions tab did not say which PR or issue a run belonged to.
- **Change:** `run-name:` in the agent, review, merge and ops caller templates (`agent: issue #N title`, `agent: rework PR #N`, `review: PR #N title` with the head branch as fallback, `review: repair sweep after push to main`, `merge: <context> <state> on <branch>`, `ops: <action>`). CI and deploy keep GitHub's own titles. Triggers, concurrency, permissions and secrets are untouched.
- **Limits:** expressions have no substring function, so the repair sweep is named by branch (not the first line of the commit message) and the merge fallback is the full SHA.
- **Rollout:** the run-name lives in the callers, so projects get it by adopting the template (a protected path, so a person merges it), not through Renovate's SHA bump.
- **Checked:** actionlint on the templates (placeholder SHA filled in), self-ci checks and tests pass.
- **Not checked:** how the names render in a live Actions tab.

## 2026-12-30 — Projects can change domain

- **Why (Bart):** some projects should move from `*.sandbox.romgens.com` to `*.romgens.com` or their own domain. The pipeline already took the domain from the project's files, but mistakes only showed up as a failed or half-working deploy.
- **Conformance (P2):** the `Caddyfile` must start with the `domain` from `.gantry.yml`. Redirect blocks for other domains may follow. Telemetry reads the file's first word as the domain, so this also keeps monitoring right without changing the collector.
- **Deploy:** a new step stops before anything is copied to the VPS when the domain does not resolve to `DEPLOY_HOST`, so the old domain keeps working.
- **Spec:** section 6.5 describes the move.
- **Limits:** redirect domains are neither checked by the deploy nor watched by telemetry.
- **Not checked:** a live deploy with the new step, and a real move. Project CI does not run the conformance check, so P2 is only enforced where `check.py` is run.

## 2026-12-31 — The latest Claude Code, Sonnet and Opus (issue #39)

- **Why (Bart):** runs stayed on Sonnet 5.5, Opus 5.5 and Claude Code 2.1.310, because the pinned `claude-code-action` decides the version. The 5.6 models need 2.1.354, and even the newest release of the action (v1.0.298) installs 2.1.345.
- **Change:** `agent.yml` and `review.yml` install `@anthropic-ai/claude-code@latest` into `$RUNNER_TEMP` and pass it with `path_to_claude_code_executable`. The model defaults are the aliases `sonnet` and `opus`. A new step writes the version and the model to the job summary.
- **Risk, accepted by Bart:** a bad release or a changed model reaches all projects at once, and nobody here has reviewed the code of `latest`. Changes still go through CI, the AI review and the merge gate. To go back, put a version in the install step and in the `model` defaults.
- **Fallback:** after three failed installs the path stays empty and the action installs its own version, with a warning. The aliases then give the newest models that version knows.
- **Tokens:** the install step runs without `GH_TOKEN` and without the variables to request an OIDC token.

## 2027-01-02 — The deploy no longer waits for the build cache

- **Why (Bart):** changes should be live sooner. In a Landje deploy, writing the build cache took 51 s of the 112 s build job, and the deploy waited for it.
- **Change:** `build.yml` only reads the cache. A new `cache` job in `deploy.yml` builds the image again without pushing it, and writes the cache while the deploy runs. It has no secrets, and if it fails the deploy still succeeds.
- **Why in `deploy.yml`:** callers start the deploy when all jobs of `build.yml` are done, so a job there would still hold it up. This way callers need no change, and projects get it through Renovate's SHA bump.
- **Cost:** about two more runner minutes per deploy. Free in public repos, counted in private ones.
- **Checked:** self-ci checks and tests pass.
- **Not checked:** a live deploy, and that the build after it finds the cache.
