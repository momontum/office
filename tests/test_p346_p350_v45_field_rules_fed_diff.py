"""P346–P350: v4.5.0 自定义扩展字段校验规则、联邦快照差异对比、143 端点与 106 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p346_field_rules_regex_enum_and_validation():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        # 非法正则应返回 422
        assert ctrl.upsert_field_rule({"field_name": "发射率", "rule_type": "regex", "pattern_or_values": "[invalid"})["http_status"] == 422

        # 合法规则写入并校验台账
        assert ctrl.upsert_field_rule({"field_name": "发射率", "rule_type": "regex", "pattern_or_values": r"0\.[0-9]{1,2}"})["http_status"] == 201
        assert ctrl.upsert_field_rule({"field_name": "安装高度", "rule_type": "enum", "pattern_or_values": "3.5m,4.0m"})["http_status"] == 201
        assert len(ctrl.list_field_rules()) == 2

        val = ctrl.validate_ledger_field_rules()
        assert val["rules_evaluated"] == 2 and val["violations_count"] >= 1
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p347_federation_snapshot_diff_detects_node_drift():
    repo_a = OpsRepository(":memory:")
    repo_a.seed_demo_data()
    srv_a = create_test_server(("127.0.0.1", 0), repo=repo_a, policy=SecurityPolicy())
    ha, pa = srv_a.server_address
    url_a = f"http://{ha}:{pa}"

    repo_main = OpsRepository(":memory:")
    srv_main = create_test_server(("127.0.0.1", 0), repo=repo_main, policy=SecurityPolicy())
    hm, pm = srv_main.server_address
    base = f"http://{hm}:{pm}"

    threading.Thread(target=srv_a.serve_forever, daemon=True).start()
    threading.Thread(target=srv_main.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        ctrl.register_federation_node("peer-a", url_a, "武汉")
        r1 = ctrl.configure_federation_sync({"enabled": False, "run_now": True})
        s1_id = r1["run_now_result"]["snapshot"]["id"]

        # 停用 peer-a 后触发第二轮快照，验证 diff 检出 reach_changed
        srv_a.shutdown(); srv_a.server_close(); repo_a.close(); repo_a = None
        r2 = ctrl.configure_federation_sync({"enabled": False, "run_now": True})
        s2_id = r2["run_now_result"]["snapshot"]["id"]

        diff = ctrl.diff_federation_snapshots(base_id=s1_id, target_id=s2_id)
        assert diff["comparable"] is True and diff["changed_nodes_count"] == 1
        assert diff["node_diffs"][0]["reach_changed"] is True and diff["node_diffs"][0]["to_reachable"] is False
    finally:
        if repo_a is not None:
            try:
                srv_a.shutdown(); srv_a.server_close(); repo_a.close()
            except Exception:
                pass
        srv_main.shutdown(); srv_main.server_close(); repo_main.close()


def test_p350_106_check_v45_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 106
