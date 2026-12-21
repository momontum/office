"""P286–P290: v3.3.0 企业 IM 外发真实接收/限流/死信重放、定时自动脱敏热备滚动保留、Web 抽屉与 58 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from backup_service import verify_backup_zip
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from outbound_notifier import render_channel_payload, validate_webhook_url
from security_headers import SecurityPolicy


def test_p286_outbound_im_templates_live_webhook_ratelimit_and_retry_recovery():
    # 1) 验证三类企业 IM 载荷模板格式
    ev = {"event_type": "ir_overtemp_alert", "severity": "critical", "source": "A1/主变1号", "message": "92.5°C"}
    assert render_channel_payload("wecom", ev)["msgtype"] == "markdown"
    assert render_channel_payload("dingtalk", ev)["msgtype"] == "markdown"
    assert render_channel_payload("feishu", ev)["msg_type"] == "interactive"

    # 2) 验证合法企业 IM 官方域名放行与非法域名拦截
    assert validate_webhook_url("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=123")
    assert validate_webhook_url("https://oapi.dingtalk.com/robot/send?access_token=abc")
    assert validate_webhook_url("https://open.feishu.cn/open-apis/bot/v2/hook/xyz")
    for bad in ("http://169.254.169.254/latest", "https://evil.example.com/hook", "http://qyapi.weixin.qq.com/insecure"):
        raised = False
        try:
            validate_webhook_url(bad)
        except ValueError:
            raised = True
        assert raised, f"Should block {bad}"

    # 3) 启动真实局域网 Webhook 接收器（可控返回 500 模拟宕机 -> 再切回 200 验证重放恢复）
    received = []
    fail_mode = {"fail": False}

    class _MockWebhookHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return
        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            if fail_mode["fail"]:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"downstream error")
                return
            received.append(body)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"errcode":0}')

    mock_srv = HTTPServer(("127.0.0.1", 0), _MockWebhookHandler)
    mh, mp = mock_srv.server_address
    hook_url = f"http://{mh}:{mp}/webhook"
    threading.Thread(target=mock_srv.serve_forever, daemon=True).start()

    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        # 注册指向真实接收器的企业微信通道，限流 2/min
        ch = ctrl.upsert_notification_channel({
            "name": "wuhan-wecom-bot",
            "channel_type": "wecom",
            "webhook_url": hook_url,
            "rate_limit_per_min": 2,
            "min_severity": "warning",
        })
        assert ch["http_status"] == 201
        cid = ch["item"]["id"]

        # 第 1 次正常送达
        r1 = ctrl.trigger_notification_test({"channel_id": cid, "severity": "critical", "message": "超温告警1"})
        assert r1["sent"] == 1 and len(received) == 1 and received[0]["msgtype"] == "markdown"

        # 第 2 次下游 500 -> 进入 retry_pending
        fail_mode["fail"] = True
        r2 = ctrl.trigger_notification_test({"channel_id": cid, "severity": "warning", "message": "超温告警2"})
        assert r2["queued_retry"] == 1

        # 第 3 次触发限流 (rate_limit_per_min=2) -> throttled
        r3 = ctrl.trigger_notification_test({"channel_id": cid, "severity": "warning", "message": "风暴告警3"})
        assert r3["throttled"] == 1

        # 下游恢复 200 -> 触发重放队列恢复发送
        fail_mode["fail"] = False
        rep = ctrl.trigger_notification_test({"retry_pending": True})
        assert rep["processed"] == 1 and rep["recovered"] == 1 and len(received) == 2
    finally:
        srv.shutdown(); srv.server_close(); repo.close()
        mock_srv.shutdown(); mock_srv.server_close()


def test_p287_auto_backup_scheduler_background_tick_and_sha256_integrity():
    with tempfile.TemporaryDirectory(prefix="autobak_v33_") as bdir:
        repo = OpsRepository(":memory:")
        repo.seed_demo_data()
        srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy(), backup_dir=bdir)
        h, p = srv.server_address
        base = f"http://{h}:{p}"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            ctrl = OpsWorkbenchController(base)
            assert ctrl.admin_login("admin", fixture_secret("admin")) is True

            # 启动 1s 自动备份（保留 2 份）并立刻执行 1 次
            r_cfg = ctrl.configure_backup_scheduler({"enabled": True, "interval_sec": 1.0, "keep_last": 2, "run_now": True})
            assert r_cfg["http_status"] == 200 and r_cfg["scheduler"]["running"] is True
            time.sleep(1.35)
            r_stop = ctrl.configure_backup_scheduler({"enabled": False})
            assert r_stop["scheduler"]["running"] is False and r_stop["scheduler"]["total_backups"] >= 2

            st = ctrl.get_backup_scheduler()
            assert 1 <= len(st["backups"]) <= 2
            latest_file = os.path.join(bdir, st["backups"][0]["filename"])
            ver = verify_backup_zip(open(latest_file, "rb").read())
            assert ver["valid"] is True and all("*.*" in ip for ip in ver["sample_ips"])
        finally:
            srv.shutdown(); srv.server_close(); repo.close()


def test_p290_58_check_v33_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 58
