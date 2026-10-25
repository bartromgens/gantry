---
name: Django Angular Web App
overview: Scaffold a full-stack web application that satisfies the gantry contract, with a Django + DRF backend, an Angular + Angular Material frontend, Playwright e2e tests, and one container image deployed with Docker Compose behind a shared Caddy.
todos:
  - id: root-files
    content: Create .gitignore, .dockerignore, MIT LICENSE, README.md, .python-version
    status: pending
  - id: django-scaffold
    content: uv project in backend/, Django project config/ and app api/, dependencies
    status: pending
  - id: django-settings
    content: Environment-driven settings.py with settings_local.py override; settings_local.py.example
    status: pending
  - id: django-api
    content: /healthz middleware, /api/config/ endpoint, OpenAPI schema, SPA fallback view
    status: pending
  - id: angular-scaffold
    content: Scaffold Angular into frontend/ with SCSS and no SSR; frontend/.nvmrc
    status: pending
  - id: angular-material
    content: Add Angular Material, app shell with toolbar, sidenav and home page
    status: pending
  - id: angular-api
    content: Proxy config, generated API client, Sentry, CSRF config
    status: pending
  - id: e2e
    content: Playwright project in e2e/ with a @smoke test
    status: pending
  - id: quality
    content: Ruff, mypy strict, pytest, Prettier, angular-eslint, Makefile targets from the contract
    status: pending
  - id: containers
    content: Dockerfile (combined image), docker-compose.yml, docker-compose.prod.yml, Caddyfile
    status: pending
  - id: gantry-files
    content: AGENTS.md, CLAUDE.md symlink, PR template, caller workflows, .gantry.yml, .gantry-version, renovate.json
    status: pending
  - id: git-init
    content: Initialize git, run the conformance check, initial commit
    status: pending
isProject: false
---

# Project Web Application

This plan creates a new project that satisfies gantry's `contract.md`. It is the source for gantry's `spec.md`. Where this plan and the contract disagree, the contract wins.

Ask Bart for these before starting: project name, subdomain, GitHub owner, Sentry project slug, and whether a frontend is needed. Without a frontend, skip section 3 and the frontend stages of the Dockerfile.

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

Remove the `main.py` that `uv init` creates.

### 2.2 Settings pattern

Production configuration comes from the contract's environment variables. Local development overrides it with `settings_local.py`, which is gitignored and never exists in an image.

In `config/settings.py`:

- `SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")`. Django refuses to start with an empty key, so a missing secret fails loudly.
- `DEBUG = False`.
- `ALLOWED_HOSTS` split from the comma-separated env var; `CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS]`.
- `DATABASES = {"default": dj_database_url.config(conn_max_age=600)}` (reads `DATABASE_URL`).
- `GIT_SHA = os.environ.get("GIT_SHA", "dev")`.
- `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`, secure session and CSRF cookies. Caddy redirects HTTP to HTTPS, so `SECURE_SSL_REDIRECT` stays off.
- `INSTALLED_APPS`: add `rest_framework`, `drf_spectacular`, `api`.
- `MIDDLEWARE`: `api.middleware.HealthzMiddleware` first, then whitenoise right after `SecurityMiddleware`.
- Whitenoise: `STATIC_ROOT = BASE_DIR / "staticfiles"`, `WHITENOISE_ROOT = BASE_DIR / "frontend_dist"` (serves the Angular build at `/`).
- DRF: `DEFAULT_SCHEMA_CLASS` from drf-spectacular, `SessionAuthentication`, `IsAuthenticated` as the default permission.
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
DATABASES = {"default": dj_database_url.parse("postgres://app:app@localhost:5432/app")}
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
- **`/api/schema/`**: the OpenAPI schema from drf-spectacular.
- **`config/urls.py`**: `api.urls` under `/api/`, `admin/`, and a final catch-all that returns `frontend_dist/index.html` so Angular routes work on reload.

### 2.4 Tests

`backend/tests/` with pytest-django and factory_boy. Start with tests for `/healthz` (ok and database down) and `/api/config/`.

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

Then scaffold, and record the Node version for the central workflows:

```bash
npx @angular/cli@latest new frontend --style=scss --ssr=false --skip-git
node --version > frontend/.nvmrc
```

### 3.2 Add Angular Material

```bash
cd frontend
npx ng add @angular/material --skip-confirmation
```

### 3.3 App shell with Material

- A Material toolbar (`mat-toolbar`) with app title "<Project Name>".
- A Material sidenav layout (`mat-sidenav-container`).
- A home page component, created with `ng generate`, showing a Material card with the `/healthz` response.

Follow the frontend conventions throughout: standalone components only, signals for state, built-in control flow (`@if`, `@for`), `inject()` over constructor injection, typed reactive forms.

### 3.4 API access

- `app.config.ts`: `provideHttpClient(withXsrfConfiguration({ cookieName: "csrftoken", headerName: "X-CSRFToken" }))`, matching Django's CSRF names.
- API client generated from `/api/schema/` into `src/app/api/` (pick a maintained Angular generator such as ng-openapi-gen and record the choice). Add an `npm run api` script; the generated code is committed and excluded from lint.
- Sentry: `@sentry/angular`, initialised from `/api/config/` in `provideAppInitializer`, with the Sentry error handler and tracing providers.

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
npm init playwright@latest e2e -- --quiet --lang=ts --no-browsers
```

- `baseURL` from the `BASE_URL` environment variable, default `http://localhost:8000`.
- One `@smoke` test that loads the home page and sees the health card. Smoke tests are read-only or use the `smoke_user` account, and finish in under 60 seconds.

## 5. Quality and the Makefile

- **Ruff** in `backend/pyproject.toml`: lint and format.
- **mypy** strict, with the django-stubs and djangorestframework-stubs plugins.
- **pytest**: `DJANGO_SETTINGS_MODULE = "config.settings"`, coverage to `coverage.xml`.
- **Frontend**: `ng add angular-eslint`, Prettier with eslint-config-prettier. Keep `strict` and `strictTemplates` from `ng new`. Unit tests with the Angular CLI default runner, coverage as lcov.

The Makefile implements the contract's targets:

```make
install:
	uv --directory backend sync --frozen
	npm --prefix frontend ci
	npm --prefix e2e ci

fix:
	uv --directory backend run ruff check --fix .
	uv --directory backend run ruff format .
	npm --prefix frontend exec -- prettier --write .
	npm --prefix frontend exec -- ng lint --fix

check:
	uv --directory backend run ruff check .
	uv --directory backend run ruff format --check .
	uv --directory backend run mypy .
	npm --prefix frontend exec -- prettier --check .
	npm --prefix frontend exec -- ng lint
	npm --prefix frontend exec -- tsc --noEmit -p tsconfig.app.json

test:
	uv --directory backend run pytest --cov --cov-report=xml
	npm --prefix frontend exec -- ng test --watch=false --coverage
	# diff-cover on both reports, threshold from diff_coverage in .gantry.yml

e2e:
	docker compose up -d --build --wait
	npm --prefix e2e exec -- playwright test; status=$$?; docker compose down -v; exit $$status

smoke:
	BASE_URL=$(BASE_URL) npm --prefix e2e exec -- playwright test --grep @smoke
```

## 6. Containers and deploy

One combined image: the Angular build is served by Django through whitenoise, so each project runs as one container. This answers the brief's phase 1 decision; record it in gantry's `docs/log.md`.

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
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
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
- The uv image is pinned by digest, not `latest`, once Renovate is set up.
- `GIT_SHA` is declared last so it doesn't invalidate the cache of earlier layers.
- The container never runs migrations at startup; deploy.yml runs `python manage.py migrate` in a one-off container first (section 6.3).

### 6.2 `docker-compose.yml`

The production-like stack for `make e2e` and local development. Migrations run as a one-off service before `web` starts, the same order as in production.

```yaml
x-app: &app
  build:
    context: .
    args:
      NODE_VERSION: ${NODE_VERSION}
      PYTHON_VERSION: ${PYTHON_VERSION}
      GIT_SHA: compose
  environment:
    DATABASE_URL: postgres://app:app@db:5432/app
    DJANGO_SECRET_KEY: compose-only
    ALLOWED_HOSTS: localhost

services:
  db:
    image: postgres:<latest-major>
    environment:
      POSTGRES_DB: app
      POSTGRES_USER: app
      POSTGRES_PASSWORD: app
    ports: ["5432:5432"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U app"]
      interval: 2s
      retries: 15

  migrate:
    <<: *app
    command: python manage.py migrate --noinput
    depends_on:
      db: { condition: service_healthy }

  web:
    <<: *app
    ports: ["8000:8000"]
    depends_on:
      migrate: { condition: service_completed_successfully }
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz')"]
      interval: 2s
      retries: 15
```

The Makefile exports `NODE_VERSION` and `PYTHON_VERSION` from the version files. Use the same Postgres major version as the shared production instance.

### 6.3 `docker-compose.prod.yml`

Production runs only the app. Postgres and Caddy are shared and run from gantry's `server/`.

```yaml
name: <project-name>

services:
  web:
    image: ghcr.io/<github-owner>/<project-name>:${GIT_SHA}
    env_file: .env
    restart: unless-stopped
    networks:
      gantry:
        aliases: [<project-name>]
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz')"]
      interval: 10s
      retries: 3

networks:
  gantry:
    external: true
```

deploy.yml copies this file and the `Caddyfile` to `/srv/<project-name>/` on the VPS, and writes `.env` there from GitHub secrets: `GIT_SHA`, `DATABASE_URL`, `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `SENTRY_DSN`, `SENTRY_ENVIRONMENT`, `SENTRY_PROJECT`. Then it runs:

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

The shared Caddy imports `/srv/*/Caddyfile`, gets the certificate, redirects HTTP to HTTPS and sets `X-Forwarded-Proto`.

## 7. Gantry files

Copy from gantry's `templates/`:

- `AGENTS.md`, plus `ln -s AGENTS.md CLAUDE.md`.
- `.github/pull_request_template.md`.
- The caller workflows into `.github/workflows/`, each referencing gantry by commit SHA.
- `.gantry.yml` with `review_rounds`, `diff_coverage`, `sentry_project`, `domain` and `smoke_user`.
- `.gantry-version` set to the latest change instruction number (`0000` before any exist).
- `renovate.json` extending gantry's shared config.

## 8. Local development

Document this in the README:

```bash
docker compose up -d db
cp backend/config/settings_local.py.example backend/config/settings_local.py
uv --directory backend run python manage.py migrate
uv --directory backend run python manage.py runserver
npm --prefix frontend start        # http://localhost:4200, proxies /api to Django
```

## 9. Git init and done

Initialize git at the root and make the initial commit. The project is done when gantry's conformance check passes and `make check`, `make test` and `make e2e` pass locally.
