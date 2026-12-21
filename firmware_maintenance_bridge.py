"""P386: 摄像头固件升级计划一键转计划检修窗口与自动告警静默联动服务"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional

from firmware_remediation_service import generate_firmware_upgrade_plan
from maintenance_window import create_maintenance_window


def schedule_maintenance_for_firmware_plan(
    conn: sqlite3.Connection,
    *,
    cabinet_filter: Optional[str] = None,
    auto_silence: bool = True,
    dry_run: bool = False,
    actor: str = "operator",
) -> Dict[str, Any]:
    """按汇集屏柜固件升级批次批量创建计划检修窗口，已存在同屏柜活跃固件检修窗口时自动跳过避免重复。"""
    plan = generate_firmware_upgrade_plan(conn)
    batches = list(plan.get("batches", []))
    if cabinet_filter:
        flt = str(cabinet_filter).strip()
        batches = [b for b in batches if flt in str(b.get("cabinet", ""))]

    existing_active = {
        (str(r["cabinet"]), str(r["title"]))
        for r in conn.execute(
            "SELECT cabinet, title FROM maintenance_windows WHERE status = 'active'"
        ).fetchall()
    }

    created_windows: List[Dict[str, Any]] = []
    skipped_batches: List[Dict[str, Any]] = []

    for b in batches:
        cab = str(b["cabinet"])
        target_ver = str(b["target_version"])
        dur = max(15, min(int(b.get("recommended_window_minutes", 30)), 1440))
        title = f"[{b['priority']}] 固件基线升级 ({target_ver})"
        note = f"涉及 {b['camera_count']} 台摄像头，目标基线 {target_ver}"

        if (cab, title) in existing_active:
            skipped_batches.append({"cabinet": cab, "title": title, "reason": "ACTIVE_WINDOW_EXISTS"})
            continue

        if dry_run:
            created_windows.append({
                "title": title,
                "cabinet": cab,
                "duration_minutes": dur,
                "auto_silence": bool(auto_silence),
                "note": note,
                "preview": True,
            })
        else:
            win = create_maintenance_window(
                conn,
                {
                    "title": title,
                    "cabinet": cab,
                    "duration_minutes": dur,
                    "auto_silence": bool(auto_silence),
                    "note": note,
                },
                actor=actor,
            )
            existing_active.add((cab, title))
            created_windows.append(win)

    return {
        "dry_run": bool(dry_run),
        "scheduled_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "batches_considered": len(batches),
        "created_count": len(created_windows),
        "skipped_count": len(skipped_batches),
        "windows": created_windows,
        "skipped": skipped_batches,
    }
