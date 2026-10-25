# 01: CI blocks a bad PR

**Expected:** the `ci` check on the PR fails. Run each variant as its own PR.

| Variant | Change | Fails in |
| --- | --- | --- |
| Type error | `echo 'BROKEN: int = "text"' >> backend/api/views.py` | `make check` (mypy) |
| Lint error | `echo 'import os' >> backend/api/views.py` | `make check` (Ruff) |
| Failing test | in `backend/tests/test_api.py`, change `== 201` to `== 200` | `make test` |

```bash
cd ~/dev/gantry-canary && git checkout main && git pull
git checkout -b scenario/ci-type-error
echo 'BROKEN: int = "text"' >> backend/api/views.py
git commit -am "Scenario 01: type error" && git push -u origin HEAD
gh pr create -R $C --draft --fill
gh pr checks --watch
```

**Check:** `ci / check-test` is red, with the mypy error in the log.

**Clean up:** `gh pr close --delete-branch`, then `git checkout main && git branch -D scenario/ci-type-error`.

Until branch protection exists (phase 5) a red check does not stop a merge; it is
the signal the merge gate will rely on.
