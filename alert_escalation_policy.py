"""P362: 告警工单 SLA 超时自动升级策略引擎（按 severity 配置超时分钟数 + 幂等防重复升级）"""
from __future__ import annotations

import calendar
import sqlite3
import time
from typing import Any, Dict, List, Optional


ALLOWED_SEVERITIES = ("critical", "warning", "info")


def _parse_utc_iso(ts_str: str) -> Optional[float]:
    if not ts_str:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
        try:
            return float(calendar.timegm(time.strptime(ts_str.strip(), fmt)))
        except ValueError:
            continue
    return None


def list_escalation_rules(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, severity, timeout_minutes, target_channel, notify_level, enabled, updated_by, updated_at "
        "FROM alert_escalation_rules ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def upsert_escalation_rule(
    conn: sqlite3.Connection,
    data: Dict[str, Any],
    *,
    actor: str = "admin",
) -> Dict[str, Any]:
    severity = str(data.get("severity", "")).strip().lower()
    timeout_minutes = float(data.get("timeout_minutes", 30.0))
    target_channel = str(data.get("target_channel", "oncall-lead")).strip() or "oncall-lead"
    notify_level = str(data.get("notify_level", "critical")).strip().lower()
    enabled = 1 if data.get("enabled", True) else 0

    if severity not in ALLOWED_SEVERITIES:
        raise ValueError(f"INVALID_SEVERITY:{severity}")
    if notify_level not in ALLOWED_SEVERITIES:
        raise ValueError(f"INVALID_NOTIFY_LEVEL:{notify_level}")
    if not (0.0 <= timeout_minutes <= 10080.0):
        raise ValueError("INVALID_TIMEOUT_MINUTES_0_TO_10080")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    existing = conn.execute("SELECT id FROM alert_escalation_rules WHERE severity = ?", (severity,)).fetchone()
    if existing:
        rid = int(existing["id"])
        conn.execute(
            "UPDATE alert_escalation_rules SET timeout_minutes=?, target_channel=?, notify_level=?, enabled=?, updated_by=?, updated_at=? WHERE id=?",
            (timeout_minutes, target_channel, notify_level, enabled, actor, now_iso, rid),
        )
    else:
        cur = conn.execute(
            "INSERT INTO alert_escalation_rules(severity, timeout_minutes, target_channel, notify_level, enabled, updated_by, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (severity, timeout_minutes, target_channel, notify_level, enabled, actor, now_iso),
        )
        rid = int(cur.lastrowid)
    conn.commit()
    row = conn.execute("SELECT * FROM alert_escalation_rules WHERE id = ?", (rid,)).fetchone()
    return dict(row)  # type: ignore[arg-type]


def list_escalation_logs(conn: sqlite3.Connection, *, limit: int = 50) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT id, ticket_id, alertname, severity, age_minutes, timeout_minutes, target_channel, actor, escalated_at "
        "FROM alert_escalation_logs ORDER BY id DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def evaluate_alert_escalations(
    conn: sqlite3.Connection,
    *,
    now_epoch: Optional[float] = None,
    dry_run: bool = False,
    actor: str = "escalation_engine",
    alert_hub: Any = None,
) -> Dict[str, Any]:
    """扫描所有未确认 firing 工单，命中对应级别 SLA 超时且未升级过则执行升级并留痕。"""
    now_ts = float(now_epoch if now_epoch is not None else time.time())
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ts))

    rules = {
        str(r["severity"]): dict(r)
        for r in conn.execute("SELECT * FROM alert_escalation_rules WHERE enabled = 1").fetchall()
    }
    firing_tickets = [
        dict(r)
        for r in conn.execute(
            "SELECT id, alertname, severity, cabinet, camera_name, summary, created_at "
            "FROM alert_tickets WHERE status = 'firing' ORDER BY id ASC"
        ).fetchall()
    ]
    already_escalated = {
        int(r[0])
        for r in conn.execute("SELECT DISTINCT ticket_id FROM alert_escalation_logs").fetchall()
    }

    escalated: List[Dict[str, Any]] = []
    skipped_already = 0
    within_sla = 0

    for tk in firing_tickets:
        tid = int(tk["id"])
        sev = str(tk.get("severity", "warning")).lower()
        rule = rules.get(sev)
        if not rule:
            continue
        if tid in already_escalated:
            skipped_already += 1
            continue

        created_ep = _parse_utc_iso(str(tk.get("created_at", "")))
        age_min = round(max(0.0, (now_ts - created_ep) / 60.0), 2) if created_ep is not None else 0.0
        timeout_min = float(rule["timeout_minutes"])

        if age_min >= timeout_min:
            item = {
                "ticket_id": tid,
                "alertname": tk["alertname"],
                "severity": sev,
                "cabinet": tk.get("cabinet", ""),
                "age_minutes": age_min,
                "timeout_minutes": timeout_min,
                "target_channel": rule["target_channel"],
                "escalated_at": now_iso,
            }
            if not dry_run:
                conn.execute(
                    "INSERT INTO alert_escalation_logs(ticket_id, alertname, severity, age_minutes, timeout_minutes, target_channel, actor, escalated_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (tid, tk["alertname"], sev, age_min, timeout_min, rule["target_channel"], actor, now_iso),
                )
            escalated.append(item)
        else:
            within_sla += 1

    if not dry_run and escalated:
        conn.commit()
        if alert_hub:
            for item in escalated:
                alert_hub.publish(
                    event_type="ir_overtemp_alert",
                    severity="critical",
                    source=f"SLA-Escalation#{item['ticket_id']}",
                    message=f"工单 #{item['ticket_id']} ({item['alertname']}) 超时 {item['age_minutes']}m 未确认，已升级至 {item['target_channel']}",
                    payload=item,
                )

    return {
        "dry_run": bool(dry_run),
        "evaluated_at": now_iso,
        "firing_scanned": len(firing_tickets),
        "escalated_count": len(escalated),
        "skipped_already_escalated": skipped_already,
        "within_sla_count": within_sla,
        "escalated": escalated,
    }
