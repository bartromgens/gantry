from pathlib import Path

import pytest

SETTINGS_PY = """\
import os

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "").split(",")
DATABASES = {"default": dj_database_url.config(env="DATABASE_URL")}
GIT_SHA = os.environ.get("GIT_SHA", "dev")
SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
SENTRY_ENVIRONMENT = os.environ.get("SENTRY_ENVIRONMENT", "production")

MIDDLEWARE = [
    "api.middleware.HealthzMiddleware",
    "django.middleware.security.SecurityMiddleware",
]
"""

BACKEND_PYPROJECT = """\
[project]
name = "backend"

[tool.mypy]
strict = true
plugins = ["mypy_django_plugin.main", "mypy_drf_plugin.main"]
"""

TSCONFIG = """\
/* To learn more about Typescript configuration file: https://www.typescriptlang.org/docs/handbook/tsconfig-json.html. */
{
  "compileOnSave": false,
  "compilerOptions": {
    "strict": true, // keep strict
    "paths": {"@app/*": ["src/app/*"]},
  },
  "angularCompilerOptions": {
    "strictTemplates": true
  }
}
"""

MAKEFILE = """\
.PHONY: install fix check test e2e smoke
install:
\tuv --directory backend sync --frozen
fix:
\t@true
check:
\t@true
test:
\t@true
e2e:
\t@true
smoke:
\t@true
"""

DOCKERFILE = """\
FROM python:3.14-slim AS app
ARG GIT_SHA
ENV GIT_SHA=${GIT_SHA}
"""

COMPOSE = """\
services:
  db:
    image: postgres:18
  migrate:
    build: .
  web:
    build: .
"""

PROD_COMPOSE = """\
name: canary
services:
  web:
    image: ghcr.io/bartromgens/canary:${GIT_SHA}
    env_file: .env
    networks:
      default:
      gantry:
        aliases: [canary]
  db:
    image: postgres:18
    environment:
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?}
    volumes:
      - db:/var/lib/postgresql
    labels:
      gantry.backup: postgres
volumes:
  db:
networks:
  gantry:
    external: true
"""

GANTRY_YML = """\
review_rounds: 3
diff_coverage: 80
frontend: true
sentry_project: canary
domain: canary.example.com
smoke_user: SMOKE_USER
"""

FILES = {
    "backend/pyproject.toml": BACKEND_PYPROJECT,
    "backend/uv.lock": "",
    "backend/manage.py": "",
    "backend/config/settings.py": SETTINGS_PY,
    "frontend/package.json": "{}",
    "frontend/package-lock.json": "{}",
    "frontend/.nvmrc": "v24\n",
    "frontend/tsconfig.json": TSCONFIG,
    "e2e/package.json": "{}",
    "e2e/package-lock.json": "{}",
    "e2e/tests/home.spec.ts": "test('home', { tag: '@smoke' }, async () => {});\n",
    ".python-version": "3.14\n",
    "Makefile": MAKEFILE,
    "Dockerfile": DOCKERFILE,
    "docker-compose.yml": COMPOSE,
    "docker-compose.prod.yml": PROD_COMPOSE,
    "Caddyfile": "canary.example.com {\n\treverse_proxy canary:8000\n}\n",
    ".gantry.yml": GANTRY_YML,
    ".gantry-version": "0000\n",
    "AGENTS.md": "# Agent rules\n",
    ".github/pull_request_template.md": "## Summary\n",
    "renovate.json": "{}",
}


@pytest.fixture
def gantry_root(tmp_path: Path) -> Path:
    root = tmp_path / "gantry"
    (root / "changes").mkdir(parents=True)
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A minimal project that satisfies every checked contract item."""
    root = tmp_path / "project"
    for name, content in FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (root / "CLAUDE.md").symlink_to("AGENTS.md")
    return root
