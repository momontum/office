"""P376: 值班排班表管理与按班次自动路由外发通道解析服务"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional


def _hour_in_shift(hour: int, start_hour: int, end_hour: int) -> bool:
    h = int(hour) % 24
    s = int(start_hour) % 24
    e = int(end_hour) % 24
    if s == e:
        return True  # 24 小时全天值守
    if s < e:
        return s <= h < e
    # 跨零点夜班（如 20 -> 8）
    return h >= s or h < e


def list_oncall_shifts(
    conn: sqlite3.Connection,
    *,
    at_hour: Optional[int] = None,
) -> Dict[str, Any]:
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, shift_name, oncall_actor, channel_name, start_hour, end_hour, enabled, note, updated_by, updated_at "
            "FROM oncall_shifts ORDER BY start_hour ASC, id ASC"
        ).fetchall()
    ]
    cur_hour = int(at_hour) % 24 if at_hour is not None else int(time.localtime().tm_hour)
    active_shifts = [
        r for r in rows
        if int(r.get("enabled", 1)) == 1 and _hour_in_shift(cur_hour, int(r["start_hour"]), int(r["end_hour"]))
    ]
    primary_active = active_shifts[0] if active_shifts else None
    return {
        "evaluated_hour": cur_hour,
        "total": len(rows),
        "active_shift": primary_active,
        "active_channels": [s["channel_name"] for s in active_shifts if s.get("channel_name")],
        "items": rows,
    }


def upsert_oncall_shift(
    conn: sqlite3.Connection,
    data: Dict[str, Any],
    *,
    actor: str = "admin",
) -> Dict[str, Any]:
    shift_name = str(data.get("shift_name", "")).strip()
    oncall_actor = str(data.get("oncall_actor", "")).strip()
    channel_name = str(data.get("channel_name", "")).strip()
    start_hour = int(data.get("start_hour", 8))
    end_hour = int(data.get("end_hour", 20))
    enabled = 1 if data.get("enabled", True) else 0
    note = str(data.get("note", "")).strip()

    if not shift_name or not oncall_actor:
        raise ValueError("MISSING_SHIFT_NAME_OR_ONCALL_ACTOR")
    if not (0 <= start_hour <= 23) or not (0 <= end_hour <= 24):
        raise ValueError("INVALID_SHIFT_HOURS_0_TO_24")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    existing = conn.execute("SELECT id FROM oncall_shifts WHERE shift_name = ?", (shift_name,)).fetchone()
    if existing:
        sid = int(existing["id"])
        conn.execute(
            "UPDATE oncall_shifts SET oncall_actor=?, channel_name=?, start_hour=?, end_hour=?, enabled=?, note=?, updated_by=?, updated_at=? WHERE id=?",
            (oncall_actor, channel_name, start_hour, end_hour % 24, enabled, note, actor, now_iso, sid),
        )
    else:
        cur = conn.execute(
            "INSERT INTO oncall_shifts(shift_name, oncall_actor, channel_name, start_hour, end_hour, enabled, note, updated_by, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (shift_name, oncall_actor, channel_name, start_hour, end_hour % 24, enabled, note, actor, now_iso),
        )
        sid = int(cur.lastrowid)
    conn.commit()
    row = conn.execute("SELECT * FROM oncall_shifts WHERE id = ?", (sid,)).fetchone()
    return dict(row)  # type: ignore[arg-type]


def delete_oncall_shift(conn: sqlite3.Connection, shift_id: int) -> bool:
    cur = conn.execute("DELETE FROM oncall_shifts WHERE id = ?", (int(shift_id),))
    conn.commit()
    return cur.rowcount > 0
