"""P327: 红外测温阈值按汇集屏柜差异化覆写与回退服务"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List


def list_cabinet_threshold_overrides(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, cabinet, threshold_c, reason, updated_by, updated_at "
        "FROM thermal_cabinet_overrides ORDER BY cabinet ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def set_cabinet_threshold_override(
    conn: sqlite3.Connection,
    *,
    cabinet: str,
    threshold_c: float,
    reason: str = "",
    actor: str = "admin",
) -> Dict[str, Any]:
    cab = str(cabinet or "").strip()
    if not cab:
        raise ValueError("MISSING_CABINET")
    val = float(threshold_c)
    if not (0.0 <= val <= 300.0):
        raise ValueError("THRESHOLD_OUT_OF_RANGE")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE;")
    try:
        cur.execute(
            "INSERT INTO thermal_cabinet_overrides(cabinet, threshold_c, reason, updated_by, updated_at) "
            "VALUES (?,?,?,?,?) "
            "ON CONFLICT(cabinet) DO UPDATE SET threshold_c=excluded.threshold_c, reason=excluded.reason, "
            "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
            (cab, val, str(reason).strip(), actor, now_iso),
        )
        cur.execute(
            "UPDATE ir_thresholds SET threshold_c=?, updated_at=? WHERE cabinet LIKE ?",
            (val, now_iso, f"%{cab}%"),
        )
        updated_thresholds = int(cur.rowcount)
        cur.execute(
            "UPDATE ir_hotspots SET threshold_c=? WHERE cabinet LIKE ?",
            (val, f"%{cab}%"),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    row = conn.execute(
        "SELECT id, cabinet, threshold_c, reason, updated_by, updated_at "
        "FROM thermal_cabinet_overrides WHERE cabinet = ?",
        (cab,),
    ).fetchone()
    res = dict(row)  # type: ignore[arg-type]
    res["updated_thresholds"] = updated_thresholds
    return res


def remove_cabinet_threshold_override(conn: sqlite3.Connection, *, cabinet: str) -> bool:
    cab = str(cabinet or "").strip()
    if not cab:
        return False
    cur = conn.execute("DELETE FROM thermal_cabinet_overrides WHERE cabinet = ?", (cab,))
    conn.commit()
    return cur.rowcount > 0
