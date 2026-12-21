"""P406–P410: v5.7.0 200 端点整百里程碑 —— 五大调度器模式编排、周报/月报聚合归档、屏柜 Prometheus 指标与 154 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p406_scheduler_orchestration_profiles_batch_and_rbac():
    assert validate_catalog()["total"] == len(GOVERNANCE_ENDPOINTS) == 200
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl_op = OpsWorkbenchController(base)
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True
        assert len(ctrl_op.list_scheduler_profiles()) == 4

        # 干跑预检不启动线程
        dry = ctrl_op.apply_scheduler_profile("day_ops", dry_run=True)
        assert dry["dry_run"] is True and dry["running_count"] == 0

        # 正式切换至 maintenance_quiet（启用 backup 与 federation_sync 共 2 个）
        q = ctrl_op.apply_scheduler_profile("maintenance_quiet", dry_run=False)
        assert q["http_status"] == 200 and q["running_count"] == 2
        assert ctrl_op.apply_scheduler_profile("unknown_mode")["http_status"] == 422

        # operator 不可调用 batch (403)，admin 可批量调整并切回 all_paused
        assert ctrl_op.batch_configure_schedulers({"patrol": {"enabled": False}})["http_status"] == 403
        ctrl_ad = OpsWorkbenchController(base)
        assert ctrl_ad.admin_login("admin", fixture_secret("admin")) is True
        b = ctrl_ad.batch_configure_schedulers({"alert_escalation": {"enabled": True, "interval_sec": 30.0}}, dry_run=False)
        assert b["http_status"] == 200 and b["running_count"] == 3
        assert ctrl_ad.apply_scheduler_profile("all_paused")["running_count"] == 0
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p407_p409_periodic_reports_cabinet_prom_metrics_and_200_signoff():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("operator", fixture_secret("operator")) is True

        rep_w = ctrl.get_periodic_ops_report(period="weekly", fmt="json")
        assert rep_w["period"] == "weekly" and "markdown" in rep_w
        rep_md = ctrl.get_periodic_ops_report(period="monthly", fmt="markdown")
        assert "全站运维月报" in rep_md

        summary = ctrl.get_periodic_ops_summary(period="weekly")
        assert "markdown" not in summary and "sla_and_mttr" in summary

        arc = ctrl.archive_periodic_ops_report(period="weekly")
        assert arc["http_status"] == 201 and arc["archive"]["id"] >= 1

        with urllib.request.urlopen(f"{base}/metrics", timeout=5) as resp:
            txt = resp.read().decode("utf-8")
            assert "ops_cabinet_availability_percent" in txt
            assert "ops_cabinet_mttr_minutes" in txt
            assert "ops_schedulers_running_total" in txt

        so = ctrl.get_200_endpoints_signoff()
        assert so["signoff_code"] == "V5.7.0-200-ENDPOINTS-MILESTONE"
        assert so["endpoints"]["total"] == 200 and so["mcp_tools"] == 38

        stats = ctrl.get_endpoints_stats()
        assert stats["total"] == 200 and stats["read_only"] + stats["mutation"] == 200

        cat = ctrl.get_mcp_tools_catalog()
        assert cat["total"] == 38
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p410_154_check_v57_200_endpoints_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] == 154
