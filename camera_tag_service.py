"""P392: 摄像头台账批量标签（Tags）管理与按标签筛选/批量测活/CSV 导出服务"""
from __future__ import annotations

import csv
import io
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from camera_probe_service import ProbeFunc, default_tcp_check


ALLOWED_TAG_MODES = ("add", "remove", "replace")


def _normalize_tags(tags: Sequence[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for t in tags:
        s = str(t or "").strip()
        if s and len(s) <= 48 and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def batch_update_camera_tags(
    conn: sqlite3.Connection,
    *,
    camera_ids: Sequence[int],
    tags: Sequence[str],
    mode: str = "add",
    actor: str = "operator",
) -> Dict[str, Any]:
    m = str(mode or "add").strip().lower()
    if m not in ALLOWED_TAG_MODES:
        raise ValueError(f"INVALID_TAG_MODE:{m}")
    cids = [int(x) for x in (camera_ids or []) if int(x) > 0]
    clean_tags = _normalize_tags(tags or [])
    if not cids:
        raise ValueError("MISSING_CAMERA_IDS")
    if m != "replace" and not clean_tags:
        raise ValueError("MISSING_TAGS")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    affected_cameras = 0
    applied_links = 0
    removed_links = 0

    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE;")
    try:
        for cid in cids:
            exists = cur.execute(
                "SELECT id FROM camera_ledger WHERE id = ? AND deleted_at IS NULL",
                (cid,),
            ).fetchone()
            if not exists:
                continue
            affected_cameras += 1
            if m == "replace":
                rc = cur.execute("DELETE FROM camera_tags WHERE camera_id = ?", (cid,)).rowcount
                removed_links += int(rc)
                for tg in clean_tags:
                    cur.execute(
                        "INSERT OR IGNORE INTO camera_tags(camera_id, tag, created_by, created_at) VALUES (?,?,?,?)",
                        (cid, tg, actor, now_iso),
                    )
                    applied_links += 1
            elif m == "add":
                for tg in clean_tags:
                    rc = cur.execute(
                        "INSERT OR IGNORE INTO camera_tags(camera_id, tag, created_by, created_at) VALUES (?,?,?,?)",
                        (cid, tg, actor, now_iso),
                    ).rowcount
                    applied_links += int(rc)
            elif m == "remove":
                for tg in clean_tags:
                    rc = cur.execute(
                        "DELETE FROM camera_tags WHERE camera_id = ? AND tag = ?",
                        (cid, tg),
                    ).rowcount
                    removed_links += int(rc)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "mode": m,
        "affected_cameras": affected_cameras,
        "applied_links": applied_links,
        "removed_links": removed_links,
        "tags": clean_tags,
        "updated_at": now_iso,
    }


def list_camera_tags_summary(
    conn: sqlite3.Connection,
    *,
    tag_filter: Optional[str] = None,
) -> Dict[str, Any]:
    tag_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT t.tag, COUNT(DISTINCT t.camera_id) AS camera_count "
            "FROM camera_tags t INNER JOIN camera_ledger c ON c.id = t.camera_id "
            "WHERE c.deleted_at IS NULL GROUP BY t.tag ORDER BY camera_count DESC, t.tag ASC"
        ).fetchall()
    ]
    matched_cameras: List[Dict[str, Any]] = []
    if tag_filter and str(tag_filter).strip():
        tf = str(tag_filter).strip()
        matched_cameras = [
            dict(r)
            for r in conn.execute(
                "SELECT c.id, c.cabinet, c.channel_no, c.camera_name, c.ip_address, c.status, c.remark "
                "FROM camera_ledger c INNER JOIN camera_tags t ON c.id = t.camera_id "
                "WHERE c.deleted_at IS NULL AND t.tag = ? ORDER BY c.id ASC",
                (tf,),
            ).fetchall()
        ]
    return {
        "total_tags": len(tag_rows),
        "tags": tag_rows,
        "tag_filter": str(tag_filter).strip() if tag_filter else None,
        "matched_cameras": matched_cameras,
    }


def probe_cameras_by_tag(
    conn: sqlite3.Connection,
    *,
    tag: str,
    ports: Sequence[int] = (554, 8000, 80),
    timeout_sec: float = 0.2,
    apply_status: bool = False,
    probe_fn: ProbeFunc = default_tcp_check,
) -> Dict[str, Any]:
    clean_tag = str(tag or "").strip()
    if not clean_tag:
        raise ValueError("MISSING_TAG")
    cams = [
        dict(r)
        for r in conn.execute(
            "SELECT c.id, c.cabinet, c.channel_no, c.camera_name, c.ip_address, c.status "
            "FROM camera_ledger c INNER JOIN camera_tags t ON c.id = t.camera_id "
            "WHERE c.deleted_at IS NULL AND t.tag = ? ORDER BY c.id ASC",
            (clean_tag,),
        ).fetchall()
    ]
    safe_ports = [int(p) for p in (ports or (554,)) if 1 <= int(p) <= 65535] or [554]

    def _probe_one(cam: Dict[str, Any]) -> Dict[str, Any]:
        ip = str(cam.get("ip_address", "")).strip()
        reachable = False
        open_ports: List[int] = []
        best_ms: Optional[float] = None
        for pt in safe_ports:
            ok, ms, _ = probe_fn(ip, pt, timeout_sec)
            if best_ms is None or ms < best_ms:
                best_ms = ms
            if ok:
                reachable = True
                open_ports.append(pt)
        detected = "online" if reachable else "offline"
        return {
            "id": int(cam["id"]),
            "cabinet": cam["cabinet"],
            "channel_no": cam["channel_no"],
            "camera_name": cam["camera_name"],
            "ip_address": ip,
            "previous_status": cam["status"],
            "detected_status": detected,
            "reachable": reachable,
            "open_ports": open_ports,
            "latency_ms": best_ms if best_ms is not None else -1.0,
            "changed": detected != cam["status"],
        }

    items: List[Dict[str, Any]] = []
    if cams:
        with ThreadPoolExecutor(max_workers=min(8, len(cams))) as pool:
            futs = [pool.submit(_probe_one, c) for c in cams]
            for f in as_completed(futs):
                items.append(f.result())
        items.sort(key=lambda x: x["id"])

    updated_count = 0
    if apply_status and items:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE;")
        try:
            for r in items:
                if r["changed"]:
                    cur.execute(
                        "UPDATE camera_ledger SET status = ? WHERE id = ? AND deleted_at IS NULL",
                        (r["detected_status"], r["id"]),
                    )
                    updated_count += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    return {
        "tag": clean_tag,
        "probed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_probed": len(items),
        "online_detected": sum(1 for i in items if i["reachable"]),
        "offline_detected": sum(1 for i in items if not i["reachable"]),
        "apply_status": bool(apply_status),
        "updated_count": updated_count,
        "items": items,
    }


def export_cameras_by_tag_csv(conn: sqlite3.Connection, *, tag: str) -> bytes:
    summary = list_camera_tags_summary(conn, tag_filter=tag)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["标签", "相机ID", "汇集屏柜", "通道号", "摄像头名称", "IP地址", "状态", "备注"])
    for c in summary["matched_cameras"]:
        writer.writerow([
            tag,
            c["id"],
            c["cabinet"],
            c["channel_no"],
            c["camera_name"],
            c["ip_address"],
            c["status"],
            c.get("remark", ""),
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
