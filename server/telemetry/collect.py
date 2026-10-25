#!/usr/bin/env python3
"""Print a JSON snapshot of the server's health for gantry's telemetry workflow.

Runs on the VPS as the deploy user, as the forced command of the telemetry SSH key
(see server/deploy-telemetry.sh), so that key can run this script and nothing else.
It only reads: disk, memory, containers, project sites and backup ages. The checks
and thresholds live in gantry's scripts/telemetry/check.py, not here.

Standard library only, compatible with the server's Python 3.12.
"""

import json
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

SITES_DIR = Path("/srv/caddy/sites")
BACKUP_DIR = Path("/srv/backups")


def memory() -> dict[str, int]:
    info = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, value = line.split(":", 1)
        info[key] = int(value.split()[0])  # kB
    return {"total_mb": info["MemTotal"] // 1024, "available_mb": info["MemAvailable"] // 1024}


def disk() -> dict[str, float]:
    usage = shutil.disk_usage("/")
    return {
        "used_percent": round(100 * usage.used / usage.total, 1),
        "free_gb": round(usage.free / 1e9, 1),
    }


def age_hours(docker_time: str) -> float:
    """Hours since a Docker timestamp such as 2026-10-25T16:10:12.123456789Z."""
    stamp = docker_time.replace("Z", "+00:00")
    if "." in stamp:  # Docker uses nanoseconds; fromisoformat takes at most microseconds.
        head, rest = stamp.split(".", 1)
        fraction, _, offset = rest.partition("+")
        stamp = f"{head}.{fraction[:6]}+{offset}"
    return round((time.time() - datetime.fromisoformat(stamp).timestamp()) / 3600, 1)


def containers() -> list[dict[str, object]]:
    ids = subprocess.run(
        ["docker", "ps", "-aq"], capture_output=True, text=True, check=True
    ).stdout.split()
    if not ids:
        return []
    inspected = json.loads(
        subprocess.run(
            ["docker", "inspect", *ids], capture_output=True, text=True, check=True
        ).stdout
    )
    result = []
    for c in inspected:
        labels = c["Config"].get("Labels") or {}
        health = (c["State"].get("Health") or {}).get("Status")
        result.append(
            {
                "name": c["Name"].lstrip("/"),
                "project": labels.get("com.docker.compose.project"),
                "service": labels.get("com.docker.compose.service"),
                "status": c["State"]["Status"],
                "health": health,
                "restarts": c["RestartCount"],
                "backup": labels.get("gantry.backup"),
                "age_hours": age_hours(c["Created"]),
            }
        )
    return result


def sites() -> list[dict[str, str]]:
    """Projects are discovered from the Caddy site files the deploy writes."""
    result = []
    for path in sorted(SITES_DIR.glob("*.Caddyfile")):
        words = path.read_text().split()
        result.append({"project": path.stem, "domain": words[0] if words else ""})
    return result


def backups() -> dict[str, float | None]:
    """Age in hours of each project's newest dump, or None when it has none."""
    now = time.time()
    result: dict[str, float | None] = {}
    if not BACKUP_DIR.is_dir():
        return result
    for project_dir in sorted(p for p in BACKUP_DIR.iterdir() if p.is_dir()):
        dumps = list(project_dir.glob("*.dump"))
        newest = max((d.stat().st_mtime for d in dumps), default=None)
        result[project_dir.name] = None if newest is None else round((now - newest) / 3600, 1)
    return result


def main() -> None:
    snapshot = {
        "collected_at": int(time.time()),
        "disk": disk(),
        "memory": memory(),
        "containers": containers(),
        "sites": sites(),
        "backups": backups(),
    }
    print(json.dumps(snapshot, indent=2))


if __name__ == "__main__":
    main()
