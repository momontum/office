"""P343: 离线备份分卷校验与断点续传状态持久化服务"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List


def record_chunk_resume_state(
    conn: sqlite3.Connection,
    *,
    source_sha256: str,
    part_count: int,
    missing_count: int,
    corrupt_count: int,
    patched_count: int,
    valid: bool,
    actor: str = "admin",
) -> Dict[str, Any]:
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    status = "verified" if valid else "needs_repair"
    cur = conn.execute(
        "INSERT INTO chunk_resume_states(source_sha256, part_count, missing_count, corrupt_count, "
        "patched_count, status, actor, updated_at) VALUES (?,?,?,?,?,?,?,?)",
        (
            str(source_sha256),
            int(part_count),
            int(missing_count),
            int(corrupt_count),
            int(patched_count),
            status,
            str(actor),
            now_iso,
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM chunk_resume_states WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    return dict(row)  # type: ignore[arg-type]


def list_chunk_resume_states(conn: sqlite3.Connection, *, limit: int = 30) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT id, source_sha256, part_count, missing_count, corrupt_count, patched_count, status, actor, updated_at "
        "FROM chunk_resume_states ORDER BY id DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]
