# 02: A migration fails on deploy

**Expected:** the deploy stops at "Migrate and start the new version", the previous
version keeps serving (`/healthz` still reports the old SHA), and an issue is opened.

The migration fails only on production data: it raises when a user exists, which
is true in production (the smoke account) but not in the empty test database, so CI
stays green, as with a real data-dependent failure.

```bash
cd ~/dev/gantry-canary && git checkout main && git pull
curl -s https://canary.sandbox.romgens.com/healthz    # note the version
cat > backend/api/migrations/0002_scenario_fail.py <<'PY'
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("api", "0001_initial")]
    operations = [
        migrations.RunSQL(
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM auth_user) THEN "
            "RAISE EXCEPTION 'scenario 02: fails on production data'; END IF; END $$;"
        )
    ]
PY
git add backend/api/migrations/0002_scenario_fail.py
git commit -m "Scenario 02: migration that fails on production data" && git push
gh run watch -R $C "$(gh run list -R $C -w deploy.yml -L1 --json databaseId -q '.[0].databaseId')"
```

**Check:**
- The run fails at "Migrate and start the new version" with `scenario 02: fails on production data`.
- `curl -s https://canary.sandbox.romgens.com/healthz` still reports the old version.
- An issue "Deploy of … failed" is open in the canary repo, assigned to Bart.

**Clean up:** `git revert --no-edit HEAD && git push`, wait for a green deploy, close the issue.
