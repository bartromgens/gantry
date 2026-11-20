"""Mark a Renovate PR low risk: plain code, no model.

Usage:
  python renovate_risk.py --repo <owner/repo> --pr <n> --sha <sha> [--dry-run]

Runs after CI succeeds on a Renovate PR, in place of the AI review. If the PR passes the
same classification the merge gate applies (merge_gate.renovate_risks), sets the
`renovate-low-risk` commit status to success, which wakes the merge gate. Otherwise it
sets nothing and the PR stays open for a person. The gate re-checks everything itself;
the status is only its trigger and its record.
"""

import argparse
import json
import subprocess
import sys
from typing import Any

from merge_gate import (
    GANTRY_REPO,
    RENOVATE_CONTEXT,
    gantry_bump_files,
    protected_paths,
    renovate_risks,
    sha_on_main,
)


def gh_json(*args: str) -> Any:
    out = subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout
    return json.loads(out or "null")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--gantry-repo", default=GANTRY_REPO)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    pr = gh_json("api", f"repos/{args.repo}/pulls/{args.pr}")
    if pr["head"]["sha"] != args.sha:
        print("The PR head moved on since CI ran; nothing to do.")
        return 0
    pages = gh_json("api", f"repos/{args.repo}/pulls/{args.pr}/files", "--paginate", "--slurp")
    changed = [f for page in pages for f in page]
    bumps = gantry_bump_files(
        changed, args.gantry_repo, lambda sha: sha_on_main(args.gantry_repo, sha)
    )
    # A gantry bump is the one protected change that does not need a person.
    files = [f["filename"] for f in changed if f["filename"] not in bumps]
    risks = renovate_risks(pr, files)
    if protected_paths(files):
        risks.append("it changes protected paths")
    if risks:
        print(f"PR #{args.pr} is not low risk, so it stays open for a person:")
        for risk in risks:
            print(f"  - {risk}")
        return 0

    print(f"PR #{args.pr} is a low-risk Renovate update.")
    if not args.dry_run:
        subprocess.run(["gh", "api", f"repos/{args.repo}/statuses/{args.sha}",
                        "-f", "state=success", "-f", f"context={RENOVATE_CONTEXT}",
                        "-f", "description=Low-risk dependency update"], check=True)  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
