"""P411. Read-only operational summaries for offline support bundles."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from typing import Any

from cabinet_sla_report import build_cabinet_sla_report, render_cabinet_sla_csv
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from scheduler_orchestrator import scheduler_statuses

SNAPSHOT_FILES = {
    "diagnostics/weekly.json", "diagnostics/monthly.json", "diagnostics/cabinet_sla.csv",
    "diagnostics/schedulers.json", "diagnostics/endpoints.json",
}
_LAST_RUN = {
    "patrol": "last_run_at", "backup": "last_backup_at", "federation_sync": "last_sync_at",
    "alert_escalation": "last_scan_at", "report_archive": "last_run_at",
}


def _utc(ts: datetime) -> str:
    return ts.isoformat(timespec="seconds").replace("+00:00", "Z")


def _json(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")


def query_activity(conn: sqlite3.Connection, now: datetime) -> tuple[dict, dict]:
    """Called under the repository lock. Do not call server or repository methods here."""
    if now.utcoffset() is None:
        raise ValueError("Expected a timezone-aware timestamp")
    now = now.astimezone(timezone.utc)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    starts = {"weekly": midnight - timedelta(days=midnight.weekday()), "monthly": midnight.replace(day=1)}
    reports = {}
    for period, start in starts.items():
        # Use the event's own timestamp, including tickets opened before the period.
        patrols, created, resolved = conn.execute(
            """SELECT
                (SELECT count(*) FROM patrol_runs WHERE julianday(finished_at) BETWEEN julianday(?1) AND julianday(?2)),
                (SELECT count(*) FROM alert_tickets WHERE julianday(created_at) BETWEEN julianday(?1) AND julianday(?2)),
                (SELECT count(*) FROM alert_tickets WHERE julianday(resolved_at) BETWEEN julianday(?1) AND julianday(?2))""",
            (_utc(start), _utc(now)),
        ).fetchone()
        reports[period] = {
            "period": period, "start": _utc(start), "end": _utc(now),
            "patrol_runs": patrols, "tickets_created": created, "tickets_resolved": resolved,
        }
    return reports, build_cabinet_sla_report(conn)


def build_snapshot(server: Any, health: dict) -> dict[str, bytes]:
    now = datetime.now(timezone.utc)
    reports, sla = server.repo.support_activity(now)
    # Only expose run state and timestamps. Scheduler settings can contain paths and URLs.
    states = {
        key: {"running": item["running"], "last_run": item.get(_LAST_RUN[key])}
        for key, item in scheduler_statuses(server).items()
    }
    running = sum(state["running"] is True for state in states.values())
    entries = {}
    for period, report in reports.items():
        report["current"] = {
            "health_score": health["score"], "health_grade": health["grade"],
            "availability_pct": sla["overall_availability_pct"],
            "mttr_minutes": sla["overall_mttr_minutes"], "schedulers_running": running,
        }
        entries[f"diagnostics/{period}.json"] = _json(report)
    entries["diagnostics/cabinet_sla.csv"] = render_cabinet_sla_csv(sla)
    entries["diagnostics/schedulers.json"] = _json({
        "captured_at": _utc(now), "total": len(states), "running": running, "schedulers": states,
    })
    catalog = validate_catalog(GOVERNANCE_ENDPOINTS)
    entries["diagnostics/endpoints.json"] = _json({
        "captured_at": _utc(now), "total": catalog["total"], "read_only": catalog["read_only_count"],
        "mutations": catalog["mutation_count"], "by_domain": catalog["domains"],
        "by_method": Counter(ep.method.upper() for ep in GOVERNANCE_ENDPOINTS),
    })
    return entries
