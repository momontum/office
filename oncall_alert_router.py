"""P381: 值班排班动态外发告警路由引擎（按生效班次筛选外发通道并附带 @值班人 提醒）"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional

from oncall_roster_service import list_oncall_shifts


def resolve_oncall_alert_route(
    conn: sqlite3.Connection,
    notifier: Any,
    *,
    at_hour: Optional[int] = None,
    severity: str = "warning",
) -> Dict[str, Any]:
    """根据当前或指定小时的生效排班解析应接收告警的外发通道列表，无匹配时自动降级到全部启用通道。"""
    roster = list_oncall_shifts(conn, at_hour=at_hour)
    active_shift = roster.get("active_shift")
    active_channel_names = [str(n).strip() for n in roster.get("active_channels", []) if str(n).strip()]

    all_channels = notifier.list_channels()
    enabled_channels = [c for c in all_channels if c.get("enabled")]

    matched = [c for c in enabled_channels if str(c.get("name", "")).strip() in active_channel_names]
    fallback_used = False
    if not matched and enabled_channels:
        matched = list(enabled_channels)
        fallback_used = True

    oncall_actor = str(active_shift["oncall_actor"]) if active_shift else "unassigned"
    shift_name = str(active_shift["shift_name"]) if active_shift else "未排班"
    mention_prefix = f"[@{oncall_actor} | {shift_name}] " if active_shift else "[未匹配值班班次] "

    return {
        "evaluated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "evaluated_hour": roster["evaluated_hour"],
        "severity": str(severity or "warning").lower(),
        "active_shift": active_shift,
        "oncall_actor": oncall_actor,
        "mention_prefix": mention_prefix,
        "active_channel_names": active_channel_names,
        "matched_channels": [
            {"id": int(c["id"]), "name": c["name"], "channel_type": c["channel_type"], "min_severity": c["min_severity"]}
            for c in matched
        ],
        "matched_count": len(matched),
        "fallback_used": fallback_used,
    }


def dispatch_oncall_routed_alert(
    conn: sqlite3.Connection,
    notifier: Any,
    event: Dict[str, Any],
    *,
    at_hour: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """将告警事件附加 @值班人 前缀并路由至当前生效班次绑定的外发通道。"""
    sev = str(event.get("severity", "warning")).lower()
    route = resolve_oncall_alert_route(conn, notifier, at_hour=at_hour, severity=sev)

    orig_msg = str(event.get("message", "")).strip() or "运维告警通知"
    enriched_event = dict(event)
    enriched_event["severity"] = sev
    enriched_event["message"] = f"{route['mention_prefix']}{orig_msg}"
    enriched_event["oncall_actor"] = route["oncall_actor"]

    if dry_run or not route["matched_channels"]:
        return {
            "dry_run": bool(dry_run),
            "route": route,
            "enriched_message": enriched_event["message"],
            "dispatched_channels": 0,
            "sent": 0,
            "queued_retry": 0,
            "throttled": 0,
            "details": [],
        }

    total_sent = 0
    total_queued = 0
    total_throttled = 0
    all_details: List[Dict[str, Any]] = []

    for ch in route["matched_channels"]:
        res = notifier.dispatch_event(enriched_event, channel_id=int(ch["id"]))
        total_sent += int(res.get("sent", 0))
        total_queued += int(res.get("queued_retry", 0))
        total_throttled += int(res.get("throttled", 0))
        all_details.extend(res.get("details", []))

    return {
        "dry_run": False,
        "route": route,
        "enriched_message": enriched_event["message"],
        "dispatched_channels": len(route["matched_channels"]),
        "sent": total_sent,
        "queued_retry": total_queued,
        "throttled": total_throttled,
        "details": all_details,
    }
