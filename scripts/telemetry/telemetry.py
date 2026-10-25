"""Gantry telemetry: turn a server snapshot into findings, and sync them to GitHub issues.

Usage: python scripts/telemetry/telemetry.py <snapshot.json> --repo <owner/repo> [--dry-run]
       python scripts/telemetry/telemetry.py --unreachable <error> --repo <owner/repo>

The snapshot comes from server/telemetry/collect.py on the VPS. This script adds the
checks that need the public internet (each project's /healthz and TLS certificate),
then opens one issue per new finding and closes issues whose finding has cleared.
Each issue carries a stable key in its body, so a finding is never reported twice.
"""

import argparse
import json
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DISK_USED_PERCENT = 80
MEMORY_AVAILABLE_PERCENT = 10
CERT_DAYS = 14
BACKUP_HOURS = 30
RESTARTS = 3
MAX_NEW_ISSUES = 5
LABEL = "telemetry"
KEY_MARKER = "telemetry-key:"


@dataclass(frozen=True)
class Finding:
    key: str
    title: str
    body: str


@dataclass(frozen=True)
class External:
    """Results of the checks made from outside the server, for one project's domain."""

    healthz: str | None  # None when /healthz answered {"status": "ok"}, else what went wrong
    cert_days: float | None  # days until the certificate expires; None when unknown


def evaluate(snapshot: dict[str, Any], external: dict[str, External]) -> list[Finding]:
    findings = []

    used = snapshot["disk"]["used_percent"]
    if used >= DISK_USED_PERCENT:
        findings.append(
            Finding(
                "server:disk",
                f"Server disk {used}% full",
                f"The root filesystem is {used}% used ({snapshot['disk']['free_gb']} GB free). "
                "Old images can be removed with the ops workflow's `prune-images` action.",
            )
        )
    memory = snapshot["memory"]
    available = 100 * memory["available_mb"] / memory["total_mb"]
    if available < MEMORY_AVAILABLE_PERCENT:
        findings.append(
            Finding(
                "server:memory",
                f"Server memory low: {available:.0f}% available",
                f"{memory['available_mb']} of {memory['total_mb']} MB available.",
            )
        )

    containers = snapshot["containers"]
    for site in snapshot["sites"]:
        project, domain = site["project"], site["domain"]
        result = external.get(project)
        if result and result.healthz:
            findings.append(
                Finding(
                    f"{project}:healthz",
                    f"{project}: https://{domain}/healthz is failing",
                    f"https://{domain}/healthz: {result.healthz}",
                )
            )
        if result and result.cert_days is not None and result.cert_days < CERT_DAYS:
            findings.append(
                Finding(
                    f"{project}:certificate",
                    f"{project}: TLS certificate expires in {result.cert_days:.0f} days",
                    f"The certificate for {domain} expires in {result.cert_days:.1f} days. "
                    "Caddy normally renews it 30 days ahead; check the Caddy logs.",
                )
            )

    for c in containers:
        name, project = c["name"], c["project"] or c["name"]
        if c["status"] != "running" or c["health"] == "unhealthy":
            state = c["status"] if c["status"] != "running" else "unhealthy"
            findings.append(
                Finding(
                    f"{project}:container:{name}", f"{project}: container {name} is {state}", ""
                )
            )
        if c["restarts"] >= RESTARTS:
            findings.append(
                Finding(
                    f"{project}:restarts:{name}",
                    f"{project}: container {name} restarted {c['restarts']} times",
                    "Docker restarted it after it exited; check `docker logs`.",
                )
            )
        if c["backup"] == "postgres":
            age = snapshot["backups"].get(project)
            if age is None and c["age_hours"] >= BACKUP_HOURS:
                findings.append(Finding(f"{project}:backup", f"{project}: no database backup", ""))
            elif age is not None and age >= BACKUP_HOURS:
                findings.append(
                    Finding(
                        f"{project}:backup",
                        f"{project}: newest database backup is {age:.0f} hours old",
                        f"Backups should run nightly; the newest dump in /srv/backups/{project} "
                        f"is {age} hours old. Check /srv/backups/backup.log.",
                    )
                )
    return findings


def check_healthz(domain: str) -> str | None:
    try:
        with urllib.request.urlopen(f"https://{domain}/healthz", timeout=10) as response:
            body = json.load(response)
    except Exception as error:
        return str(error)
    return None if body.get("status") == "ok" else f"reports {body}"


def cert_days(domain: str) -> float | None:
    try:
        context = ssl.create_default_context()
        with (
            socket.create_connection((domain, 443), timeout=10) as sock,
            context.wrap_socket(sock, server_hostname=domain) as tls,
        ):
            not_after = tls.getpeercert()["notAfter"]  # type: ignore[index]  # set for verified peers
    except Exception:
        return None  # an unreachable site is reported by the /healthz check
    return (ssl.cert_time_to_seconds(str(not_after)) - time.time()) / 86400


@dataclass(frozen=True)
class Issue:
    number: int
    key: str


def issue_key(body: str) -> str | None:
    for line in body.splitlines():
        if KEY_MARKER in line:
            return line.split(KEY_MARKER, 1)[1].strip(" ->")
    return None


UNREACHABLE = "server:unreachable"


def plan(findings: list[Finding], open_issues: list[Issue]) -> tuple[list[Finding], list[Issue]]:
    """Which findings need a new issue, and which open issues have cleared.

    When the server is unreachable nothing else is known, so no other issue is closed.
    """
    open_keys = {issue.key for issue in open_issues}
    current = {f.key for f in findings}
    to_create = [f for f in findings if f.key not in open_keys][:MAX_NEW_ISSUES]
    if UNREACHABLE in current:
        return to_create, []
    to_close = [issue for issue in open_issues if issue.key not in current]
    return to_create, to_close


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


def sync(repo: str, findings: list[Finding], run_url: str) -> None:
    gh("label", "create", LABEL, "--repo", repo, "--color", "d93f0b", "--force")
    listed = json.loads(
        gh("issue", "list", "--repo", repo, "--label", LABEL, "--state", "open",
           "--limit", "200", "--json", "number,body")
    )  # fmt: skip
    open_issues = [
        Issue(i["number"], key) for i in listed if (key := issue_key(i["body"])) is not None
    ]
    to_create, to_close = plan(findings, open_issues)
    for f in to_create:
        body = f"{f.body}\n\nFound by {run_url}\n\n<!-- {KEY_MARKER} {f.key} -->"
        gh("issue", "create", "--repo", repo, "--label", LABEL, "--title", f.title, "--body", body)
        print(f"opened: {f.title}")
    for issue in to_close:
        gh("issue", "close", str(issue.number), "--repo", repo,
           "--comment", f"Resolved: no longer found by {run_url}")  # fmt: skip
        print(f"closed: #{issue.number} ({issue.key})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("snapshot", type=Path, nargs="?")
    parser.add_argument(
        "--unreachable", metavar="ERROR", help="the snapshot could not be collected"
    )
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-url", default="the telemetry workflow")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if args.unreachable is not None:
        findings = [
            Finding(UNREACHABLE, "Server unreachable for telemetry", args.unreachable or "")
        ]
    elif args.snapshot is None:
        parser.error("a snapshot file or --unreachable is required")
    else:
        snapshot = json.loads(args.snapshot.read_text())
        external = {
            site["project"]: External(check_healthz(site["domain"]), cert_days(site["domain"]))
            for site in snapshot["sites"]
        }
        findings = evaluate(snapshot, external)
    for f in findings:
        print(f"FINDING {f.key}: {f.title}")
    if not findings:
        print("All checks passed.")
    if not args.dry_run:
        sync(args.repo, findings, args.run_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
