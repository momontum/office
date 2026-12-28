"""P407: 全站运维周报/月报聚合报表生成与自动归档引擎"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

from support_bundle import evaluate_site_health_check


ALLOWED_PERIODS = ("weekly", "monthly")


def build_periodic_ops_summary(server: Any, *, period: str = "weekly") -> Dict[str, Any]:
    p = str(period or "weekly").strip().lower()
    if p not in ALLOWED_PERIODS:
        raise ValueError(f"INVALID_REPORT_PERIOD:{p}")

    now = datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    period_label = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}" if p == "weekly" else now.strftime("%Y-%m")

    health = evaluate_site_health_check(server)
    activity, cab_sla = server.repo.support_activity(now)
    comp = server.repo.get_compliance_summary()
    fw = server.repo.get_firmware_audit_report()
    tags_arc = server.repo.get_tags_and_archives_summary()
    tickets_firing = server.repo.list_alert_tickets(status="firing", limit=200)
    tickets_resolved = server.repo.list_alert_tickets(status="resolved", limit=200)
    esc_logs = server.repo.list_escalation_logs(limit=200)

    scheds = {
        "patrol": server.patrol_scheduler.status_dict()["running"],
        "backup": server.backup_scheduler.status_dict()["running"],
        "federation_sync": server.federation_sync.status_dict()["running"],
        "alert_escalation": server.escalation_scheduler.status_dict()["running"],
        "report_archive": server.archive_scheduler.status_dict()["running"],
    }

    return {
        "period": p,
        "period_label": period_label,
        "generated_at": now_iso,
        "activity": activity[p],
        "health": {
            "score": health["score"],
            "grade": health["grade"],
            "status": health["status"],
        },
        "sla_and_mttr": {
            "cabinet_count": cab_sla["cabinet_count"],
            "overall_availability_pct": cab_sla["overall_availability_pct"],
            "overall_mttr_minutes": cab_sla["overall_mttr_minutes"],
        },
        "compliance": {
            "ledger_quality_score": comp["quality"]["quality_score"],
            "quality_issues": comp["quality"]["issues_count"],
            "field_rule_violations": comp["field_rules"]["violations_count"],
            "firmware_compliance_rate_pct": fw["compliance_rate_pct"],
            "firmware_outdated_count": fw["outdated_count"],
            "firmware_drift_count": fw["config_drift_count"],
        },
        "alerting": {
            "firing_tickets": len(tickets_firing),
            "resolved_tickets": len(tickets_resolved),
            "sla_escalations_total": len(esc_logs),
        },
        "assets": {
            "camera_tags_count": tags_arc["total_tags"],
            "recent_archives_count": tags_arc["recent_archives_count"],
        },
        "schedulers_running_count": sum(1 for v in scheds.values() if v),
        "schedulers": scheds,
    }


def build_periodic_ops_report(server: Any, *, period: str = "weekly") -> Dict[str, Any]:
    summary = build_periodic_ops_summary(server, period=period)
    cab_sla = server.repo.get_cabinet_sla_report()
    period_cn = "运维周报" if summary["period"] == "weekly" else "运维月报"

    lines = [
        f"# momontum/office 全站{period_cn}（{summary['period_label']}）",
        "",
        f"- 生成时间（UTC）：`{summary['generated_at']}`",
        f"- 周期窗口（UTC）：{summary['activity']['start']} ～ {summary['activity']['end']}",
        f"- 周期内巡检结束：**{summary['activity']['patrol_runs']}** / 新建工单：**{summary['activity']['tickets_created']}** / 完成工单：**{summary['activity']['tickets_resolved']}**",
        "- 以下为当前全站状态快照；最近工单及升级记录不代表周期累计。",
        f"- 全站体检评分：**{summary['health']['score']} 分 ({summary['health']['grade']})**",
        f"- 综合可用率：**{summary['sla_and_mttr']['overall_availability_pct']}%** | 平均工单 MTTR：**{summary['sla_and_mttr']['overall_mttr_minutes']} 分钟**",
        f"- 台账质量分：**{summary['compliance']['ledger_quality_score']}** | 扩展字段违规：**{summary['compliance']['field_rule_violations']}** | 固件合规率：**{summary['compliance']['firmware_compliance_rate_pct']}%**",
        f"- 告警工单：活跃 **{summary['alerting']['firing_tickets']}** / 已闭环 **{summary['alerting']['resolved_tickets']}** / SLA 升级累计 **{summary['alerting']['sla_escalations_total']}**",
        f"- 运行中后台调度器：**{summary['schedulers_running_count']} / 5**",
        "",
        "## 汇集屏柜 SLA & MTTR 明细",
        "",
        "| 汇集屏柜 | 在线/总数 | 可用率 | MTTR(分) | SLA 等级 |",
        "| :--- | :---: | ---: | ---: | :---: |",
    ]
    for item in cab_sla.get("items", []):
        lines.append(
            f"| {item['cabinet']} | {item['online_cameras']}/{item['total_cameras']} | {item['availability_pct']}% | {item['mttr_minutes']} | **{item['sla_grade']}** |"
        )
    md = "\n".join(lines) + "\n"
    return {
        **summary,
        "cabinet_items": cab_sla.get("items", []),
        "markdown": md,
    }


def archive_periodic_ops_report(
    server: Any,
    *,
    period: str = "weekly",
    actor: str = "operator",
) -> Dict[str, Any]:
    rep = build_periodic_ops_report(server, period=period)
    period_cn = "运维周报" if rep["period"] == "weekly" else "运维月报"
    rec = server.repo.create_report_archive(
        report_type="custom",
        title=f"全站{period_cn} ({rep['period_label']})",
        content_md=rep["markdown"],
        period_label=rep["period_label"],
        actor=actor,
    )
    return {
        "period": rep["period"],
        "period_label": rep["period_label"],
        "archive": rec,
    }
