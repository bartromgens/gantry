# 05: The disk fills up

**Expected:** the next telemetry run opens a "Server disk N% full" issue in the gantry
repo; once the space is freed, the following run closes it.

```bash
# Fill the disk to about 85% with one large file.
ssh deploy@$H 'size=$(df -B1G --output=size / | tail -1); used=$(df -B1G --output=used / | tail -1);
  fill=$(( size * 85 / 100 - used )); echo "filling ${fill}G"; fallocate -l "${fill}G" /srv/scenario-fill; df -h /'
gh workflow run telemetry.yml -R $G
gh run watch -R $G "$(gh run list -R $G -w telemetry.yml -L1 --json databaseId -q '.[0].databaseId')"
gh issue list -R $G --label telemetry
```

**Check:** an open issue "Server disk 85% full" with the `telemetry` label.

**Clean up and check it closes:**

```bash
ssh deploy@$H 'rm /srv/scenario-fill; df -h /'
gh workflow run telemetry.yml -R $G   # then: the issue is closed with "Resolved"
```

Space taken by old images is freed with the canary's ops workflow:
`gh workflow run ops.yml -R $C -f action=prune-images`. It does not remove the
scenario's file, which is not an image.
