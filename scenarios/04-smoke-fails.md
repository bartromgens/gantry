# 04: Smoke tests fail in production

**Expected:** `/healthz` reports the new SHA, the smoke tests fail, and an issue is
opened.

The change breaks the core path (saving a note) while the backend stays healthy.
The same Playwright tests run in CI's e2e job, so this is pushed straight to `main`
to skip CI: the scenario tests the deploy's verify step, not CI.

```bash
cd ~/dev/gantry-canary && git checkout main && git pull
sed -i 's/>Save</>Store</' frontend/src/app/notes/notes.html
git diff --stat   # notes.html only
git commit -am "Scenario 04: break the save button for the smoke tests" && git push
gh run watch -R $C "$(gh run list -R $C -w deploy.yml -L1 --json databaseId -q '.[0].databaseId')"
```

**Check:**
- "Verify: /healthz reports the new version" passes; "Verify: smoke tests against production" fails on the `Save` button.
- An issue "Deploy of … failed" is open, assigned to Bart.

**Clean up:** `git revert --no-edit HEAD && git push`, wait for a green deploy, close the issue.
