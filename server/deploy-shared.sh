#!/usr/bin/env bash
#
# Deploys the shared services (Caddy, Postgres) to a host as the deploy user.
# Idempotent: re-run it after changing anything in server/caddy or server/postgres.
#
#   server/deploy-shared.sh <host>

set -euo pipefail

host="${1:?usage: server/deploy-shared.sh <host>}"
here="$(cd "$(dirname "$0")" && pwd)"
remote="deploy@${host}"

ssh "${remote}" 'mkdir -p /srv/caddy/sites /srv/postgres'
scp -q "${here}/caddy/docker-compose.yml" "${here}/caddy/main.Caddyfile" "${remote}:/srv/caddy/"
scp -q "${here}/postgres/docker-compose.yml" "${remote}:/srv/postgres/"

ssh "${remote}" bash -s <<'REMOTE'
set -euo pipefail
# The Postgres superuser password is generated once and never leaves the server.
if [[ ! -f /srv/postgres/.env ]]; then
    umask 077
    printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)" >/srv/postgres/.env
fi
cd /srv/postgres && docker compose up -d --wait
cd /srv/caddy && docker compose up -d
docker exec caddy caddy reload --config /etc/caddy/Caddyfile
docker ps --format '{{.Names}}\t{{.Status}}'
REMOTE
