# Gantry project contract

The contract is the interface between a project and gantry's central workflows. A project must satisfy every item. Agents never improvise or loosen it; changes to the contract ship as change instructions in `changes/`.

Each item has an ID. `conformance/check.py` verifies the items marked **checked** and reports failures by ID. Items marked **reviewed** cannot be checked mechanically; CI, the deploy verify step and the AI reviewer cover them.

Run the check with:

```bash
uv run --project <gantry> python <gantry>/conformance/check.py <project-dir>
```

Items that only apply to projects with a frontend are marked *(frontend)*. A project without a frontend sets `frontend: false` in `.gantry.yml` and skips them.

## Layout

| ID | Requirement | |
| --- | --- | --- |
| L1 | `backend/` holds the Django project as a uv project: `backend/pyproject.toml`, `backend/uv.lock`, `backend/manage.py`. | checked |
| L2 | *(frontend)* `frontend/` holds the Angular project with `package.json` and `package-lock.json`. | checked |
| L3 | `e2e/` holds the Playwright project with `package.json` and `package-lock.json`. | checked |
| L4 | `.python-version` at the root. *(frontend)* `frontend/.nvmrc`. Central workflows read versions only from these files. | checked |
| L5 | `Makefile` at the root (see Makefile targets). | checked |
| L6 | `Dockerfile` at the root builds one combined image: Django serves the Angular build. | checked |
| L7 | `docker-compose.yml` runs the full production-like stack for e2e tests and local development: services `db`, `migrate` and `web`. | checked |
| L8 | `docker-compose.prod.yml` (see Production). | checked |
| L9 | `Caddyfile` with the project's site block (see Production). | checked |
| L10 | `.gantry.yml` and `.gantry-version` (see Settings). | checked |
| L11 | `AGENTS.md` under 100 lines, and `CLAUDE.md` as a symlink to it. | checked |
| L12 | `.github/pull_request_template.md` and `renovate.json`. | checked |

## Makefile targets

| ID | Target | Does | Used by |
| --- | --- | --- | --- |
| M1 | `install` | Install all dependencies from lockfiles | CI, agent |
| M1 | `fix` | Ruff fix and format, Prettier write, eslint fix | Agent, pre-commit |
| M1 | `check` | Ruff check and format check, mypy, Prettier check, eslint, `tsc --noEmit`; fails on any issue | CI |
| M1 | `test` | Backend and frontend unit and integration tests; fails when diff coverage is below `diff_coverage` | CI |
| M1 | `e2e` | Start the Compose stack, run all Playwright tests, tear down | CI |
| M1 | `smoke BASE_URL=…` | Run only `@smoke` Playwright tests against the given URL | Deploy verify |

M1 is **checked** for the presence of every target, and **reviewed** for what each does.

## Runtime

| ID | Requirement | |
| --- | --- | --- |
| R1 | `GET /healthz` returns JSON `{"status": "ok", "version": "<GIT_SHA>", "db": "ok"}` with status 200, and a non-200 status when the database check fails. | reviewed |
| R2 | `/healthz` is served by `HealthzMiddleware`, the first entry in `MIDDLEWARE` in `backend/config/settings.py`, so it bypasses `ALLOWED_HOSTS` and `SECURE_SSL_REDIRECT`. Docker health checks and telemetry call it by container hostname over plain HTTP. | checked |
| R3 | The `Dockerfile` declares `ARG GIT_SHA` and exposes it as `ENV GIT_SHA` at runtime. | checked |
| R4 | The container serves on port 8000 and never runs migrations at startup. `python manage.py migrate` works as a one-off command in the image. | reviewed |
| R5 | The image runs as a non-root user and contains no source maps. | reviewed |

## Environment variables

The app reads its configuration from these names only. `backend/config/settings.py` must reference each one marked *settings*.

| ID | Variable | Purpose | |
| --- | --- | --- | --- |
| E1 | `DATABASE_URL` | Postgres connection | settings |
| E1 | `DJANGO_SECRET_KEY` | Django secret | settings |
| E1 | `ALLOWED_HOSTS` | Comma-separated hosts | settings |
| E1 | `SENTRY_DSN` | Sentry DSN (backend and frontend) | settings |
| E1 | `SENTRY_ENVIRONMENT` | Sentry environment, `production` by default | settings |
| E1 | `GIT_SHA` | Deployed commit | settings |
| E1 | `SENTRY_PROJECT` | Sentry project slug, used by the build | |

E1 is **checked**: every *settings* name appears in `settings.py`.

## Production

| ID | Requirement | |
| --- | --- | --- |
| P1 | `docker-compose.prod.yml` sets the Compose project `name` (the deploy uses it as the project name, as in `/srv/<name>`) and has two services. `web`: image `ghcr.io/<owner>/<project>:${GIT_SHA}`, `env_file: .env`, and the external network `gantry`, so the shared Caddy can reach it. `db`: the project's own Postgres (`postgres` or `postgis/postgis` image) with a named volume, the `gantry.backup: postgres` label, and only the project's default network, never `gantry`. Its password comes from `POSTGRES_PASSWORD` in `.env`. | checked |
| P2 | The `Caddyfile` starts with a site block for exactly the `domain` in `.gantry.yml` (no comment or second address before the `{`), which reverse-proxies to the project's container on port 8000. Any further blocks only redirect other domains, such as `www` or a previous one, to it. | checked (first block), reviewed (further blocks) |
| P3 | Secrets reach the server only as `/srv/<project>/.env`, written by the deploy workflow, which also builds `DATABASE_URL` from `POSTGRES_PASSWORD`. No secrets in the repository. A project's own variables (API keys) travel in one optional secret, `PROJECT_ENV`, as `NAME=value` lines appended to that file; the deploy drops names this contract reserves. | reviewed |

## Tests

| ID | Requirement | |
| --- | --- | --- |
| T1 | Playwright smoke tests are tagged `@smoke`; at least one exists. | checked |
| T2 | Smoke tests are read-only or use the `smoke_user` account and clean up its data, finish in under 60 seconds, and cover every core user path, not just page loads. | reviewed |
| T3 | Database migrations follow expand-contract: additive and backward-compatible. Destructive changes ship as a separate, later PR. | reviewed |

## Code quality

| ID | Requirement | |
| --- | --- | --- |
| Q1 | mypy runs in strict mode with the django-stubs and djangorestframework-stubs plugins, configured in `backend/pyproject.toml`. | checked |
| Q2 | *(frontend)* `frontend/tsconfig.json` sets `compilerOptions.strict` and `angularCompilerOptions.strictTemplates`. | checked |

## Settings

| ID | Requirement | |
| --- | --- | --- |
| G1 | `.gantry.yml` contains `review_rounds` (integer ≥ 1), `diff_coverage` (integer 0–100), `frontend` (boolean), and `sentry_project`, `domain` and `smoke_user` (non-empty strings). `domain` is the one hostname the app is served on. `smoke_user` is the name of the secret holding the test credentials, never the credentials. | checked |
| G2 | `.gantry-version` holds the four-digit number of the last applied change instruction, `0000` before any. It is never ahead of the newest change in gantry's `changes/`. | checked |

Example `.gantry.yml`:

```yaml
review_rounds: 3
diff_coverage: 80
frontend: true
sentry_project: canary
domain: canary.example.com
smoke_user: SMOKE_USER
```
