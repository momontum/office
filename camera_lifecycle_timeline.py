"""P372: 摄像头台账与告警工单关联图谱及全生命周期时间线服务"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional


def build_camera_lifecycle_timeline(
    conn: sqlite3.Connection,
    camera_id: int,
    *,
    limit: int = 50,
) -> Optional[Dict[str, Any]]:
    """按 camera_id 聚合点位档案、红外测温样本、告警工单、SLA升级记录与台账修订快照。"""
    cam_row = conn.execute(
        "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json, deleted_at "
        "FROM camera_ledger WHERE id = ?",
        (int(camera_id),),
    ).fetchone()
    if not cam_row:
        return None

    cam = dict(cam_row)
    try:
        cam["custom_attrs"] = json.loads(cam.pop("custom_attrs_json", "{}") or "{}")
    except Exception:
        cam["custom_attrs"] = {}

    cname = str(cam["camera_name"])
    cab = str(cam["cabinet"])
    safe_limit = max(1, min(int(limit), 200))

    events: List[Dict[str, Any]] = []

    # 1. 红外测温采样记录
    ir_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, camera_name, cabinet, max_temp_c, threshold_c, sampled_at "
            "FROM ir_hotspots WHERE camera_name = ? ORDER BY id DESC LIMIT ?",
            (cname, safe_limit),
        ).fetchall()
    ]
    for r in ir_rows:
        is_alert = float(r["max_temp_c"]) >= float(r["threshold_c"])
        events.append({
            "event_type": "ir_sample",
            "ts": str(r.get("sampled_at") or ""),
            "severity": "critical" if is_alert else "info",
            "summary": f"红外采样 {float(r['max_temp_c']):.1f}°C (阈值 {float(r['threshold_c']):.1f}°C)",
            "ref_id": int(r["id"]),
            "detail": r,
        })

    # 2. 关联 Alertmanager 告警工单（按相机名或同屏柜匹配）
    ticket_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, alertname, severity, cabinet, camera_name, status, summary, created_at, updated_at "
            "FROM alert_tickets WHERE camera_name = ? OR (camera_name = '' AND cabinet = ?) "
            "ORDER BY id DESC LIMIT ?",
            (cname, cab, safe_limit),
        ).fetchall()
    ]
    ticket_ids: List[int] = []
    for t in ticket_rows:
        tid = int(t["id"])
        ticket_ids.append(tid)
        events.append({
            "event_type": "alert_ticket",
            "ts": str(t.get("created_at") or ""),
            "severity": str(t.get("severity") or "warning"),
            "summary": f"工单 #{tid} [{t['status']}] {t['alertname']}: {t.get('summary', '')}",
            "ref_id": tid,
            "detail": t,
        })

    # 3. 关联工单的 SLA 升级记录
    esc_rows: List[Dict[str, Any]] = []
    if ticket_ids:
        ph = ",".join("?" for _ in ticket_ids)
        esc_rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT id, ticket_id, alertname, severity, age_minutes, timeout_minutes, target_channel, escalated_at "
                f"FROM alert_escalation_logs WHERE ticket_id IN ({ph}) ORDER BY id DESC LIMIT ?",
                (*ticket_ids, safe_limit),
            ).fetchall()
        ]
        for e in esc_rows:
            events.append({
                "event_type": "sla_escalation",
                "ts": str(e.get("escalated_at") or ""),
                "severity": "critical",
                "summary": f"工单 #{e['ticket_id']} 超时 {e['age_minutes']}m 升级至 {e['target_channel']}",
                "ref_id": int(e["id"]),
                "detail": e,
            })

    # 4. 台账变更修订历史
    rev_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, camera_id, op, actor, created_at FROM ledger_revisions "
            "WHERE camera_id = ? ORDER BY id DESC LIMIT ?",
            (int(camera_id), safe_limit),
        ).fetchall()
    ]
    for rv in rev_rows:
        events.append({
            "event_type": "ledger_revision",
            "ts": str(rv.get("created_at") or ""),
            "severity": "info",
            "summary": f"台账修订 #{rv['id']} ({rv['op']}) by {rv['actor']}",
            "ref_id": int(rv["id"]),
            "detail": rv,
        })

    # 5. 所属屏柜计划检修窗口
    mnt_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, title, cabinet, status, duration_minutes, created_at "
            "FROM maintenance_windows WHERE cabinet = ? OR ? LIKE '%' || cabinet || '%' "
            "ORDER BY id DESC LIMIT ?",
            (cab, cab, safe_limit),
        ).fetchall()
    ]
    for mw in mnt_rows:
        events.append({
            "event_type": "maintenance_window",
            "ts": str(mw.get("created_at") or ""),
            "severity": "info",
            "summary": f"计划检修 #{mw['id']} [{mw['status']}] {mw['title']} ({mw['duration_minutes']}m)",
            "ref_id": int(mw["id"]),
            "detail": mw,
        })

    events.sort(key=lambda x: (x["ts"], x["ref_id"]), reverse=True)
    trimmed = events[:safe_limit]

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "camera": cam,
        "counts": {
            "ir_samples": len(ir_rows),
            "alert_tickets": len(ticket_rows),
            "sla_escalations": len(esc_rows),
            "ledger_revisions": len(rev_rows),
            "maintenance_windows": len(mnt_rows),
            "timeline_events": len(trimmed),
        },
        "timeline": trimmed,
    }
