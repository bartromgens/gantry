import copy
from typing import Any

import pytest

import telemetry
from telemetry import External, Finding, Issue

HEALTHY: dict[str, Any] = {
    "disk": {"used_percent": 40.0, "free_gb": 60.0},
    "memory": {"total_mb": 6000, "available_mb": 4000},
    "containers": [
        {
            "name": "canary-web-1",
            "project": "canary",
            "status": "running",
            "health": "healthy",
            "restarts": 0,
            "backup": None,
            "age_hours": 50.0,
        },
        {
            "name": "canary-db-1",
            "project": "canary",
            "status": "running",
            "health": "healthy",
            "restarts": 0,
            "backup": "postgres",
            "age_hours": 50.0,
        },
        {
            "name": "caddy",
            "project": "caddy",
            "status": "running",
            "health": None,
            "restarts": 0,
            "backup": None,
            "age_hours": 50.0,
        },
    ],
    "sites": [{"project": "canary", "domain": "canary.example.com"}],
    "backups": {"canary": 5.0},
}
OK = {"canary": External(healthz=None, cert_days=80.0)}


def keys(snapshot: dict[str, Any], external: dict[str, External] = OK) -> set[str]:
    return {f.key for f in telemetry.evaluate(snapshot, external)}


def snapshot(**changes: Any) -> dict[str, Any]:
    s = copy.deepcopy(HEALTHY)
    s.update(changes)
    return s


def container(name: str, **changes: Any) -> dict[str, Any]:
    s = copy.deepcopy(HEALTHY)
    next(c for c in s["containers"] if c["name"] == name).update(changes)
    return s


def test_healthy_server_has_no_findings() -> None:
    assert keys(HEALTHY) == set()


def test_disk_full() -> None:
    assert keys(snapshot(disk={"used_percent": 93.0, "free_gb": 7.0})) == {"server:disk"}


def test_memory_low() -> None:
    assert keys(snapshot(memory={"total_mb": 6000, "available_mb": 300})) == {"server:memory"}


def test_healthz_failing() -> None:
    external = {"canary": External(healthz="HTTP Error 502", cert_days=80.0)}
    assert keys(HEALTHY, external) == {"canary:healthz"}


def test_certificate_expiring() -> None:
    external = {"canary": External(healthz=None, cert_days=5.0)}
    assert keys(HEALTHY, external) == {"canary:certificate"}


@pytest.mark.parametrize(
    "changes", [{"status": "exited"}, {"health": "unhealthy"}], ids=["stopped", "unhealthy"]
)
def test_container_down(changes: dict[str, Any]) -> None:
    assert keys(container("canary-web-1", **changes)) == {"canary:container:canary-web-1"}


def test_restart_loop() -> None:
    assert keys(container("caddy", restarts=4)) == {"caddy:restarts:caddy"}


def test_stale_backup() -> None:
    assert keys(snapshot(backups={"canary": 31.0})) == {"canary:backup"}


def test_missing_backup_after_grace_period() -> None:
    assert keys(snapshot(backups={})) == {"canary:backup"}


def test_missing_backup_for_a_new_database_is_not_flagged_yet() -> None:
    s = container("canary-db-1", age_hours=2.0)
    s["backups"] = {}
    assert keys(s) == set()


def finding(key: str) -> Finding:
    return Finding(key, key, "")


def test_plan_opens_new_and_closes_cleared() -> None:
    findings = [finding("server:disk"), finding("canary:healthz")]
    open_issues = [Issue(1, "canary:healthz"), Issue(2, "canary:backup")]
    to_create, to_close = telemetry.plan(findings, open_issues)
    assert [f.key for f in to_create] == ["server:disk"]
    assert to_close == [Issue(2, "canary:backup")]


def test_plan_opens_at_most_five() -> None:
    to_create, _ = telemetry.plan([finding(f"k{i}") for i in range(8)], [])
    assert len(to_create) == telemetry.MAX_NEW_ISSUES


def test_issue_key_round_trip() -> None:
    body = f"text\n\n<!-- {telemetry.KEY_MARKER} canary:backup -->"
    assert telemetry.issue_key(body) == "canary:backup"
    assert telemetry.issue_key("no marker") is None


def test_unreachable_server_closes_nothing() -> None:
    findings = [finding(telemetry.UNREACHABLE)]
    to_create, to_close = telemetry.plan(findings, [Issue(1, "canary:backup")])
    assert [f.key for f in to_create] == [telemetry.UNREACHABLE]
    assert to_close == []


def test_reachable_again_closes_unreachable_issue() -> None:
    _, to_close = telemetry.plan([], [Issue(3, telemetry.UNREACHABLE)])
    assert to_close == [Issue(3, telemetry.UNREACHABLE)]
