#!/usr/bin/env bash
#
# Installs the nightly Postgres backup on a host, as the deploy user: copies
# server/backup/ to /srv/backup and adds a crontab entry (03:15 UTC). Dumps go to
# /srv/backups/<project>/. Idempotent: re-run it after changing server/backup.
#
#   server/deploy-backup.sh <host>

set -euo pipefail

host="${1:?usage: server/deploy-backup.sh <host>}"
here="$(cd "$(dirname "$0")" && pwd)"
remote="deploy@${host}"

ssh "${remote}" 'mkdir -p /srv/backup && install -d -m 700 /srv/backups'
scp -q "${here}/backup/backup.sh" "${here}/backup/restore.sh" "${remote}:/srv/backup/"

ssh "${remote}" bash -s <<'REMOTE'
set -euo pipefail
entry='15 3 * * * /srv/backup/backup.sh >>/srv/backups/backup.log 2>&1 # gantry-backup'
{ crontab -l 2>/dev/null | grep -v '# gantry-backup' || true; echo "${entry}"; } | crontab -
crontab -l
REMOTE
