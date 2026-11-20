import json
import subprocess
import urllib.error
from collections.abc import Sequence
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
    assert new_project.main(["demo"], env={}) == 1
    assert "error: DEPLOY_HOST is not set" in capsys.readouterr().err


def test_main_succeeds(github: FakeGitHub) -> None:
    assert new_project.main(["demo"], env=ENV) == 0
