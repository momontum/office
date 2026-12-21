"""P367: Prometheus / Alertmanager v4 全景告警规则 YAML 生成器"""
from __future__ import annotations

import time
from typing import Any, Dict, List


def build_alertmanager_rules_v4(
    *,
    quality_min_score: int = 80,
    ir_warn_c: float = 75.0,
    ir_crit_c: float = 85.0,
    snapshot_quota_mb: int = 512,
) -> Dict[str, Any]:
    rules: List[Dict[str, Any]] = [
        {
            "alert": "InfraredHotspotWarning",
            "expr": f"ops_ir_max_temperature_celsius >= {ir_warn_c:.1f}",
            "for": "2m",
            "severity": "warning",
            "summary": "红外测温热点超温预警 ({{ $labels.cabinet }} / {{ $labels.camera_name }})",
        },
        {
            "alert": "InfraredHotspotCritical",
            "expr": f"ops_ir_max_temperature_celsius >= {ir_crit_c:.1f}",
            "for": "1m",
            "severity": "critical",
            "summary": "红外测温热点严重超温告警 ({{ $labels.cabinet }} / {{ $labels.camera_name }})",
        },
        {
            "alert": "CameraOfflineDetected",
            "expr": "ops_cameras_offline_total > 0",
            "for": "3m",
            "severity": "warning",
            "summary": "存在离线摄像头点位，请按汇集屏柜排查光模块与供电",
        },
        {
            "alert": "LedgerQualityScoreDegraded",
            "expr": f"ops_ledger_quality_score < {int(quality_min_score)}",
            "for": "5m",
            "severity": "warning",
            "summary": f"台账跨表质量分低于 {int(quality_min_score)} 分，存在重复 IP 或孤立测温源",
        },
        {
            "alert": "LedgerFieldRuleViolationsActive",
            "expr": "ops_field_rule_violations_total > 0",
            "for": "5m",
            "severity": "warning",
            "summary": "台账自定义扩展字段存在合规违规项，请执行合规体检或自动回填",
        },
        {
            "alert": "AlertTicketSlaEscalated",
            "expr": "increase(ops_alert_escalations_total[15m]) > 0",
            "for": "0m",
            "severity": "critical",
            "summary": "告警工单触发 SLA 超时自动升级，请值班负责人立即介入",
        },
        {
            "alert": "SnapshotStorageQuotaHigh",
            "expr": f"(ops_storage_snapshot_bytes / 1048576) > {int(snapshot_quota_mb * 0.85)}",
            "for": "10m",
            "severity": "warning",
            "summary": f"红外抓图快照占用超过配额 85% ({snapshot_quota_mb} MB)，请检查保留清理策略",
        },
    ]

    lines = [
        "# momontum/office Prometheus & Alertmanager v4 全景告警规则",
        f"# Generated at (UTC): {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}",
        "groups:",
        "  - name: momontum_office_v4_ops_rules",
        "    interval: 30s",
        "    rules:",
    ]
    for r in rules:
        lines.extend([
            f"      - alert: {r['alert']}",
            f"        expr: {r['expr']}",
            f"        for: {r['for']}",
            "        labels:",
            f"          severity: {r['severity']}",
            "          service: momontum-office",
            "        annotations:",
            f'          summary: "{r["summary"]}"',
        ])

    yaml_text = "\n".join(lines) + "\n"
    return {
        "version": "4.9.0",
        "group_name": "momontum_office_v4_ops_rules",
        "rules_count": len(rules),
        "rules": rules,
        "yaml": yaml_text,
    }
