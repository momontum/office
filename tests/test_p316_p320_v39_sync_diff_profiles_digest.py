"""P316–P320: v3.9.0 同步差异预览与冲突检测、红外多阈值模板切换、全量运维合集报告与 82 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import os
import tempfile
import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p316_sync_diff_preview_detects_inserts_and_conflicts():
    repo_a = OpsRepository(":memory:")
    repo_a.seed_demo_data()
    # 站点 A 新增一台相机并修改 CH-02 的 IP 以制造冲突
    repo_a._conn.execute("UPDATE camera_ledger SET ip_address=?, status=? WHERE id=?", ("192.168.10.222", "online", 2))
    repo_a._conn.commit()
    repo_a.create_camera({"cabinet": "G9-新增柜", "channel_no": "CH-01", "camera_name": "新入账相机", "ip_address": "192.168.90.1", "status": "online"})
    srv_a = create_test_server(("127.0.0.1", 0), repo=repo_a, policy=SecurityPolicy())
    ha, pa = srv_a.server_address

    repo_b = OpsRepository(":memory:")
    repo_b.seed_demo_data()
    srv_b = create_test_server(("127.0.0.1", 0), repo=repo_b, policy=SecurityPolicy())
    hb, pb = srv_b.server_address

    threading.Thread(target=srv_a.serve_forever, daemon=True).start()
    threading.Thread(target=srv_b.serve_forever, daemon=True).start()
    try:
        ctrl_a = OpsWorkbenchController(f"http://{ha}:{pa}")
        ctrl_b = OpsWorkbenchController(f"http://{hb}:{pb}")
        assert ctrl_a.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl_b.admin_login("admin", fixture_secret("admin")) is True

        with tempfile.TemporaryDirectory() as tmp:
            pkg = os.path.join(tmp, "a.opsync")
            assert ctrl_a.export_encrypted_sync(pkg, passphrase=fixture_secret("diff_pass"), source_node="site-A")["ok"] is True

            diff = ctrl_b.preview_encrypted_sync_diff(pkg, passphrase=fixture_secret("diff_pass"))
            assert diff["http_status"] == 200 and diff["verified"] is True
            assert diff["cameras"]["inserts"] == 1
            assert diff["cameras"]["conflicts"] == 1
            assert diff["has_conflicts"] is True
            # 预览不得修改站点 B 台账数量
            assert len(ctrl_b.list_cameras()) == 3
    finally:
        srv_a.shutdown(); srv_a.server_close(); repo_a.close()
        srv_b.shutdown(); srv_b.server_close(); repo_b.close()


def test_p317_p318_thermal_profiles_apply_and_ops_digest_export():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        profs = ctrl.list_thermal_profiles()
        assert len(profs["items"]) == 3

        app_res = ctrl.apply_thermal_profile("winter_normal")
        assert app_res["http_status"] == 200 and app_res["applied_threshold_c"] == 70.0 and app_res["updated_cameras"] >= 2

        with tempfile.TemporaryDirectory() as tmp:
            md_out = os.path.join(tmp, "digest.md")
            exp = ctrl.export_ops_digest_markdown(md_out)
            assert exp["ok"] is True and os.path.exists(md_out)
            txt = open(md_out, encoding="utf-8").read()
            assert "全量运维合集报告" in txt and "汇集屏柜联合统计" in txt and "红外温升趋势异常摘要" in txt
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p320_82_check_v39_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 82
