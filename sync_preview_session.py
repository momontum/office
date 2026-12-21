"""P326: 离线同步差异预览会话持久化与校验合并服务"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from typing import Any, Dict, List, Optional

from federation_merge_service import apply_encrypted_sync_with_strategy
from sync_diff_service import preview_encrypted_sync_diff


def create_and_store_sync_preview(
    conn: sqlite3.Connection,
    *,
    envelope_bytes: bytes,
    passphrase: str,
    actor: str = "admin",
) -> Dict[str, Any]:
    diff = preview_encrypted_sync_diff(conn, envelope_bytes=envelope_bytes, passphrase=passphrase)
    env_sha = hashlib.sha256(envelope_bytes).hexdigest()
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    cur = conn.execute(
        "INSERT INTO sync_preview_sessions(envelope_sha256, source_node, has_conflicts, "
        "inserts_count, updates_count, conflicts_count, status, diff_json, created_by, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            env_sha,
            str(diff.get("source_node", "")),
            1 if diff.get("has_conflicts") else 0,
            int(diff["cameras"]["inserts"]),
            int(diff["cameras"]["updates"]),
            int(diff["cameras"]["conflicts"]),
            "pending",
            json.dumps(diff, ensure_ascii=False),
            actor,
            now_iso,
        ),
    )
    conn.commit()
    sid = int(cur.lastrowid)
    return {
        "preview_id": sid,
        "envelope_sha256": env_sha,
        "status": "pending",
        "created_at": now_iso,
        **diff,
    }


def list_sync_previews(conn: sqlite3.Connection, *, limit: int = 30) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT id, envelope_sha256, source_node, has_conflicts, inserts_count, updates_count, "
        "conflicts_count, status, created_by, created_at, applied_at, receipt_sha256 "
        "FROM sync_preview_sessions ORDER BY id DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def apply_stored_sync_preview(
    conn: sqlite3.Connection,
    *,
    preview_id: int,
    envelope_bytes: bytes,
    passphrase: str,
    strategy: str = "merge_prefer_online",
    allow_conflicts: bool = True,
    actor: str = "admin",
) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM sync_preview_sessions WHERE id = ?", (int(preview_id),)).fetchone()
    if not row:
        raise LookupError("SYNC_PREVIEW_NOT_FOUND")
    sess = dict(row)
    if sess["status"] == "applied":
        raise ValueError("SYNC_PREVIEW_ALREADY_APPLIED")

    actual_sha = hashlib.sha256(envelope_bytes).hexdigest()
    if actual_sha != sess["envelope_sha256"]:
        raise ValueError("ENVELOPE_SHA256_MISMATCH_WITH_PREVIEW")

    if int(sess["has_conflicts"]) == 1 and not allow_conflicts:
        raise ValueError("CONFLICTS_NOT_ALLOWED_BY_POLICY")

    receipt = apply_encrypted_sync_with_strategy(
        conn,
        envelope_bytes=envelope_bytes,
        passphrase=passphrase,
        strategy=strategy,
        actor=actor,
    )
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn.execute(
        "UPDATE sync_preview_sessions SET status='applied', applied_at=?, receipt_sha256=? WHERE id=?",
        (now_iso, receipt["receipt_sha256"], int(preview_id)),
    )
    conn.commit()
    return {
        "preview_id": int(preview_id),
        "status": "applied",
        "applied_at": now_iso,
        "receipt": receipt,
    }
