import json
from pathlib import Path

import pytest

import review_verdict
from review_verdict import Verdict, next_step, parse, render


def raw(verdict: str = "approve", *severities: str) -> dict[str, object]:
    return {
        "verdict": verdict,
        "summary": "Does what the ticket asks.",
        "findings": [
            {"severity": s, "title": f"{s} finding", "detail": "why", "file": "a.py", "line": 3}
            for s in severities
        ],
    }


def test_approve_without_findings() -> None:
    assert parse(raw("approve")).verdict == "approve"


def test_blocking_finding_forces_request_changes() -> None:
    assert parse(raw("approve", "blocking")).verdict == "request_changes"


def test_request_changes_without_blocking_becomes_approve() -> None:
    # Style nits never justify request_changes.
    assert parse(raw("request_changes", "nit", "minor")).verdict == "approve"


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {"verdict": "maybe", "summary": "x"},
        {"verdict": "approve", "summary": ""},
        {"verdict": "approve", "summary": "x", "findings": [{"severity": "huge", "title": "t"}]},
        {"verdict": "approve", "summary": "x", "findings": [{"severity": "nit", "title": ""}]},
    ],
)
def test_invalid_verdicts_are_rejected(bad: object) -> None:
    with pytest.raises(ValueError):
        parse(bad)


def test_line_must_be_an_integer() -> None:
    data = raw("approve", "nit")
    data["findings"][0]["line"] = True  # type: ignore[index]  # findings is a list of dicts
    assert parse(data).findings[0].line is None


@pytest.mark.parametrize(
    ("verdict", "round_number", "expected"),
    [
        ("approve", 1, "approve"),
        ("request_changes", 1, "rework"),
        ("request_changes", 2, "rework"),
        ("request_changes", 3, "needs-attention"),
        ("approve", 3, "approve"),
    ],
)
def test_next_step(verdict: str, round_number: int, expected: str) -> None:
    assert next_step(Verdict(verdict, "s", []), round_number, max_rounds=3) == expected


def test_render_has_marker_and_escapes_pipes() -> None:
    data = raw("request_changes", "blocking")
    data["findings"][0]["title"] = "a | b"  # type: ignore[index]  # findings is a list of dicts
    body = render(parse(data), 2, 3, "rework")
    assert body.startswith(f"{review_verdict.MARKER} round=2 -->")
    assert "a \\| b" in body
    assert "round 2 of 3" in body


def test_dry_run_prints_without_calling_github(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "verdict.json"
    path.write_text(json.dumps(raw("request_changes", "blocking")))
    assert (
        review_verdict.main([str(path), "--repo", "o/r", "--pr", "1", "--sha", "abc", "--dry-run"])
        == 0
    )
    assert "next step: rework" in capsys.readouterr().out


def test_missing_verdict_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "verdict.json"
    path.write_text("")
    assert (
        review_verdict.main([str(path), "--repo", "o/r", "--pr", "1", "--sha", "abc", "--dry-run"])
        == 1
    )
