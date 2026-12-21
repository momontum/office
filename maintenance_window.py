"""P302: 计划检修维护窗口日历与自动告警静默联动服务"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional

from alert_ticket_service import create_silence, delete_silence


def _now_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def list_maintenance_windows(
    conn: sqlite3.Connection,
    *,
    status: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    if status:
        rows = conn.execute(
            "SELECT * FROM maintenance_windows WHERE status = ? ORDER BY id DESC LIMIT ?",
            (status.strip().lower(), safe_limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM maintenance_windows ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_maintenance_window(
    conn: sqlite3.Connection,
    data: Dict[str, Any],
    *,
    actor: str = "operator",
) -> Dict[str, Any]:
    title = str(data.get("title", "")).strip()
    cabinet = str(data.get("cabinet", "")).strip()
    duration_minutes = int(data.get("duration_minutes", 60))
    auto_silence = bool(data.get("auto_silence", True))
    note = str(data.get("note", "")).strip()

    if not title or not cabinet:
        raise ValueError("MISSING_TITLE_OR_CABINET")
    if not (5 <= duration_minutes <= 10080):
        raise ValueError("INVALID_DURATION_5_TO_10080_MIN")

    now_ts = time.time()
    start_iso = str(data.get("start_at") or _now_utc())
    end_iso = str(data.get("end_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ts + duration_minutes * 60.0)))

    silence_id: Optional[int] = None
    if auto_silence:
        sil = create_silence(
            conn,
            alertname="",
            cabinet=cabinet,
            duration_minutes=duration_minutes,
            reason=f"计划检修窗口: {title}",
            created_by=actor,
        )
        silence_id = int(sil["id"])

    now_iso = _now_utc()
    cur = conn.execute(
        "INSERT INTO maintenance_windows(title, cabinet, status, start_at, end_at, duration_minutes, "
        "auto_silence, silence_id, note, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            title,
            cabinet,
            "active",
            start_iso,
            end_iso,
            duration_minutes,
            1 if auto_silence else 0,
            silence_id,
            note,
            actor,
            now_iso,
            now_iso,
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM maintenance_windows WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)  # type: ignore[arg-type]


def complete_maintenance_window(
    conn: sqlite3.Connection,
    window_id: int,
    *,
    actor: str = "operator",
    note: str = "",
    revoke_silence: bool = True,
) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM maintenance_windows WHERE id = ?", (window_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    silence_revoked = False
    if revoke_silence and item.get("silence_id"):
        silence_revoked = delete_silence(conn, int(item["silence_id"]))

    now_iso = _now_utc()
    merged_note = (item.get("note") or "")
    if note.strip():
        merged_note = (merged_note + " | " + note.strip()).strip(" |")

    conn.execute(
        "UPDATE maintenance_windows SET status='completed', note=?, completed_by=?, completed_at=?, updated_at=? WHERE id=?",
        (merged_note, actor, now_iso, now_iso, window_id),
    )
    conn.commit()
    updated = dict(conn.execute("SELECT * FROM maintenance_windows WHERE id = ?", (window_id,)).fetchone())
    updated["silence_revoked"] = silence_revoked
    return updated
