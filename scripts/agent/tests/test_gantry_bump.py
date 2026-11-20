from typing import Any

import pytest

from merge_gate import GANTRY_REPO, bumped_shas, gantry_bump_files, protected_paths

OLD = "1" * 40
NEW = "2" * 40
OTHER = "3" * 40


def uses(sha: str, workflow: str = "ci.yml", repo: str = GANTRY_REPO, indent: int = 4) -> str:
    return f"{' ' * indent}uses: {repo}/.github/workflows/{workflow}@{sha} # main"


def patch(*lines: str) -> str:
    return "@@ -14,7 +14,7 @@ jobs:\n  ci:\n" + "\n".join(lines) + "\n     permissions:\n"


def bump(workflow: str = "ci.yml", old: str = OLD, new: str = NEW) -> str:
    return patch(f"-{uses(old, workflow)}", f"+{uses(new, workflow)}")


def test_a_pin_bump_is_recognised() -> None:
    assert bumped_shas(bump(), GANTRY_REPO) == [NEW]


def test_two_bumps_in_one_file_both_count() -> None:
    two = bump("build.yml", OLD, NEW) + bump("deploy.yml", OLD, OTHER)
    assert bumped_shas(two, GANTRY_REPO) == [NEW, OTHER]


@pytest.mark.parametrize(
    "diff",
    [
        # Another action, even a pinned one.
        patch(
            "-    uses: actions/checkout@" + OLD + " # v7.0.1",
            "+    uses: actions/checkout@" + NEW + " # v7.0.1",
        ),
        # A different repository that merely looks like gantry.
        patch(f"-{uses(OLD, repo='evil/gantry')}", f"+{uses(NEW, repo='evil/gantry')}"),
        # A different workflow swapped in.
        patch(f"-{uses(OLD, 'ci.yml')}", f"+{uses(NEW, 'deploy.yml')}"),
        # An unrelated line changed next to a bump.
        bump() + patch("-    permissions: {}", "+    permissions: write-all"),
        # A line added without a removed counterpart: a new secret, a new job.
        patch(f"+{uses(NEW)}"),
        patch(f"-{uses(OLD)}", f"+{uses(NEW)}", "+      NEW_SECRET: ${{ secrets.NEW_SECRET }}"),
        # A pin to something that is not a full SHA, or no longer tracks main.
        patch(f"-{uses(OLD)}", f"+{uses('main')}"),
        patch(f"-{uses(OLD)}", f"+{uses(NEW)}".replace("# main", "# v1")),
        # Indentation changed: the line may have moved under another key.
        patch(f"-{uses(OLD, indent=4)}", f"+{uses(NEW, indent=8)}"),
        # Nothing actually changed.
        patch(f"-{uses(OLD)}", f"+{uses(OLD)}"),
        "",
    ],
)
def test_anything_but_a_pin_bump_is_rejected(diff: str) -> None:
    assert bumped_shas(diff, GANTRY_REPO) == []


def file(name: str, diff: str, status: str = "modified") -> dict[str, Any]:
    return {"filename": name, "status": status, "patch": diff}


def test_bump_files_need_the_new_sha_to_be_on_gantry_main() -> None:
    files = [file(".github/workflows/ci.yml", bump())]
    assert gantry_bump_files(files, GANTRY_REPO, lambda sha: sha == NEW) == [
        ".github/workflows/ci.yml"
    ]
    # A SHA from a fork, or a commit that was never merged, resolves on GitHub but is not on main.
    assert gantry_bump_files(files, GANTRY_REPO, lambda sha: False) == []


def test_every_bumped_sha_in_a_file_must_be_on_main() -> None:
    two = bump("build.yml", OLD, NEW) + bump("deploy.yml", OLD, OTHER)
    files = [file(".github/workflows/deploy.yml", two)]
    assert gantry_bump_files(files, GANTRY_REPO, lambda sha: sha == NEW) == []
    assert gantry_bump_files(files, GANTRY_REPO, lambda sha: True) == [
        ".github/workflows/deploy.yml"
    ]


@pytest.mark.parametrize(
    "name",
    [
        "Dockerfile",
        ".github/dependabot.yml",
        ".github/workflows/nested/ci.yml",
        ".github/workflows/ci.yaml",
        ".github/scripts/ci.yml",
    ],
)
def test_only_caller_workflows_qualify(name: str) -> None:
    assert gantry_bump_files([file(name, bump())], GANTRY_REPO, lambda sha: True) == []


def test_new_renamed_or_patchless_files_do_not_qualify() -> None:
    name = ".github/workflows/ci.yml"
    assert gantry_bump_files([file(name, bump(), "added")], GANTRY_REPO, lambda s: True) == []
    assert gantry_bump_files([file(name, bump(), "renamed")], GANTRY_REPO, lambda s: True) == []
    no_patch = {"filename": name, "status": "modified"}  # GitHub omits the patch of big diffs
    assert gantry_bump_files([no_patch], GANTRY_REPO, lambda s: True) == []


def test_the_rest_of_a_mixed_pr_stays_protected() -> None:
    files = [
        file(".github/workflows/ci.yml", bump()),
        file(
            ".github/workflows/ops.yml",
            patch("-    permissions: {}", "+    permissions: write-all"),
        ),
        file("Dockerfile", "@@ -1 +1 @@\n-FROM a\n+FROM b"),
    ]
    bumps = gantry_bump_files(files, GANTRY_REPO, lambda sha: True)
    remaining = [f["filename"] for f in files if f["filename"] not in bumps]
    assert bumps == [".github/workflows/ci.yml"]
    assert protected_paths(remaining) == [".github/workflows/ops.yml", "Dockerfile"]
