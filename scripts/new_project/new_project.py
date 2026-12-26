"""Set up the GitHub repository and Sentry project for a new gantry project, and push it.

Usage: python3 scripts/new_project/new_project.py setup [--dry-run] [--sentry-team <team>]
                                                        <project> [<sentry-slug>]
       python3 scripts/new_project/new_project.py push [--dry-run] <project-dir>

`setup` creates the private repo and its `agent` label (the label that starts the author
agent), generates the per-project secrets, copies the shared ones, sets the repository
variables, and checks that every name the callers need exists.
Secret values only travel through stdin into `gh secret set`; they are never printed
or written to disk. Idempotent: re-run it to fill in what is missing. It never
overwrites POSTGRES_PASSWORD, DJANGO_SECRET_KEY or SMOKE_USER, because changing them on
a live project breaks it.

`push` makes the first push of a project built from spec.md, which deploys it. It first
checks everything that deploy needs, reports every problem at once, and pushes nothing
unless all pass: a clean `main`, the conformance check, the repo's secrets and
variables, an empty repo, DNS for the domain in .gantry.yml pointing at DEPLOY_HOST,
and, while gantry is private, its Actions access setting. The repo name is the directory
name. It needs no shared values from the environment.

Shared values come from the environment only. Keep them in one LastPass Secure Note
(KEY=value lines, multi-line keys in single quotes) and load it without it touching
the disk:

    (set -a; source <(lpass show --notes gantry/shared-env); set +a
     python3 scripts/new_project/new_project.py setup [--dry-run] <project>)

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
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

OWNER = "bartromgens"
GANTRY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SENTRY_URL = "https://sentry.io"
AGENT_LABEL = ("agent", "5319e7", "Start the Claude Code author agent on this issue")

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
DOMAIN = re.compile(r"^domain:\s*[\"']?([^\s\"']+)", re.MULTILINE)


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


def missing_names(repo: str) -> list[str]:
    secrets_ = gh_names(repo, "secret")
    variables = gh_names(repo, "variable")
    missing = [f"secret {n}" for n in EXPECTED_SECRETS if n not in secrets_]
    return missing + [f"variable {n}" for n in EXPECTED_VARIABLES if n not in variables]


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

    # Labelling an issue `agent` starts the author agent, and GitHub only offers labels that
    # exist. --force makes this safe to repeat.
    label, color, description = AGENT_LABEL
    if not dry_run:
        run_ok(["gh", "label", "create", label, "--repo", repo, "--color", color,
                "--description", description, "--force"])  # fmt: skip
    log(f"{prefix}ensure label {label}")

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

    missing = missing_names(repo)
    if missing:
        raise SetupError(f"the repository is incomplete, missing: {', '.join(missing)}")
    log(f"{repo} is ready. Still manual: install the merge-gate, Claude and Renovate Apps on it,")
    log("DNS if the domain is not under the sandbox wildcard, and Seer in Sentry.")
    log("Next: build the project from spec.md, then run `new_project.py push <project-dir>`.")


def resolve(host: str) -> set[str]:
    try:
        return {str(info[4][0]) for info in socket.getaddrinfo(host, 443)}
    except socket.gaierror:
        return set()


def remote_matches(url: str, repo: str) -> bool:
    url = url.strip().removesuffix(".git")
    return url in (f"git@github.com:{repo}", f"https://github.com/{repo}")


def workflow_access_problems() -> list[str]:
    """Whether other repos may call gantry's workflows."""
    gantry = f"{OWNER}/gantry"
    view = run(["gh", "repo", "view", gantry, "--json", "visibility"])
    # Any repo can call a public repo's workflows, and GitHub answers 422 for the setting there.
    if view.returncode == 0 and json.loads(view.stdout).get("visibility") == "PUBLIC":
        return []
    access = run(["gh", "api", f"repos/{gantry}/actions/permissions/access"])
    level = json.loads(access.stdout).get("access_level") if access.returncode == 0 else None
    if level == "user":
        return []
    return [
        "gantry's Settings > Actions > Access must allow repositories owned by "
        f"{OWNER} (it is {level or 'unknown'}), or the callers cannot use its workflows"
    ]


def push_problems(project_dir: Path, repo: str) -> list[str]:
    """Everything the first deploy needs that can be checked; empty when ready."""
    problems = []

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return run(["git", "-C", str(project_dir), *args])

    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch.returncode != 0:
        problems.append(f"{project_dir} is not a git repository with a commit")
    elif branch.stdout.strip() != "main":
        problems.append(f"the current branch is {branch.stdout.strip()}, not main")
    elif git("status", "--porcelain").stdout.strip():
        problems.append("the working tree has uncommitted changes")
    origin = git("remote", "get-url", "origin")
    if origin.returncode == 0 and not remote_matches(origin.stdout, repo):
        problems.append(f"remote origin is {origin.stdout.strip()}, not {repo}")

    check = GANTRY_ROOT / "conformance" / "check.py"
    conformance = run(
        ["uv", "run", "--project", str(GANTRY_ROOT), "python", str(check), str(project_dir)]
    )
    if conformance.returncode != 0:
        failures = (conformance.stdout + conformance.stderr).strip().splitlines()
        problems.append("the conformance check fails:\n    " + "\n    ".join(failures))

    if run(["gh", "repo", "view", repo]).returncode != 0:
        return [*problems, f"repo {repo} does not exist; run `new_project.py setup` first"]
    problems += [
        f"the repo has no {name}; re-run `new_project.py setup`" for name in missing_names(repo)
    ]
    commits = run(["gh", "api", f"repos/{repo}/commits?per_page=1"])
    if commits.returncode == 0:
        problems.append(f"{repo} already has commits; this command only makes the first push")
    elif "empty" not in commits.stderr.lower():
        problems.append(f"could not read the commits of {repo}: {commits.stderr.strip()}")

    gantry_yml = project_dir / ".gantry.yml"
    match = DOMAIN.search(gantry_yml.read_text()) if gantry_yml.is_file() else None
    host = run(["gh", "variable", "get", "DEPLOY_HOST", "--repo", repo]).stdout.strip()
    if match is None:
        problems.append("no domain in .gantry.yml")
    elif host:
        domain = match.group(1)
        addresses = resolve(domain)
        if not addresses:
            problems.append(f"{domain} does not resolve; add its DNS record")
        elif not addresses & resolve(host):
            problems.append(f"{domain} resolves to {', '.join(sorted(addresses))}, not to {host}")

    return problems + workflow_access_problems()


def push(project_dir: Path, dry_run: bool) -> None:
    project_dir = project_dir.resolve()
    project = project_dir.name
    if not NAME.fullmatch(project):
        raise SetupError("the directory name is the project name and must be a valid one")
    repo = f"{OWNER}/{project}"
    problems = push_problems(project_dir, repo)
    if problems:
        raise SetupError("not pushing:\n  - " + "\n  - ".join(problems))
    if dry_run:
        log(f"[dry run] all checks pass; would push main to {repo}, which deploys it")
        return
    if run(["git", "-C", str(project_dir), "remote", "get-url", "origin"]).returncode != 0:
        run_ok(
            ["git", "-C", str(project_dir), "remote", "add", "origin", f"git@github.com:{repo}.git"]
        )
    run_ok(["git", "-C", str(project_dir), "push", "-u", "origin", "main"])
    log(f"pushed main to {repo}; the deploy runs at https://github.com/{repo}/actions")
    log("Still manual, if not done: install the merge-gate, Claude and Renovate Apps on it,")
    log("and enable Seer for the Sentry project.")


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    setup_parser = commands.add_parser("setup", help="create the repo, secrets and Sentry project")
    setup_parser.add_argument("project")
    setup_parser.add_argument("sentry_slug", nargs="?")
    setup_parser.add_argument("--dry-run", action="store_true")
    setup_parser.add_argument("--sentry-team")
    push_parser = commands.add_parser("push", help="check everything, then make the first push")
    push_parser.add_argument("project_dir", type=Path)
    push_parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "push":
            push(args.project_dir, args.dry_run)
            return 0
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
