# 07: The app container stops

**Expected:** telemetry opens "canary: https://…/healthz is failing" and "canary:
container canary-web-1 is exited"; the ops workflow's `restart` brings the app back,
and the next telemetry run closes both issues.

```bash
ssh deploy@$H 'cd /srv/canary && docker compose -f docker-compose.prod.yml stop web'
gh workflow run telemetry.yml -R $G
gh issue list -R $G --label telemetry
```

**Recover with the ops workflow and check the issues close:**

```bash
gh workflow run ops.yml -R $C -f action=restart
curl -s https://canary.sandbox.romgens.com/healthz
gh workflow run telemetry.yml -R $G   # then: both issues are closed with "Resolved"
```
