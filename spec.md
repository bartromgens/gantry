# Gantry project spec

How an agent creates a new gantry project: a Django + DRF backend, an Angular + Angular Material frontend, Playwright e2e tests, and one container image deployed with Docker Compose behind a shared Caddy.

The project must satisfy [contract.md](contract.md). Where this spec and the contract disagree, the contract wins. This spec describes intent and conventions; it leaves versions to the official generators.

Ask Bart for these before starting: project name, subdomain, Sentry project slug, and whether a frontend is needed. The GitHub owner is `bartromgens`. Without a frontend, set `frontend: false` in `.gantry.yml` and skip section 3 and the frontend stages of the Dockerfile.

Work through the sections in order, committing after each.

[gantry-canary](https://github.com/bartromgens/gantry-canary) is the reference implementation of this spec. When a step is unclear, look at how the canary does it; its notes model and page are canary-specific and not part of the spec.

## Project Structure

```
<project-name>/
├── backend/                       # uv project (pyproject.toml, uv.lock, .venv/)
│   ├── manage.py
│   ├── config/                    # Django project (settings, URLs, WSGI/ASGI)
│   │   ├── settings.py            # env-driven; imports settings_local.py at the bottom
│   │   ├── settings_local.py.example
│   │   ├── urls.py
│   │   └── wsgi.py
│   ├── api/                       # Django app: API endpoints, healthz middleware
│   └── tests/
├── frontend/                      # Angular project (ng new), .nvmrc
├── e2e/                           # Playwright project
├── Dockerfile                     # combined image: Angular build + Django
├── docker-compose.yml             # production-like stack for e2e and local Postgres
├── docker-compose.prod.yml        # production: app only, on the shared gantry network
├── Caddyfile                      # site block for the shared Caddy
├── Makefile
├── .python-version
├── .gantry.yml
├── .gantry-version
├── AGENTS.md                      # CLAUDE.md is a symlink to it
├── .github/                       # caller workflows, PR template
├── renovate.json
├── .gitignore
├── .dockerignore
├── LICENSE                        # MIT
└── README.md
```

## Versions

Use the latest stable versions of everything, from the official generators. Look versions up; never write them from memory. Pin Docker base images by digest (Renovate keeps them current).

---

## 1. Root-Level Files

- **`.gitignore`**: Python, Node/Angular and IDE ignores, plus `backend/config/settings_local.py`, `.venv/`, `node_modules/`, `dist/`, Playwright reports.
- **`.dockerignore`**: `.git`, `.venv`, `node_modules`, `dist`, `e2e`, `settings_local.py`.
- **`LICENSE`**: MIT, copyright holder "<Project Name>".
- **`README.md`**: short overview and the local development steps (section 8).
- **`.python-version`**: the latest stable Python.

## 2. Backend: Django + DRF

### 2.1 Create the project

```bash
uv init --app --no-readme backend
cd backend
uv add django djangorestframework drf-spectacular dj-database-url "psycopg[binary]" whitenoise gunicorn sentry-sdk
uv add --dev ruff mypy django-stubs djangorestframework-stubs pytest pytest-django pytest-cov factory-boy diff-cover
uv run django-admin startproject config .
uv run python manage.py startapp api
```

- Remove the `main.py` that `uv init` creates, and the `backend/.python-version` it writes; the root `.python-version` applies.
- Annotate `main()` in the generated `manage.py` with `-> None`, for mypy strict.

### 2.2 Settings pattern

Production configuration comes from the contract's environment variables. Local development overrides it with `settings_local.py`, which is gitignored and never exists in an image.

In `config/settings.py`:

- `SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")`. Django refuses to start with an empty key, so a missing secret fails loudly.
- `DEBUG = False`.
- `ALLOWED_HOSTS` split from the comma-separated env var; `CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS]`.
- `DATABASES` parsed from `DATABASE_URL` with `dj_database_url.parse(..., conn_max_age=600)`, and `{}` when it is unset. (`dj_database_url.config()` logs a warning on every command when the variable is unset, as in local development.)
- `GIT_SHA = os.environ.get("GIT_SHA", "dev")`.
- `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`, secure session and CSRF cookies. Caddy redirects HTTP to HTTPS, so `SECURE_SSL_REDIRECT` stays off.
- `INSTALLED_APPS`: add `rest_framework`, `drf_spectacular`, `api`.
- `MIDDLEWARE`: `api.middleware.HealthzMiddleware` first, then whitenoise right after `SecurityMiddleware`.
- Whitenoise: `STATIC_ROOT = BASE_DIR / "staticfiles"`, `CompressedManifestStaticFilesStorage`, and `FRONTEND_DIST = BASE_DIR / "frontend_dist"` served at `/` through `WHITENOISE_ROOT` (only when the directory exists, so development and tests don't warn) with `WHITENOISE_INDEX_FILE = True`.
- DRF: `DEFAULT_SCHEMA_CLASS` from drf-spectacular, `SessionAuthentication`, `IsAuthenticated` as the default permission, page-number pagination. JSON only: `JSONRenderer` and `JSONParser` as the only renderer and parser (this keeps the generated client to one content type), and `TEST_REQUEST_DEFAULT_FORMAT = "json"`.
- Sentry: `sentry_sdk.init(dsn=SENTRY_DSN, environment=SENTRY_ENVIRONMENT, release=GIT_SHA, traces_sample_rate=0.1)` when `SENTRY_DSN` is set.
- At the **bottom** of the file, import overrides:

```python
try:
    from .settings_local import *  # noqa: F401 F403
except ImportError:
    pass
```

**`config/settings_local.py.example`** (committed):

```python
import dj_database_url

DEBUG = True
SECRET_KEY = "change-me-to-a-random-secret-key"
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
DATABASES = {"default": dj_database_url.parse("postgres://app:app@localhost:55432/app")}
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
```

### 2.3 API app

- **`api/middleware.py`**: the contract's `/healthz`. It answers before any other middleware, so it skips the `ALLOWED_HOSTS` check that internal checks by container hostname would fail.

```python
from collections.abc import Callable

from django.conf import settings
from django.db import connection
from django.http import HttpRequest, HttpResponse, JsonResponse


class HealthzMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.path != "/healthz":
            return self.get_response(request)
        try:
            connection.ensure_connection()
            db = "ok"
        except Exception:
            db = "error"
        return JsonResponse(
            {"status": "ok" if db == "ok" else "error", "version": settings.GIT_SHA, "db": db},
            status=200 if db == "ok" else 503,
        )
```

- **`GET /api/config/`**: public; returns `{"sentry_dsn", "environment", "release"}` so the frontend gets runtime config without a rebuild.
- **Login**, because every API endpoint requires it by default:
  - `GET /api/auth/me/`: public; the logged-in user, or 204 when logged out. Decorated with `ensure_csrf_cookie`, so the frontend's first call sets Django's CSRF cookie.
  - `POST /api/auth/login/` (public) and `POST /api/auth/logout/`, using Django's `authenticate`, `login` and `logout`.
- **`/api/schema/`**: the OpenAPI schema from drf-spectacular. Give every function-based view an `extend_schema` with its request and response serializers, so the generated client is typed.
- **`config/urls.py`**: `api.urls` under `/api/`, `admin/`, and a final catch-all (excluding `api/`, `admin/` and `static/`) that returns `FRONTEND_DIST / "index.html"`, or 404 when there is no build, so Angular routes work on reload.

### 2.4 Tests

`backend/tests/` with pytest-django and factory_boy. Start with tests for `/healthz` (ok, database down, and a host outside `ALLOWED_HOSTS`), `/api/config/`, login and logout, and the SPA fallback with and without a build (override `FRONTEND_DIST` with a temporary directory, so the result does not depend on a local build).

Tests need Postgres: `docker compose up -d db` locally, a Postgres service in CI.

Tool settings in `backend/pyproject.toml` that the generated code needs:

- Ruff: ignore `RUF012` (Django `Meta` and DRF class attributes are lists by convention), and `SIM105` in `config/settings.py` (keeps the `settings_local` import readable). Exclude `api/migrations`.
- mypy: exclude `api/migrations/`; ignore the missing import of `config.settings_local` (`ignore_missing_imports` in an override for that module): the file is optional and gitignored, so it is absent on a clean checkout and in CI, and `make check` fails there without the override; `follow_imports = "skip"` for `factory` (factory_boy has no type hints), and `disallow_subclassing_any = false`, `warn_return_any = false` for `tests.*`. Create objects in tests with `Factory.create()`, which mypy sees as `Any`, not `Factory()`.
- pytest: `filterwarnings = ["ignore:No directory at:UserWarning"]` (whitenoise warns that `staticfiles/` is missing when collectstatic has not run).

## 3. Frontend: Angular + Angular Material

### 3.1 Scaffold

Check the minimum Node.js version required by the latest Angular CLI and switch to it via nvm if necessary:

```bash
REQUIRED_NODE=$(npm view @angular/cli engines.node 2>/dev/null | grep -oP '>=\K[0-9]+' | head -1)
CURRENT_NODE=$(node -e "process.stdout.write(process.versions.node.split('.')[0])")

if [ -n "$REQUIRED_NODE" ] && [ "$CURRENT_NODE" -lt "$REQUIRED_NODE" ]; then
  nvm install "$REQUIRED_NODE"
  nvm use "$REQUIRED_NODE"
fi
```

Then scaffold, and record the Node major version for the central workflows and the Dockerfile (`node:<major>-slim`; `node --version` would write a leading `v` that breaks the image tag):

```bash
npx @angular/cli@latest new frontend --style=scss --ssr=false --skip-git --interactive=false --defaults
node -p 'process.versions.node.split(".")[0]' > frontend/.nvmrc
rm frontend/README.md
```

`ng new` already adds Prettier and a `.prettierrc`.

### 3.2 Add Angular Material

```bash
cd frontend
npx ng add @angular/material --skip-confirmation
```

### 3.3 App shell with Material

- A Material toolbar (`mat-toolbar`) with app title "<Project Name>".
- A Material sidenav layout (`mat-sidenav-container`).
- A home page component, created with `ng generate`, showing a Material card with the `/healthz` response (`data-testid="health"`, for the smoke test).
- Login: an `Auth` service holding the user in a signal (`load()`, `login()`, `logout()`), a functional `authGuard` that redirects to `/login?next=…`, a login page with a typed reactive form, and the username with a "Log out" button in the toolbar.

Follow the frontend conventions throughout: standalone components only, signals for state, built-in control flow (`@if`, `@for`), `inject()` over constructor injection, typed reactive forms.

### 3.4 API access

- `app.config.ts`: `provideHttpClient(withXsrfConfiguration({ cookieName: "csrftoken", headerName: "X-CSRFToken" }))`, matching Django's CSRF names.
- API client generated with ng-openapi-gen into `src/app/api/`, configured in `ng-openapi-gen.json` (`input: openapi.yaml`, `output: src/app/api`). It generates functions called through the `Api` service: `await api.invoke(notesList, { page: 1 })`. The `npm run api` script writes the schema with drf-spectacular, without a running server, then generates the client:

  ```json
  "api": "uv --directory ../backend run python manage.py spectacular --file ../frontend/openapi.yaml --validate && ng-openapi-gen"
  ```

  Commit `openapi.yaml` and the generated code. Exclude `src/app/api/` from ESLint, Prettier and coverage.
- Sentry: `@sentry/angular`. In `provideAppInitializer`, fetch `/api/config/`, call `Sentry.init` (with `browserTracingIntegration` and `tracesSampleRate: 0.1`) when the DSN is set, inject `Sentry.TraceService`, and load the logged-in user. Provide `Sentry.createErrorHandler()` as the `ErrorHandler`.

### 3.5 Proxy config

Create `frontend/proxy.conf.json` and set it as `proxyConfig` in the `serve` options in `angular.json`:

```json
{
  "/api": { "target": "http://localhost:8000", "secure": false },
  "/healthz": { "target": "http://localhost:8000", "secure": false }
}
```

## 4. E2E: Playwright

```bash
npm init -y playwright@latest e2e -- --quiet --lang=ts --no-browsers --no-examples
mkdir e2e/tests
npm --prefix e2e install -D typescript
```

- Replace the generated `playwright.config.ts` with a short one: `testDir: './tests'`, `baseURL` from the `BASE_URL` environment variable (default `http://localhost:8000`), Chromium only.
- `e2e/tsconfig.json` with `strict`, `noEmit` and `types: ["node"]`, so `make check` type-checks the tests.
- `@smoke` tests that cover every core user path, not just page loads: at least the health card, and logging in. Smoke tests are read-only or use the smoke account and delete what they create, and finish in under 60 seconds.
- The smoke account's credentials come from the `SMOKE_USER` environment variable as `username:password`. In production it holds the secret named by `smoke_user` in `.gantry.yml`; the e2e Compose stack creates a matching account (section 6.2).

## 5. Quality and the Makefile

- **Ruff** in `backend/pyproject.toml`: lint and format.
- **mypy** strict, with the django-stubs and djangorestframework-stubs plugins.
- **pytest**: `DJANGO_SETTINGS_MODULE = "config.settings"`, coverage to `coverage.xml`.
- **Frontend**: `ng add angular-eslint`, then `npm install -D eslint-config-prettier` and add `require('eslint-config-prettier/flat')` last in `eslint.config.js`.
- **Strictness**: set `compilerOptions.strict` and `angularCompilerOptions.strictTemplates` to `true` explicitly in `frontend/tsconfig.json`. Angular 22 with TypeScript 6 makes them the default and no longer writes them, but the contract (Q2) requires them in the file.
- **Unit tests**: the Angular CLI default runner (Vitest), with `npm install -D @vitest/coverage-v8` for coverage as lcov. In `angular.json`, set the test options `coverageInclude: ["src/app/**/*.ts"]` (so untested files count) and `coverageExclude` for `src/app/api/**` and spec files. API calls resolve after the test flushes them, so wait with `setTimeout` before `fixture.whenStable()`.

The Makefile implements the contract's targets. Run `make check` and `make test` on a clean clone, without `settings_local.py`, before calling a project done: that is the only way to see what CI sees. Run frontend and e2e tools from inside their directory: `npm --prefix … exec` keeps the current directory, so `prettier .` would check the whole repository.

```make
# Targets from gantry's contract (contract.md, item M1).

export PYTHON_VERSION := $(shell cat .python-version)
export NODE_VERSION := $(shell cat frontend/.nvmrc)
DIFF_COVERAGE := $(shell sed -n 's/^diff_coverage: *//p' .gantry.yml)
DIFF_BASE ?= origin/main

BACKEND := uv --directory backend run
E2E := npm --prefix e2e exec --

.PHONY: install fix check test e2e smoke

install:
	uv --directory backend sync --frozen
	npm --prefix frontend ci
	npm --prefix e2e ci
	$(E2E) playwright install chromium

fix:
	$(BACKEND) ruff check --fix .
	$(BACKEND) ruff format .
	cd frontend && npx prettier --write .
	cd frontend && npx ng lint --fix

check:
	$(BACKEND) ruff check .
	$(BACKEND) ruff format --check .
	$(BACKEND) mypy .
	$(BACKEND) python manage.py makemigrations --check --dry-run
	cd frontend && npx prettier --check .
	cd frontend && npx ng lint
	cd frontend && npx tsc --noEmit -p tsconfig.app.json
	cd frontend && npx tsc --noEmit -p tsconfig.spec.json
	cd e2e && npx tsc --noEmit -p .

test:
	$(BACKEND) pytest --cov --cov-report=xml
	cd frontend && npx ng test --watch=false --coverage --coverage-reporters=lcov
	@# diff-cover cannot mix report formats, and lcov paths are relative to frontend/.
	sed 's#^SF:#SF:frontend/#' frontend/coverage/frontend/lcov.info > frontend/coverage/lcov.info
	@if git rev-parse -q --verify $(DIFF_BASE) >/dev/null; then \
		uv run --project backend diff-cover backend/coverage.xml \
			--compare-branch=$(DIFF_BASE) --fail-under=$(DIFF_COVERAGE) && \
		uv run --project backend diff-cover frontend/coverage/lcov.info \
			--compare-branch=$(DIFF_BASE) --fail-under=$(DIFF_COVERAGE); \
	else \
		echo "No $(DIFF_BASE); skipping diff coverage."; \
	fi

e2e:
	docker compose up -d --build --wait
	cd e2e && npx playwright test; status=$$?; cd .. && docker compose down -v; exit $$status

smoke:
	cd e2e && BASE_URL=$(BASE_URL) npx playwright test --grep @smoke
```

## 6. Containers and deploy

One combined image: the Angular build is served by Django through whitenoise, so each project runs as one container. One image keeps things simple; split it later if a project needs that.

### 6.1 `Dockerfile`

```dockerfile
# syntax=docker/dockerfile:1
ARG NODE_VERSION
ARG PYTHON_VERSION

FROM node:${NODE_VERSION}-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npx ng build --source-map

# build.yml exports this stage to upload source maps to Sentry
FROM scratch AS frontend-dist
COPY --from=frontend /frontend/dist/frontend/browser /

FROM python:${PYTHON_VERSION}-slim AS app
COPY --from=ghcr.io/astral-sh/uv:<uv-version> /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
COPY --from=frontend-dist / ./frontend_dist
RUN find frontend_dist -name '*.map' -delete \
 && DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput
RUN useradd --create-home app
USER app
ARG GIT_SHA
ENV GIT_SHA=${GIT_SHA}
EXPOSE 8000
CMD ["gunicorn", "config.wsgi", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-"]
```

- `NODE_VERSION` and `PYTHON_VERSION` come from `frontend/.nvmrc` and `.python-version`; the Makefile and build.yml pass them as build args.
- Use the current uv release as `<uv-version>`; Renovate then pins it and the base images by digest.
- The Angular build inlines Google Fonts, so the image build needs network access.
- `GIT_SHA` is declared last so it doesn't invalidate the cache of earlier layers.
- The container never runs migrations at startup; deploy.yml runs `python manage.py migrate` in a one-off container first (section 6.3).

### 6.2 `docker-compose.yml`

The production-like stack for `make e2e` and local development. Migrations run as a one-off service before `web` starts, the same order as in production.

```yaml
x-app: &app
  build:
    context: .
    args:
      NODE_VERSION: ${NODE_VERSION:-}
      PYTHON_VERSION: ${PYTHON_VERSION:-}
      GIT_SHA: compose
  environment:
    DATABASE_URL: postgres://app:app@db:5432/app
    DJANGO_SECRET_KEY: compose-only
    ALLOWED_HOSTS: localhost
    # The account the smoke tests log in with.
    DJANGO_SUPERUSER_USERNAME: smoke
    DJANGO_SUPERUSER_PASSWORD: smoke-password
    DJANGO_SUPERUSER_EMAIL: smoke@localhost

services:
  db:
    image: postgres:<latest-major>
    environment:
      POSTGRES_DB: app
      POSTGRES_USER: app
      POSTGRES_PASSWORD: app
    # An uncommon host port, so it does not clash with a local Postgres (often on 5432 or 5433).
    ports: ["127.0.0.1:${DB_PORT:-55432}:5432"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U app"]
      interval: 2s
      retries: 15

  migrate:
    <<: *app
    command: sh -c "python manage.py migrate --noinput && python manage.py createsuperuser --noinput"
    depends_on:
      db: { condition: service_healthy }

  web:
    <<: *app
    ports: ["127.0.0.1:8000:8000"]
    depends_on:
      migrate: { condition: service_completed_successfully }
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz')"]
      interval: 2s
      retries: 15
```

The Makefile exports `NODE_VERSION` and `PYTHON_VERSION` from the version files; the `:-` defaults let `docker compose up -d db` run without them. Secure cookies work over plain HTTP here because browsers treat `localhost` as secure. Use the same Postgres image as `docker-compose.prod.yml`.

### 6.3 `docker-compose.prod.yml`

Production runs the app and its own Postgres. Caddy is shared and runs from gantry's `server/`; it reaches the app on the `gantry` network, while the database stays on the project's default network.

```yaml
name: <project-name>

services:
  web:
    image: ghcr.io/<github-owner>/<project-name>:${GIT_SHA}
    env_file: .env
    restart: unless-stopped
    depends_on:
      db: { condition: service_healthy }
    networks:
      default:
      gantry:
        aliases: [<project-name>]
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz')"]
      interval: 10s
      retries: 3

  # The project's own Postgres, only on the project's default network.
  db:
    image: postgres:18
    restart: unless-stopped
    environment:
      POSTGRES_DB: app
      POSTGRES_USER: app
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?set in .env by the deploy}
    volumes:
      - db:/var/lib/postgresql
    labels:
      gantry.backup: postgres
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U app"]
      interval: 5s
      retries: 10

volumes:
  db:

networks:
  gantry:
    external: true
```

deploy.yml copies this file to `/srv/<project-name>/` and the `Caddyfile` to `/srv/caddy/sites/<project-name>.Caddyfile` on the VPS, and writes `.env` there from GitHub secrets: `GIT_SHA`, `POSTGRES_PASSWORD`, `DATABASE_URL` (built from it: `postgres://app:<password>@db:5432/app`), `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `SENTRY_DSN`, `SENTRY_ENVIRONMENT`, `SENTRY_PROJECT`, `SMOKE_USER`, plus the lines of the optional `PROJECT_ENV` secret (`NAME=value`, one per line; for the app's own API keys; reserved names are dropped; put a value containing `$` in single quotes). It runs, in short (the smoke account is created or updated with `manage.py shell` after migrating):

```bash
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml run --rm web python manage.py migrate --noinput
docker compose -f docker-compose.prod.yml up -d
docker exec caddy caddy reload --config /etc/caddy/Caddyfile
```

If migrations fail, the script stops and the old container keeps serving.

### 6.4 `Caddyfile`

```
<subdomain>.<domain> {
	reverse_proxy <project-name>:8000
}
```

The shared Caddy imports `/srv/caddy/sites/*.Caddyfile` (it never sees the projects' `.env` files), gets the certificate, redirects HTTP to HTTPS and sets `X-Forwarded-Proto`.

### 6.5 Changing the domain

The app is served on one domain, which can be any hostname that points at the VPS. To move a project:

1. Create the DNS record for the new domain, pointing at `DEPLOY_HOST`. The deploy stops before changing anything when it is missing. Also point any domain that should redirect, such as `www`; the deploy does not check those.
2. Register the new domain with third parties that know the old one, such as the redirect URIs of an OAuth client.
3. In one PR, set `domain` in `.gantry.yml`, replace the old domain elsewhere in the repository (`git grep <old-domain>`, for example `og:url` in `index.html`), and update the `Caddyfile`, with the new domain first:

   ```
   <new-domain> {
   	reverse_proxy <project-name>:8000
   }

   <old-domain> {
   	redir https://<new-domain>{uri} permanent
   }
   ```

4. A person merges it, because the `Caddyfile` is a protected path. The deploy then verifies the new domain.

The database is untouched. Users have to log in again and lose anything the browser stored for the old domain. Telemetry only watches the new domain, not the redirects.

## 7. Gantry files

Copy from gantry's `templates/`:

- `AGENTS.md`, plus `ln -s AGENTS.md CLAUDE.md`.
- `.github/pull_request_template.md`.
- The caller workflows from `templates/caller-workflows/` into `.github/workflows/`, with `GANTRY_SHA` replaced by the gantry commit to use. Each caller names its runs (`run-name:`) after the PR, issue or operation, so the Actions tab shows what a run belongs to; when a template changes, projects adopt it by copying the file again, since Renovate only moves the SHA. Then set up the repository. `scripts/new_project/new_project.py setup <project>` does the repo, variables and secrets below and creates the Sentry project (see its header for the shared values it reads); the list is what it sets:
  - Label: `agent` (labelling an issue with it starts the author agent; GitHub only offers labels that exist).
  - Variables: `DEPLOY_HOST` (the VPS address) and `DEPLOY_KNOWN_HOSTS` (`ssh-keyscan -t ed25519 <host>`).
  - Optional secret `PROJECT_ENV`: `gh secret set PROJECT_ENV -R <owner>/<project>`, then paste `NAME=value` lines. Set it only when the app needs its own variables.
  - Secrets: `DEPLOY_SSH_KEY` (the private `gantry-deploy` key), `DJANGO_SECRET_KEY` (`openssl rand -hex 32`), `SENTRY_DSN`, `SENTRY_AUTH_TOKEN`, `SMOKE_USER` (`smoke:<openssl rand -hex 16>`), and `POSTGRES_PASSWORD` (`openssl rand -hex 32`). Never change `POSTGRES_PASSWORD` afterwards without also changing it inside Postgres: the image only reads it when it creates the database.
- `.gantry.yml` with `review_rounds`, `diff_coverage`, `frontend`, `sentry_project`, `domain` and `smoke_user` (see contract item G1).
- `.gantry-version` set to the latest change instruction number (`0000` before any exist).
- `renovate.json` extending gantry's shared config.

## 8. Local development

Document this in the README:

```bash
make install
docker compose up -d db
cp backend/config/settings_local.py.example backend/config/settings_local.py
uv --directory backend run python manage.py migrate
uv --directory backend run python manage.py createsuperuser
uv --directory backend run python manage.py runserver
npm --prefix frontend start        # http://localhost:4200, proxies /api to Django
```

## 9. Git init and done

Initialize git at the root and make the initial commit. The project is done when the conformance check passes and `make check`, `make test` and `make e2e` pass locally:

```bash
uv run --project <gantry> python <gantry>/conformance/check.py .
```

Then make the first push, which deploys the project. Don't push by hand: this checks everything the deploy needs first (secrets and variables, DNS, the conformance check, a clean `main`) and pushes nothing if any check fails:

```bash
python3 <gantry>/scripts/new_project/new_project.py push .
```
