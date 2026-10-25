#!/usr/bin/env bash
#
# Provisions a fresh Ubuntu LTS VPS for gantry. Idempotent: safe to re-run.
#
# Run it from your machine, as root on the server:
#
#   server/provision-remote.sh <host>
#
# What it does:
#   - Updates packages and enables unattended security upgrades
#   - Creates the admin user (sudo with password) and the deploy user (Docker only),
#     each with its public key from server/keys/
#   - Enables UFW with only SSH (22), HTTP (80) and HTTPS (443) open
#   - Installs Docker Engine and the Compose plugin, with log rotation
#   - Creates the shared `gantry` Docker network and /srv, owned by the deploy user
#   - Turns off SSH password and root login, but only once the admin user has a
#     sudo password, so a run can never lock you out
#
# Note: Docker publishes container ports past UFW. Only Caddy publishes ports (80, 443);
# The apps stay on the internal `gantry` network, and each project's Postgres on its own
# project network.

set -euo pipefail

ADMIN_USER="${ADMIN_USER:?}"
ADMIN_KEY="${ADMIN_KEY:?}"
DEPLOY_USER="${DEPLOY_USER:-deploy}"
DEPLOY_KEY="${DEPLOY_KEY:?}"

log() { printf '\n\e[1;32m==>\e[0m %s\n' "$*"; }

require_root() {
    if [[ ${EUID} -ne 0 ]]; then
        echo "This script must run as root." >&2
        exit 1
    fi
}

install_packages() {
    log "Updating packages"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -y
    apt-get upgrade -y
    apt-get install -y ca-certificates curl gnupg ufw unattended-upgrades
    dpkg-reconfigure -f noninteractive unattended-upgrades
}

install_key() {
    local user=$1 key=$2
    local ssh_dir="/home/${user}/.ssh"
    install -d -m 700 -o "${user}" -g "${user}" "${ssh_dir}"
    touch "${ssh_dir}/authorized_keys"
    chmod 600 "${ssh_dir}/authorized_keys"
    chown "${user}:${user}" "${ssh_dir}/authorized_keys"
    if ! grep -qxF "${key}" "${ssh_dir}/authorized_keys"; then
        printf '%s\n' "${key}" >>"${ssh_dir}/authorized_keys"
    fi
}

create_users() {
    log "Ensuring users '${ADMIN_USER}' (sudo) and '${DEPLOY_USER}' (Docker only)"
    for user in "${ADMIN_USER}" "${DEPLOY_USER}"; do
        if ! id -u "${user}" >/dev/null 2>&1; then
            adduser --disabled-password --gecos "" "${user}"
        fi
    done
    usermod -aG sudo "${ADMIN_USER}"
    install -m 0440 /dev/stdin "/etc/sudoers.d/90-${ADMIN_USER}" <<<"${ADMIN_USER} ALL=(ALL:ALL) ALL"
    install_key "${ADMIN_USER}" "${ADMIN_KEY}"
    install_key "${DEPLOY_USER}" "${DEPLOY_KEY}"
}

configure_firewall() {
    log "Configuring UFW (SSH, HTTP, HTTPS)"
    ufw default deny incoming
    ufw default allow outgoing
    ufw allow 22/tcp
    ufw allow 80/tcp
    ufw allow 443/tcp
    ufw allow 443/udp
    ufw --force enable
}

install_docker() {
    log "Installing Docker Engine and the Compose plugin"
    if ! command -v docker >/dev/null 2>&1; then
        install -m 0755 -d /etc/apt/keyrings
        curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
        chmod a+r /etc/apt/keyrings/docker.asc
        local codename
        # /etc/os-release only exists on the server, not where shellcheck runs.
        # shellcheck disable=SC1091
        codename="$(. /etc/os-release && echo "${VERSION_CODENAME}")"
        cat >/etc/apt/sources.list.d/docker.list <<EOF
deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${codename} stable
EOF
        apt-get update -y
        apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    fi
    # Rotate container logs so they cannot fill the disk.
    cat >/etc/docker/daemon.json <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
EOF
    systemctl enable docker
    systemctl restart docker
    usermod -aG docker "${DEPLOY_USER}"
}

prepare_docker() {
    log "Creating the gantry network and /srv"
    docker network inspect gantry >/dev/null 2>&1 || docker network create gantry
    install -d -m 755 -o "${DEPLOY_USER}" -g "${DEPLOY_USER}" /srv
}

harden_ssh() {
    if [[ "$(passwd -S "${ADMIN_USER}" | awk '{print $2}')" != "P" ]]; then
        log "Skipping SSH hardening: '${ADMIN_USER}' has no sudo password yet"
        cat <<EOF

Root and password login stay enabled for now. Next:
  1. As root on the server, set the password:  passwd ${ADMIN_USER}
  2. Check that 'ssh ${ADMIN_USER}@<host>' and 'sudo -v' work.
  3. Run this script again to turn off root and password login.
EOF
        return
    fi
    log "Turning off SSH password and root login"
    cat >/etc/ssh/sshd_config.d/10-gantry.conf <<'EOF'
# Managed by gantry server/provision.sh
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
EOF
    chmod 644 /etc/ssh/sshd_config.d/10-gantry.conf
    sshd -t
    systemctl reload ssh
}

main() {
    require_root
    install_packages
    create_users
    configure_firewall
    install_docker
    prepare_docker
    harden_ssh
    log "Done"
}

main "$@"
