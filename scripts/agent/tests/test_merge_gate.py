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
    reviews: list[dict[str, Any]] | None = None,
) -> list[str]:
    return blockers(
        pr,
        SHA,
        runs,
        statuses,
        reviews or [],
        APP,
        ["claude[bot]", "bartromgens"],
        ["check-test", "e2e"],
    )


def review(login: str, state: str, at: str) -> dict[str, Any]:
    return {"user": {"login": login}, "state": state, "submitted_at": at}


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


def test_a_person_requesting_changes_blocks_the_merge() -> None:
    reviews = [review("bartromgens", "CHANGES_REQUESTED", "2026-10-25T12:00:00Z")]
    assert "bartromgens has requested changes" in reasons(reviews=reviews)


def test_a_later_approval_clears_the_request() -> None:
    reviews = [
        review("bartromgens", "CHANGES_REQUESTED", "2026-10-25T12:00:00Z"),
        review("bartromgens", "APPROVED", "2026-10-25T13:00:00Z"),
    ]
    assert reasons(reviews=reviews) == []


def test_a_dismissed_request_does_not_block() -> None:
    reviews = [
        review("bartromgens", "CHANGES_REQUESTED", "2026-10-25T12:00:00Z"),
        review("bartromgens", "DISMISSED", "2026-10-25T13:00:00Z"),
    ]
    assert reasons(reviews=reviews) == []


def test_a_comment_or_pending_review_does_not_clear_a_request() -> None:
    reviews = [
        review("bartromgens", "CHANGES_REQUESTED", "2026-10-25T12:00:00Z"),
        review("bartromgens", "COMMENTED", "2026-10-25T13:00:00Z"),
        {"user": {"login": "bartromgens"}, "state": "PENDING", "submitted_at": None},
    ]
    assert "bartromgens has requested changes" in reasons(reviews=reviews)


def test_the_apps_own_earlier_request_is_replaced_by_its_approval() -> None:
    # What happened on canary PR #14: changes requested, then approved on the fixed commit.
    reviews = [
        review(APP, "CHANGES_REQUESTED", "2026-10-25T19:23:49Z"),
        review(APP, "APPROVED", "2026-10-25T19:29:07Z"),
    ]
    assert reasons(reviews=reviews) == []


def test_one_reviewers_approval_does_not_clear_anothers_request() -> None:
    reviews = [
        review("bartromgens", "CHANGES_REQUESTED", "2026-10-25T12:00:00Z"),
        review(APP, "APPROVED", "2026-10-25T13:00:00Z"),
    ]
    assert reasons(reviews=reviews) == ["bartromgens has requested changes"]


RENOVATE = "renovate[bot]"
RENOVATE_STATUSES: list[dict[str, Any]] = [
    {
        "context": "renovate-low-risk",
        "state": "success",
        "creator": {"login": APP},
        "updated_at": "2026-10-25T11:00:00Z",
    }
]


def label(*names: str) -> list[dict[str, str]]:
    return [{"name": n} for n in names]


def renovate_reasons(
    labels: list[str] | None = None,
    files: list[str] | None = None,
    statuses: list[dict[str, Any]] = RENOVATE_STATUSES,
) -> list[str]:
    pr = changed(user={"login": RENOVATE}, labels=label(*(labels or ["update-low-risk"])))
    return blockers(
        pr,
        SHA,
        RUNS,
        statuses,
        [],
        APP,
        ["claude[bot]", "bartromgens"],
        ["check-test", "e2e"],
        files or ["uv.lock", "pyproject.toml"],
        RENOVATE,
    )


def test_a_low_risk_renovate_pr_merges_without_the_ai_review() -> None:
    assert renovate_reasons() == []


def test_renovate_is_not_allowed_without_the_renovate_path() -> None:
    assert any("not allowed" in r for r in reasons(changed(user={"login": RENOVATE})))


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        ([], "did not label"),
        (["update-low-risk", "update-risky"], "update-risky"),
        (["update-risky"], "did not label"),
    ],
)
def test_renovate_labels(labels: list[str], expected: str) -> None:
    result = renovate_reasons(labels=labels or ["other"])
    assert any(expected in r for r in result)


def test_renovate_may_only_change_dependency_files() -> None:
    result = renovate_reasons(files=["uv.lock", "app/views.py"])
    assert any("app/views.py" in r for r in result)


@pytest.mark.parametrize(
    "files",
    [
        ["frontend/package.json", "frontend/package-lock.json"],
        ["backend/pyproject.toml", "backend/uv.lock"],
        ["e2e/package-lock.json", "backend/requirements-dev.txt"],
    ],
)
def test_renovate_may_change_manifests_in_subdirectories(files: list[str]) -> None:
    assert renovate_reasons(files=files) == []


def test_a_manifest_name_in_a_directory_does_not_make_other_files_dependency_files() -> None:
    result = renovate_reasons(files=["frontend/package.json/evil.py", "frontend/src/app/app.ts"])
    assert any("frontend/package.json/evil.py" in r and "app.ts" in r for r in result)


def test_renovate_needs_its_own_status_from_the_app() -> None:
    assert any("no renovate-low-risk status" in r for r in renovate_reasons(statuses=[]))
    assert any("no renovate-low-risk status" in r for r in renovate_reasons(statuses=STATUSES))
    forged = [{**RENOVATE_STATUSES[0], "creator": {"login": "someone"}}]
    assert any("not gantry-merge-gate[bot]" in r for r in renovate_reasons(statuses=forged))


def test_renovate_still_needs_green_checks() -> None:
    pr = changed(user={"login": RENOVATE}, labels=label("update-low-risk"))
    failing = [{"name": "ci / e2e", "status": "completed", "conclusion": "failure"}, *RUNS[:1]]
    result = blockers(
        pr, SHA, failing, RENOVATE_STATUSES, [], APP, [], ["e2e"], ["uv.lock"], RENOVATE
    )
    assert any("e2e" in r for r in result)
