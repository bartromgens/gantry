# 03: The image reports the old SHA

**Expected:** the new container starts and is healthy, but `/healthz` never reports
the new SHA, so the verify step fails and an issue is opened. There is no automatic
rollback: the stale container keeps serving until the fix-forward deploy.

```bash
cd ~/dev/gantry-canary && git checkout main && git pull
sed -i 's/^ENV GIT_SHA=\${GIT_SHA}$/ENV GIT_SHA=stale/' Dockerfile
git diff --stat   # Dockerfile only
git commit -am "Scenario 03: image reports a stale version" && git push
gh run watch -R $C "$(gh run list -R $C -w deploy.yml -L1 --json databaseId -q '.[0].databaseId')"
```

**Check:**
- The run fails at "Verify: /healthz reports the new version" with `reports 'stale', expected <sha>`.
- An issue "Deploy of … failed" is open, assigned to Bart.

**Clean up:** `git revert --no-edit HEAD && git push`, wait for a green deploy, close the issue.
