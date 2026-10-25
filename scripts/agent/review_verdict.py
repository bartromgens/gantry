"""Publish the AI reviewer's verdict on a PR. Plain code: no model is involved here.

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


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


def rounds_so_far(repo: str, pr: int) -> int:
    pages = json.loads(gh("api", f"repos/{repo}/issues/{pr}/comments", "--paginate", "--slurp"))
    return sum(1 for page in pages for c in page if c["body"].startswith(MARKER))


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
