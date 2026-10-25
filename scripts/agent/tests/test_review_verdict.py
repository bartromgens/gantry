import json
from pathlib import Path
from typing import Any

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


PATCH = """@@ -1,4 +1,5 @@
 import os
-import sys
+import json
+import re

 def f():
@@ -20,3 +21,4 @@ def g():
     x = 1
+    y = 2
     return x
\\ No newline at end of file"""

# A real patch, as GitHub returned it for the canary's PR #13 (shortened). GitHub starts a
# blank context line with a single space.
REAL_PATCH = "\n".join(
    [
        "@@ -10,14 +10,28 @@",
        " from rest_framework.response import Response",
        " ",
        " from api.models import Note",
        "-from api.serializers import ClientConfigSerializer, LoginSerializer",
        "+from api.serializers import (",
        "+    ClientConfigSerializer,",
        "+    LoginSerializer,",
        "+)",
        " ",
        " ",
        " class NoteViewSet(viewsets.ModelViewSet[Note]):",
    ]
)


def test_diff_lines_covers_added_and_context_lines() -> None:
    # New-file lines: 1 context, 2-3 added, 4-5 context; the second hunk starts at 21.
    assert review_verdict.diff_lines(PATCH) == {1, 2, 3, 4, 5, 21, 22, 23}


def test_diff_lines_on_a_real_github_patch() -> None:
    # Context 10-12, removed line skipped, added 13-16, context 17-19.
    assert review_verdict.diff_lines(REAL_PATCH) == set(range(10, 20))


def test_diff_lines_without_a_patch() -> None:
    assert review_verdict.diff_lines(None) == set()
    assert review_verdict.diff_lines("") == set()


def test_inline_comments_only_for_lines_in_the_diff() -> None:
    findings = [
        review_verdict.Finding("blocking", "On a changed line", "why", "a.py", 22),
        review_verdict.Finding("minor", "Outside the diff", "", "a.py", 99),
        review_verdict.Finding("nit", "Other file", "", "b.py", 22),
        review_verdict.Finding("nit", "No line", "", "a.py", None),
    ]
    comments = review_verdict.inline_comments(findings, {"a.py": review_verdict.diff_lines(PATCH)})
    assert comments == [
        {
            "path": "a.py",
            "line": 22,
            "side": "RIGHT",
            "body": "**blocking**: On a changed line\n\nwhy",
        }
    ]


def test_review_event() -> None:
    assert review_verdict.review_event(Verdict("approve", "s", [])) == "APPROVE"
    assert review_verdict.review_event(Verdict("request_changes", "s", [])) == "REQUEST_CHANGES"


def test_count_rounds_counts_reviews_and_fallback_comments() -> None:
    marker = review_verdict.MARKER
    reviews: list[list[dict[str, Any]]] = [
        [{"body": f"{marker} round=1 -->"}, {"body": "someone else"}, {"body": None}]
    ]
    comments: list[list[dict[str, Any]]] = [
        [{"body": f"{marker} round=2 -->"}, {"body": "chatter"}]
    ]
    assert review_verdict.count_rounds(reviews, comments) == 2
    assert review_verdict.count_rounds([], []) == 0
