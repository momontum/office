"""P396–P400: v5.5.0 四百阶段里程碑 —— 报告归档周期调度器与滚动裁剪、Web 归档抽屉/标签筛选、184端点与146项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading
import time
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p396_report_archive_scheduler_tick_pruning_and_delete():
    assert validate_catalog()["total"] == len(GOVERNANCE_ENDPOINTS) >= 184
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl_op = OpsWorkbenchController(base)
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True

        # 非法类型与非法间隔拦截 422
        assert ctrl_op.configure_archive_scheduler({"report_type": "unknown"})["http_status"] == 422
        assert ctrl_op.configure_archive_scheduler({"interval_sec": 0.1})["http_status"] == 422

        # 开启 1s 后台归档调度，保留上限 2 份
        r_on = ctrl_op.configure_archive_scheduler({"enabled": True, "interval_sec": 1.0, "report_type": "ops_digest", "keep_archives": 2, "run_now": True})
        assert r_on["http_status"] == 200 and r_on["scheduler"]["running"] is True
        time.sleep(2.35)
        r_off = ctrl_op.configure_archive_scheduler({"enabled": False})
        assert r_off["scheduler"]["running"] is False and r_off["scheduler"]["total_runs"] >= 3

        # 验证滚动裁剪严格保持 <= 2 份
        arcs = ctrl_op.list_report_archives(limit=20)
        assert len(arcs) == 2

        # operator 不能删除归档 (403)，admin 可删 (200)
        assert ctrl_op.delete_report_archive(arcs[0]["id"])["http_status"] == 403
        ctrl_ad = OpsWorkbenchController(base)
        assert ctrl_ad.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl_ad.delete_report_archive(arcs[0]["id"])["http_status"] == 200
        assert ctrl_ad.delete_report_archive(arcs[0]["id"])["http_status"] == 404
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p397_p399_web_v55_and_p400_grand_signoff():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        so = ctrl.get_p400_signoff()
        assert so["signoff_code"] == "P1-P400-V5.5.0-GRAND-SIGNOFF"
        assert so["phases_completed"] == 400
        assert so["endpoints_total"] >= 184 and so["mcp_tools"] >= 36
        assert len(so["schedulers"]) == 5

        with urllib.request.urlopen(f"{base}/dashboard", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert "report-archives-drawer" in html and "cam-tag-filter" in html
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p400_146_check_v55_grand_milestone_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 146
