"""P332: 摄像头台账与红外热点跨表数据质量审计引擎"""
from __future__ import annotations

import ipaddress
import sqlite3
import time
from typing import Any, Dict, List


def run_ledger_quality_audit(conn: sqlite3.Connection) -> Dict[str, Any]:
    cams = [
        dict(r)
        for r in conn.execute(
            "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark "
            "FROM camera_ledger WHERE deleted_at IS NULL ORDER BY id ASC"
        ).fetchall()
    ]
    hotspots = [
        dict(r)
        for r in conn.execute(
            "SELECT camera_name, cabinet, max_temp_c, threshold_c "
            "FROM ir_hotspots ORDER BY id DESC"
        ).fetchall()
    ]

    issues: List[Dict[str, Any]] = []

    # 1. 非法 IP 检查
    ip_map: Dict[str, List[Dict[str, Any]]] = {}
    ch_map: Dict[tuple, List[Dict[str, Any]]] = {}
    cam_names = set()
    missing_remark_ids: List[int] = []

    for c in cams:
        ip = str(c.get("ip_address", "")).strip()
        cam_names.add(str(c.get("camera_name", "")))
        try:
            ipaddress.ip_address(ip)
            ip_map.setdefault(ip, []).append(c)
        except ValueError:
            issues.append({
                "code": "INVALID_IP",
                "severity": "high",
                "camera_id": c["id"],
                "cabinet": c["cabinet"],
                "detail": f"点位 {c['camera_name']} 的 IP '{ip}' 格式非法",
            })

        key = (str(c.get("cabinet", "")), str(c.get("channel_no", "")))
        ch_map.setdefault(key, []).append(c)

        if not str(c.get("remark", "") or "").strip():
            missing_remark_ids.append(int(c["id"]))

    # 2. 重复 IP 检查
    duplicate_ips = 0
    for ip, grp in ip_map.items():
        if len(grp) > 1:
            duplicate_ips += 1
            issues.append({
                "code": "DUPLICATE_IP",
                "severity": "medium",
                "ip_address": ip,
                "camera_ids": [g["id"] for g in grp],
                "detail": f"IP {ip} 被 {len(grp)} 台摄像头共用",
            })

    # 3. 汇集屏柜+通道号冲突检查
    channel_conflicts = 0
    for (cab, ch), grp in ch_map.items():
        if len(grp) > 1:
            channel_conflicts += 1
            issues.append({
                "code": "CHANNEL_CONFLICT",
                "severity": "high",
                "cabinet": cab,
                "channel_no": ch,
                "camera_ids": [g["id"] for g in grp],
                "detail": f"{cab} 通道 {ch} 存在 {len(grp)} 条重复映射",
            })

    # 4. 孤立红外测温源（未入账 camera_ledger）
    orphan_hotspots: List[str] = []
    seen_orphans = set()
    for hs in hotspots:
        cname = str(hs.get("camera_name", ""))
        if cname and cname not in cam_names and cname not in seen_orphans:
            seen_orphans.add(cname)
            orphan_hotspots.append(cname)
            issues.append({
                "code": "ORPHAN_THERMOMETRY_SOURCE",
                "severity": "low",
                "camera_name": cname,
                "cabinet": hs.get("cabinet", ""),
                "detail": f"测温源 '{cname}' 尚未录入摄像头台账",
            })

    penalty = min(100, len([i for i in issues if i["severity"] == "high"]) * 20 + len([i for i in issues if i["severity"] == "medium"]) * 10 + len([i for i in issues if i["severity"] == "low"]) * 3)
    quality_score = max(0, 100 - penalty)

    return {
        "audited_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_cameras": len(cams),
        "quality_score": quality_score,
        "issues_count": len(issues),
        "duplicate_ip_groups": duplicate_ips,
        "channel_conflicts": channel_conflicts,
        "orphan_hotspots": orphan_hotspots,
        "missing_remark_count": len(missing_remark_ids),
        "issues": issues,
    }
