"""P207 + P262: 红外测温与全链路可观测性套件（Prometheus /metrics + Alertmanager 5 规则 + Grafana v3 6 面板 JSON）"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def render_prometheus_metrics(
    *,
    cameras: List[Dict[str, Any]],
    hotspots: List[Dict[str, Any]],
    active_mcp_sessions: int,
    uptime_sec: float,
    tickets: Optional[List[Dict[str, Any]]] = None,
    active_silences_count: Optional[int] = None,
    latest_patrol: Optional[Dict[str, Any]] = None,
    storage_status: Optional[Dict[str, Any]] = None,
    quality_score: Optional[int] = None,
    field_rule_violations: Optional[int] = None,
    escalations_total: Optional[int] = None,
    cabinet_sla_items: Optional[List[Dict[str, Any]]] = None,
    schedulers_running_count: Optional[int] = None,
) -> str:
    """渲染标准 Prometheus Text Exposition Format 0.0.4（向后兼容旧版参数调用）。"""
    lines: List[str] = [
        "# HELP ops_governance_uptime_seconds Process uptime in seconds.",
        "# TYPE ops_governance_uptime_seconds gauge",
        f"ops_governance_uptime_seconds {uptime_sec:.2f}",
        "# HELP ops_mcp_active_sessions Number of active Streamable HTTP MCP sessions.",
        "# TYPE ops_mcp_active_sessions gauge",
        f"ops_mcp_active_sessions {active_mcp_sessions}",
        "# HELP ops_camera_online Camera online status (1=online, 0=offline).",
        "# TYPE ops_camera_online gauge",
    ]

    for cam in cameras:
        val = 1 if cam.get("status") == "online" else 0
        labels = (
            f'cabinet="{_escape_label(str(cam.get("cabinet", "")))}",'
            f'channel_no="{_escape_label(str(cam.get("channel_no", "")))}",'
            f'camera_name="{_escape_label(str(cam.get("camera_name", "")))}",'
            f'ip="{_escape_label(str(cam.get("ip_address", "")))}"'
        )
        lines.append(f"ops_camera_online{{{labels}}} {val}")

    lines.extend([
        "# HELP ops_ir_max_temperature_celsius Latest maximum infrared temperature per camera.",
        "# TYPE ops_ir_max_temperature_celsius gauge",
    ])
    for hs in hotspots:
        labels = (
            f'cabinet="{_escape_label(str(hs.get("cabinet", "")))}",'
            f'camera_name="{_escape_label(str(hs.get("camera_name", "")))}"'
        )
        lines.append(f"ops_ir_max_temperature_celsius{{{labels}}} {float(hs['max_temp_c']):.2f}")

    lines.extend([
        "# HELP ops_ir_threshold_celsius Configured infrared alarm threshold per camera.",
        "# TYPE ops_ir_threshold_celsius gauge",
    ])
    for hs in hotspots:
        labels = (
            f'cabinet="{_escape_label(str(hs.get("cabinet", "")))}",'
            f'camera_name="{_escape_label(str(hs.get("camera_name", "")))}"'
        )
        lines.append(f"ops_ir_threshold_celsius{{{labels}}} {float(hs['threshold_c']):.2f}")

    lines.extend([
        "# HELP ops_ir_hotspot_alerting Whether camera temperature reached or exceeded threshold (1=alert, 0=normal).",
        "# TYPE ops_ir_hotspot_alerting gauge",
    ])
    for hs in hotspots:
        labels = (
            f'cabinet="{_escape_label(str(hs.get("cabinet", "")))}",'
            f'camera_name="{_escape_label(str(hs.get("camera_name", "")))}"'
        )
        alert_val = 1 if float(hs["max_temp_c"]) >= float(hs["threshold_c"]) else 0
        lines.append(f"ops_ir_hotspot_alerting{{{labels}}} {alert_val}")

    # P262: Alertmanager 工单积压与静默窗口指标
    if tickets is not None:
        counts = {"firing": 0, "acked": 0, "silenced": 0, "resolved": 0}
        for t in tickets:
            st = str(t.get("status", "firing"))
            counts[st] = counts.get(st, 0) + 1
        lines.extend([
            "# HELP ops_alert_tickets_total Current count of Alertmanager incident tickets by status.",
            "# TYPE ops_alert_tickets_total gauge",
        ])
        for st, cnt in counts.items():
            lines.append(f'ops_alert_tickets_total{{status="{_escape_label(st)}"}} {cnt}')

    if active_silences_count is not None:
        lines.extend([
            "# HELP ops_alert_silences_active Number of currently active maintenance alert silences.",
            "# TYPE ops_alert_silences_active gauge",
            f"ops_alert_silences_active {int(active_silences_count)}",
        ])

    # P262: 定时巡检健康度与抓图统计指标
    if latest_patrol is not None:
        healthy_val = 1 if latest_patrol.get("status") == "healthy" else 0
        cap_ok = int(latest_patrol.get("capture_ok", 0))
        cap_fail = int(latest_patrol.get("capture_failed", 0))
        lines.extend([
            "# HELP ops_patrol_last_healthy Latest scheduled patrol status (1=healthy, 0=attention_needed).",
            "# TYPE ops_patrol_last_healthy gauge",
            f"ops_patrol_last_healthy {healthy_val}",
            "# HELP ops_patrol_last_capture_ok Successful camera captures in latest patrol run.",
            "# TYPE ops_patrol_last_capture_ok gauge",
            f"ops_patrol_last_capture_ok {cap_ok}",
            "# HELP ops_patrol_last_capture_failed Failed camera captures in latest patrol run.",
            "# TYPE ops_patrol_last_capture_failed gauge",
            f"ops_patrol_last_capture_failed {cap_fail}",
        ])

    # P262: 快照磁盘存储占用指标
    if storage_status is not None:
        lines.extend([
            "# HELP ops_snapshot_storage_bytes Total bytes occupied by captured infrared snapshot files.",
            "# TYPE ops_snapshot_storage_bytes gauge",
            f"ops_snapshot_storage_bytes {int(storage_status.get('snapshot_total_bytes', 0))}",
            "# HELP ops_snapshot_file_count Total count of retained snapshot files.",
            "# TYPE ops_snapshot_file_count gauge",
            f"ops_snapshot_file_count {int(storage_status.get('snapshot_file_count', 0))}",
        ])

    if quality_score is not None:
        lines.extend([
            "# HELP ops_ledger_quality_score Cross-table camera ledger quality score (0-100).",
            "# TYPE ops_ledger_quality_score gauge",
            f"ops_ledger_quality_score {int(quality_score)}",
        ])
    if field_rule_violations is not None:
        lines.extend([
            "# HELP ops_field_rule_violations_total Active custom field rule violations.",
            "# TYPE ops_field_rule_violations_total gauge",
            f"ops_field_rule_violations_total {int(field_rule_violations)}",
        ])
    if escalations_total is not None:
        lines.extend([
            "# HELP ops_alert_escalations_total Total escalated alert tickets.",
            "# TYPE ops_alert_escalations_total counter",
            f"ops_alert_escalations_total {int(escalations_total)}",
        ])
    if cabinet_sla_items:
        lines.extend([
            "# HELP ops_cabinet_availability_percent Camera online availability percentage per cabinet.",
            "# TYPE ops_cabinet_availability_percent gauge",
        ])
        for item in cabinet_sla_items:
            cab = _escape_label(str(item.get("cabinet", "unknown")))
            lines.append(f'ops_cabinet_availability_percent{{cabinet="{cab}"}} {float(item.get("availability_pct", 0.0)):.2f}')
        lines.extend([
            "# HELP ops_cabinet_mttr_minutes Mean time to resolve alert tickets in minutes per cabinet.",
            "# TYPE ops_cabinet_mttr_minutes gauge",
        ])
        for item in cabinet_sla_items:
            cab = _escape_label(str(item.get("cabinet", "unknown")))
            lines.append(f'ops_cabinet_mttr_minutes{{cabinet="{cab}"}} {float(item.get("mttr_minutes", 0.0)):.2f}')
    if schedulers_running_count is not None:
        lines.extend([
            "# HELP ops_schedulers_running_total Number of active background daemon schedulers.",
            "# TYPE ops_schedulers_running_total gauge",
            f"ops_schedulers_running_total {int(schedulers_running_count)}",
        ])
    return "\n".join(lines) + "\n"


def generate_alertmanager_rules_yaml(warning_for: str = "2m", critical_delta_c: float = 10.0) -> str:
    """生成可直接落盘给 Prometheus/Alertmanager 加载的 5 条红外、台账、工单与巡检告警规则。"""
    return f"""groups:
  - name: ops_ir_thermometry_alerts
    interval: 30s
    rules:
      - alert: InfraredHotspotWarning
        expr: ops_ir_max_temperature_celsius >= ops_ir_threshold_celsius
        for: {warning_for}
        labels:
          severity: warning
          component: ir_camera
        annotations:
          summary: "红外测温越限预警: {{{{ $labels.cabinet }}}} / {{{{ $labels.camera_name }}}}"
          description: "当前最高温 {{{{ $value }}}}°C 已达到或超过告警阈值，请核对汇集屏柜通道与设备工况。"

      - alert: InfraredHotspotCritical
        expr: (ops_ir_max_temperature_celsius - ops_ir_threshold_celsius) >= {critical_delta_c:.1f}
        for: 1m
        labels:
          severity: critical
          component: ir_camera
        annotations:
          summary: "红外测温严重超温: {{{{ $labels.cabinet }}}} / {{{{ $labels.camera_name }}}}"
          description: "超阈值幅度达 {{{{ $value }}}}°C，需立即现场复核测温点并启动应急处置。"

      - alert: CameraLedgerOffline
        expr: ops_camera_online == 0
        for: 3m
        labels:
          severity: warning
          component: camera_ledger
        annotations:
          summary: "摄像头离线: {{{{ $labels.cabinet }}}} {{{{ $labels.channel_no }}}} ({{{{ $labels.camera_name }}}})"
          description: "IP {{{{ $labels.ip }}}} 持续离线超过 3 分钟，请排查光模块、交换机端口或供电。"

      - alert: AlertTicketBacklogHigh
        expr: ops_alert_tickets_total{{status="firing"}} >= 3
        for: 5m
        labels:
          severity: warning
          component: alerting_tickets
        annotations:
          summary: "未确认告警工单积压: 当前 {{{{ $value }}}} 条"
          description: "超过 5 分钟存在 3 条及以上未确认 firing 工单，请值班员通过桌面端或鸿蒙 NetOps Desk 处置。"

      - alert: PatrolCaptureFailureDetected
        expr: ops_patrol_last_capture_failed > 0
        for: 1m
        labels:
          severity: warning
          component: patrol_scheduler
        annotations:
          summary: "最近一次定时巡检存在 {{{{ $value }}}} 台相机抓图失败"
          description: "请打开抓图故障诊断 (IR-09) 检查熔断状态与 RTSP/ISAPI 连通性。"
"""


def generate_grafana_dashboard_json(datasource_uid: str = "prometheus-ops") -> Dict[str, Any]:
    """生成 Grafana v3 全景可观测性看板 JSON（保持稳定 uid 兼容既有链接，升级为 6 个核心面板）。"""
    return {
        "uid": "ops-ir-camledger-v2",
        "title": "CamLedger & 红外测温全景可观测性看板 (v3 / P262)",
        "schemaVersion": 39,
        "version": 3,
        "refresh": "15s",
        "tags": ["camledger", "infrared", "momontum-office", "p262", "v2.8"],
        "panels": [
            {
                "id": 1,
                "type": "stat",
                "title": "摄像头在线率",
                "gridPos": {"h": 6, "w": 6, "x": 0, "y": 0},
                "datasource": {"type": "prometheus", "uid": datasource_uid},
                "targets": [{"expr": "100 * avg(ops_camera_online)", "refId": "A"}],
                "fieldConfig": {"defaults": {"unit": "percent", "min": 0, "max": 100}},
            },
            {
                "id": 2,
                "type": "stat",
                "title": "当前越限红外点位数",
                "gridPos": {"h": 6, "w": 6, "x": 6, "y": 0},
                "datasource": {"type": "prometheus", "uid": datasource_uid},
                "targets": [{"expr": "sum(ops_ir_hotspot_alerting)", "refId": "A"}],
            },
            {
                "id": 3,
                "type": "table",
                "title": "红外测温 Top-5 热点排行",
                "gridPos": {"h": 10, "w": 12, "x": 12, "y": 0},
                "datasource": {"type": "prometheus", "uid": datasource_uid},
                "targets": [
                    {
                        "expr": "topk(5, ops_ir_max_temperature_celsius)",
                        "instant": True,
                        "format": "table",
                        "refId": "A",
                    }
                ],
            },
            {
                "id": 4,
                "type": "timeseries",
                "title": "各汇集屏柜红外最高温趋势 (°C)",
                "gridPos": {"h": 10, "w": 12, "x": 0, "y": 6},
                "datasource": {"type": "prometheus", "uid": datasource_uid},
                "targets": [
                    {
                        "expr": "ops_ir_max_temperature_celsius",
                        "legendFormat": "{{cabinet}} / {{camera_name}}",
                        "refId": "A",
                    }
                ],
                "fieldConfig": {"defaults": {"unit": "celsius"}},
            },
            {
                "id": 5,
                "type": "bargauge",
                "title": "Alertmanager 告警工单状态积压",
                "gridPos": {"h": 6, "w": 12, "x": 12, "y": 10},
                "datasource": {"type": "prometheus", "uid": datasource_uid},
                "targets": [
                    {
                        "expr": "ops_alert_tickets_total",
                        "legendFormat": "{{status}}",
                        "refId": "A",
                    }
                ],
            },
            {
                "id": 6,
                "type": "stat",
                "title": "巡检抓图健康度与快照磁盘占用 (Bytes)",
                "gridPos": {"h": 6, "w": 12, "x": 0, "y": 16},
                "datasource": {"type": "prometheus", "uid": datasource_uid},
                "targets": [
                    {"expr": "ops_patrol_last_healthy", "legendFormat": "patrol_healthy", "refId": "A"},
                    {"expr": "ops_snapshot_storage_bytes", "legendFormat": "snapshot_bytes", "refId": "B"},
                ],
            },
        ],
    }
