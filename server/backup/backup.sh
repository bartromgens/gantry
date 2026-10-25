#!/usr/bin/env bash
#
# Dumps the Postgres database of every running container labelled
# `gantry.backup=postgres` into ${BACKUP_DIR}/<project>/, and prunes old dumps.
# Runs nightly from the deploy user's crontab (see server/deploy-backup.sh).
#
# Each dump is written to a temporary file, checked with pg_restore --list, and only
# then renamed, so a half-written or unreadable dump is never mistaken for a backup.
# The exit status is non-zero if any project failed; the rest are still backed up.
#
# To send dumps off the server, set BACKUP_HOOK to a command that gets the new dump
# file as its only argument (for example an rclone or aws s3 cp wrapper).

set -uo pipefail

BACKUP_DIR="${BACKUP_DIR:-/srv/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
BACKUP_HOOK="${BACKUP_HOOK:-}"

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }

failed=0

backup_one() {
    local container=$1 project user db dir stamp tmp dump
    project="$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "${container}")"
    user="$(docker exec "${container}" printenv POSTGRES_USER </dev/null)"
    db="$(docker exec "${container}" printenv POSTGRES_DB </dev/null)"
    dir="${BACKUP_DIR}/${project}"
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    dump="${dir}/${project}-${stamp}.dump"
    tmp="${dump}.tmp"

    mkdir -p "${dir}"
    if ! docker exec "${container}" pg_dump -U "${user}" -d "${db}" --format=custom </dev/null >"${tmp}"; then
        log "FAIL ${project}: pg_dump failed"
        rm -f "${tmp}"
        return 1
    fi
    if ! docker exec -i "${container}" pg_restore --list <"${tmp}" >/dev/null; then
        log "FAIL ${project}: the dump is not a readable archive"
        rm -f "${tmp}"
        return 1
    fi
    mv "${tmp}" "${dump}"
    log "OK   ${project}: $(basename "${dump}") ($(du -h "${dump}" | cut -f1))"

    prune "${dir}" "${dump}"
    if [[ -n "${BACKUP_HOOK}" ]] && ! "${BACKUP_HOOK}" "${dump}"; then
        log "FAIL ${project}: BACKUP_HOOK failed for $(basename "${dump}")"
        return 1
    fi
}

# Delete dumps older than RETENTION_DAYS, but never the newest one.
prune() {
    local dir=$1 newest=$2 old
    while IFS= read -r old; do
        [[ "${old}" == "${newest}" ]] && continue
        rm -f -- "${old}"
        log "DEL  $(basename "${old}")"
    done < <(find "${dir}" -maxdepth 1 -name '*.dump' -mtime "+${RETENTION_DAYS}")
}

main() {
    local containers
    containers="$(docker ps --filter label=gantry.backup=postgres --format '{{.Names}}')"
    if [[ -z "${containers}" ]]; then
        log "No running containers labelled gantry.backup=postgres"
        return 1
    fi
    while IFS= read -r container; do
        backup_one "${container}" || failed=1
    done <<<"${containers}"
    return "${failed}"
}

main "$@"
