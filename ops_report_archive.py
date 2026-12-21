"""P391: 巡检报告与运维合集报告归档、SHA-256 校验与历史关键词检索服务"""
from __future__ import annotations

import hashlib
import sqlite3
import time
from typing import Any, Dict, List, Optional


ALLOWED_REPORT_TYPES = ("ops_digest", "patrol", "firmware_plan", "custom")


def create_report_archive(
    conn: sqlite3.Connection,
    *,
    report_type: str,
    title: str,
    content_md: str,
    period_label: str = "",
    actor: str = "operator",
) -> Dict[str, Any]:
    rtype = str(report_type or "").strip().lower()
    if rtype not in ALLOWED_REPORT_TYPES:
        raise ValueError(f"INVALID_REPORT_TYPE:{rtype}")
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("MISSING_ARCHIVE_TITLE")
    body = str(content_md or "")
    if not body.strip():
        raise ValueError("EMPTY_ARCHIVE_CONTENT")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    period = str(period_label or "").strip() or time.strftime("%Y-%m-%d", time.gmtime())
    raw_bytes = body.encode("utf-8")
    sha256 = hashlib.sha256(raw_bytes).hexdigest()

    cur = conn.execute(
        "INSERT INTO ops_report_archives(report_type, title, period_label, content_md, size_bytes, sha256, archived_by, archived_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (rtype, clean_title, period, body, len(raw_bytes), sha256, str(actor), now_iso),
    )
    conn.commit()
    aid = int(cur.lastrowid)
    return get_report_archive(conn, aid)  # type: ignore[return-value]


def list_report_archives(
    conn: sqlite3.Connection,
    *,
    report_type: Optional[str] = None,
    query: Optional[str] = None,
    limit: int = 30,
) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    sql = (
        "SELECT id, report_type, title, period_label, size_bytes, sha256, archived_by, archived_at "
        "FROM ops_report_archives WHERE 1=1"
    )
    params: List[Any] = []
    if report_type:
        sql += " AND report_type = ?"
        params.append(str(report_type).strip().lower())
    if query and str(query).strip():
        kw = f"%{str(query).strip()}%"
        sql += " AND (title LIKE ? OR period_label LIKE ? OR content_md LIKE ?)"
        params.extend([kw, kw, kw])
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(safe_limit)
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def get_report_archive(conn: sqlite3.Connection, archive_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM ops_report_archives WHERE id = ?", (int(archive_id),)).fetchone()
    return dict(row) if row else None

def delete_report_archive(conn: sqlite3.Connection, archive_id: int) -> bool:
    cur = conn.execute("DELETE FROM ops_report_archives WHERE id = ?", (int(archive_id),))
    conn.commit()
    return cur.rowcount > 0


def prune_report_archives(conn: sqlite3.Connection, *, keep_count: int = 50) -> int:
    safe_keep = max(1, int(keep_count))
    old_ids = [
        int(r[0])
        for r in conn.execute(
            "SELECT id FROM ops_report_archives ORDER BY id DESC LIMIT -1 OFFSET ?",
            (safe_keep,),
        ).fetchall()
    ]
    if not old_ids:
        return 0
    ph = ",".join("?" for _ in old_ids)
    cur = conn.execute(f"DELETE FROM ops_report_archives WHERE id IN ({ph})", old_ids)
    conn.commit()
    return int(cur.rowcount)
