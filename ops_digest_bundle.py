"""P318: 全量运维合集报告生成器（Markdown 汇总巡检、屏柜、交接班、健康体检与温升趋势）"""
from __future__ import annotations

import time
from typing import Any, Dict

from ir_trend_analyzer import analyze_ir_temperature_trends
from reporting_export_service import build_cabinet_summary_report, render_cabinet_summary_markdown
from support_bundle import evaluate_site_health_check


def generate_ops_digest_markdown(server: Any) -> Dict[str, Any]:
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    health = evaluate_site_health_check(server)
    cab_report = build_cabinet_summary_report(
        cameras=server.repo.query_cameras(),
        hotspots=server.repo.query_top_hotspots(limit=200),
        tickets=server.repo.list_alert_tickets(limit=200),
    )
    trends = analyze_ir_temperature_trends(server.repo._conn)
    latest_patrol = server.repo.get_patrol_run(None)
    handovers = server.repo.list_shift_handovers(limit=5)
    diag = server.repo.diagnose_ir_capture(active_probe=False)

    sections = [
        "# momontum/office 全量运维合集报告 (v3.9.0)",
        "",
        f"- 生成时间（UTC）：`{now_iso}`",
        f"- 全站健康体检：**{health['score']} / 100（等级 {health['grade']}）** | 抓图诊断状态：`{diag['status']}`（异常项 {diag['findings_count']}）",
        "",
        "## 一、汇集屏柜联合统计",
        "",
        render_cabinet_summary_markdown(cab_report).strip(),
        "",
        "## 二、红外温升趋势异常摘要",
        "",
        f"- 已分析相机：**{trends['total_cameras_analyzed']}** 台 | 风险异常：**{trends['anomaly_count']}** 台",
    ]
    for a in trends.get("anomalies", [])[:10]:
        sections.append(
            f"- **[{a['risk_level'].upper()}] {a['cabinet']} / {a['camera_name']}**：最新 {a['latest_temp_c']}°C（阈值 {a['threshold_c']}°C，累计变化 {a['total_delta_c']:+.1f}°C）"
        )

    sections.extend(["", "## 三、最近交接班记录", ""])
    if handovers:
        for h in handovers:
            sections.append(
                f"- **#{h['id']} {h['shift_name']}**（{h['outgoing_actor']} → {h['incoming_actor']}，状态 `{h['status']}`，继承工单 {h['carried_tickets_count']} / 检修 {h['carried_windows_count']}）"
            )
    else:
        sections.append("- 暂无交接班记录。")

    sections.extend(["", "## 四、最新定时巡检日报附录", ""])
    if latest_patrol and latest_patrol.get("report_md"):
        sections.append(str(latest_patrol["report_md"]).strip())
    else:
        sections.append("- 尚未执行定时巡检。")

    md = "\n".join(sections) + "\n"
    return {
        "generated_at": now_iso,
        "health_score": health["score"],
        "health_grade": health["grade"],
        "cabinet_count": cab_report["cabinet_count"],
        "trend_anomalies": trends["anomaly_count"],
        "handover_count": len(handovers),
        "markdown": md,
    }
