"""P256–P260: v2.7.0 定时巡检调度器与日报导出、Alertmanager Webhook 双向工单/静默、Windows 服务脚本与 34 项门禁"""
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
            raise AssertionError(f"Expected {exc_type.__name__}")

    pytest = _DummyPytest()  # type: ignore[assignment]

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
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


def test_p256_patrol_scheduler_reports_and_html_xss_escape():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    # 注入含 HTML 脚本标签的相机备注/名称，验证 HTML 日报严格转义防 XSS
    repo.create_camera({
        "cabinet": "X1-<script>alert(1)</script>",
        "channel_no": "CH-88",
        "camera_name": "测试<img src=x onerror=alert(1)>",
        "ip_address": "192.168.10.88",
        "status": "online",
    })
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        res = ctrl.trigger_patrol_run(driver="simulated", simulate_mode="overtemp")
        assert res["ok"] is True
        run_id = res["run"]["id"]

        with tempfile.TemporaryDirectory() as tmp:
            md_path = ctrl.export_patrol_report(run_id, os.path.join(tmp, "r.md"), fmt="markdown")
            html_path = ctrl.export_patrol_report(run_id, os.path.join(tmp, "r.html"), fmt="html")
            md_txt = open(md_path, encoding="utf-8").read()
            html_txt = open(html_path, encoding="utf-8").read()
            assert "运维定时巡检日报" in md_txt
            assert "<script>" not in html_txt and "&lt;script&gt;" in html_txt

        # 通过 MCP 工具拉取最近巡检日报
        st, hdrs, _ = _http(f"{base}/mcp", "POST", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = hdrs["mcp-session-id"]
        st2, _, raw2 = _http(
            f"{base}/mcp",
            "POST",
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_latest_patrol_report", "arguments": {}}},
            {"Mcp-Session-Id": sid},
        )
        assert st == 200 and st2 == 200 and "运维定时巡检日报" in raw2.decode("utf-8")
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p257_alertmanager_webhook_secret_idempotency_silence_and_ack_lifecycle():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy(), webhook_secret="am-sec-2026")
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        wh = {
            "status": "firing",
            "alerts": [{
                "fingerprint": "fp-live-001",
                "status": "firing",
                "labels": {"alertname": "InfraredHotspotCritical", "severity": "critical", "cabinet": "A1-汇集屏柜", "camera_name": "主变1号红外枪机"},
                "annotations": {"summary": "严重超温 95.0°C"},
            }],
        }
        # 1) 密钥错误应返回 401
        assert _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh, {"X-Alertmanager-Secret": "wrong"})[0] == 401
        # 2) 正确密钥创建工单，重复推送幂等更新不重复建单
        c1, _, r1 = _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh, {"X-Alertmanager-Secret": "am-sec-2026"})
        c2, _, r2 = _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh, {"X-Alertmanager-Secret": "am-sec-2026"})
        assert c1 == 200 and json.loads(r1)["created"] == 1
        assert c2 == 200 and json.loads(r2)["updated"] == 1
        tid = json.loads(r1)["tickets"][0]["id"]

        # 3) 值班员 ack 后，再次收到 firing 不覆盖 acked 状态
        assert ctrl.ack_alert_ticket(tid, action="ack", note="已派单")["ticket"]["status"] == "acked"
        _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh, {"X-Alertmanager-Secret": "am-sec-2026"})
        assert ctrl.list_alert_tickets(status="acked")[0]["id"] == tid

        # 4) Alertmanager 推送 resolved 自动闭环
        wh_res = {"status": "resolved", "alerts": [{**wh["alerts"][0], "status": "resolved"}]}
        c3, _, r3 = _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh_res, {"X-Alertmanager-Secret": "am-sec-2026"})
        assert c3 == 200 and json.loads(r3)["resolved"] == 1
        assert ctrl.list_alert_tickets(status="resolved")[0]["id"] == tid

        # 5) 静默窗口生效验证
        sil = ctrl.create_alert_silence(alertname="CameraLedgerOffline", cabinet="B2", duration_minutes=45, reason="换光模块")
        assert sil["http_status"] == 201
        wh_s = {
            "status": "firing",
            "alerts": [{"fingerprint": "fp-sil-b2", "status": "firing", "labels": {"alertname": "CameraLedgerOffline", "cabinet": "B2-汇集屏柜"}}],
        }
        cs, _, rs = _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh_s, {"X-Alertmanager-Secret": "am-sec-2026"})
        assert cs == 200 and json.loads(rs)["silenced"] == 1
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p260_34_check_v27_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 34
