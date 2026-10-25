#!/usr/bin/env bash
#
# Runs server/provision.sh on a host as root, with the public keys from server/keys/.
#
#   server/provision-remote.sh <host>
#
# Keep a second SSH session to the host open until you have checked that you can
# still log in as the admin user.

set -euo pipefail

host="${1:?usage: server/provision-remote.sh <host>}"
here="$(cd "$(dirname "$0")" && pwd)"

admin_key="$(cat "${here}/keys/admin.pub")"
deploy_key="$(cat "${here}/keys/deploy.pub")"

# The keys are meant to expand here, on the client.
# shellcheck disable=SC2029
ssh "root@${host}" \
    "ADMIN_USER=bart ADMIN_KEY='${admin_key}' DEPLOY_KEY='${deploy_key}' bash -s" \
    <"${here}/provision.sh"
