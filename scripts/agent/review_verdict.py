"""Publish the AI reviewer's verdict on a PR. Plain code: no model is involved here.

The verdict is submitted as a real GitHub review by the merge-gate App (Approve or
Request changes), with an inline comment on each diff line a finding points at; the
review body carries the full findings table. If GitHub refuses the review, the same
text is posted as a plain PR comment, so the loop never stalls. The `ai-review`
commit status stays the merge gate's input.

Usage:
  python review_verdict.py <verdict.json> --repo <owner/repo> --pr <n> --sha <sha>
      [--max-rounds 3] [--notify bartromgens] [--dry-run]

The reviewer (review.yml) writes its verdict as JSON. This script validates it,
enforces the rule that only blocking findings justify request_changes, posts the
findings as a PR comment, sets the `ai-review` commit status, and then either
dispatches the author agent for another round or parks the PR as needs-attention.
"""

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

STATUS_CONTEXT = "ai-review"
MARKER = "<!-- gantry-review"
SEVERITIES = ("blocking", "minor", "nit")
NEEDS_ATTENTION = "needs-attention"


@dataclass(frozen=True)
class Finding:
    severity: str
    title: str
    detail: str
    file: str | None = None
    line: int | None = None


@dataclass(frozen=True)
class Verdict:
    verdict: str  # approve | request_changes
    summary: str
    findings: list[Finding]

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "blocking"]


def parse(raw: Any) -> Verdict:
    """Validate the reviewer's JSON and apply the blocking-findings rule."""
    if not isinstance(raw, dict):
        raise ValueError("verdict must be a JSON object")
    if raw.get("verdict") not in ("approve", "request_changes"):
        raise ValueError(f"verdict must be approve or request_changes, got {raw.get('verdict')!r}")
    summary = raw.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("summary must be a non-empty string")
    findings = []
    for i, f in enumerate(raw.get("findings") or []):
        if not isinstance(f, dict) or f.get("severity") not in SEVERITIES:
            raise ValueError(f"finding {i} needs a severity from {SEVERITIES}")
        if not isinstance(f.get("title"), str) or not f["title"].strip():
            raise ValueError(f"finding {i} needs a title")
        line = f.get("line")
        findings.append(
            Finding(
                severity=f["severity"],
                title=f["title"].strip(),
                detail=str(f.get("detail") or "").strip(),
                file=f.get("file") or None,
                line=line if isinstance(line, int) and not isinstance(line, bool) else None,
            )
        )
    # The rule, enforced here rather than trusted to the model: only blocking findings
    # justify request_changes, and blocking findings always mean request_changes.
    verdict = "request_changes" if any(f.severity == "blocking" for f in findings) else "approve"
    return Verdict(verdict, summary.strip(), findings)


def next_step(verdict: Verdict, round_number: int, max_rounds: int) -> str:
    """approve, rework (dispatch the author agent) or needs-attention (park the PR)."""
    if verdict.verdict == "approve":
        return "approve"
    return "rework" if round_number < max_rounds else "needs-attention"


def render(verdict: Verdict, round_number: int, max_rounds: int, step: str) -> str:
    icon = "✅" if verdict.verdict == "approve" else "❌"
    lines = [
        f"{MARKER} round={round_number} -->",
        f"## {icon} AI review, round {round_number} of {max_rounds}: `{verdict.verdict}`",
        "",
        verdict.summary,
    ]
    if verdict.findings:
        lines += ["", "| # | Severity | Where | Finding |", "| --- | --- | --- | --- |"]
        for i, f in enumerate(verdict.findings, 1):
            where = (
                f"`{f.file}:{f.line}`" if f.file and f.line else (f"`{f.file}`" if f.file else "")
            )
            title = f.title.replace("|", "\\|")
            lines.append(f"| {i} | {f.severity} | {where} | {title} |")
        details = [f for f in verdict.findings if f.detail]
        if details:
            lines += ["", "<details><summary>Details</summary>", ""]
            for i, f in enumerate(verdict.findings, 1):
                if f.detail:
                    lines += [f"**{i}. {f.title}**", "", f.detail, ""]
            lines.append("</details>")
    lines.append("")
    if step == "rework":
        lines.append("The author agent will address the blocking findings.")
    elif step == "needs-attention":
        lines.append(
            f"Still blocking after {max_rounds} rounds: this PR is labelled "
            f"`{NEEDS_ATTENTION}` and will not be merged automatically."
        )
    else:
        lines.append("Approved. The merge gate merges once all checks pass.")
    return "\n".join(lines)


def diff_lines(patch: str | None) -> set[int]:
    """Line numbers on the new side of a file's patch that can take an inline comment.

    GitHub only accepts inline comments on lines inside the diff: added lines and the
    context lines around them.
    """
    lines: set[int] = set()
    new = 0
    for line in (patch or "").splitlines():
        header = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if header:
            new = int(header.group(1))
        elif line.startswith("\\") or line.startswith("-"):
            continue  # "\ No newline at end of file", or a removed line
        elif new:
            lines.add(new)
            new += 1
    return lines


def inline_comments(
    findings: list[Finding], commentable: dict[str, set[int]]
) -> list[dict[str, Any]]:
    """The findings that point at a line inside the diff, as review comments."""
    comments = []
    for f in findings:
        if f.file and f.line and f.line in commentable.get(f.file, set()):
            body = f"**{f.severity}**: {f.title}" + (f"\n\n{f.detail}" if f.detail else "")
            comments.append({"path": f.file, "line": f.line, "side": "RIGHT", "body": body})
    return comments


def review_event(verdict: Verdict) -> str:
    return "APPROVE" if verdict.verdict == "approve" else "REQUEST_CHANGES"


def count_rounds(
    review_pages: list[list[dict[str, Any]]], comment_pages: list[list[dict[str, Any]]]
) -> int:
    """Rounds so far: reviews and fallback comments that start with the marker."""
    return sum(
        1
        for pages in (review_pages, comment_pages)
        for page in pages
        for item in page
        if (item.get("body") or "").startswith(MARKER)
    )


def gh(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["gh", *args], input=stdin, capture_output=True, text=True, check=True
    ).stdout


def gh_pages(path: str) -> list[list[dict[str, Any]]]:
    pages: list[list[dict[str, Any]]] = json.loads(gh("api", path, "--paginate", "--slurp"))
    return pages


def rounds_so_far(repo: str, pr: int) -> int:
    return count_rounds(
        gh_pages(f"repos/{repo}/pulls/{pr}/reviews"),
        gh_pages(f"repos/{repo}/issues/{pr}/comments"),
    )


def submit_review(repo: str, pr: int, sha: str, verdict: Verdict, body: str) -> int:
    """Submit the review with inline comments; returns how many inline comments it has."""
    commentable = {
        f["filename"]: diff_lines(f.get("patch"))
        for page in gh_pages(f"repos/{repo}/pulls/{pr}/files")
        for f in page
    }
    comments = inline_comments(verdict.findings, commentable)
    payload = {
        "commit_id": sha,
        "body": body,
        "event": review_event(verdict),
        "comments": comments,
    }
    gh(
        "api", f"repos/{repo}/pulls/{pr}/reviews", "--method", "POST", "--input", "-",
        stdin=json.dumps(payload),
    )  # fmt: skip
    return len(comments)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("verdict", type=Path)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--notify", default="bartromgens")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    try:
        verdict = parse(json.loads(args.verdict.read_text() or "null"))
    except (ValueError, json.JSONDecodeError) as error:
        # A missing or malformed verdict is never an approval.
        print(f"Invalid verdict: {error}", file=sys.stderr)
        if not args.dry_run:
            gh("api", f"repos/{args.repo}/statuses/{args.sha}", "-f", "state=error",
               "-f", f"context={STATUS_CONTEXT}", "-f", "description=The reviewer returned no valid verdict",
               "-f", f"target_url={args.run_url}")  # fmt: skip
        return 1

    round_number = (0 if args.dry_run else rounds_so_far(args.repo, args.pr)) + 1
    step = next_step(verdict, round_number, args.max_rounds)
    comment = render(verdict, round_number, args.max_rounds, step)
    print(comment)
    print(f"\nnext step: {step}")
    if args.dry_run:
        return 0

    try:
        inline = submit_review(args.repo, args.pr, args.sha, verdict, comment)
        print(f"submitted a {review_event(verdict)} review with {inline} inline comment(s)")
    except subprocess.CalledProcessError as error:
        # Never stall the loop over presentation: fall back to a plain comment.
        reason = (error.stderr or "").strip()[:300]
        print(f"GitHub refused the review ({reason}); posting a comment", file=sys.stderr)
        gh("pr", "comment", str(args.pr), "--repo", args.repo, "--body", comment)
    state = "success" if verdict.verdict == "approve" else "failure"
    description = f"round {round_number}: {verdict.verdict} ({len(verdict.blocking)} blocking)"
    gh("api", f"repos/{args.repo}/statuses/{args.sha}", "-f", f"state={state}",
       "-f", f"context={STATUS_CONTEXT}", "-f", f"description={description}",
       "-f", f"target_url={args.run_url}")  # fmt: skip
    if step == "rework":
        gh("workflow", "run", "agent.yml", "--repo", args.repo, "-f", f"pr={args.pr}")
    elif step == "needs-attention":
        gh("label", "create", NEEDS_ATTENTION, "--repo", args.repo, "--color", "e99695", "--force")
        gh("pr", "edit", str(args.pr), "--repo", args.repo, "--add-label", NEEDS_ATTENTION,
           "--add-assignee", args.notify)  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
