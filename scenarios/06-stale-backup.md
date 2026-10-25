# 06: Backups are stale or missing

**Expected:** telemetry opens "canary: newest database backup is N hours old" (or
"no database backup"); the next backup and telemetry run close it.

A database younger than 30 hours with no backup yet is not flagged, so a new project
does not raise an issue before its first nightly backup. To test on a fresh server,
make the existing dumps look old instead of deleting them:

```bash
ssh deploy@$H '/srv/backup/backup.sh && ls -l /srv/backups/canary'   # at least one dump
ssh deploy@$H 'touch -d "2 days ago" /srv/backups/canary/*.dump'
gh workflow run telemetry.yml -R $G
gh issue list -R $G --label telemetry
```

On a server older than 30 hours, also test deleting them:
`ssh deploy@$H 'rm /srv/backups/canary/*.dump'` gives "canary: no database backup".

**Clean up and check it closes:**

```bash
ssh deploy@$H '/srv/backup/backup.sh'
gh workflow run telemetry.yml -R $G   # then: the issue is closed with "Resolved"
```
