# 08: Restore the canary database

**Expected:** a restore of the newest backup into a scratch database succeeds and
contains the canary's tables and data. This is phase 4's restore exit criterion.

```bash
ssh deploy@$H '/srv/backup/backup.sh'
ssh deploy@$H '/srv/backup/restore.sh canary'
ssh deploy@$H 'docker exec canary-db-1 psql -U app -d app_restore -tAc "SELECT username FROM auth_user"'
```

**Check:** `restore.sh` reports the tables in `app_restore`, and the query lists the
smoke account.

**Clean up:** `ssh deploy@$H 'docker exec canary-db-1 psql -U app -d postgres -c "DROP DATABASE app_restore"'`

To restore over the live database in a real incident: stop the app
(`docker compose -f docker-compose.prod.yml stop web` in `/srv/canary`), run
`/srv/backup/restore.sh canary --database app --overwrite-live`, then start the app
again with the ops workflow's `restart`.
