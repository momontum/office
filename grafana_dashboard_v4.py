"""P361: Grafana v4 全景运维仪表盘 JSON 生成器（适配 Prometheus 指标与 Alertmanager 告警工单）"""
from __future__ import annotations

import time
from typing import Any, Dict


def build_grafana_dashboard_v4(
    *,
    datasource_uid: str = "prometheus-ops",
    title: str = "momontum/office 红外测温与台账治理全景大盘 (v4.8)",
) -> Dict[str, Any]:
    """生成可直接导入 Grafana 9/10/11 的标准 Dashboard JSON（v4 版，9 个核心面板 + 屏柜变量）。"""
    ds = {"type": "prometheus", "uid": datasource_uid}
    panels = [
        {
            "id": 1,
            "type": "stat",
            "title": "摄像头在线数",
            "gridPos": {"h": 4, "w": 4, "x": 0, "y": 0},
            "datasource": ds,
            "targets": [{"expr": "ops_cameras_online_total", "refId": "A"}],
        },
        {
            "id": 2,
            "type": "stat",
            "title": "越限红外点位",
            "gridPos": {"h": 4, "w": 4, "x": 4, "y": 0},
            "datasource": ds,
            "targets": [{"expr": "ops_ir_alerting_points_total", "refId": "A"}],
            "fieldConfig": {"defaults": {"thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "red", "value": 1}]}}},
        },
        {
            "id": 3,
            "type": "gauge",
            "title": "台账跨表质量分 (0-100)",
            "gridPos": {"h": 4, "w": 4, "x": 8, "y": 0},
            "datasource": ds,
            "targets": [{"expr": "ops_ledger_quality_score", "refId": "A"}],
            "fieldConfig": {"defaults": {"min": 0, "max": 100, "thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "yellow", "value": 75}, {"color": "green", "value": 90}]}}},
        },
        {
            "id": 4,
            "type": "stat",
            "title": "自定义扩展字段违规数",
            "gridPos": {"h": 4, "w": 4, "x": 12, "y": 0},
            "datasource": ds,
            "targets": [{"expr": "ops_field_rule_violations_total", "refId": "A"}],
        },
        {
            "id": 5,
            "type": "stat",
            "title": "未闭环工单 / 超时升级数",
            "gridPos": {"h": 4, "w": 4, "x": 16, "y": 0},
            "datasource": ds,
            "targets": [
                {"expr": 'ops_alert_tickets_total{status="firing"}', "legendFormat": "firing", "refId": "A"},
                {"expr": "ops_alert_escalations_total", "legendFormat": "escalated", "refId": "B"},
            ],
        },
        {
            "id": 6,
            "type": "stat",
            "title": "快照磁盘占用 (MB)",
            "gridPos": {"h": 4, "w": 4, "x": 20, "y": 0},
            "datasource": ds,
            "targets": [{"expr": "ops_storage_snapshot_bytes / 1048576", "refId": "A"}],
        },
        {
            "id": 7,
            "type": "timeseries",
            "title": "红外测温 Top 热点最高温趋势 (°C)",
            "gridPos": {"h": 8, "w": 12, "x": 0, "y": 4},
            "datasource": ds,
            "targets": [{"expr": 'ops_ir_max_temperature_celsius{cabinet=~"$cabinet"}', "legendFormat": "{{cabinet}} / {{camera_name}}", "refId": "A"}],
        },
        {
            "id": 8,
            "type": "bargauge",
            "title": "按汇集屏柜最高温与阈值对比",
            "gridPos": {"h": 8, "w": 12, "x": 12, "y": 4},
            "datasource": ds,
            "targets": [{"expr": 'max by (cabinet) (ops_ir_max_temperature_celsius{cabinet=~"$cabinet"})', "legendFormat": "{{cabinet}}", "refId": "A"}],
        },
        {
            "id": 9,
            "type": "table",
            "title": "巡检成功率与 MCP 活跃会话监控",
            "gridPos": {"h": 6, "w": 24, "x": 0, "y": 12},
            "datasource": ds,
            "targets": [
                {"expr": "ops_patrol_last_capture_ok", "legendFormat": "抓图成功数", "refId": "A"},
                {"expr": "ops_patrol_last_capture_failed", "legendFormat": "抓图失败数", "refId": "B"},
                {"expr": "ops_mcp_active_sessions", "legendFormat": "MCP活跃会话", "refId": "C"},
            ],
        },
    ]

    return {
        "uid": "momontum-ops-v4-8",
        "title": title,
        "schemaVersion": 39,
        "version": 4,
        "refresh": "15s",
        "tags": ["momontum-office", "infrared", "camera-ledger", "v4.8"],
        "templating": {
            "list": [
                {
                    "name": "cabinet",
                    "type": "query",
                    "datasource": ds,
                    "query": "label_values(ops_ir_max_temperature_celsius, cabinet)",
                    "includeAll": True,
                    "multi": True,
                    "allValue": ".*",
                }
            ]
        },
        "panels": panels,
        "x-generated-at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
