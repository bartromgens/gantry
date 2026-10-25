#!/usr/bin/env bash
#
# Creates a database and role for a project on the shared Postgres, and stores the
# resulting DATABASE_URL as a GitHub Actions secret in the project's repository.
# The generated password goes straight from the server into the secret; it is not
# printed or written to disk locally. Re-running it rotates the password.
#
#   server/postgres/create-db.sh <host> <project> <owner/repo>
#
# Example: server/postgres/create-db.sh 62.212.79.172 canary bartromgens/gantry-canary

set -euo pipefail

host="${1:?usage: create-db.sh <host> <project> <owner/repo>}"
project="${2:?usage: create-db.sh <host> <project> <owner/repo>}"
repo="${3:?usage: create-db.sh <host> <project> <owner/repo>}"

if [[ ! "${project}" =~ ^[a-z][a-z0-9_]*$ ]]; then
    echo "Project name must match ^[a-z][a-z0-9_]*\$ to be a database name." >&2
    exit 1
fi

ssh "deploy@${host}" bash -s -- "${project}" <<'REMOTE' | gh secret set DATABASE_URL --repo "${repo}"
set -euo pipefail
project="$1"
password="$(openssl rand -hex 32)"
docker exec -i postgres psql -v ON_ERROR_STOP=1 -qU postgres -d postgres >/dev/null <<SQL
SELECT format('CREATE ROLE %I LOGIN', '${project}')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${project}')\gexec
ALTER ROLE "${project}" PASSWORD '${password}';
SELECT format('CREATE DATABASE %I OWNER %I', '${project}', '${project}')
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '${project}')\gexec
REVOKE ALL ON DATABASE "${project}" FROM PUBLIC;
SQL
printf 'postgres://%s:%s@postgres:5432/%s' "${project}" "${password}" "${project}"
REMOTE

echo "Created database '${project}' and set DATABASE_URL in ${repo}."
