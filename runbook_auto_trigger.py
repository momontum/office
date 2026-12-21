"""P401: 告警工单自动触发排障 Runbook 联动引擎（规则管理 + 幂等扫描执行）"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional


ALLOWED_SEVERITIES = ("critical", "warning", "info", "any")


def list_runbook_auto_triggers(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, rule_name, alertname_pattern, severity, run_capture_verify, enabled, updated_by, updated_at "
        "FROM runbook_auto_triggers ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def upsert_runbook_auto_trigger(
    conn: sqlite3.Connection,
    data: Dict[str, Any],
    *,
    actor: str = "admin",
) -> Dict[str, Any]:
    rule_name = str(data.get("rule_name", "")).strip()
    pattern = str(data.get("alertname_pattern", "")).strip()
    severity = str(data.get("severity", "any")).strip().lower()
    run_cap = 1 if data.get("run_capture_verify", True) else 0
    enabled = 1 if data.get("enabled", True) else 0

    if not rule_name or not pattern:
        raise ValueError("MISSING_RULE_NAME_OR_ALERTNAME_PATTERN")
    if severity not in ALLOWED_SEVERITIES:
        raise ValueError(f"INVALID_SEVERITY:{severity}")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    existing = conn.execute("SELECT id FROM runbook_auto_triggers WHERE rule_name = ?", (rule_name,)).fetchone()
    if existing:
        rid = int(existing["id"])
        conn.execute(
            "UPDATE runbook_auto_triggers SET alertname_pattern=?, severity=?, run_capture_verify=?, enabled=?, updated_by=?, updated_at=? WHERE id=?",
            (pattern, severity, run_cap, enabled, actor, now_iso, rid),
        )
    else:
        cur = conn.execute(
            "INSERT INTO runbook_auto_triggers(rule_name, alertname_pattern, severity, run_capture_verify, enabled, updated_by, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (rule_name, pattern, severity, run_cap, enabled, actor, now_iso),
        )
        rid = int(cur.lastrowid)
    conn.commit()
    row = conn.execute("SELECT * FROM runbook_auto_triggers WHERE id = ?", (rid,)).fetchone()
    return dict(row)  # type: ignore[arg-type]


def delete_runbook_auto_trigger(conn: sqlite3.Connection, rule_id: int) -> bool:
    cur = conn.execute("DELETE FROM runbook_auto_triggers WHERE id = ?", (int(rule_id),))
    conn.commit()
    return cur.rowcount > 0


def _rule_matches_ticket(rule: Dict[str, Any], ticket: Dict[str, Any]) -> bool:
    pat = str(rule.get("alertname_pattern", "")).strip().lower()
    aname = str(ticket.get("alertname", "")).strip().lower()
    if pat != "*" and pat not in aname:
        return False
    rsev = str(rule.get("severity", "any")).strip().lower()
    tsev = str(ticket.get("severity", "warning")).strip().lower()
    return rsev == "any" or rsev == tsev


def evaluate_runbook_auto_triggers(
    *,
    repo: Any,
    runbook_engine: Any,
    dry_run: bool = False,
    actor: str = "operator",
) -> Dict[str, Any]:
    """扫描所有 firing 告警工单，匹配启用的自动排障规则并幂等执行只读诊断 Runbook（无锁嵌套）。"""
    with repo._lock:
        rules = [r for r in list_runbook_auto_triggers(repo._conn) if int(r.get("enabled", 1)) == 1]
        firing_tickets = [
            dict(r)
            for r in repo._conn.execute(
                "SELECT id, alertname, severity, cabinet, camera_name, status "
                "FROM alert_tickets WHERE status = 'firing' ORDER BY id ASC"
            ).fetchall()
        ]
        already_triggered = {
            (int(r["rule_id"]), int(r["ticket_id"]))
            for r in repo._conn.execute(
                "SELECT rule_id, ticket_id FROM runbook_auto_executions"
            ).fetchall()
        }

    triggered: List[Dict[str, Any]] = []
    skipped_already = 0
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    for tk in firing_tickets:
        tid = int(tk["id"])
        for rule in rules:
            rid = int(rule["id"])
            if not _rule_matches_ticket(rule, tk):
                continue
            if (rid, tid) in already_triggered:
                skipped_already += 1
                continue

            if dry_run:
                triggered.append({
                    "rule_id": rid,
                    "rule_name": rule["rule_name"],
                    "ticket_id": tid,
                    "alertname": tk["alertname"],
                    "preview": True,
                })
                continue

            # 在锁外执行 Runbook 诊断流，防止非重入锁自死锁
            exec_rec = runbook_engine.execute(
                actor=actor,
                ticket_id=tid,
                run_capture_verify=bool(rule.get("run_capture_verify", 1)),
                driver="simulated",
                simulate_mode="normal",
            )
            exec_id = int(exec_rec["id"])
            with repo._lock:
                repo._conn.execute(
                    "INSERT OR IGNORE INTO runbook_auto_executions(rule_id, ticket_id, execution_id, triggered_by, triggered_at) "
                    "VALUES (?,?,?,?,?)",
                    (rid, tid, exec_id, actor, now_iso),
                )
                repo._conn.commit()
            already_triggered.add((rid, tid))
            triggered.append({
                "rule_id": rid,
                "rule_name": rule["rule_name"],
                "ticket_id": tid,
                "alertname": tk["alertname"],
                "execution_id": exec_id,
                "verdict": exec_rec.get("verdict"),
            })

    return {
        "dry_run": bool(dry_run),
        "evaluated_at": now_iso,
        "rules_enabled": len(rules),
        "firing_scanned": len(firing_tickets),
        "triggered_count": len(triggered),
        "skipped_already_triggered": skipped_already,
        "triggered": triggered,
    }
