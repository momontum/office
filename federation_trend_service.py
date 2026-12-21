"""P342: 联邦节点健康历史快照趋势分析服务"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List


def analyze_federation_sync_trends(conn: sqlite3.Connection, *, limit: int = 30) -> Dict[str, Any]:
    safe_limit = max(1, min(int(limit), 200))
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT id, trigger, total_nodes, healthy_nodes, degraded_nodes, total_cameras, "
            "total_offline_cameras, total_ir_alerts, elapsed_ms, synced_at "
            "FROM federation_snapshots ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    ]
    rows.reverse()

    if not rows:
        return {
            "analyzed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "snapshot_count": 0,
            "avg_health_ratio": 0.0,
            "degraded_snapshots_count": 0,
            "avg_elapsed_ms": 0.0,
            "stability": "no_data",
            "series": [],
        }

    ratios: List[float] = []
    degraded_cnt = 0
    latencies: List[float] = []
    series: List[Dict[str, Any]] = []

    for r in rows:
        tot = int(r.get("total_nodes", 0) or 0)
        hl = int(r.get("healthy_nodes", 0) or 0)
        deg = int(r.get("degraded_nodes", 0) or 0)
        ratio = round((hl / tot) * 100.0, 1) if tot > 0 else 100.0
        ratios.append(ratio)
        if deg > 0:
            degraded_cnt += 1
        ms = float(r.get("elapsed_ms", 0.0) or 0.0)
        latencies.append(ms)
        series.append({
            "id": r["id"],
            "synced_at": r["synced_at"],
            "health_ratio_pct": ratio,
            "degraded_nodes": deg,
            "elapsed_ms": ms,
        })

    avg_ratio = round(sum(ratios) / len(ratios), 1)
    avg_ms = round(sum(latencies) / len(latencies), 2)
    stability = "healthy" if degraded_cnt == 0 else ("degraded" if degraded_cnt < len(rows) else "critical")

    return {
        "analyzed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "snapshot_count": len(rows),
        "avg_health_ratio": avg_ratio,
        "degraded_snapshots_count": degraded_cnt,
        "avg_elapsed_ms": avg_ms,
        "stability": stability,
        "series": series,
    }
