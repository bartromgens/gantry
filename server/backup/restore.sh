#!/usr/bin/env bash
#
# Restores a project's database from a dump made by backup.sh.
#
#   restore.sh <project> [--file DUMP] [--database NAME] [--overwrite-live]
#
# By default it restores the newest dump into a scratch database `<db>_restore`, so
# you can inspect it without touching the live one. To replace the live database,
# stop the app first (docker compose stop web), then pass --overwrite-live.

set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/srv/backups}"

usage() {
    echo "usage: restore.sh <project> [--file DUMP] [--database NAME] [--overwrite-live]" >&2
    exit 2
}

[[ $# -ge 1 ]] || usage
project=$1
shift
file="" database="" overwrite_live=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --file) file="${2:?}"; shift 2 ;;
        --database) database="${2:?}"; shift 2 ;;
        --overwrite-live) overwrite_live=1; shift ;;
        *) usage ;;
    esac
done

container="$(docker ps --filter label=gantry.backup=postgres \
    --filter "label=com.docker.compose.project=${project}" --format '{{.Names}}' | head -n1)"
if [[ -z "${container}" ]]; then
    echo "No running Postgres container found for project '${project}'." >&2
    exit 1
fi
user="$(docker exec "${container}" printenv POSTGRES_USER </dev/null)"
live_db="$(docker exec "${container}" printenv POSTGRES_DB </dev/null)"
database="${database:-${live_db}_restore}"

if [[ -z "${file}" ]]; then
    file="$(find "${BACKUP_DIR}/${project}" -maxdepth 1 -name '*.dump' 2>/dev/null | sort | tail -n1)"
fi
if [[ -z "${file}" || ! -f "${file}" ]]; then
    echo "No dump found for project '${project}' in ${BACKUP_DIR}/${project}." >&2
    exit 1
fi

if [[ "${database}" == "${live_db}" && "${overwrite_live}" -ne 1 ]]; then
    echo "Refusing to overwrite the live database '${live_db}' without --overwrite-live." >&2
    exit 1
fi

# No -i: psql -c needs no stdin, and docker would swallow the rest of a piped script.
psql() { docker exec "${container}" psql -v ON_ERROR_STOP=1 -U "${user}" -d postgres "$@" </dev/null; }

echo "Restoring $(basename "${file}") into '${database}' (container ${container})"
if [[ "${database}" != "${live_db}" ]]; then
    psql -c "DROP DATABASE IF EXISTS \"${database}\"" -c "CREATE DATABASE \"${database}\""
    docker exec -i "${container}" pg_restore -U "${user}" -d "${database}" --no-owner <"${file}"
else
    docker exec -i "${container}" pg_restore -U "${user}" -d "${database}" \
        --clean --if-exists --no-owner <"${file}"
fi

tables="$(docker exec "${container}" psql -U "${user}" -d "${database}" -tAc \
    "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'" </dev/null)"
echo "Done: '${database}' has ${tables} tables in the public schema."
