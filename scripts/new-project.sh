#!/usr/bin/env bash
#
# Sets up the GitHub repository and Sentry project for a new gantry project: creates the
# private repo, generates the per-project secrets, copies the shared ones, sets the
# repository variables, and checks that every name the callers need exists. Secret values
# only travel through pipes into `gh secret set`; they are never printed or written to disk.
# Idempotent: re-run it to fill in what is missing. It never overwrites POSTGRES_PASSWORD,
# DJANGO_SECRET_KEY or SMOKE_USER, because changing them on a live project breaks it.
#
#   scripts/new-project.sh [--dry-run] [--sentry-team <team>] <project> [<sentry-slug>]
#
# Shared values come from the environment only; nothing is read from or written to a file.
# Keep them in one LastPass Secure Note (KEY=value lines, multi-line keys in single quotes)
# and load it without it touching the disk:
#
#   (set -a; source <(lpass show --notes gantry/shared-env); set +a
#    scripts/new-project.sh [--dry-run] [--sentry-team <team>] <project>)
#
#   DEPLOY_HOST                   VPS address
#   DEPLOY_SSH_KEY                 the private gantry-deploy key (the key text, multi-line)
#   MERGE_GATE_CLIENT_ID           client ID of the merge-gate App
#   MERGE_GATE_PRIVATE_KEY         the merge-gate App's private key (the .pem text)
#   CLAUDE_CODE_OAUTH_TOKEN        from `claude setup-token`
#   SENTRY_AUTH_TOKEN              Sentry token for releases and source maps
# Optional, to create the Sentry project and fetch its DSN:
#   SENTRY_ADMIN_TOKEN             Sentry token with project:write
#   SENTRY_ORG                     default bartromgens
#   SENTRY_URL                     default https://sentry.io (use the EU region host if the org lives there)
# Without SENTRY_ADMIN_TOKEN, set SENTRY_DSN.
#
# Not covered, still manual: installing the merge-gate, Claude and Renovate Apps on the
# repo, DNS for a domain outside the sandbox wildcard, and Seer in Sentry.

set -euo pipefail

owner=bartromgens
dry_run=false
sentry_team=""

while [[ "${1:-}" == --* ]]; do
    case "$1" in
        --dry-run) dry_run=true ;;
        --sentry-team) sentry_team="${2:?--sentry-team needs a value}"; shift ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

project="${1:?usage: scripts/new-project.sh [--dry-run] [--sentry-team <team>] <project> [<sentry-slug>]}"
sentry_slug="${2:-${project}}"
repo="${owner}/${project}"

log() { printf '==> %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[[ "${project}" =~ ^[a-z0-9][a-z0-9-]*$ ]] || die "project name must be lowercase letters, digits and dashes"

require() {
    local name
    for name in "$@"; do
        [[ -n "${!name:-}" ]] || die "${name} is not set in the environment"
    done
}
require DEPLOY_HOST DEPLOY_SSH_KEY MERGE_GATE_CLIENT_ID MERGE_GATE_PRIVATE_KEY \
    CLAUDE_CODE_OAUTH_TOKEN SENTRY_AUTH_TOKEN

# put_secret NAME: the value arrives on stdin.
put_secret() {
    if ${dry_run}; then
        cat >/dev/null
        log "[dry run] set secret $1"
    else
        gh secret set "$1" --repo "${repo}" >/dev/null
        log "set secret $1"
    fi
}

put_variable() {
    if ${dry_run}; then
        log "[dry run] set variable $1"
    else
        gh variable set "$1" --repo "${repo}" --body "$2" >/dev/null
        log "set variable $1"
    fi
}

secret_exists() {
    ! ${dry_run} && gh secret list --repo "${repo}" --json name --jq '.[].name' | grep -qx "$1"
}

# generate_once NAME PREFIX BYTES: a random secret that is never regenerated.
generate_once() {
    if secret_exists "$1"; then
        log "keep existing secret $1"
    else
        printf '%s%s' "$2" "$(openssl rand -hex "$3")" | put_secret "$1"
    fi
}

# --- GitHub repository ---

if ${dry_run} || ! gh repo view "${repo}" >/dev/null 2>&1; then
    if ${dry_run}; then
        log "[dry run] create private repo ${repo}"
    else
        gh repo create "${repo}" --private >/dev/null
        log "created private repo ${repo}"
    fi
else
    log "repo ${repo} exists"
fi

# --- Sentry project and DSN ---

sentry_url="${SENTRY_URL:-https://sentry.io}"
sentry_org="${SENTRY_ORG:-${owner}}"
dsn="${SENTRY_DSN:-}"

sentry_api() {
    curl -fsS -H "Authorization: Bearer ${SENTRY_ADMIN_TOKEN}" -H 'Content-Type: application/json' "$@"
}

if [[ -z "${dsn}" && -n "${SENTRY_ADMIN_TOKEN:-}" ]]; then
    if ${dry_run}; then
        log "[dry run] create Sentry project ${sentry_slug} and fetch its DSN"
        dsn=dry-run
    else
        keys_url="${sentry_url}/api/0/projects/${sentry_org}/${sentry_slug}/keys/"
        if ! sentry_api "${keys_url}" >/dev/null 2>&1; then
            [[ -n "${sentry_team}" ]] || die "Sentry project ${sentry_slug} does not exist; pass --sentry-team to create it"
            sentry_api -X POST "${sentry_url}/api/0/teams/${sentry_org}/${sentry_team}/projects/" \
                -d "{\"name\": \"${sentry_slug}\", \"slug\": \"${sentry_slug}\", \"platform\": \"python-django\"}" >/dev/null
            log "created Sentry project ${sentry_slug}"
        fi
        dsn="$(sentry_api "${keys_url}" | python3 -c 'import json, sys; print(json.load(sys.stdin)[0]["dsn"]["public"])')"
    fi
fi
[[ -n "${dsn}" ]] || die "no Sentry DSN: set SENTRY_ADMIN_TOKEN or SENTRY_DSN"

# --- Variables and secrets ---

put_variable DEPLOY_HOST "${DEPLOY_HOST}"
if ${dry_run}; then
    log "[dry run] set variable DEPLOY_KNOWN_HOSTS from ssh-keyscan"
else
    known_hosts="$(ssh-keyscan -t ed25519 "${DEPLOY_HOST}" 2>/dev/null)"
    [[ -n "${known_hosts}" ]] || die "ssh-keyscan returned nothing for ${DEPLOY_HOST}"
    put_variable DEPLOY_KNOWN_HOSTS "${known_hosts}"
fi
put_variable MERGE_GATE_CLIENT_ID "${MERGE_GATE_CLIENT_ID}"

generate_once DJANGO_SECRET_KEY "" 32
generate_once POSTGRES_PASSWORD "" 32
generate_once SMOKE_USER "smoke:" 16

put_secret SENTRY_DSN <<<"${dsn}"
put_secret SENTRY_AUTH_TOKEN <<<"${SENTRY_AUTH_TOKEN}"
put_secret CLAUDE_CODE_OAUTH_TOKEN <<<"${CLAUDE_CODE_OAUTH_TOKEN}"
put_secret DEPLOY_SSH_KEY <<<"${DEPLOY_SSH_KEY}"
put_secret MERGE_GATE_PRIVATE_KEY <<<"${MERGE_GATE_PRIVATE_KEY}"

# --- Verify ---

if ${dry_run}; then
    log "dry run done; nothing was changed"
    exit 0
fi

missing=0
have_secrets="$(gh secret list --repo "${repo}" --json name --jq '.[].name')"
have_variables="$(gh variable list --repo "${repo}" --json name --jq '.[].name')"
for name in DEPLOY_SSH_KEY DJANGO_SECRET_KEY POSTGRES_PASSWORD SENTRY_DSN SENTRY_AUTH_TOKEN \
    SMOKE_USER CLAUDE_CODE_OAUTH_TOKEN MERGE_GATE_PRIVATE_KEY; do
    grep -qx "${name}" <<<"${have_secrets}" || { echo "missing secret ${name}" >&2; missing=1; }
done
for name in DEPLOY_HOST DEPLOY_KNOWN_HOSTS MERGE_GATE_CLIENT_ID; do
    grep -qx "${name}" <<<"${have_variables}" || { echo "missing variable ${name}" >&2; missing=1; }
done
((missing == 0)) || die "the repository is incomplete"

log "${repo} is ready. Still manual: install the merge-gate, Claude and Renovate Apps on it,"
log "DNS if the domain is not under the sandbox wildcard, and Seer in Sentry."
