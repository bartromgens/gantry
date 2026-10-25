#!/usr/bin/env bash
#
# Deploys the shared Caddy to a host as the deploy user. Each project runs its own
# Postgres in its docker-compose.prod.yml. Idempotent: re-run it after changing server/caddy.
#
#   server/deploy-shared.sh <host>

set -euo pipefail

host="${1:?usage: server/deploy-shared.sh <host>}"
here="$(cd "$(dirname "$0")" && pwd)"
remote="deploy@${host}"

ssh "${remote}" 'mkdir -p /srv/caddy/sites'
scp -q "${here}/caddy/docker-compose.yml" "${here}/caddy/main.Caddyfile" "${remote}:/srv/caddy/"

ssh "${remote}" bash -s <<'REMOTE'
set -euo pipefail
cd /srv/caddy && docker compose up -d
docker exec caddy caddy reload --config /etc/caddy/Caddyfile
docker ps --format '{{.Names}}\t{{.Status}}'
REMOTE
