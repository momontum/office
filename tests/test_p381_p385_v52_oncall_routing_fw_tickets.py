"""P381–P385: v5.2.0 值班外发动态路由与 @值班人、固件漂移一键工单与升级计划草稿、170 端点与 134 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p381_oncall_dynamic_channel_routing_and_fallback():
    assert validate_catalog()["total"] == len(GOVERNANCE_ENDPOINTS) >= 170
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    # 注入模拟发送函数，避免真实外网请求
    sent_payloads = []
    srv.notifier._sender = lambda url, payload, timeout: (sent_payloads.append((url, payload)) or (True, 200, "ok"))

    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        # 创建与白班/夜班同名的两个企业微信通道
        assert ctrl.upsert_notification_channel({
            "name": "ops-day-wecom",
            "channel_type": "wecom",
            "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=day-key",
            "min_severity": "warning",
            "enabled": True,
        })["http_status"] == 201
        assert ctrl.upsert_notification_channel({
            "name": "ops-night-wecom",
            "channel_type": "wecom",
            "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=night-key",
            "min_severity": "warning",
            "enabled": True,
        })["http_status"] == 201

        # 白班 (hour=10) 仅命中 ops-day-wecom 并附加 @operator
        rp_day = ctrl.get_oncall_route_preview(at_hour=10, severity="critical")
        assert rp_day["oncall_actor"] == "operator" and rp_day["fallback_used"] is False
        assert [c["name"] for c in rp_day["matched_channels"]] == ["ops-day-wecom"]

        # 夜班 (hour=23) 真实路由分发仅投递至 ops-night-wecom 并含 @admin 前缀
        res = ctrl.dispatch_oncall_routed_alert({"hour": 23, "severity": "critical", "message": "主变红外越限", "dry_run": False})
        assert res["http_status"] == 200 and res["dispatched_channels"] == 1 and res["sent"] == 1
        assert "@admin" in res["enriched_message"]
        assert len(sent_payloads) == 1 and "night-key" in sent_payloads[0][0]
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p382_firmware_drift_tickets_idempotency_and_upgrade_plan():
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
            {"camera_id": 1, "firmware_version": "V5.7.15", "target_version": "V5.7.15", "config_sha256": "a1", "baseline_sha256": "a1"},
            {"camera_id": 2, "firmware_version": "V5.5.0", "target_version": "V5.7.15", "config_sha256": "b1", "baseline_sha256": "b2"},
            {"camera_id": 3, "firmware_version": "V5.7.15", "target_version": "V5.7.15", "config_sha256": "c1", "baseline_sha256": "c2"},
        ])["saved_count"] == 3

        # 干跑预检不建工单
        dry = ctrl.create_firmware_drift_tickets(dry_run=True)
        assert dry["dry_run"] is True and dry["candidates_count"] == 2 and len(ctrl.list_alert_tickets()) == 0

        # 正式建单与升级计划分组验证
        tk = ctrl.create_firmware_drift_tickets(dry_run=False)
        assert tk["created_or_updated"] == 2 and len(ctrl.list_alert_tickets()) == 2

        plan_json = ctrl.get_firmware_upgrade_plan(fmt="json")
        assert plan_json["non_compliant_count"] == 2 and plan_json["batches_count"] == 2
        assert plan_json["batches"][0]["priority"] == "P1"

        plan_md = ctrl.get_firmware_upgrade_plan(fmt="markdown")
        assert "# 摄像头固件与配置基线升级整改计划草稿" in plan_md and "P1" in plan_md
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p385_134_check_v52_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 134
