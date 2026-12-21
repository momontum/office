"""P382: 摄像头固件与配置基线偏差一键生成告警工单与分组升级整改计划"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List

from alert_ticket_service import ingest_alertmanager_webhook
from firmware_audit_service import get_firmware_audit_report


def generate_firmware_upgrade_plan(conn: sqlite3.Connection) -> Dict[str, Any]:
    """按汇集屏柜与目标基线固件版本聚合需整改摄像头，输出分级升级计划与 Markdown 草稿。"""
    rep = get_firmware_audit_report(conn)
    non_compliant = [
        r for r in rep.get("items", [])
        if r.get("status") in ("outdated", "config_drift", "outdated_and_drift")
    ]

    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for item in non_compliant:
        key = (str(item.get("cabinet") or "未分配屏柜"), str(item.get("target_version") or "基线核对"))
        groups.setdefault(key, []).append(item)

    batches: List[Dict[str, Any]] = []
    for (cab, target_ver), cams in sorted(groups.items()):
        has_both = any(c["status"] == "outdated_and_drift" for c in cams)
        priority = "P1" if has_both else "P2"
        batches.append({
            "priority": priority,
            "cabinet": cab,
            "target_version": target_ver,
            "camera_count": len(cams),
            "cameras": [
                {
                    "camera_id": int(c["camera_id"]),
                    "channel_no": c["channel_no"],
                    "camera_name": c["camera_name"],
                    "ip_address": c["ip_address"],
                    "current_version": c.get("firmware_version") or "-",
                    "status": c["status"],
                }
                for c in cams
            ],
            "recommended_window_minutes": max(30, len(cams) * 15),
        })

    batches.sort(key=lambda b: (0 if b["priority"] == "P1" else 1, b["cabinet"]))
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    md_lines = [
        "# 摄像头固件与配置基线升级整改计划草稿",
        "",
        f"- 生成时间（UTC）：`{now_iso}`",
        f"- 当前全站固件合规率：**{rep['compliance_rate_pct']}%**（待整改 **{len(non_compliant)}** 台，分 **{len(batches)}** 批次）",
        "",
    ]
    if not batches:
        md_lines.append("- 所有已巡检摄像头均符合固件与配置基线要求，无需安排升级批次。")
    else:
        md_lines.extend([
            "| 优先级 | 汇集屏柜 | 目标基线固件 | 涉及台数 | 建议检修窗口(分) |",
            "| :---: | :--- | :--- | ---: | ---: |",
        ])
        for b in batches:
            md_lines.append(
                f"| {b['priority']} | {b['cabinet']} | `{b['target_version']}` | {b['camera_count']} | {b['recommended_window_minutes']} |"
            )

    return {
        "generated_at": now_iso,
        "compliance_rate_pct": rep["compliance_rate_pct"],
        "non_compliant_count": len(non_compliant),
        "batches_count": len(batches),
        "batches": batches,
        "markdown": "\n".join(md_lines) + "\n",
    }


def create_tickets_for_firmware_drift(
    conn: sqlite3.Connection,
    *,
    dry_run: bool = False,
    actor: str = "operator",
) -> Dict[str, Any]:
    """将固件过期或配置漂移点位批量转为幂等告警工单（复用 Alertmanager 静默与指纹去重）。"""
    rep = get_firmware_audit_report(conn)
    non_compliant = [
        r for r in rep.get("items", [])
        if r.get("status") in ("outdated", "config_drift", "outdated_and_drift")
    ]

    alerts: List[Dict[str, Any]] = []
    for r in non_compliant:
        st = str(r["status"])
        sev = "critical" if st == "outdated_and_drift" else "warning"
        alertname = "CameraFirmwareAndConfigDrift" if st == "outdated_and_drift" else (
            "CameraFirmwareOutdated" if st == "outdated" else "CameraConfigBaselineDrift"
        )
        alerts.append({
            "fingerprint": f"fw-drift-cam-{r['camera_id']}-{st}",
            "status": "firing",
            "labels": {
                "alertname": alertname,
                "severity": sev,
                "cabinet": str(r.get("cabinet") or ""),
                "camera_name": str(r.get("camera_name") or ""),
                "source": f"firmware_audit:{actor}",
            },
            "annotations": {
                "summary": f"{r['camera_name']} 固件/配置偏差 ({st}): 当前={r.get('firmware_version') or '-'}, 目标={r.get('target_version') or '-'}",
            },
        })

    if dry_run or not alerts:
        return {
            "dry_run": bool(dry_run),
            "candidates_count": len(alerts),
            "created_or_updated": 0,
            "silenced": 0,
            "preview_alerts": alerts,
        }

    res = ingest_alertmanager_webhook(conn, {"status": "firing", "alerts": alerts})
    return {
        "dry_run": False,
        "candidates_count": len(alerts),
        "created": int(res.get("created", 0)),
        "updated": int(res.get("updated", 0)),
        "created_or_updated": int(res.get("created", 0)) + int(res.get("updated", 0)),
        "silenced": int(res.get("silenced", 0)),
        "tickets": res.get("tickets", []),
    }
