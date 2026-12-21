"""P341: 台账质量孤立测温源补录草稿一键批量入库服务"""
from __future__ import annotations

import ipaddress
import sqlite3
import time
from typing import Any, Dict, List

from ledger_qa_remediation import build_quality_remediation_plan


def apply_orphan_remediation_drafts(
    conn: sqlite3.Connection,
    *,
    dry_run: bool = False,
    actor: str = "admin",
) -> Dict[str, Any]:
    """将质量审计生成的 ORPHAN_THERMOMETRY_SOURCE 补录草稿批量入库（跳过冲突与非法 IP）。"""
    plan = build_quality_remediation_plan(conn)
    candidates = [a for a in plan.get("actions", []) if a.get("code") == "ORPHAN_THERMOMETRY_SOURCE"]

    inserted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    cur = conn.cursor()
    if not dry_run:
        cur.execute("BEGIN IMMEDIATE;")
    try:
        for idx, act in enumerate(candidates, start=1):
            draft = act.get("draft_patch") or {}
            cab = str(draft.get("cabinet", "")).strip() or "待分配屏柜"
            cname = str(draft.get("camera_name", "")).strip()
            ip = str(draft.get("ip_address", "192.168.10.200")).strip()
            ch = str(draft.get("channel_no", "")).strip() or f"CH-AUTO-{idx:02d}"
            status = str(draft.get("status", "online")).strip() or "online"

            try:
                ipaddress.ip_address(ip)
            except ValueError:
                skipped.append({"camera_name": cname, "reason": "INVALID_IP"})
                continue

            dup_ch = cur.execute(
                "SELECT id FROM camera_ledger WHERE cabinet=? AND channel_no=? AND deleted_at IS NULL",
                (cab, ch),
            ).fetchone()
            if dup_ch:
                ch = f"{ch}-{int(time.time()) % 10000}"

            dup_name = cur.execute(
                "SELECT id FROM camera_ledger WHERE camera_name=? AND deleted_at IS NULL",
                (cname,),
            ).fetchone()
            if dup_name:
                skipped.append({"camera_name": cname, "reason": "ALREADY_IN_LEDGER"})
                continue

            dup_ip = cur.execute(
                "SELECT id FROM camera_ledger WHERE ip_address=? AND deleted_at IS NULL",
                (ip,),
            ).fetchone()
            if dup_ip:
                skipped.append({"camera_name": cname, "reason": "DUPLICATE_IP_SKIPPED"})
                continue

            if not dry_run:
                cur.execute(
                    "INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json) "
                    "VALUES (?,?,?,?,?,?,'{}')",
                    (cab, ch, cname, ip, status, f"自动补录自测温源({actor})"),
                )
            inserted.append({"cabinet": cab, "channel_no": ch, "camera_name": cname, "ip_address": ip})

        if not dry_run:
            conn.commit()
    except Exception:
        if not dry_run:
            conn.rollback()
        raise

    return {
        "dry_run": bool(dry_run),
        "candidates_count": len(candidates),
        "inserted_count": len(inserted),
        "skipped_count": len(skipped),
        "inserted": inserted,
        "skipped": skipped,
        "applied_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
