"""P352: 联邦同步快照差异对比 Markdown 简报生成器"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, Optional

from federation_diff_service import diff_federation_snapshots


def build_federation_diff_markdown(
    conn: sqlite3.Connection,
    *,
    base_snapshot_id: Optional[int] = None,
    target_snapshot_id: Optional[int] = None,
) -> Dict[str, Any]:
    diff = diff_federation_snapshots(conn, base_snapshot_id=base_snapshot_id, target_snapshot_id=target_snapshot_id)
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if not diff.get("comparable"):
        md = f"# 联邦同步快照差异对比简报\n\n- 生成时间（UTC）：`{now_iso}`\n- 状态：快照不足，无法对比（`{diff.get('reason')}`）。\n"
        return {"comparable": False, "generated_at": now_iso, "markdown": md, **diff}

    td = diff["totals_delta"]
    lines = [
        "# 联邦同步快照差异对比简报",
        "",
        f"- 生成时间（UTC）：`{now_iso}`",
        f"- 对比区间：快照 **#{diff['base_snapshot_id']}** → 快照 **#{diff['target_snapshot_id']}**",
        f"- 汇总变化：健康节点 `{td['healthy_nodes']:+d}` | 降级节点 `{td['degraded_nodes']:+d}` | 离线相机 `{td['offline_cameras']:+d}` | 红外告警 `{td['ir_alerts']:+d}`",
        f"- 变更节点数：**{diff['changed_nodes_count']}**",
        "",
        "| 节点名称 | 变更类型 | 可达性变化 | 离线增量 | 告警增量 |",
        "| :--- | :---: | :---: | ---: | ---: |",
    ]
    for nd in diff.get("node_diffs", []):
        reach_str = f"{nd.get('from_reachable')}→{nd.get('to_reachable')}" if nd.get("reach_changed") else str(nd.get("reachable", "-"))
        lines.append(
            f"| {nd['node_name']} | `{nd['change']}` | {reach_str} | {nd.get('offline_delta', 0):+d} | {nd.get('alert_delta', 0):+d} |"
        )
    if not diff.get("node_diffs"):
        lines.append("| - | 无变化 | - | 0 | 0 |")
    md = "\n".join(lines) + "\n"
    return {"comparable": True, "generated_at": now_iso, "markdown": md, **diff}
