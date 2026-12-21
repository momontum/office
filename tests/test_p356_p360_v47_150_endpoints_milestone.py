"""P356–P360: v4.7.0 150 端点整阶段封版 —— 规则删除、Tab 9 合规面板、Web 合规/主备卡片、全景快照与 114 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p356_p357_150_endpoints_rule_delete_and_governance_snapshot():
    cat = validate_catalog()
    assert cat["valid"] is True and cat["total"] == len(GOVERNANCE_ENDPOINTS) >= 150

    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        created = ctrl.upsert_field_rule({"field_name": "临时规则", "rule_type": "required", "pattern_or_values": ""})
        rid = created["rule"]["id"]
        assert ctrl.delete_field_rule(rid)["http_status"] == 200
        assert ctrl.delete_field_rule(rid)["http_status"] == 404

        snap = ctrl.get_governance_snapshot()
        assert snap["milestone"]["endpoints_total"] >= 150
        assert snap["milestone"]["desktop_tabs"] >= 9
        assert "quality_score" in snap["compliance"]

        ms = ctrl.get_milestone_summary()
        assert ms["mcp_tools"] >= 28

        mh = ctrl.get_mcp_health()
        assert mh["tools_count"] >= 28 and mh["resources_count"] == 5 and mh["prompts_count"] == 3

        with urllib.request.urlopen(f"{base}/dashboard", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert "kpi-compliance" in html and "kpi-failover" in html
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p360_114_check_v47_150_endpoints_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 114
