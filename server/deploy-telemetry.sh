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

# ssh joins its arguments into one string for the remote shell, which splits it at the
# spaces, so the key must be quoted for that shell. (Unquoted, $1 was only "ssh-ed25519",
# the empty key matched every line, and the deploy key was deleted from authorized_keys.)
ssh "${remote}" bash -s -- "$(printf '%q' "${key}")" <<'REMOTE'
set -euo pipefail
key="$1"
chmod 755 /srv/telemetry/collect.py
keys=~/.ssh/authorized_keys
blob="$(awk '{print $2}' <<<"${key}")"
if [[ "${#blob}" -lt 40 ]]; then
    echo "Refusing to touch authorized_keys: the key argument looks wrong: '${key}'" >&2
    exit 1
fi
before="$(grep -vcF "${blob}" "${keys}" || true)"
cp -p "${keys}" "${keys}.bak"
# Drop any earlier line for this key, then add it with the forced command.
grep -vF "${blob}" "${keys}" >"${keys}.new" || true
printf 'restrict,command="/srv/telemetry/collect.py" %s\n' "${key}" >>"${keys}.new"
after="$(grep -vc 'command="/srv/telemetry/collect.py"' "${keys}.new" || true)"
if [[ "${after}" -ne "${before}" || "${after}" -lt 1 ]]; then
    echo "Refusing to install: the other keys would change (${before} before, ${after} after)." >&2
    rm -f "${keys}.new"
    exit 1
fi
chmod 600 "${keys}.new"
mv "${keys}.new" "${keys}"
echo "authorized_keys: ${after} other key(s) kept, 1 telemetry key (backup in ${keys}.bak)"
REMOTE
