#!/usr/bin/env bash
#
# Installs the telemetry collector on a host, as the deploy user: copies
# server/telemetry/collect.py to /srv/telemetry and authorizes the telemetry key
# (server/keys/telemetry.pub) for that one command only. Whatever command a client
# sends with this key, SSH runs collect.py, with no shell, PTY or forwarding.
# Idempotent: re-run it after changing collect.py or the key.
#
#   server/deploy-telemetry.sh <host>

set -euo pipefail

host="${1:?usage: server/deploy-telemetry.sh <host>}"
here="$(cd "$(dirname "$0")" && pwd)"
remote="deploy@${host}"
key="$(cat "${here}/keys/telemetry.pub")"

ssh "${remote}" 'mkdir -p /srv/telemetry'
scp -q "${here}/telemetry/collect.py" "${remote}:/srv/telemetry/collect.py"

ssh "${remote}" bash -s -- "${key}" <<'REMOTE'
set -euo pipefail
key="$1"
chmod 755 /srv/telemetry/collect.py
keys=~/.ssh/authorized_keys
# Drop any earlier line for this key, then add it with the forced command.
blob="$(awk '{print $2}' <<<"${key}")"
grep -vF "${blob}" "${keys}" >"${keys}.new" || true
printf 'restrict,command="/srv/telemetry/collect.py" %s\n' "${key}" >>"${keys}.new"
chmod 600 "${keys}.new"
mv "${keys}.new" "${keys}"
grep -c 'command="/srv/telemetry/collect.py"' "${keys}"
REMOTE
