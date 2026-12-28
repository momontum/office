"""P372: 摄像头台账与告警工单关联图谱及全生命周期时间线服务"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional


TIMELINE_EVENT_TYPES = ("ir_sample", "alert_ticket", "sla_escalation", "ledger_revision", "maintenance_window")


def build_camera_lifecycle_timeline(
    conn: sqlite3.Connection,
    camera_id: int,
    *,
    limit: int = 50,
    event_type: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """按 camera_id 聚合点位档案、红外测温样本、告警工单、SLA升级记录与台账修订快照。"""
    if event_type is not None and event_type not in TIMELINE_EVENT_TYPES:
        raise ValueError("INVALID_TIMELINE_EVENT_TYPE")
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
            "FROM ir_hotspots WHERE camera_name = ? AND cabinet = ? ORDER BY id DESC LIMIT ?",
            (cname, cab, safe_limit),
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

    # 2. 关联 Alertmanager 告警工单（同屏柜内相机或屏柜级工单）
    ticket_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, alertname, severity, cabinet, camera_name, status, summary, created_at, updated_at "
            "FROM alert_tickets WHERE cabinet = ? AND (camera_name = ? OR camera_name = '') "
            "ORDER BY id DESC LIMIT ?",
            (cab, cname, safe_limit),
        ).fetchall()
    ]
    for t in ticket_rows:
        tid = int(t["id"])
        events.append({
            "event_type": "alert_ticket",
            "ts": str(t.get("created_at") or ""),
            "severity": str(t.get("severity") or "warning"),
            "summary": f"工单 #{tid} [{t['status']}] {t['alertname']}: {t.get('summary', '')}",
            "ref_id": tid,
            "detail": t,
        })

    # 3. 独立查询所有同作用域工单的 SLA 升级，避免旧工单的新升级被截断。
    esc_rows = [dict(r) for r in conn.execute(
        "SELECT e.id,e.ticket_id,e.alertname,e.severity,e.age_minutes,e.timeout_minutes,e.target_channel,e.escalated_at,t.cabinet,t.camera_name "
        "FROM alert_escalation_logs e JOIN alert_tickets t ON t.id=e.ticket_id "
        "WHERE t.cabinet=? AND (t.camera_name=? OR t.camera_name='') ORDER BY e.id DESC LIMIT ?",
        (cab, cname, safe_limit),
    ).fetchall()]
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
            "FROM maintenance_windows WHERE cabinet = ? "
            "ORDER BY id DESC LIMIT ?",
            (cab, safe_limit),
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
    trimmed = [event for event in events if event_type is None or event["event_type"] == event_type][:safe_limit]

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
