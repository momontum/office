"""P376–P380: v5.1.0 值班排班路由（含跨零点夜班）、摄像头固件/配置基线审计与 CSV 导出、166 端点与 130 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import os
import tempfile
import threading
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p376_oncall_roster_wraparound_hours_and_rbac():
    assert validate_catalog()["total"] == len(GOVERNANCE_ENDPOINTS) >= 166
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl_op = OpsWorkbenchController(base)
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True
        assert ctrl_op.upsert_oncall_shift({"shift_name": "X", "oncall_actor": "operator"})["http_status"] == 403

        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl.list_oncall_shifts(at_hour=9)["active_shift"]["shift_name"] == "白班值守"
        assert ctrl.list_oncall_shifts(at_hour=23)["active_shift"]["shift_name"] == "夜班值守"
        assert ctrl.list_oncall_shifts(at_hour=3)["active_shift"]["shift_name"] == "夜班值守"
        assert ctrl.upsert_oncall_shift({"shift_name": "非法", "oncall_actor": "admin", "start_hour": 25})["http_status"] == 422

        added = ctrl.upsert_oncall_shift({"shift_name": "周末值守", "oncall_actor": "admin", "channel_name": "weekend-im", "start_hour": 0, "end_hour": 0})
        assert added["http_status"] == 201
        sid = added["shift"]["id"]
        assert ctrl.delete_oncall_shift(sid)["http_status"] == 200
        assert ctrl.delete_oncall_shift(sid)["http_status"] == 404
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p377_p378_firmware_baseline_audit_csv_and_web_card():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("operator", fixture_secret("operator")) is True

        rec = ctrl.record_camera_firmware_batch([
            {"camera_id": 1, "firmware_version": "V5.7.15", "target_version": "V5.7.15", "config_sha256": "1111", "baseline_sha256": "1111"},
            {"camera_id": 2, "firmware_version": "V5.6.0", "target_version": "V5.7.15", "config_sha256": "2222", "baseline_sha256": "2222"},
            {"camera_id": 3, "firmware_version": "V5.7.15", "target_version": "V5.7.15", "config_sha256": "3333", "baseline_sha256": "4444"},
            {"camera_id": 9999, "firmware_version": "V1.0"},
        ])
        assert rec["http_status"] == 200 and rec["saved_count"] == 3 and rec["skipped_count"] == 1

        rep = ctrl.get_firmware_audit_report()
        assert rep["total_cameras"] == 3
        assert rep["compliant_count"] == 1
        assert rep["outdated_count"] == 1
        assert rep["config_drift_count"] == 1
        assert rep["uninspected_count"] == 0

        with tempfile.TemporaryDirectory() as tmp:
            out_csv = os.path.join(tmp, "fw_audit.csv")
            ctrl.export_firmware_audit_csv(out_csv)
            raw = open(out_csv, "rb").read()
            assert raw.startswith(b"\xef\xbb\xbf")
            txt = raw.decode("utf-8-sig")
            assert "V5.7.15" in txt and "config_drift" in txt and "outdated" in txt

        with urllib.request.urlopen(f"{base}/dashboard", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert "kpi-oncall-fw" in html
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p380_130_check_v51_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 130
