"""P351–P355: v4.6.0 字段规则一键补默认值、联邦差异简报导出、合规汇总、146 端点与 110 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p351_field_rules_remediate_dry_run_and_commit():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl.upsert_field_rule({"field_name": "供电方式", "rule_type": "enum", "pattern_or_values": "PoE,AC220"})["http_status"] == 201

        dry = ctrl.apply_field_rule_defaults(dry_run=True)
        assert dry["dry_run"] is True and dry["patched_cameras_count"] >= 1

        applied = ctrl.apply_field_rule_defaults(dry_run=False)
        assert applied["dry_run"] is False and applied["patched_cameras_count"] >= 1
        val = ctrl.validate_ledger_field_rules()
        assert not any(v["field_name"] == "供电方式" for v in val["violations"])
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p352_p353_federation_diff_markdown_and_compliance_summary():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        ctrl.register_federation_node("n1", base, "武汉")
        ctrl.configure_federation_sync({"enabled": False, "run_now": True})
        ctrl.configure_federation_sync({"enabled": False, "run_now": True})

        md = ctrl.fetch_federation_diff_report(fmt="markdown").decode("utf-8")
        assert "# 联邦同步快照差异对比简报" in md

        cs = ctrl.get_compliance_summary()
        assert cs["ok"] is True and cs["schema_version"] == 25 and "quality_score" in cs
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p355_110_check_v46_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 110
