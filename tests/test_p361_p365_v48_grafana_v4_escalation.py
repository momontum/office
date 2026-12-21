"""P361–P365: v4.8.0 Grafana v4 全景仪表盘、告警工单 SLA 超时升级、155 端点与 118 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import threading
import time
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p361_grafana_v4_dashboard_and_prometheus_quality_metrics():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        res = ctrl.fetch_grafana_dashboard_v4(datasource_uid="prom-wuhan")
        dash = res["dashboard"]
        assert dash["version"] == 4 and len(dash["panels"]) == 9
        assert dash["panels"][0]["datasource"]["uid"] == "prom-wuhan"

        with urllib.request.urlopen(f"{base}/metrics", timeout=5) as resp:
            txt = resp.read().decode("utf-8")
            assert "ops_ledger_quality_score" in txt
            assert "ops_field_rule_violations_total" in txt
            assert "ops_alert_escalations_total" in txt
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p362_alert_sla_escalation_idempotency_and_rbac():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    repo.ingest_alertmanager_webhook({
        "status": "firing",
        "alerts": [{"fingerprint": "fp-sla-1", "status": "firing", "labels": {"alertname": "InfraredHotspotCritical", "severity": "critical", "cabinet": "A1"}}],
    })
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl_admin = OpsWorkbenchController(base)
        assert ctrl_admin.admin_login("admin", fixture_secret("admin")) is True
        assert len(ctrl_admin.list_escalation_rules()) == 2
        assert ctrl_admin.upsert_escalation_rule({"severity": "critical", "timeout_minutes": 5.0, "target_channel": "lead-oncall"})["http_status"] == 201
        assert ctrl_admin.upsert_escalation_rule({"severity": "unknown", "timeout_minutes": 5.0})["http_status"] == 422

        ctrl_op = OpsWorkbenchController(base)
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True
        # 未超时不升级
        ev0 = ctrl_op.evaluate_alert_escalations(dry_run=False, now_epoch=time.time() + 60.0)
        assert ev0["escalated_count"] == 0 and ev0["within_sla_count"] == 1

        # 干跑预检超时 10 分钟不落库
        ev_dry = ctrl_op.evaluate_alert_escalations(dry_run=True, now_epoch=time.time() + 600.0)
        assert ev_dry["dry_run"] is True and ev_dry["escalated_count"] == 1
        assert len(ctrl_op.list_escalation_logs()) == 0

        # 正式触发升级并验证二次评估幂等跳过
        ev1 = ctrl_op.evaluate_alert_escalations(dry_run=False, now_epoch=time.time() + 600.0)
        assert ev1["escalated_count"] == 1
        ev2 = ctrl_op.evaluate_alert_escalations(dry_run=False, now_epoch=time.time() + 900.0)
        assert ev2["escalated_count"] == 0 and ev2["skipped_already_escalated"] == 1
        assert len(ctrl_op.list_escalation_logs()) == 1
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p365_118_check_v48_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 118
