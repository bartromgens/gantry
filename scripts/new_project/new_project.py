"""Set up the GitHub repository and Sentry project for a new gantry project.

Usage: python3 scripts/new_project/new_project.py [--dry-run] [--sentry-team <team>]
                                                  <project> [<sentry-slug>]

Creates the private repo, generates the per-project secrets, copies the shared ones,
sets the repository variables, and checks that every name the callers need exists.
Secret values only travel through stdin into `gh secret set`; they are never printed
or written to disk. Idempotent: re-run it to fill in what is missing. It never
overwrites POSTGRES_PASSWORD, DJANGO_SECRET_KEY or SMOKE_USER, because changing them on
a live project breaks it.

Shared values come from the environment only. Keep them in one LastPass Secure Note
(KEY=value lines, multi-line keys in single quotes) and load it without it touching
the disk:

    (set -a; source <(lpass show --notes gantry/shared-env); set +a
     python3 scripts/new_project/new_project.py [--dry-run] <project>)

    DEPLOY_HOST              VPS address
    DEPLOY_SSH_KEY           the private gantry-deploy key (the key text, multi-line)
    MERGE_GATE_CLIENT_ID     client ID of the merge-gate App
    MERGE_GATE_PRIVATE_KEY   the merge-gate App's private key (the .pem text)
    CLAUDE_CODE_OAUTH_TOKEN  from `claude setup-token`
    SENTRY_AUTH_TOKEN        Sentry token for releases and source maps

Optional, to create the Sentry project and fetch its DSN:

    SENTRY_ADMIN_TOKEN       Sentry token with project:write
    SENTRY_ORG               default bartromgens
    SENTRY_URL               default https://sentry.io (the EU region host if the org lives there)

Without SENTRY_ADMIN_TOKEN, set SENTRY_DSN.

Not covered, still manual: installing the merge-gate, Claude and Renovate Apps on the
repo, DNS for a domain outside the sandbox wildcard, and Seer in Sentry.
"""

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

OWNER = "bartromgens"
DEFAULT_SENTRY_URL = "https://sentry.io"

REQUIRED_ENV = (
    "DEPLOY_HOST",
    "DEPLOY_SSH_KEY",
    "MERGE_GATE_CLIENT_ID",
    "MERGE_GATE_PRIVATE_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "SENTRY_AUTH_TOKEN",
)
# Generated once per project and never replaced: name -> (prefix, random bytes).
GENERATED_SECRETS = {
    "DJANGO_SECRET_KEY": ("", 32),
    "POSTGRES_PASSWORD": ("", 32),
    "SMOKE_USER": ("smoke:", 16),
}
EXPECTED_SECRETS = (
    "DEPLOY_SSH_KEY",
    "DJANGO_SECRET_KEY",
    "POSTGRES_PASSWORD",
    "SENTRY_DSN",
    "SENTRY_AUTH_TOKEN",
    "SMOKE_USER",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "MERGE_GATE_PRIVATE_KEY",
)
EXPECTED_VARIABLES = ("DEPLOY_HOST", "DEPLOY_KNOWN_HOSTS", "MERGE_GATE_CLIENT_ID")

NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*")


class SetupError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    env: Mapping[str, str]

    def shared(self, name: str) -> str:
        return self.env[name].strip()

    @property
    def sentry_url(self) -> str:
        return self.env.get("SENTRY_URL", DEFAULT_SENTRY_URL).rstrip("/")

    @property
    def sentry_org(self) -> str:
        return self.env.get("SENTRY_ORG") or OWNER


def run(args: Sequence[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a command and return it whatever its status; stdin carries any secret."""
    return subprocess.run(args, input=stdin, capture_output=True, text=True, check=False)


def run_ok(args: Sequence[str], stdin: str | None = None) -> str:
    result = run(args, stdin)
    if result.returncode != 0:
        raise SetupError(f"`{' '.join(args[:4])}` failed: {result.stderr.strip()}")
    return result.stdout


def http_json(method: str, url: str, token: str, body: dict[str, Any] | None = None) -> Any:
    request = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def check_config(config: Config, project: str, slug: str, team: str | None) -> None:
    if not NAME.fullmatch(project):
        raise SetupError("project name must be lowercase letters, digits, dashes and underscores")
    if not NAME.fullmatch(slug):
        raise SetupError(
            "the Sentry slug must be lowercase letters, digits, dashes and underscores"
        )
    if team is not None and not NAME.fullmatch(team):
        raise SetupError(
            "the Sentry team must be lowercase letters, digits, dashes and underscores"
        )
    for name in REQUIRED_ENV:
        if not config.env.get(name, "").strip():
            raise SetupError(f"{name} is not set in the environment")
    if not HOST.fullmatch(config.shared("DEPLOY_HOST")):
        raise SetupError("DEPLOY_HOST must be a bare host name or address")
    if not config.sentry_url.startswith("https://"):
        raise SetupError("SENTRY_URL must start with https://")
    if not config.env.get("SENTRY_DSN") and not config.env.get("SENTRY_ADMIN_TOKEN"):
        raise SetupError("no Sentry DSN: set SENTRY_ADMIN_TOKEN or SENTRY_DSN")


def gh_names(repo: str, kind: str) -> set[str]:
    output = run_ok(["gh", kind, "list", "--repo", repo, "--json", "name"])
    return {item["name"] for item in json.loads(output)}


def set_secret(repo: str, name: str, value: str) -> None:
    run_ok(["gh", "secret", "set", name, "--repo", repo], stdin=value.strip())


def set_variable(repo: str, name: str, value: str) -> None:
    run_ok(["gh", "variable", "set", name, "--repo", repo, "--body", value.strip()])


def known_hosts(host: str) -> str:
    output = run_ok(["ssh-keyscan", "-t", "ed25519", host])
    lines = [line for line in output.splitlines() if line.strip() and not line.startswith("#")]
    if not lines:
        raise SetupError(f"ssh-keyscan returned nothing for {host}")
    return "\n".join(lines)


def sentry_dsn(config: Config, slug: str, team: str | None) -> str:
    """The DSN of the Sentry project, creating the project when it does not exist yet."""
    token = config.env["SENTRY_ADMIN_TOKEN"]
    base = f"{config.sentry_url}/api/0"
    keys_url = f"{base}/projects/{config.sentry_org}/{slug}/keys/"
    try:
        keys = http_json("GET", keys_url, token)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise SetupError(f"Sentry answered {error.code} for project {slug}") from error
        if team is None:
            raise SetupError(
                f"Sentry project {slug} does not exist; pass --sentry-team to create it"
            ) from None
        body = {"name": slug, "slug": slug, "platform": "python-django"}
        http_json("POST", f"{base}/teams/{config.sentry_org}/{team}/projects/", token, body)
        log(f"created Sentry project {slug}")
        keys = http_json("GET", keys_url, token)
    if not keys:
        raise SetupError(f"Sentry project {slug} has no client keys")
    return str(keys[0]["dsn"]["public"])


def log(message: str) -> None:
    print(f"==> {message}", file=sys.stderr)


def setup(config: Config, project: str, slug: str, team: str | None, dry_run: bool) -> None:
    repo = f"{OWNER}/{project}"
    check_config(config, project, slug, team)
    prefix = "[dry run] " if dry_run else ""

    if dry_run:
        log(f"{prefix}create private repo {repo} if it does not exist")
    elif run(["gh", "repo", "view", repo]).returncode == 0:
        log(f"repo {repo} exists")
    else:
        run_ok(["gh", "repo", "create", repo, "--private"])
        log(f"created private repo {repo}")

    dsn = config.env.get("SENTRY_DSN", "").strip()
    if not dsn:
        if dry_run:
            log(f"{prefix}create Sentry project {slug} if needed and fetch its DSN")
            dsn = "dry-run"
        else:
            dsn = sentry_dsn(config, slug, team)

    variables = {
        "DEPLOY_HOST": config.shared("DEPLOY_HOST"),
        "DEPLOY_KNOWN_HOSTS": "dry-run" if dry_run else known_hosts(config.shared("DEPLOY_HOST")),
        "MERGE_GATE_CLIENT_ID": config.shared("MERGE_GATE_CLIENT_ID"),
    }
    for name, value in variables.items():
        if not dry_run:
            set_variable(repo, name, value)
        log(f"{prefix}set variable {name}")

    existing = set() if dry_run else gh_names(repo, "secret")
    secrets_to_set = {
        "SENTRY_DSN": dsn,
        "SENTRY_AUTH_TOKEN": config.shared("SENTRY_AUTH_TOKEN"),
        "CLAUDE_CODE_OAUTH_TOKEN": config.shared("CLAUDE_CODE_OAUTH_TOKEN"),
        "DEPLOY_SSH_KEY": config.shared("DEPLOY_SSH_KEY"),
        "MERGE_GATE_PRIVATE_KEY": config.shared("MERGE_GATE_PRIVATE_KEY"),
    }
    for name, (value_prefix, size) in GENERATED_SECRETS.items():
        if name in existing:
            log(f"keep existing secret {name}")
        else:
            secrets_to_set[name] = value_prefix + secrets.token_hex(size)
    for name, value in secrets_to_set.items():
        if not dry_run:
            set_secret(repo, name, value)
        log(f"{prefix}set secret {name}")

    if dry_run:
        log("dry run done; nothing was changed")
        return

    missing = [f"secret {n}" for n in EXPECTED_SECRETS if n not in gh_names(repo, "secret")]
    missing += [f"variable {n}" for n in EXPECTED_VARIABLES if n not in gh_names(repo, "variable")]
    if missing:
        raise SetupError(f"the repository is incomplete, missing: {', '.join(missing)}")
    log(f"{repo} is ready. Still manual: install the merge-gate, Claude and Renovate Apps on it,")
    log("DNS if the domain is not under the sandbox wildcard, and Seer in Sentry.")


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("project")
    parser.add_argument("sentry_slug", nargs="?")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sentry-team")
    args = parser.parse_args(argv)
    try:
        config = Config(os.environ if env is None else env)
        setup(
            config, args.project, args.sentry_slug or args.project, args.sentry_team, args.dry_run
        )
    except SetupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
