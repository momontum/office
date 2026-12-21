"""P331: 多节点联邦健康权重评分与自动故障转移路由服务"""
from __future__ import annotations

import time
from typing import Any, Dict, List


def score_federation_nodes(summary: Dict[str, Any]) -> Dict[str, Any]:
    """基于在线状态、延迟、离线相机占比与越限告警数计算各节点 0-100 健康权重分并排序主备候选。"""
    nodes: List[Dict[str, Any]] = list(summary.get("nodes", []))
    scored: List[Dict[str, Any]] = []

    for n in nodes:
        reachable = bool(n.get("reachable"))
        ready = bool(n.get("ready"))
        latency_ms = float(n.get("latency_ms", 9999.0) or 9999.0)
        cam_total = int(n.get("camera_records", 0) or 0)
        cam_offline = int(n.get("offline_cameras", 0) or 0)
        alerts = int(n.get("ir_alert_count", 0) or 0)

        if not reachable:
            score = 0.0
            role = "offline"
        else:
            score = 100.0
            if not ready:
                score -= 25.0
            # 延迟惩罚（每 50ms 扣 2 分，最多扣 20 分）
            score -= min(20.0, max(0.0, (latency_ms - 10.0) / 50.0 * 2.0))
            # 离线占比惩罚
            if cam_total > 0:
                score -= min(25.0, (cam_offline / cam_total) * 25.0)
            # 越限告警惩罚
            score -= min(25.0, alerts * 5.0)
            score = round(max(1.0, min(100.0, score)), 2)
            role = "standby"

        scored.append({
            "id": n.get("id"),
            "node_name": n.get("node_name"),
            "base_url": n.get("base_url"),
            "region": n.get("region", "default"),
            "reachable": reachable,
            "ready": ready,
            "latency_ms": latency_ms,
            "health_weight": score,
            "failover_role": role,
            "error": n.get("error"),
        })

    scored.sort(key=lambda x: (-x["health_weight"], x["latency_ms"], str(x["node_name"])))
    primary = None
    for item in scored:
        if item["reachable"] and item["ready"]:
            item["failover_role"] = "primary"
            primary = item
            break

    failover_triggered = False
    if nodes and primary is not None:
        first_node_id = nodes[0].get("id")
        failover_triggered = (primary.get("id") != first_node_id)

    return {
        "evaluated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "primary_node": primary,
        "failover_triggered": failover_triggered,
        "healthy_candidates": sum(1 for s in scored if s["reachable"] and s["ready"]),
        "nodes": scored,
    }
