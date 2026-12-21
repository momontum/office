"""P306: 多值班员交接班日志与未闭环事项自动继承服务"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional


def _now_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def list_shift_handovers(conn: sqlite3.Connection, *, limit: int = 30) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT id, shift_name, outgoing_actor, incoming_actor, status, summary_note, "
        "carried_tickets_count, carried_windows_count, carried_alerts_count, "
        "created_at, acknowledged_by, acknowledged_at "
        "FROM shift_handovers ORDER BY id DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_shift_handover(conn: sqlite3.Connection, handover_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM shift_handovers WHERE id = ?", (handover_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["carried_snapshot"] = json.loads(item.pop("snapshot_json", "{}") or "{}")
    return item


def create_shift_handover(
    conn: sqlite3.Connection,
    data: Dict[str, Any],
    *,
    outgoing_actor: str = "operator",
) -> Dict[str, Any]:
    shift_name = str(data.get("shift_name", "")).strip() or time.strftime("%Y-%m-%d-SHIFT", time.gmtime())
    incoming_actor = str(data.get("incoming_actor", "")).strip()
    summary_note = str(data.get("summary_note", "")).strip()
    if not incoming_actor:
        raise ValueError("MISSING_INCOMING_ACTOR")

    open_tickets = [
        dict(r)
        for r in conn.execute(
            "SELECT id, alertname, severity, cabinet, camera_name, status, summary "
            "FROM alert_tickets WHERE status IN ('firing', 'acked') ORDER BY id DESC LIMIT 50"
        ).fetchall()
    ]
    active_windows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, title, cabinet, duration_minutes, end_at "
            "FROM maintenance_windows WHERE status = 'active' ORDER BY id DESC LIMIT 50"
        ).fetchall()
    ]
    ir_alerts = [
        dict(r)
        for r in conn.execute(
            "SELECT camera_name, cabinet, max_temp_c, threshold_c, sampled_at "
            "FROM ir_hotspots WHERE max_temp_c >= threshold_c ORDER BY max_temp_c DESC LIMIT 20"
        ).fetchall()
    ]

    snapshot = {
        "open_tickets": open_tickets,
        "active_maintenance_windows": active_windows,
        "ir_alerts": ir_alerts,
    }
    now_iso = _now_utc()
    cur = conn.execute(
        "INSERT INTO shift_handovers(shift_name, outgoing_actor, incoming_actor, status, summary_note, "
        "carried_tickets_count, carried_windows_count, carried_alerts_count, snapshot_json, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            shift_name,
            outgoing_actor,
            incoming_actor,
            "pending_ack",
            summary_note,
            len(open_tickets),
            len(active_windows),
            len(ir_alerts),
            json.dumps(snapshot, ensure_ascii=False),
            now_iso,
        ),
    )
    conn.commit()
    return get_shift_handover(conn, int(cur.lastrowid))  # type: ignore[return-value]


def acknowledge_shift_handover(
    conn: sqlite3.Connection,
    handover_id: int,
    *,
    actor: str,
    note: str = "",
) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM shift_handovers WHERE id = ?", (handover_id,)).fetchone()
    if not row:
        return None
    now_iso = _now_utc()
    merged_note = (row["summary_note"] or "")
    if note.strip():
        merged_note = (merged_note + " | 接班备注: " + note.strip()).strip(" |")
    conn.execute(
        "UPDATE shift_handovers SET status='acknowledged', acknowledged_by=?, acknowledged_at=?, summary_note=? WHERE id=?",
        (actor, now_iso, merged_note, handover_id),
    )
    conn.commit()
    return get_shift_handover(conn, handover_id)
