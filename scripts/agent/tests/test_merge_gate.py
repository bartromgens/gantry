import copy
from typing import Any

import pytest

from merge_gate import blockers, protected_paths

APP = "gantry-merge-gate[bot]"
SHA = "abc123"
REPO = {"full_name": "bartromgens/gantry-canary", "default_branch": "main"}
PR: dict[str, Any] = {
    "state": "open",
    "draft": False,
    "head": {"sha": SHA, "repo": REPO},
    "base": {"ref": "main", "repo": REPO},
    "user": {"login": "claude[bot]"},
    "labels": [],
}
RUNS: list[dict[str, Any]] = [
    {"name": "ci / check-test", "status": "completed", "conclusion": "success"},
    {"name": "ci / e2e", "status": "completed", "conclusion": "success"},
    {"name": "review / review", "status": "completed", "conclusion": "success"},
]
STATUSES: list[dict[str, Any]] = [
    {
        "context": "ai-review",
        "state": "failure",
        "creator": {"login": APP},
        "updated_at": "2026-10-25T10:00:00Z",
    },
    {
        "context": "ai-review",
        "state": "success",
        "creator": {"login": APP},
        "updated_at": "2026-10-25T11:00:00Z",
    },
]


def reasons(
    pr: dict[str, Any] = PR,
    runs: list[dict[str, Any]] = RUNS,
    statuses: list[dict[str, Any]] = STATUSES,
) -> list[str]:
    return blockers(
        pr, SHA, runs, statuses, APP, ["claude[bot]", "bartromgens"], ["check-test", "e2e"]
    )


def changed(**changes: Any) -> dict[str, Any]:
    pr = copy.deepcopy(PR)
    for key, value in changes.items():
        pr[key] = value
    return pr


def test_all_conditions_met() -> None:
    assert reasons() == []


@pytest.mark.parametrize(
    ("pr", "expected"),
    [
        (changed(draft=True), "draft"),
        (changed(head={"sha": "other", "repo": REPO}), "head moved"),
        (changed(head={"sha": SHA, "repo": {"full_name": "someone/fork"}}), "fork"),
        (changed(head={"sha": SHA, "repo": None}), "fork"),
        (changed(base={"ref": "develop", "repo": REPO}), "default branch"),
        (changed(user={"login": "stranger"}), "not allowed"),
        (changed(labels=[{"name": "needs-attention"}]), "needs-attention"),
    ],
)
def test_pr_conditions(pr: dict[str, Any], expected: str) -> None:
    assert any(expected in r for r in reasons(pr=pr))


def test_failed_or_running_check_blocks() -> None:
    runs = copy.deepcopy(RUNS)
    runs[1]["conclusion"] = "failure"
    assert any("ci / e2e concluded failure" in r for r in reasons(runs=runs))
    runs[1].update(status="in_progress", conclusion=None)
    assert any("still in_progress" in r for r in reasons(runs=runs))


def test_required_checks_must_exist() -> None:
    assert any("required check e2e" in r for r in reasons(runs=RUNS[:1]))


def test_own_merge_check_is_ignored() -> None:
    runs = [*RUNS, {"name": "merge / merge", "status": "in_progress", "conclusion": None}]
    assert reasons(runs=runs) == []


def test_latest_review_status_counts() -> None:
    assert any("ai-review is failure" in r for r in reasons(statuses=list(reversed(STATUSES))[1:]))


def test_review_status_must_come_from_the_app() -> None:
    forged = [
        {**STATUSES[1], "creator": {"login": "claude[bot]"}, "updated_at": "2026-10-25T12:00:00Z"}
    ]
    assert any("set by claude[bot]" in r for r in reasons(statuses=STATUSES + forged))


def test_missing_review_status_blocks() -> None:
    assert "no ai-review status yet" in reasons(statuses=[])


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        "Dockerfile",
        "frontend/Dockerfile",
        "docker-compose.yml",
        "docker-compose.prod.yml",
        "Caddyfile",
        "Makefile",
    ],
)
def test_protected_paths(path: str) -> None:
    assert protected_paths([path, "backend/api/views.py"]) == [path]


def test_ordinary_paths_are_not_protected() -> None:
    assert protected_paths(["backend/api/views.py", "frontend/src/app/app.ts", "README.md"]) == []
