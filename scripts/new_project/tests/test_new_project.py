import json
import re
import subprocess
import urllib.error
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

import new_project
from new_project import Config, SetupError

ENV = {
    "DEPLOY_HOST": "203.0.113.1",
    "DEPLOY_SSH_KEY": "-----BEGIN KEY-----\nabc\n-----END KEY-----\n",
    "MERGE_GATE_CLIENT_ID": "Iv23li",
    "MERGE_GATE_PRIVATE_KEY": "pem-text",
    "CLAUDE_CODE_OAUTH_TOKEN": "oauth-token\n",
    "SENTRY_AUTH_TOKEN": "sentry-token",
    "SENTRY_DSN": "https://key@sentry.example/1",
}


class FakeGitHub:
    """Stands in for `gh` and `ssh-keyscan`, and keeps the repo's state."""

    def __init__(self, repo_exists: bool = False, secrets: dict[str, str] | None = None) -> None:
        self.repo_exists = repo_exists
        self.secrets = dict(secrets or {})
        self.variables: dict[str, str] = {}
        self.created: list[str] = []
        self.labels: list[str] = []
        self.drop: set[str] = set()  # names to silently not store, to test the final check

    def run(
        self, args: Sequence[str], stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        def done(returncode: int = 0, stdout: str = "") -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, returncode, stdout, "")

        match list(args):
            case ["gh", "repo", "view", _]:
                return done(0 if self.repo_exists else 1)
            case ["gh", "repo", "create", repo, "--private"]:
                self.repo_exists = True
                self.created.append(repo)
            case ["gh", "label", "create", name, "--repo", _, *rest]:
                assert "--force" in rest  # so that re-running setup does not fail
                self.labels.append(name)
            case ["gh", "secret", "set", name, "--repo", _]:
                assert stdin is not None
                if name not in self.drop:
                    self.secrets[name] = stdin
            case ["gh", "variable", "set", name, "--repo", _, "--body", value]:
                if name not in self.drop:
                    self.variables[name] = value
            case ["gh", "secret", "list", "--repo", _, "--json", "name"]:
                return done(stdout=json.dumps([{"name": n} for n in self.secrets]))
            case ["gh", "variable", "list", "--repo", _, "--json", "name"]:
                return done(stdout=json.dumps([{"name": n} for n in self.variables]))
            case ["ssh-keyscan", "-t", "ed25519", host]:
                return done(stdout=f"# {host}:22 SSH-2.0-OpenSSH\n{host} ssh-ed25519 AAAA\n")
            case _:
                raise AssertionError(f"unexpected command {args}")
        return done()


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(new_project, "run", fake.run)
    return fake


def setup(env: dict[str, str] | None = None, **kwargs: Any) -> None:
    options: dict[str, Any] = {"slug": "demo", "team": None, "dry_run": False} | kwargs
    new_project.setup(
        Config(env or ENV), "demo", options["slug"], options["team"], options["dry_run"]
    )


def test_creates_repo_variables_and_secrets(github: FakeGitHub) -> None:
    setup()
    assert github.created == ["bartromgens/demo"]
    assert github.variables == {
        "DEPLOY_HOST": "203.0.113.1",
        "DEPLOY_KNOWN_HOSTS": "203.0.113.1 ssh-ed25519 AAAA",
        "MERGE_GATE_CLIENT_ID": "Iv23li",
    }
    assert set(github.secrets) == set(new_project.EXPECTED_SECRETS)


def test_creates_the_agent_label(github: FakeGitHub) -> None:
    setup()
    assert github.labels == ["agent"]


def test_the_agent_label_is_ensured_on_an_existing_repo(github: FakeGitHub) -> None:
    github.repo_exists = True
    setup()
    assert github.labels == ["agent"]


def test_secret_values_carry_no_trailing_whitespace(github: FakeGitHub) -> None:
    setup()
    assert github.secrets["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-token"
    assert github.secrets["DEPLOY_SSH_KEY"] == "-----BEGIN KEY-----\nabc\n-----END KEY-----"
    assert github.secrets["SMOKE_USER"].startswith("smoke:")
    assert len(github.secrets["SMOKE_USER"]) == len("smoke:") + 32
    assert len(github.secrets["POSTGRES_PASSWORD"]) == 64


def test_existing_repo_is_not_created_again(github: FakeGitHub) -> None:
    github.repo_exists = True
    setup()
    assert github.created == []


def test_generated_secrets_are_never_replaced(github: FakeGitHub) -> None:
    github.secrets = {name: "old" for name in new_project.GENERATED_SECRETS}
    setup()
    assert all(github.secrets[name] == "old" for name in new_project.GENERATED_SECRETS)
    assert github.secrets["SENTRY_AUTH_TOKEN"] == "sentry-token"


def test_dry_run_runs_no_command_and_no_request(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("a dry run must not call anything")

    monkeypatch.setattr(new_project, "run", fail)
    monkeypatch.setattr(new_project, "http_json", fail)
    setup(dry_run=True)
    setup(
        {k: v for k, v in ENV.items() if k != "SENTRY_DSN"} | {"SENTRY_ADMIN_TOKEN": "t"},
        dry_run=True,
    )


def test_incomplete_repo_is_reported(github: FakeGitHub) -> None:
    github.drop = {"SENTRY_DSN", "DEPLOY_KNOWN_HOSTS"}
    with pytest.raises(SetupError, match=r"secret SENTRY_DSN.*variable DEPLOY_KNOWN_HOSTS"):
        setup()


@pytest.mark.parametrize("missing", new_project.REQUIRED_ENV)
def test_every_required_value_is_checked(github: FakeGitHub, missing: str) -> None:
    with pytest.raises(SetupError, match=missing):
        setup({k: v for k, v in ENV.items() if k != missing})
    assert github.created == []


@pytest.mark.parametrize(
    ("kwargs", "env"),
    [
        ({}, {"DEPLOY_HOST": "ssh://deploy@host"}),
        ({}, {"SENTRY_URL": "http://sentry.example"}),
        ({"slug": 'a", "x": "y'}, {}),
        ({"team": "Team One"}, {}),
    ],
)
def test_bad_input_is_rejected_before_anything_runs(
    github: FakeGitHub, kwargs: dict[str, Any], env: dict[str, str]
) -> None:
    with pytest.raises(SetupError):
        setup(ENV | env, **kwargs)
    assert github.created == []


def test_a_dsn_or_an_admin_token_is_required(github: FakeGitHub) -> None:
    with pytest.raises(SetupError, match="no Sentry DSN"):
        setup({k: v for k, v in ENV.items() if k != "SENTRY_DSN"})


class FakeSentry:
    def __init__(self, exists: bool) -> None:
        self.exists = exists
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(
        self, method: str, url: str, token: str, body: dict[str, Any] | None = None
    ) -> Any:
        assert token == "admin"
        self.calls.append((method, url, body))
        if method == "POST":
            self.exists = True
            return {}
        if not self.exists:
            raise urllib.error.HTTPError(url, 404, "not found", None, None)  # type: ignore[arg-type]
        return [{"dsn": {"public": "https://k@sentry.example/9"}}]


ADMIN_ENV = {k: v for k, v in ENV.items() if k != "SENTRY_DSN"} | {"SENTRY_ADMIN_TOKEN": "admin"}


def test_sentry_project_is_created_when_missing(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    sentry = FakeSentry(exists=False)
    monkeypatch.setattr(new_project, "http_json", sentry)
    setup(ADMIN_ENV, team="platform")
    assert github.secrets["SENTRY_DSN"] == "https://k@sentry.example/9"
    method, url, body = sentry.calls[1]
    assert (method, url) == ("POST", "https://sentry.io/api/0/teams/bartromgens/platform/projects/")
    assert body == {"name": "demo", "slug": "demo", "platform": "python-django"}


def test_sentry_project_is_reused_when_it_exists(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    sentry = FakeSentry(exists=True)
    monkeypatch.setattr(new_project, "http_json", sentry)
    setup(ADMIN_ENV)
    assert [call[0] for call in sentry.calls] == ["GET"]
    assert github.secrets["SENTRY_DSN"] == "https://k@sentry.example/9"


def test_missing_sentry_project_needs_a_team(
    github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(new_project, "http_json", FakeSentry(exists=False))
    with pytest.raises(SetupError, match="--sentry-team"):
        setup(ADMIN_ENV)


def test_main_reports_errors_without_a_traceback(
    github: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert new_project.main(["setup", "demo"], env={}) == 1
    assert "error: DEPLOY_HOST is not set" in capsys.readouterr().err


def test_main_succeeds(github: FakeGitHub) -> None:
    assert new_project.main(["setup", "demo"], env=ENV) == 0


class FakeFirstPush:
    """Stands in for git, uv and gh for `push`; every check passes until a test breaks one."""

    def __init__(self) -> None:
        self.branch = "main"
        self.dirty = ""
        self.origin: str | None = None
        self.conformance = ""  # failure output; empty when the check passes
        self.repo_exists = True
        self.missing: set[str] = set()
        self.has_commits = False
        self.gantry_visibility: str | None = "PRIVATE"  # None when gh cannot read it
        self.access_level = "user"
        self.pushed: list[str] = []

    def run(
        self, args: Sequence[str], stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        def done(
            returncode: int = 0, stdout: str = "", stderr: str = ""
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args, returncode, stdout, stderr)

        match list(args):
            case ["git", "-C", _, "rev-parse", "--abbrev-ref", "HEAD"]:
                return done(stdout=self.branch + "\n")
            case ["git", "-C", _, "status", "--porcelain"]:
                return done(stdout=self.dirty)
            case ["git", "-C", _, "remote", "get-url", "origin"]:
                return done(0, self.origin) if self.origin else done(2)
            case ["git", "-C", _, "remote", "add", "origin", url]:
                self.origin = url
            case ["git", "-C", _, "push", "-u", "origin", "main"]:
                self.pushed.append(self.origin or "")
            case ["uv", "run", "--project", _, "python", _, _]:
                return done(1 if self.conformance else 0, self.conformance)
            case ["gh", "repo", "view", _]:
                return done(0 if self.repo_exists else 1)
            case ["gh", kind, "list", "--repo", _, "--json", "name"]:
                names = (
                    new_project.EXPECTED_SECRETS
                    if kind == "secret"
                    else new_project.EXPECTED_VARIABLES
                )
                present = [{"name": n} for n in names if n not in self.missing]
                return done(stdout=json.dumps(present))
            case ["gh", "api", "repos/bartromgens/demo/commits?per_page=1"]:
                if self.has_commits:
                    return done(stdout="[]")
                return done(1, stderr="gh: Git Repository is empty. (HTTP 409)")
            case ["gh", "variable", "get", "DEPLOY_HOST", "--repo", _]:
                return done(stdout="203.0.113.1\n")
            case ["gh", "repo", "view", "bartromgens/gantry", "--json", "visibility"]:
                if self.gantry_visibility is None:
                    return done(1)
                return done(stdout=json.dumps({"visibility": self.gantry_visibility}))
            case ["gh", "api", "repos/bartromgens/gantry/actions/permissions/access"]:
                if self.gantry_visibility == "PUBLIC":
                    return done(1, stderr="gh: Access policy only applies to private (HTTP 422)")
                return done(stdout=json.dumps({"access_level": self.access_level}))
            case _:
                raise AssertionError(f"unexpected command {args}")
        return done()


DNS = {
    "demo.sandbox.example": {"203.0.113.1"},
    "wrong.example": {"198.51.100.7"},
    "203.0.113.1": {"203.0.113.1"},
}


@pytest.fixture
def first_push(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[FakeFirstPush, Path]:
    fake = FakeFirstPush()
    monkeypatch.setattr(new_project, "run", fake.run)
    monkeypatch.setattr(new_project, "resolve", lambda host: DNS.get(host, set()))
    project_dir = tmp_path / "demo"
    project_dir.mkdir()
    (project_dir / ".gantry.yml").write_text("review_rounds: 3\ndomain: demo.sandbox.example\n")
    return fake, project_dir


def test_push_adds_the_remote_and_pushes_when_everything_is_ready(
    first_push: tuple[FakeFirstPush, Path],
) -> None:
    fake, project_dir = first_push
    new_project.push(project_dir, dry_run=False)
    assert fake.pushed == ["git@github.com:bartromgens/demo.git"]


def test_push_keeps_a_matching_remote(first_push: tuple[FakeFirstPush, Path]) -> None:
    fake, project_dir = first_push
    fake.origin = "https://github.com/bartromgens/demo.git\n"
    new_project.push(project_dir, dry_run=False)
    assert len(fake.pushed) == 1


def test_push_dry_run_checks_but_does_not_push(first_push: tuple[FakeFirstPush, Path]) -> None:
    fake, project_dir = first_push
    new_project.push(project_dir, dry_run=True)
    assert fake.pushed == []
    assert fake.origin is None


def test_push_needs_no_access_setting_when_gantry_is_public(
    first_push: tuple[FakeFirstPush, Path],
) -> None:
    fake, project_dir = first_push
    fake.gantry_visibility = "PUBLIC"
    new_project.push(project_dir, dry_run=False)
    assert len(fake.pushed) == 1


def test_push_checks_the_access_setting_when_visibility_is_unknown(
    first_push: tuple[FakeFirstPush, Path],
) -> None:
    fake, project_dir = first_push
    fake.gantry_visibility = None
    fake.access_level = "none"
    with pytest.raises(SetupError, match="Actions > Access"):
        new_project.push(project_dir, dry_run=False)
    assert fake.pushed == []


@pytest.mark.parametrize(
    ("breaks", "message"),
    [
        (lambda f, d: setattr(f, "branch", "work"), "branch is work"),
        (lambda f, d: setattr(f, "dirty", " M a.py\n"), "uncommitted changes"),
        (lambda f, d: setattr(f, "origin", "git@github.com:someone/else.git"), "someone/else"),
        (lambda f, d: setattr(f, "conformance", "FAIL L5: Makefile missing\n"), "FAIL L5"),
        (lambda f, d: setattr(f, "repo_exists", False), "run `new_project.py setup` first"),
        (lambda f, d: setattr(f, "missing", {"SENTRY_DSN"}), "no secret SENTRY_DSN"),
        (lambda f, d: setattr(f, "has_commits", True), "already has commits"),
        (lambda f, d: setattr(f, "access_level", "none"), "Actions > Access"),
        (
            lambda f, d: (d / ".gantry.yml").write_text("domain: other.example\n"),
            "other.example does not resolve",
        ),
        (
            lambda f, d: (d / ".gantry.yml").write_text("domain: wrong.example\n"),
            "not to 203.0.113.1",
        ),
        (lambda f, d: (d / ".gantry.yml").write_text("review_rounds: 3\n"), "no domain"),
    ],
)
def test_push_refuses_when_a_check_fails(
    first_push: tuple[FakeFirstPush, Path], breaks: Any, message: str
) -> None:
    fake, project_dir = first_push
    breaks(fake, project_dir)
    with pytest.raises(SetupError, match=re.escape(message)):
        new_project.push(project_dir, dry_run=False)
    assert fake.pushed == []


def test_push_reports_every_problem_at_once(first_push: tuple[FakeFirstPush, Path]) -> None:
    fake, project_dir = first_push
    fake.dirty = " M a.py\n"
    fake.access_level = "none"
    with pytest.raises(SetupError) as error:
        new_project.push(project_dir, dry_run=False)
    assert "uncommitted changes" in str(error.value)
    assert "Actions > Access" in str(error.value)
