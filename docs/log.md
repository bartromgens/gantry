# Gantry log

Running log of decisions and problems. Newest entries at the bottom.

## 2026-10-25

- **One combined image per project.** Django serves the Angular build through whitenoise, so each project runs as one container with one health check and one Caddy route. Chosen to keep things simple; splitting into separate backend and frontend images later is a change instruction.
- **Docker Compose + Caddy instead of Kamal.** Zero-downtime deploys and automatic rollback are not needed. Compose is one familiar tool for local, e2e and production; a failed deploy is fixed forward.
- **Migrations run in a one-off container before `docker compose up -d`.** A failed migration stops the deploy while the old container keeps serving.
- **GitHub account `bartromgens`; `gantry` and `gantry-canary` private for now.**
