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
