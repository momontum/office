"""P316: 离线同步包差异预览引擎（对比台账新增/更新/冲突、知识库变更与阈值漂移）"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Tuple

from sync_bundle_service import decrypt_sync_envelope


def preview_encrypted_sync_diff(
    conn: sqlite3.Connection,
    *,
    envelope_bytes: bytes,
    passphrase: str,
) -> Dict[str, Any]:
    """解密验签后不修改数据库，逐条对比本地与导入包的摄像头台账、知识库与阈值差异。"""
    payload = decrypt_sync_envelope(envelope_bytes, passphrase)
    incoming_cams: List[Dict[str, Any]] = list(payload.get("cameras", []))
    incoming_kbs: List[Dict[str, Any]] = list(payload.get("kb_articles", []))
    incoming_ths: List[Dict[str, Any]] = list(payload.get("ir_thresholds", []))

    local_cams: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in conn.execute(
        "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json "
        "FROM camera_ledger WHERE deleted_at IS NULL"
    ).fetchall():
        d = dict(r)
        local_cams[(str(d["cabinet"]), str(d["channel_no"]))] = d

    cam_inserts: List[Dict[str, Any]] = []
    cam_updates: List[Dict[str, Any]] = []
    cam_conflicts: List[Dict[str, Any]] = []
    cam_unchanged: int = 0

    for c in incoming_cams:
        key = (str(c.get("cabinet", "")), str(c.get("channel_no", "")))
        loc = local_cams.get(key)
        if not loc:
            cam_inserts.append({
                "cabinet": key[0],
                "channel_no": key[1],
                "camera_name": c.get("camera_name", ""),
                "ip_address": c.get("ip_address", ""),
            })
            continue

        same_name = str(loc.get("camera_name", "")) == str(c.get("camera_name", ""))
        same_ip = str(loc.get("ip_address", "")) == str(c.get("ip_address", ""))
        same_status = str(loc.get("status", "")) == str(c.get("status", ""))
        same_remark = str(loc.get("remark", "")) == str(c.get("remark", ""))
        same_extra = str(loc.get("custom_attrs_json", "{}") or "{}") == str(c.get("custom_attrs_json", "{}") or "{}")

        if same_name and same_ip and same_status and same_remark and same_extra:
            cam_unchanged += 1
        elif not same_ip or not same_status:
            cam_conflicts.append({
                "cabinet": key[0],
                "channel_no": key[1],
                "local_ip": loc.get("ip_address"),
                "incoming_ip": c.get("ip_address"),
                "local_status": loc.get("status"),
                "incoming_status": c.get("status"),
            })
        else:
            cam_updates.append({
                "cabinet": key[0],
                "channel_no": key[1],
                "camera_name": c.get("camera_name", ""),
            })

    local_kbs = {
        str(r["symptom"]): dict(r)
        for r in conn.execute("SELECT symptom, solution, category FROM kb_articles WHERE archived_at IS NULL").fetchall()
    }
    kb_inserts = 0
    kb_updates = 0
    for k in incoming_kbs:
        sym = str(k.get("symptom", ""))
        loc = local_kbs.get(sym)
        if not loc:
            kb_inserts += 1
        elif str(loc.get("solution", "")) != str(k.get("solution", "")) or str(loc.get("category", "")) != str(k.get("category", "")):
            kb_updates += 1

    local_ths = {
        str(r["camera_name"]): float(r["threshold_c"])
        for r in conn.execute("SELECT camera_name, threshold_c FROM ir_thresholds").fetchall()
    }
    th_changes = 0
    for th in incoming_ths:
        cname = str(th.get("camera_name", ""))
        val = float(th.get("threshold_c", 75.0))
        if cname not in local_ths or abs(local_ths[cname] - val) > 1e-6:
            th_changes += 1

    return {
        "verified": True,
        "source_node": payload.get("source_node", ""),
        "exported_at": payload.get("exported_at", ""),
        "cameras": {
            "inserts": len(cam_inserts),
            "updates": len(cam_updates),
            "conflicts": len(cam_conflicts),
            "unchanged": cam_unchanged,
            "insert_samples": cam_inserts[:20],
            "conflict_samples": cam_conflicts[:20],
        },
        "kb_articles": {"inserts": kb_inserts, "updates": kb_updates},
        "ir_thresholds": {"changes": th_changes},
        "has_conflicts": len(cam_conflicts) > 0,
    }
