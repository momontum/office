"""P296–P300: v3.5.0 整百里程碑 —— 红外温升趋势检测、双次巡检对比、离线升级预检、100 端点与 66 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p296_ir_temperature_rapid_rise_detection_and_patrol_compare():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    # 注入连续温升采样，验证快速温升检测 (60 -> 68.5, delta=+8.5 >= 5.0)
    repo.record_ir_sample({"camera_name": "温升测试红外", "cabinet": "C2-汇集屏柜", "max_temp_c": 60.0, "threshold_c": 75.0})
    repo.record_ir_sample({"camera_name": "温升测试红外", "cabinet": "C2-汇集屏柜", "max_temp_c": 68.5, "threshold_c": 75.0})

    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        tr = ctrl.get_ir_trends(rapid_rise_delta_c=5.0)
        assert tr["ok"] is True and tr["anomaly_count"] >= 3
        rising = next(t for t in tr["trends"] if t["camera_name"] == "温升测试红外")
        assert rising["direction"] == "rapid_rise" and rising["risk_level"] == "warning" and rising["total_delta_c"] == 8.5

        # 触发两次巡检并对比差异
        assert ctrl.trigger_patrol_run(simulate_mode="normal")["ok"] is True
        assert ctrl.trigger_patrol_run(simulate_mode="overtemp")["ok"] is True
        cmp_res = ctrl.compare_patrol_runs()
        assert cmp_res["ok"] is True and cmp_res["comparable"] is True and cmp_res["single_run_fallback"] is False
        assert cmp_res["verdict"] in ("degraded", "unchanged", "improved")
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p297_p298_century_100_endpoints_preflight_and_overview():
    cat = validate_catalog()
    assert cat["valid"] is True and cat["total"] == len(GOVERNANCE_ENDPOINTS) >= 100

    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        pf = ctrl.get_upgrade_preflight()
        assert pf["ok"] is True and pf["upgrade_ready"] is True and pf["passed_count"] == 6

        ov = ctrl.get_system_overview()
        assert ov["ok"] is True and ov["endpoints_total"] >= 100 and ov["mcp_tools_count"] >= 16

        # /system/config 仅限 admin
        assert ctrl.get_runtime_config()["http_status"] == 401
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        cfg_res = ctrl.get_runtime_config()
        assert cfg_res["http_status"] == 200 and cfg_res["config"]["read_only_mode"] is True
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p300_66_check_century_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 74
