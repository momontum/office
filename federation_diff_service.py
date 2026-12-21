"""P347: 联邦同步快照差异对比服务（相邻两次快照的节点变化与告警漂移）"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional


def diff_federation_snapshots(
    conn: sqlite3.Connection,
    *,
    base_snapshot_id: Optional[int] = None,
    target_snapshot_id: Optional[int] = None,
) -> Dict[str, Any]:
    if base_snapshot_id is None or target_snapshot_id is None:
        rows = conn.execute(
            "SELECT id, trigger, total_nodes, healthy_nodes, degraded_nodes, total_cameras, "
            "total_offline_cameras, total_ir_alerts, elapsed_ms, summary_json, synced_at "
            "FROM federation_snapshots ORDER BY id DESC LIMIT 2"
        ).fetchall()
        if len(rows) < 2:
            return {"comparable": False, "reason": "INSUFFICIENT_SNAPSHOTS", "node_diffs": []}
        target = dict(rows[0])
        base = dict(rows[1])
    else:
        r_b = conn.execute("SELECT * FROM federation_snapshots WHERE id = ?", (int(base_snapshot_id),)).fetchone()
        r_t = conn.execute("SELECT * FROM federation_snapshots WHERE id = ?", (int(target_snapshot_id),)).fetchone()
        if not r_b or not r_t:
            raise LookupError("FEDERATION_SNAPSHOT_NOT_FOUND")
        base = dict(r_b)
        target = dict(r_t)

    base_nodes = {
        str(n.get("node_name")): n
        for n in (json.loads(base.get("summary_json") or "{}").get("nodes") or [])
    }
    target_nodes = {
        str(n.get("node_name")): n
        for n in (json.loads(target.get("summary_json") or "{}").get("nodes") or [])
    }

    all_names = sorted(set(base_nodes.keys()) | set(target_nodes.keys()))
    node_diffs: List[Dict[str, Any]] = []
    for name in all_names:
        b_n = base_nodes.get(name)
        t_n = target_nodes.get(name)
        if b_n is None:
            node_diffs.append({"node_name": name, "change": "added", "reachable": bool(t_n.get("reachable"))})
        elif t_n is None:
            node_diffs.append({"node_name": name, "change": "removed", "reachable": False})
        else:
            reach_changed = bool(b_n.get("reachable")) != bool(t_n.get("reachable"))
            offline_delta = int(t_n.get("offline_cameras", 0)) - int(b_n.get("offline_cameras", 0))
            alert_delta = int(t_n.get("ir_alert_count", 0)) - int(b_n.get("ir_alert_count", 0))
            if reach_changed or offline_delta != 0 or alert_delta != 0:
                node_diffs.append({
                    "node_name": name,
                    "change": "changed",
                    "reach_changed": reach_changed,
                    "from_reachable": bool(b_n.get("reachable")),
                    "to_reachable": bool(t_n.get("reachable")),
                    "offline_delta": offline_delta,
                    "alert_delta": alert_delta,
                })

    return {
        "comparable": True,
        "base_snapshot_id": int(base["id"]),
        "target_snapshot_id": int(target["id"]),
        "totals_delta": {
            "healthy_nodes": int(target["healthy_nodes"]) - int(base["healthy_nodes"]),
            "degraded_nodes": int(target["degraded_nodes"]) - int(base["degraded_nodes"]),
            "offline_cameras": int(target["total_offline_cameras"]) - int(base["total_offline_cameras"]),
            "ir_alerts": int(target["total_ir_alerts"]) - int(base["total_ir_alerts"]),
        },
        "changed_nodes_count": len(node_diffs),
        "node_diffs": node_diffs,
    }
