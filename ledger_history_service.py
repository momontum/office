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
    if rev["op"].startswith(("batch_update:", "batch_undo:")):
        raise ValueError("BATCH_UNDO_REQUIRED")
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


# P422: atomic, bounded bulk changes. Reuse revision storage rather than a new schema.
class BatchConflict(ValueError):
    """A selected camera changed after preview, or a batch cannot safely be undone."""


def _batch_hash(value: Any) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _batch_snapshot(conn: sqlite3.Connection, camera_id: int) -> Dict[str, Any]:
    row = conn.execute(
        "SELECT id,cabinet,channel_no,camera_name,ip_address,status,remark,custom_attrs_json,deleted_at "
        "FROM camera_ledger WHERE id=?", (camera_id,),
    ).fetchone()
    if row is None or row["deleted_at"] is not None:
        raise BatchConflict("BATCH_CAMERA_MISSING_OR_DELETED")
    return dict(row)


def _latest_revision(conn: sqlite3.Connection, camera_id: int) -> int:
    return int(conn.execute("SELECT COALESCE(MAX(id),0) FROM ledger_revisions WHERE camera_id=?", (camera_id,)).fetchone()[0])


def _batch_revision(conn, *, camera_id, op, actor, snapshot):
    conn.execute(
        "INSERT INTO ledger_revisions(camera_id,op,actor,snapshot_json,created_at) VALUES (?,?,?,?,?)",
        (camera_id, op, actor, json.dumps(snapshot, ensure_ascii=True), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
    )


def _validate_batch_edit(body: Dict[str, Any]):
    ids = body.get("camera_ids")
    changes = body.get("changes")
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 50
            or any(type(cid) is not int or not 1 <= cid <= 2**63 - 1 for cid in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("INVALID_BATCH_CAMERA_IDS")
    if not isinstance(changes, dict) or not changes or set(changes) - {"status", "remark"}:
        raise ValueError("INVALID_BATCH_FIELDS")
    if "status" in changes and changes["status"] not in ("online", "offline"):
        raise ValueError("INVALID_STATUS")
    if "remark" in changes:
        remark = changes["remark"]
        if not isinstance(remark, str) or len(remark) > 500 or "\x00" in remark:
            raise ValueError("INVALID_BATCH_REMARK")
        try:
            remark.encode("utf-8")
        except UnicodeError:
            raise ValueError("INVALID_BATCH_REMARK") from None
    return sorted(ids), changes


def apply_camera_batch(conn: sqlite3.Connection, body: Dict[str, Any], *, actor: str) -> Dict[str, Any]:
    """Caller holds repository lock. Preview is read-only; writes and revisions commit together."""
    import hmac
    import uuid

    action = body.get("batch_action")
    if action not in ("preview", "commit", "undo"):
        raise ValueError("INVALID_BATCH_ACTION")
    if action == "undo":
        if set(body) != {"batch_action", "batch_id"}:
            raise ValueError("INVALID_BATCH_REQUEST")
        batch_id = body.get("batch_id")
        if not isinstance(batch_id, str) or len(batch_id) != 32 or any(c not in "0123456789abcdef" for c in batch_id):
            raise ValueError("INVALID_BATCH_ID")
    else:
        expected_keys = {"batch_action", "camera_ids", "changes"}
        if action == "commit":
            expected_keys.add("preview_token")
        if set(body) != expected_keys:
            raise ValueError("INVALID_BATCH_REQUEST")
        ids, changes = _validate_batch_edit(body)
        token = body.get("preview_token")
        if action == "commit" and (not isinstance(token, str) or len(token) != 64 or any(c not in "0123456789abcdef" for c in token)):
            raise ValueError("INVALID_BATCH_PREVIEW_TOKEN")

    conn.execute("BEGIN" if action == "preview" else "BEGIN IMMEDIATE")
    try:
        if action == "undo":
            revisions = conn.execute(
                "SELECT id,camera_id,snapshot_json FROM ledger_revisions WHERE op=? AND actor=? ORDER BY camera_id",
                ("batch_update:" + batch_id, actor),
            ).fetchall()
            if not revisions or len(revisions) > 50:
                raise BatchConflict("BATCH_NOT_FOUND")
            work = []
            for rev in revisions:
                cid = int(rev["camera_id"])
                current = _batch_snapshot(conn, cid)
                original = json.loads(rev["snapshot_json"])
                if (_latest_revision(conn, cid) != rev["id"]
                        or original.get("_batch_after_sha256") != _batch_hash(current)):
                    raise BatchConflict("BATCH_UNDO_CONFLICT")
                work.append((current, {**current, "status": original["status"], "remark": original["remark"]}))
            op = "batch_undo:" + batch_id
        else:
            snapshots = [(_batch_snapshot(conn, cid), _latest_revision(conn, cid)) for cid in ids]
            preview_token = _batch_hash([actor, changes, snapshots])
            work = [(snap, {**snap, **changes}) for snap, _ in snapshots]
            work = [(old, new) for old, new in work if old != new]
            if action == "preview":
                items = [{"id": old["id"], "camera_name": old["camera_name"],
                          "before": {key: old[key] for key in changes},
                          "after": {key: new[key] for key in changes}} for old, new in work]
                conn.commit()
                return {"batch_action": action, "preview_token": preview_token, "selected": len(ids),
                        "changed": len(items), "items": items}
            if not hmac.compare_digest(token, preview_token):
                raise BatchConflict("BATCH_PREVIEW_STALE")
            if not work:
                raise ValueError("BATCH_NO_CHANGES")
            batch_id = uuid.uuid4().hex
            op = "batch_update:" + batch_id

        offline = []
        for old, new in work:
            snapshot = dict(old)
            if action == "commit":
                snapshot["_batch_after_sha256"] = _batch_hash(new)
            _batch_revision(conn, camera_id=old["id"], op=op, actor=actor, snapshot=snapshot)
            conn.execute("UPDATE camera_ledger SET status=?,remark=? WHERE id=?",
                         (new["status"], new["remark"], old["id"]))
            if old["status"] != new["status"] and new["status"] == "offline":
                offline.append({key: new[key] for key in ("id", "cabinet", "channel_no", "camera_name", "ip_address", "status")})
        conn.commit()
        return {"batch_action": action, "batch_id": batch_id, "changed": len(work), "_offline_items": offline}
    except Exception:
        conn.rollback()
        raise
