"""The merge gate: plain code, no model. Merges a PR only when every condition holds.

Usage:
  python merge_gate.py --repo <owner/repo> --sha <sha> --app-login <app>[bot]
      [--allowed-authors claude[bot],bartromgens] [--required-checks check-test,e2e]
      [--notify bartromgens] [--renovate-login renovate[bot]] [--dry-run]

Runs when a commit status changes. For the open PR whose head is <sha> it checks:
  - the PR comes from a branch in this repo (never a fork), targets the default
    branch, is not a draft, and its head is still <sha>;
  - its author is allowed;
  - every check run on <sha> passed, including the required CI checks;
  - the latest `ai-review` status is success and was set by the merge-gate App;
  - nobody's latest review requests changes (a person's "Request changes" blocks the
    merge until they approve, dismiss it or the PR is closed);
  - the policy check: no changes to protected paths (those park the PR as
    needs-attention, so Bart decides). The one exception is a Renovate PR whose only
    protected changes are gantry bumps (see gantry_bump_files).
A Renovate PR (--renovate-login) takes a separate path instead of the AI review: it
merges when Renovate labelled it low risk (patch, minor, digest or lockfile updates, no
major), it changes only dependency manifests and lockfiles, and the `renovate-low-risk`
status was set by the App (renovate_risk.py, which runs after CI).
A gantry bump is a Renovate PR that only moves the commit SHA in the callers'
`uses: <gantry>/.github/workflows/<name>.yml@<sha> # main` lines, to a commit that is on
gantry's main. Any other change to a protected path still parks the PR for Bart.
Then it squash-merges with --match-head-commit, so a push after the checks cannot
slip in.
"""

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any

from review_verdict import NEEDS_ATTENTION, STATUS_CONTEXT

RENOVATE_CONTEXT = "renovate-low-risk"
# Set by renovate.json on Renovate PRs: low-risk update types, and anything that needs a
# person (a major update, or a 0.x minor, which may break). A grouped PR can carry both.
LOW_RISK_LABEL = "update-low-risk"
RISKY_LABEL = "update-risky"
# The only files a Renovate PR may change to merge without a person, in any directory: a
# project keeps them in subdirectories (backend/uv.lock, frontend/package-lock.json).
RENOVATE_FILES = (
    "uv.lock",
    "pyproject.toml",
    "requirements*.txt",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    ".pre-commit-config.yaml",
)

# Changes here can alter the pipeline that checks everything else, so Bart decides.
PROTECTED = (
    ".github/*",
    "Dockerfile",
    "*/Dockerfile",
    "docker-compose*.yml",
    "Caddyfile",
    "Makefile",
)
PASSING = {"success", "neutral", "skipped"}

GANTRY_REPO = "bartromgens/gantry"
CALLER_WORKFLOW = re.compile(r"\.github/workflows/[\w.-]+\.yml")
# A reusable-workflow reference as the caller templates write it: pinned by full SHA,
# with the branch it tracks in the trailing comment.
GANTRY_USES = re.compile(
    r"(?P<indent>\s*)uses: (?P<repo>[\w.-]+/[\w.-]+)/\.github/workflows/(?P<workflow>[\w.-]+\.yml)"
    r"@(?P<sha>[0-9a-f]{40}) # main"
)


def protected_paths(files: list[str]) -> list[str]:
    return [f for f in files if any(fnmatch.fnmatch(f, pattern) for pattern in PROTECTED)]


def bumped_shas(patch: str, gantry_repo: str) -> list[str]:
    """The new commit SHAs when a diff only moves gantry pins; empty when it does anything else.

    Every removed line must be a gantry `uses:` line that its added counterpart repeats
    unchanged apart from the SHA. Context lines and hunk headers carry no change.
    """
    removed: list[re.Match[str]] = []
    added: list[re.Match[str]] = []
    for line in patch.splitlines():
        if line.startswith(("+", "-")):
            match = GANTRY_USES.fullmatch(line[1:])
            if match is None or match["repo"] != gantry_repo:
                return []
            (added if line[0] == "+" else removed).append(match)
    if not added or len(added) != len(removed):
        return []
    for old, new in zip(removed, added, strict=True):
        if (old["indent"], old["workflow"]) != (new["indent"], new["workflow"]) or (
            old["sha"] == new["sha"]
        ):
            return []
    return [new["sha"] for new in added]


def gantry_bump_files(
    files: list[dict[str, Any]], gantry_repo: str, on_main: Callable[[str], bool]
) -> list[str]:
    """Caller workflows whose only change is a gantry bump to a commit on gantry's main.

    Gantry's workflows run with the project's deploy secrets, so what makes a bump safe
    enough to skip a person is that nothing else in the file moved and that the new SHA is
    really part of gantry's main: GitHub resolves commits from forks by SHA too.
    """
    result = []
    for file in files:
        if file.get("status") != "modified" or not CALLER_WORKFLOW.fullmatch(file["filename"]):
            continue
        shas = bumped_shas(file.get("patch") or "", gantry_repo)
        if shas and all(on_main(sha) for sha in shas):
            result.append(file["filename"])
    return result


def renovate_risks(pr: dict[str, Any], files: list[str]) -> list[str]:
    """Reasons a Renovate PR needs a person; empty means it is low risk."""
    labels = {label["name"] for label in pr.get("labels", [])}
    reasons = []
    if LOW_RISK_LABEL not in labels:
        reasons.append(f"Renovate did not label it {LOW_RISK_LABEL}")
    if RISKY_LABEL in labels:
        reasons.append(f"it is labelled {RISKY_LABEL} (a major or 0.x update)")
    other = [
        f
        for f in files
        if not any(fnmatch.fnmatch(PurePosixPath(f).name, p) for p in RENOVATE_FILES)
    ]
    if other:
        reasons.append(f"it changes files beyond dependency manifests: {', '.join(other)}")
    return reasons


def reviewers_requesting_changes(reviews: list[dict[str, Any]]) -> list[str]:
    """Reviewers whose latest decisive review is "changes requested".

    As on GitHub, a later approval or dismissal replaces an earlier request, while a plain
    comment or a pending (unsubmitted) review does not.
    """
    latest: dict[str, tuple[str, str]] = {}
    for review in reviews:
        if review["state"] not in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            continue
        when = review.get("submitted_at") or ""
        login = review["user"]["login"]
        if login not in latest or when >= latest[login][0]:
            latest[login] = (when, review["state"])
    return sorted(login for login, (_, state) in latest.items() if state == "CHANGES_REQUESTED")


def blockers(
    pr: dict[str, Any],
    sha: str,
    check_runs: list[dict[str, Any]],
    statuses: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    app_login: str,
    allowed_authors: list[str],
    required_checks: list[str],
    files: list[str] | None = None,
    renovate_login: str = "",
) -> list[str]:
    """Every reason not to merge now; empty means the PR may be merged."""
    renovate = bool(renovate_login) and pr["user"]["login"] == renovate_login
    reasons = []
    if pr["state"] != "open" or pr.get("draft"):
        reasons.append("the PR is not open, or is a draft")
    if pr["head"]["sha"] != sha:
        reasons.append("the PR head moved on since this status")
    if (
        pr["head"]["repo"] is None
        or pr["head"]["repo"]["full_name"] != pr["base"]["repo"]["full_name"]
    ):
        reasons.append("the PR comes from a fork")
    if pr["base"]["ref"] != pr["base"]["repo"]["default_branch"]:
        reasons.append("the PR does not target the default branch")
    if pr["user"]["login"] not in allowed_authors and not renovate:
        reasons.append(f"author {pr['user']['login']} is not allowed")
    if renovate:
        reasons += [f"Renovate PR: {r}" for r in renovate_risks(pr, files or [])]
    if any(label["name"] == NEEDS_ATTENTION for label in pr.get("labels", [])):
        reasons.append(f"the PR is labelled {NEEDS_ATTENTION}")

    runs = [r for r in check_runs if not r["name"].startswith("merge")]
    for run in runs:
        if run["status"] != "completed":
            reasons.append(f"check {run['name']} is still {run['status']}")
        elif run["conclusion"] not in PASSING:
            reasons.append(f"check {run['name']} concluded {run['conclusion']}")
    for required in required_checks:
        if not any(r["name"].endswith(required) and r["conclusion"] == "success" for r in runs):
            reasons.append(f"required check {required} has not passed")

    reasons += [f"{login} has requested changes" for login in reviewers_requesting_changes(reviews)]

    context = RENOVATE_CONTEXT if renovate else STATUS_CONTEXT
    review = [s for s in statuses if s["context"] == context]
    latest = max(review, key=lambda s: s["updated_at"], default=None)  # ISO 8601 sorts as text
    if latest is None:
        reasons.append(f"no {context} status yet")
    elif latest["creator"]["login"] != app_login:
        reasons.append(
            f"the {context} status was set by {latest['creator']['login']}, not {app_login}"
        )
    elif latest["state"] != "success":
        reasons.append(f"{context} is {latest['state']}")
    return reasons


def gh_json(*args: str) -> Any:
    out = subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout
    return json.loads(out or "null")


def sha_on_main(gantry_repo: str, sha: str) -> bool:
    """Whether the commit is part of the history of gantry's main."""
    try:
        status = gh_json("api", f"repos/{gantry_repo}/compare/main...{sha}")["status"]
    except subprocess.CalledProcessError:
        return False
    return str(status) in ("behind", "identical")


def gh_pages(path: str, key: str | None = None) -> list[Any]:
    """All items of a paginated API list; `key` names the list inside each page."""
    pages = gh_json("api", path, "--paginate", "--slurp")
    return [item for page in pages for item in (page[key] if key else page)]


def gh(*args: str) -> None:
    subprocess.run(["gh", *args], check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--app-login", required=True)
    parser.add_argument("--allowed-authors", default="claude[bot],bartromgens")
    parser.add_argument("--required-checks", default="check-test,e2e")
    parser.add_argument("--notify", default="bartromgens")
    parser.add_argument("--renovate-login", default="renovate[bot]")
    parser.add_argument("--gantry-repo", default=GANTRY_REPO)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    repo, sha = args.repo, args.sha

    prs = [p for p in gh_json("api", f"repos/{repo}/commits/{sha}/pulls") if p["state"] == "open"]
    if not prs:
        print(f"No open PR has {sha} as a commit; nothing to merge.")
        return 0
    pr = gh_json("api", f"repos/{repo}/pulls/{prs[0]['number']}")
    number = pr["number"]

    changed = gh_pages(f"repos/{repo}/pulls/{number}/files")
    files = [f["filename"] for f in changed]
    if args.renovate_login and pr["user"]["login"] == args.renovate_login:
        bumps = gantry_bump_files(
            changed, args.gantry_repo, lambda sha: sha_on_main(args.gantry_repo, sha)
        )
        if bumps:
            print(f"PR #{number} only bumps gantry in: {', '.join(bumps)}")
        files = [f for f in files if f not in bumps]
    touched = protected_paths(files)
    if touched:
        print(f"PR #{number} changes protected paths: {', '.join(touched)}")
        already = any(label["name"] == NEEDS_ATTENTION for label in pr.get("labels", []))
        if not args.dry_run and not already:
            gh("label", "create", NEEDS_ATTENTION, "--repo", repo, "--color", "e99695", "--force")
            gh("pr", "edit", str(number), "--repo", repo, "--add-label", NEEDS_ATTENTION,
               "--add-assignee", args.notify)  # fmt: skip
            gh("pr", "comment", str(number), "--repo", repo, "--body",
               "The merge gate will not merge this PR: it changes protected paths "
               f"({', '.join(f'`{t}`' for t in touched)}). Bart decides on these.")  # fmt: skip
        return 0

    check_runs = gh_pages(f"repos/{repo}/commits/{sha}/check-runs", "check_runs")
    statuses = gh_pages(f"repos/{repo}/commits/{sha}/statuses")
    reviews = gh_pages(f"repos/{repo}/pulls/{number}/reviews")
    reasons = blockers(
        pr,
        sha,
        check_runs,
        statuses,
        reviews,
        args.app_login,
        args.allowed_authors.split(","),
        [c for c in args.required_checks.split(",") if c],
        files,
        args.renovate_login,
    )
    if reasons:
        print(f"Not merging PR #{number} yet:")
        for reason in reasons:
            print(f"  - {reason}")
        return 0

    print(f"Merging PR #{number} at {sha}")
    if not args.dry_run:
        gh("pr", "merge", str(number), "--repo", repo, "--squash", "--match-head-commit", sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
