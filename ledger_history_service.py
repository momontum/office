"""P321: 摄像头台账变更历史快照与一键回滚服务"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional


def record_ledger_revision(
    conn: sqlite3.Connection,
    *,
    camera_id: int,
    op: str,
    actor: str,
    snapshot: Optional[Dict[str, Any]],
) -> int:
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cur = conn.execute(
        "INSERT INTO ledger_revisions(camera_id, op, actor, snapshot_json, created_at) VALUES (?,?,?,?,?)",
        (int(camera_id), str(op), str(actor), json.dumps(snapshot or {}, ensure_ascii=False), now_iso),
    )
    conn.commit()
    return int(cur.lastrowid)


def list_ledger_revisions(
    conn: sqlite3.Connection,
    *,
    camera_id: Optional[int] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    if camera_id is not None:
        rows = conn.execute(
            "SELECT id, camera_id, op, actor, created_at FROM ledger_revisions "
            "WHERE camera_id = ? ORDER BY id DESC LIMIT ?",
            (int(camera_id), safe_limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, camera_id, op, actor, created_at FROM ledger_revisions ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_ledger_revision(conn: sqlite3.Connection, revision_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM ledger_revisions WHERE id = ?", (int(revision_id),)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["snapshot"] = json.loads(item.pop("snapshot_json", "{}") or "{}")
    return item


def rollback_ledger_revision(
    conn: sqlite3.Connection,
    *,
    revision_id: int,
    actor: str = "admin",
) -> Optional[Dict[str, Any]]:
    rev = get_ledger_revision(conn, revision_id)
    if not rev:
        return None
    snap = rev.get("snapshot") or {}
    if not snap or not snap.get("camera_name"):
        raise ValueError("REVISION_SNAPSHOT_EMPTY")

    cam_id = int(rev["camera_id"])
    # 先记录回滚前的当前快照，便于再次撤销
    cur_row = conn.execute(
        "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json, deleted_at "
        "FROM camera_ledger WHERE id = ?",
        (cam_id,),
    ).fetchone()
    if cur_row:
        record_ledger_revision(conn, camera_id=cam_id, op="pre_rollback", actor=actor, snapshot=dict(cur_row))

    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE;")
    try:
        if cur_row:
            cur.execute(
                "UPDATE camera_ledger SET cabinet=?, channel_no=?, camera_name=?, ip_address=?, status=?, "
                "remark=?, custom_attrs_json=?, deleted_at=NULL WHERE id=?",
                (
                    str(snap["cabinet"]),
                    str(snap["channel_no"]),
                    str(snap["camera_name"]),
                    str(snap["ip_address"]),
                    str(snap.get("status", "online")),
                    str(snap.get("remark", "")),
                    str(snap.get("custom_attrs_json", "{}") or "{}"),
                    cam_id,
                ),
            )
        else:
            cur.execute(
                "INSERT INTO camera_ledger(id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json, deleted_at) "
                "VALUES (?,?,?,?,?,?,?,?,NULL)",
                (
                    cam_id,
                    str(snap["cabinet"]),
                    str(snap["channel_no"]),
                    str(snap["camera_name"]),
                    str(snap["ip_address"]),
                    str(snap.get("status", "online")),
                    str(snap.get("remark", "")),
                    str(snap.get("custom_attrs_json", "{}") or "{}"),
                ),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    restored = conn.execute(
        "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json "
        "FROM camera_ledger WHERE id = ?",
        (cam_id,),
    ).fetchone()
    return {
        "restored_from_revision": int(revision_id),
        "camera": dict(restored) if restored else None,
    }
