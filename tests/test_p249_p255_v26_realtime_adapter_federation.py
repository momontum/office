"""P249–P255: v2.6.0 工业红外抓图适配器与熔断、SSE 实时推送续传、双节点真实联邦聚合与 30 项门禁回归"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import tempfile
import threading
import urllib.error
import urllib.request

try:
    import pytest
except ImportError:
    from contextlib import contextmanager

    class _DummyPytest:
        @staticmethod
        @contextmanager
        def raises(exc_type):
            try:
                yield
            except exc_type:
                return
            raise AssertionError(f"Expected {exc_type.__name__} to be raised")

    pytest = _DummyPytest()  # type: ignore[assignment]

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from ir_camera_adapter import CameraCaptureManager, CaptureRequest, RtspFfmpegDriver
from mcp_http_server import OpsRepository
from multi_node_aggregator import validate_lan_peer_url
from realtime_alert_hub import RealtimeAlertHub
from security_headers import SecurityPolicy


def _http(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
    hdrs = {"Content-Type": "application/json"} if isinstance(body, dict) else {}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def test_p249_capture_adapter_snapshot_circuit_breaker_and_rtsp_sanitization():
    with tempfile.TemporaryDirectory(prefix="snap_") as tmp:
        mgr = CameraCaptureManager(snapshot_dir=tmp, failure_threshold=2, cooldown_sec=10.0)
        req_ok = CaptureRequest(1, "主变1号", "A1", "CH-01", "192.168.10.11", driver="simulated", simulate_mode="overtemp")
        res = mgr.capture(req_ok)
        assert res.ok is True and res.max_temp_c == 88.4 and res.snapshot_path and os.path.exists(res.snapshot_path)

        # 连续 2 次超时触发熔断，第 3 次直接 CAPTURE_CIRCUIT_OPEN
        req_to = CaptureRequest(2, "主变2号", "A1", "CH-02", "192.168.10.12", driver="simulated", simulate_mode="timeout")
        assert mgr.capture(req_to).error_code == "CAPTURE_TIMEOUT"
        assert mgr.capture(req_to).error_code == "CAPTURE_TIMEOUT"
        assert mgr.capture(req_to).error_code == "CAPTURE_CIRCUIT_OPEN"
        assert mgr.breaker_status(2)["state"] == "open"

        mgr.reset_breaker(2)
        assert mgr.breaker_status(2)["state"] == "closed"

        # RTSP URL 防注入校验
        safe_url = RtspFfmpegDriver.build_safe_rtsp_url(
            CaptureRequest(1, "C", "A1", "CH-01", "192.168.10.11", username="ad min", password="p@ss/1")
        )
        assert "ad%20min:p%40ss%2F1@192.168.10.11:554" in safe_url
        with pytest.raises(ValueError):
            RtspFfmpegDriver.build_safe_rtsp_url(CaptureRequest(1, "C", "A1", "CH-01", "192.168.10.11; rm -rf /"))


def test_p250_realtime_alert_hub_replay_and_live_sse_stream():
    hub = RealtimeAlertHub(max_history=50)
    e1 = hub.publish(event_type="ir_overtemp_alert", severity="warning", source="A1/IR1", message="80C")
    e2 = hub.publish(event_type="camera_offline", severity="warning", source="A1/C2", message="offline")
    assert e2.event_id == e1.event_id + 1

    # Last-Event-ID 断点续传仅回放 e2
    sid, _, replay = hub.subscribe(last_event_id=e1.event_id)
    try:
        assert len(replay) == 1 and replay[0].event_id == e2.event_id
    finally:
        hub.unsubscribe(sid)
    assert hub.subscriber_count() == 0


def test_p251_two_node_live_lan_federation_and_anti_ssrf():
    # 防 SSRF：拒绝公网与云元数据地址
    for bad in ("http://169.254.169.254", "https://8.8.8.8:8765", "http://evil.example.com", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            validate_lan_peer_url(bad)

    # 启动两个真实独立节点（主站 A 与 分站 B）
    repo_a = OpsRepository(":memory:")
    repo_a.seed_demo_data()
    srv_a = create_test_server(("127.0.0.1", 0), repo=repo_a, policy=SecurityPolicy())
    ha, pa = srv_a.server_address
    url_a = f"http://{ha}:{pa}"

    repo_b = OpsRepository(":memory:")
    repo_b.seed_demo_data()
    repo_b.record_ir_sample({"camera_name": "分站超温红外B", "cabinet": "B9-汇集屏柜", "max_temp_c": 94.2, "threshold_c": 75.0})
    srv_b = create_test_server(("127.0.0.1", 0), repo=repo_b, policy=SecurityPolicy())
    hb, pb = srv_b.server_address
    url_b = f"http://{hb}:{pb}"

    threading.Thread(target=srv_a.serve_forever, daemon=True).start()
    threading.Thread(target=srv_b.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(url_a)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        assert ctrl.register_federation_node("武汉主站A", url_a, "武汉-汉口")["http_status"] == 201
        assert ctrl.register_federation_node("武汉分站B", url_b, "武汉-光谷")["http_status"] == 201
        assert ctrl.register_federation_node("非法外网", "http://8.8.8.8:8765")["http_status"] == 422

        summary = ctrl.fetch_federation_summary()
        assert summary["total_nodes"] == 2
        assert summary["healthy_nodes"] == 2
        assert summary["degraded_nodes"] == 0
        assert summary["total_cameras"] == 6
        assert summary["top_cross_site_alerts"][0]["max_temp_c"] == 94.2
        assert summary["top_cross_site_alerts"][0]["node_name"] == "武汉分站B"

        # 触发主站模拟超温抓图并通过 SSE / MCP 读取实时告警
        cap = ctrl.run_ir_capture(1, driver="simulated", simulate_mode="overtemp", simulate_temp_c=89.5)
        assert cap["ok"] is True
        alerts = ctrl.list_recent_alerts(10)
        assert any(a["event_type"] == "ir_overtemp_alert" for a in alerts)

        st, hdrs, raw = _http(f"{url_a}/api/v1/events/stream?once=1&last_event_id=0&max_events=1")
        assert st == 200 and "text/event-stream" in hdrs["content-type"] and "ir_overtemp_alert" in raw.decode("utf-8")
    finally:
        srv_a.shutdown(); srv_a.server_close(); repo_a.close()
        srv_b.shutdown(); srv_b.server_close(); repo_b.close()


def test_p255_30_check_v26_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 30
