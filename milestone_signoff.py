"""P357: 150 端点整阶段里程碑摘要与全景合规快照服务"""
from __future__ import annotations

import time
from typing import Any, Dict

from app_version import APP_VERSION
from federation_failover_service import score_federation_nodes
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from support_bundle import evaluate_site_health_check


def build_milestone_release_summary(server: Any) -> Dict[str, Any]:
    cat = validate_catalog()
    mig = getattr(server.repo, "migration_report", {})
    return {
        "version": APP_VERSION,
        "milestone": f"P1-P417 (v{APP_VERSION} · Windows Workbench)",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "endpoints_total": cat["total"],
        "endpoints_valid": cat["valid"],
        "read_only_endpoints": cat["read_only_count"],
        "mutation_endpoints": cat["mutation_count"],
        "schema_version": mig.get("current_version", 20),
        "mcp_tools": len(server.mcp.list_tools_metadata()),
        "mcp_resources": len(server.mcp.rp.list_resources()),
        "mcp_prompts": len(server.mcp.rp.list_prompts()),
        "desktop_tabs": 10,
        "harmonyos_pages": 6,
    }


def build_full_governance_snapshot(server: Any) -> Dict[str, Any]:
    """汇总 8 维度体检、台账合规、联邦主备权重与里程碑元数据（只读、单次拉取无嵌套锁）。"""
    health = evaluate_site_health_check(server)
    comp = server.repo.get_compliance_summary()
    fed_sum = server.repo.get_federation_summary(timeout_sec=1.0)
    failover = score_federation_nodes(fed_sum)
    milestone = build_milestone_release_summary(server)
    return {
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "milestone": milestone,
        "health": {"score": health["score"], "grade": health["grade"], "status": health["status"]},
        "compliance": {
            "quality_score": comp["quality"]["quality_score"],
            "quality_issues": comp["quality"]["issues_count"],
            "field_rules_compliant": comp["field_rules"]["compliant"],
            "field_rule_violations": comp["field_rules"]["violations_count"],
        },
        "federation": {
            "primary_node": failover.get("primary_node"),
            "healthy_candidates": failover.get("healthy_candidates", 0),
            "failover_triggered": failover.get("failover_triggered", False),
        },
    }

def build_p400_grand_signoff(server: Any) -> Dict[str, Any]:
    """SYS-12: 汇总 P1-P400 全周期终验核心指标（184 端点、36 MCP 工具、23 步迁移、5 大后台调度器）。"""
    base = build_milestone_release_summary(server)
    health = evaluate_site_health_check(server)
    comp = server.repo.get_compliance_summary()
    fw = server.repo.get_firmware_audit_report()
    tags_arc = server.repo.get_tags_and_archives_summary()
    return {
        "signoff_code": "P1-P400-V5.5.0-GRAND-SIGNOFF",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "version": "5.5.0",
        "phases_completed": 400,
        "endpoints_total": base["endpoints_total"],
        "endpoints_valid": base["endpoints_valid"],
        "mcp_tools": base["mcp_tools"],
        "mcp_resources": base["mcp_resources"],
        "mcp_prompts": base["mcp_prompts"],
        "schema_version": base["schema_version"],
        "desktop_tabs": base["desktop_tabs"],
        "harmonyos_pages": base["harmonyos_pages"],
        "schedulers": {
            "patrol_running": server.patrol_scheduler.status_dict()["running"],
            "backup_running": server.backup_scheduler.status_dict()["running"],
            "federation_sync_running": server.federation_sync.status_dict()["running"],
            "escalation_running": server.escalation_scheduler.status_dict()["running"],
            "report_archive_running": server.archive_scheduler.status_dict()["running"],
        },
        "live_metrics": {
            "health_score": health["score"],
            "health_grade": health["grade"],
            "ledger_quality_score": comp["quality"]["quality_score"],
            "firmware_compliance_rate_pct": fw["compliance_rate_pct"],
            "camera_tags_count": tags_arc["total_tags"],
            "recent_archives_count": tags_arc["recent_archives_count"],
        },
    }

def build_endpoint_stats() -> Dict[str, Any]:
    by_category: Dict[str, int] = {}
    by_auth: Dict[str, int] = {}
    by_method: Dict[str, int] = {}
    read_only = 0
    mutation = 0
    for ep in GOVERNANCE_ENDPOINTS:
        by_category[ep.domain] = by_category.get(ep.domain, 0) + 1
        by_auth[ep.auth] = by_auth.get(ep.auth, 0) + 1
        by_method[ep.method] = by_method.get(ep.method, 0) + 1
        if ep.read_only:
            read_only += 1
        else:
            mutation += 1
    return {
        "total": len(GOVERNANCE_ENDPOINTS),
        "read_only": read_only,
        "mutation": mutation,
        "by_category": dict(sorted(by_category.items())),
        "by_auth": dict(sorted(by_auth.items())),
        "by_method": dict(sorted(by_method.items())),
    }


def build_200_endpoints_signoff(server: Any) -> Dict[str, Any]:
    """SYS-14: 导出 200 端点整百大里程碑全景签收报告。"""
    p400 = build_p400_grand_signoff(server)
    stats = build_endpoint_stats()
    return {
        "signoff_code": "V5.7.0-200-ENDPOINTS-MILESTONE",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "version": "5.7.0",
        "current_version": APP_VERSION,
        "phases_completed": 410,
        "endpoints": stats,
        "mcp_tools": p400["mcp_tools"],
        "mcp_resources": p400["mcp_resources"],
        "mcp_prompts": p400["mcp_prompts"],
        "schema_version": p400["schema_version"],
        "desktop_tabs": p400["desktop_tabs"],
        "harmonyos_pages": p400["harmonyos_pages"],
        "schedulers": p400["schedulers"],
        "live_metrics": p400["live_metrics"],
    }
