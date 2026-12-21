"""P331–P335: v4.2.0 联邦故障转移健康权重评分、台账跨表质量审计、托盘动作清单与 94 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server

import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from federation_failover_service import score_federation_nodes
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p331_federation_failover_weights_prefers_healthy_standby():
    summary = {
        "nodes": [
            {"id": 1, "node_name": "site-a", "base_url": "http://10.0.0.1:8765", "region": "A", "reachable": False, "ready": False, "latency_ms": 2500.0, "camera_records": 10, "offline_cameras": 10, "ir_alert_count": 0},
            {"id": 2, "node_name": "site-b", "base_url": "http://10.0.0.2:8765", "region": "B", "reachable": True, "ready": True, "latency_ms": 18.0, "camera_records": 10, "offline_cameras": 0, "ir_alert_count": 0},
            {"id": 3, "node_name": "site-c", "base_url": "http://10.0.0.3:8765", "region": "C", "reachable": True, "ready": True, "latency_ms": 120.0, "camera_records": 10, "offline_cameras": 2, "ir_alert_count": 2},
        ]
    }
    plan = score_federation_nodes(summary)
    assert plan["failover_triggered"] is True
    assert plan["primary_node"]["node_name"] == "site-b"
    assert plan["nodes"][0]["health_weight"] > plan["nodes"][1]["health_weight"] > plan["nodes"][2]["health_weight"]


def test_p332_p333_ledger_quality_audit_and_tray_actions():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    # 注入重复 IP 与孤立测温源，验证质量体检扣分与检出
    repo.create_camera({"cabinet": "DUP-柜", "channel_no": "CH-99", "camera_name": "重复IP相机", "ip_address": "192.168.10.11", "status": "online"})
    repo.record_ir_sample({"camera_name": "未入账孤立红外", "cabinet": "Z9", "max_temp_c": 65.0})

    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        qa = ctrl.get_ledger_quality_audit()
        assert qa["ok"] is True and qa["duplicate_ip_groups"] == 1 and "未入账孤立红外" in qa["orphan_hotspots"]
        assert qa["quality_score"] < 100

        actions = ctrl.list_tray_actions()
        assert len(actions) >= 5 and any(a["id"] == "quality_audit" for a in actions)
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p335_94_check_v42_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 94
