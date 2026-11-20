import argparse
import json
import subprocess
import time
from typing import Any

import pytest
import repair
from repair import MARKER, count_repairs, decide, render, tail

APP = "gantry-merge-gate[bot]"
AUTHORS = ["claude[bot]"]


def comment(body: str, login: str = APP, at: str = "2026-11-20T10:00:00Z") -> dict[str, Any]:
    return {"user": {"login": login}, "body": body, "created_at": at}


def attempt(at: str = "2026-11-20T10:00:00Z") -> dict[str, Any]:
    return comment(f"{MARKER} reason=ci attempt=1 -->\n## repair", at=at)


def pr(**kwargs: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "number": 19,
        "state": "open",
        "draft": False,
        "user": {"login": "claude[bot]"},
        "labels": [],
        "head": {"sha": "abc"},
    }
    return base | kwargs


def test_the_first_failure_is_repaired() -> None:
    assert decide(pr(), [], APP, AUTHORS, 2) == ("repair", "")


def test_repair_attempts_are_counted_from_the_app_only() -> None:
    forged = comment(f"{MARKER} reason=ci attempt=1 -->", login="mallory")
    quoted = comment(f"I saw this: {MARKER} reason=ci -->")
    assert count_repairs([attempt(), forged, quoted, comment("hello")], APP) == 1


def test_the_budget_ends_in_a_park_not_another_attempt() -> None:
    comments = [attempt("2026-11-20T10:00:00Z"), attempt("2026-11-20T11:00:00Z")]
    action, why = decide(pr(), comments, APP, AUTHORS, 2, head_time="2026-11-20T12:00:00Z")
    assert action == "park"
    assert "2 repair attempts" in why


def test_a_forged_comment_cannot_use_up_or_extend_the_budget() -> None:
    forged = [comment(f"{MARKER} -->", login="mallory") for _ in range(5)]
    assert decide(pr(), forged, APP, AUTHORS, 2)[0] == "repair"


def test_one_attempt_left_still_repairs() -> None:
    comments = [attempt("2026-11-20T10:00:00Z")]
    assert decide(pr(), comments, APP, AUTHORS, 2, head_time="2026-11-20T11:00:00Z")[0] == "repair"


def test_an_agent_that_has_not_pushed_since_the_last_attempt_is_left_alone() -> None:
    comments = [attempt("2026-11-20T10:00:00Z")]
    action, why = decide(pr(), comments, APP, AUTHORS, 2, head_time="2026-11-20T09:59:00Z")
    assert action == "skip"
    assert "not pushed" in why


@pytest.mark.parametrize(
    "overrides",
    [
        {"state": "closed"},
        {"draft": True},
        {"user": {"login": "renovate[bot]"}},
        {"user": {"login": "bartromgens"}},
        {"labels": [{"name": "needs-attention"}]},
    ],
)
def test_prs_that_are_not_the_agents_to_repair_are_skipped(overrides: dict[str, Any]) -> None:
    assert decide(pr(**overrides), [], APP, AUTHORS, 2)[0] == "skip"


def test_a_parked_pr_is_not_parked_again() -> None:
    parked = pr(labels=[{"name": "needs-attention"}])
    comments = [attempt(), attempt()]
    assert decide(parked, comments, APP, AUTHORS, 2)[0] == "skip"


def test_tail_drops_colour_codes_and_timestamps_and_stays_bounded() -> None:
    log = "\n".join(f"2026-11-20T22:16:05.1234567Z \x1b[31mline {n}\x1b[0m" for n in range(500))
    out = tail(log)
    assert "\x1b" not in out
    assert "2026-11-20" not in out
    assert out.splitlines()[-1] == "line 499"
    assert len(out.splitlines()) == repair.LOG_LINES
    assert len(tail("x" * 100_000)) == repair.LOG_CHARS


def test_the_ci_comment_carries_the_marker_the_log_and_the_budget() -> None:
    body = render("ci", 1, 2, "Failed jobs: check-test\n\nboom ```", "https://example/run/1")
    assert body.startswith(f"{MARKER} reason=ci attempt=1 -->")
    assert "attempt 1 of 2" in body
    assert "Failed jobs: check-test" in body
    assert "https://example/run/1" in body
    assert body.count("```") == 2  # a log cannot close the code block early


def test_the_conflict_comment_needs_no_log() -> None:
    body = render("conflicts", 2, 2, "", "")
    assert body.startswith(f"{MARKER} reason=conflicts attempt=2 -->")
    assert "no longer merges cleanly" in body


class FakeGh:
    """Stands in for `gh`; records what the script asks it to do."""

    def __init__(self, comments: list[dict[str, Any]], prs: list[dict[str, Any]]) -> None:
        self.comments = comments
        self.prs = prs
        self.calls: list[tuple[str, ...]] = []
        self.mergeable: dict[int, bool | None] = {}
        self.commit_time = "2026-11-20T12:00:00Z"

    def __call__(self, *args: str, stdin: str | None = None, token: str | None = None) -> str:
        self.calls.append(args)
        path = args[1] if args[0] == "api" else ""
        if path.endswith("/comments"):
            return json.dumps([self.comments])
        if "/commits/" in path:
            return json.dumps({"commit": {"committer": {"date": self.commit_time}}})
        if path.startswith("repos/o/r/pulls?"):
            return json.dumps(self.prs)
        if "/pulls/" in path:
            number = int(path.rsplit("/", 1)[1])
            found = next(p for p in self.prs if p["number"] == number)
            return json.dumps(found | {"mergeable": self.mergeable.get(number)})
        return ""

    def did(self, *prefix: str) -> list[tuple[str, ...]]:
        return [c for c in self.calls if c[: len(prefix)] == prefix]


def args(**kwargs: Any) -> argparse.Namespace:
    base = {
        "app_login": APP,
        "authors": "claude[bot]",
        "max_repairs": 2,
        "notify": "bartromgens",
        "dry_run": False,
    }
    return argparse.Namespace(**(base | kwargs))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGh:
    gh = FakeGh([], [pr()])
    monkeypatch.setattr(repair, "gh", gh)
    return gh


def test_a_repair_posts_the_comment_then_dispatches_the_agent(fake: FakeGh) -> None:
    repair.repair("o/r", pr(), args(), "ci", "Failed jobs: e2e", "https://run")
    posted = fake.did("pr", "comment")
    assert len(posted) == 1
    assert MARKER in posted[0][posted[0].index("--body") + 1]
    assert fake.did("workflow", "run", "agent.yml", "--repo", "o/r", "-f", "pr=19")


def test_nothing_is_dispatched_when_the_budget_is_spent(fake: FakeGh) -> None:
    fake.comments = [attempt("2026-11-20T09:00:00Z"), attempt("2026-11-20T10:00:00Z")]
    repair.repair("o/r", pr(), args(), "ci", "x", "https://run")
    assert not fake.did("workflow")
    assert fake.did("pr", "edit", "19", "--repo", "o/r", "--add-label", "needs-attention",
                    "--add-assignee", "bartromgens")  # fmt: skip
    assert "gave up" in fake.did("pr", "comment")[0][-1]


def test_a_dry_run_changes_nothing(fake: FakeGh) -> None:
    repair.repair("o/r", pr(), args(dry_run=True), "ci", "x", "https://run")
    assert not fake.did("pr") and not fake.did("workflow")


def test_conflicts_only_touch_agent_prs_that_do_not_merge(
    fake: FakeGh, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "sleep", lambda s: None)
    fake.prs = [
        pr(number=1),  # merges cleanly
        pr(number=2),  # conflicts
        pr(number=3, user={"login": "renovate[bot]"}),  # not the agent's
    ]
    fake.mergeable = {1: True, 2: False, 3: False}
    monkeypatch.setattr(subprocess, "run", None)  # nothing may leave the fake
    code = repair.main(["conflicts", "--repo", "o/r", "--app-login", APP])
    assert code == 0
    dispatched = fake.did("workflow", "run")
    assert dispatched == [("workflow", "run", "agent.yml", "--repo", "o/r", "-f", "pr=2")]
    assert "reason=conflicts" in fake.did("pr", "comment")[0][-1]


def test_unknown_mergeability_is_retried_then_left_alone(
    fake: FakeGh, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[int] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    fake.mergeable = {19: None}
    assert repair.mergeable("o/r", 19) is None
    assert len(sleeps) == 6
    assert not fake.did("workflow")


def test_a_ci_failure_on_an_older_commit_is_ignored(fake: FakeGh) -> None:
    code = repair.main(
        ["ci", "--repo", "o/r", "--pr", "19", "--sha", "old", "--run-id", "7", "--app-login", APP]
    )
    assert code == 0
    assert not fake.did("pr") and not fake.did("workflow")
