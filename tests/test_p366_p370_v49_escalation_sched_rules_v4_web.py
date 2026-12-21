"""P366–P370: v4.9.0 告警 SLA 升级后台守护调度器、Alertmanager v4 规则 YAML、Web 抽屉、158 端点与 122 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading
import time
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p366_escalation_scheduler_background_tick_and_rbac():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl_v = OpsWorkbenchController(base)
        assert ctrl_v.admin_login("viewer", fixture_secret("viewer")) is True
        assert ctrl_v.configure_escalation_scheduler({"enabled": True, "interval_sec": 1.0})["http_status"] == 403

        ctrl_op = OpsWorkbenchController(base)
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True
        assert ctrl_op.configure_escalation_scheduler({"interval_sec": 0.2})["http_status"] == 422

        r_on = ctrl_op.configure_escalation_scheduler({"enabled": True, "interval_sec": 1.0})
        assert r_on["http_status"] == 200 and r_on["scheduler"]["running"] is True
        time.sleep(1.3)
        r_off = ctrl_op.configure_escalation_scheduler({"enabled": False})
        assert r_off["scheduler"]["running"] is False and r_off["scheduler"]["total_scans"] >= 1
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p367_p368_alertmanager_rules_v4_and_web_v49_drawer():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        yml = ctrl.fetch_alertmanager_rules_v4(fmt="yaml")
        assert "momontum_office_v4_ops_rules" in yml
        assert "LedgerQualityScoreDegraded" in yml
        assert "LedgerFieldRuleViolationsActive" in yml
        assert "AlertTicketSlaEscalated" in yml

        js = ctrl.fetch_alertmanager_rules_v4(fmt="json")
        assert js["rules_count"] == 7

        with urllib.request.urlopen(f"{base}/dashboard", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert "escalation-logs-drawer" in html and "downloadGrafanaV4()" in html
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p370_122_check_v49_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 122
