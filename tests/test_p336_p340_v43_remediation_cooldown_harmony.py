"""P336–P340: v4.3.0 质量修复建议与 CSV 导出、故障转移冷却防抖与历史记录、135 端点与 98 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import os
import tempfile
import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p336_quality_remediation_plan_and_csv_export():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    repo.record_ir_sample({"camera_name": "孤立红外源", "cabinet": "K9", "max_temp_c": 62.0})
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        with tempfile.TemporaryDirectory() as tmp:
            out_csv = os.path.join(tmp, "rem.csv")
            ctrl.export_quality_remediation_csv(out_csv)
            raw = open(out_csv, "rb").read()
            assert raw.startswith(b"\xef\xbb\xbf") and "ORPHAN_THERMOMETRY_SOURCE" in raw.decode("utf-8-sig")
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p337_failover_cooldown_debounce_and_history_persistence():
    from mcp_http_server import OpsRepository
    from security_headers import SecurityPolicy

    repo_a = OpsRepository(":memory:")
    repo_a.seed_demo_data()
    srv_a = create_test_server(("127.0.0.1", 0), repo=repo_a, policy=SecurityPolicy())
    ha, pa = srv_a.server_address
    url_a = f"http://{ha}:{pa}"

    repo_b = OpsRepository(":memory:")
    repo_b.seed_demo_data()
    srv_b = create_test_server(("127.0.0.1", 0), repo=repo_b, policy=SecurityPolicy())
    hb, pb = srv_b.server_address
    url_b = f"http://{hb}:{pb}"

    threading.Thread(target=srv_a.serve_forever, daemon=True).start()
    threading.Thread(target=srv_b.serve_forever, daemon=True).start()

    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    srv.failover_ctrl.cooldown_sec = 60.0
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        n1 = ctrl.register_federation_node("node-1", url_a, "A")["item"]["id"]
        n2 = ctrl.register_federation_node("node-2", url_b, "B")["item"]["id"]

        # 首次评估选出主节点并记录事件
        e1 = ctrl.evaluate_failover()
        assert e1["switched"] is True and e1["active_primary"] in ("node-1", "node-2")

        # 停用主站 A 与备站 B 中当前主节点模拟故障，冷却期内再次评估应被防抖抑制
        if e1["active_primary"] == "node-1":
            srv_a.shutdown(); srv_a.server_close(); repo_a.close()
            expected_next = "node-2"
        else:
            srv_b.shutdown(); srv_b.server_close(); repo_b.close()
            expected_next = "node-1"
        e2 = ctrl.evaluate_failover(force=False)
        assert e2["switched"] is False and e2["suppressed_by_cooldown"] is True

        # force=True 强制切主并落盘第二条历史事件
        e3 = ctrl.evaluate_failover(force=True)
        assert e3["switched"] is True and e3["active_primary"] == expected_next
        hist = ctrl.list_failover_events()
        assert hist["total"] == 2
        _ = (n1, n2)
    finally:
        srv.shutdown(); srv.server_close(); repo.close()
        try:
            srv_b.shutdown(); srv_b.server_close(); repo_b.close()
        except Exception:
            pass


def test_p340_98_check_v43_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 98
