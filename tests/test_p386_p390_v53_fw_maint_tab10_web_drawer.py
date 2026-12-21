"""P386–P390: v5.3.0 固件计划转检修窗口与自动静默、桌面端第10标签页、Web整改计划抽屉、173端点与138项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p386_firmware_plan_to_maintenance_windows_and_auto_silence():
    assert validate_catalog()["total"] == len(GOVERNANCE_ENDPOINTS) >= 173
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("operator", fixture_secret("operator")) is True

        assert ctrl.record_camera_firmware_batch([
            {"camera_id": 1, "firmware_version": "V5.7.15", "target_version": "V5.7.15", "config_sha256": "a", "baseline_sha256": "a"},
            {"camera_id": 2, "firmware_version": "V5.5.0", "target_version": "V5.7.15", "config_sha256": "b", "baseline_sha256": "c"},
            {"camera_id": 3, "firmware_version": "V5.6.1", "target_version": "V5.7.15", "config_sha256": "d", "baseline_sha256": "d"},
        ])["saved_count"] == 3

        # 干跑预检不创建窗口
        dry = ctrl.schedule_firmware_maintenance(auto_silence=True, dry_run=True)
        assert dry["dry_run"] is True and dry["created_count"] == 2 and len(ctrl.list_maintenance_windows()) == 0

        # 正式创建两批计划检修窗口并自动联动告警静默
        res1 = ctrl.schedule_firmware_maintenance(auto_silence=True, dry_run=False)
        assert res1["created_count"] == 2 and all(w["silence_id"] is not None for w in res1["windows"])
        assert len(ctrl.list_maintenance_windows(status="active")) == 2

        # 再次执行自动幂等跳过活跃窗口
        res2 = ctrl.schedule_firmware_maintenance(auto_silence=True, dry_run=False)
        assert res2["created_count"] == 0 and res2["skipped_count"] == 2
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p387_p388_oncall_summary_desktop_10_tabs_and_web_drawer():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        s_day = ctrl.get_oncall_summary(at_hour=10)
        assert s_day["oncall_actor"] == "operator" and "firmware_compliance_rate_pct" in s_day

        tabs = ctrl.list_desktop_tabs()
        assert len(tabs) == 10 and tabs[-1]["id"] == "oncall_firmware"

        ms = ctrl.get_milestone_summary()
        assert ms["desktop_tabs"] == 10 and ms["endpoints_total"] >= 173

        with urllib.request.urlopen(f"{base}/dashboard", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert "firmware-plan-drawer" in html and "openFirmwarePlanDrawer()" in html
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p390_138_check_v53_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 138
