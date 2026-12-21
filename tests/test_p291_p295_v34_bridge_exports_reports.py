"""P291–P295: v3.4.0 告警总线异步自动外发联动、台账/红外 CSV 导出回导兼容、屏柜联合报表与 62 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from ledger_import_service import preview_csv_import
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p291_realtime_alert_hub_auto_dispatches_to_outbound_im_webhook():
    received = []
    got_ev = threading.Event()

    class _Receiver(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return
        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            received.append(json.loads(self.rfile.read(ln).decode("utf-8")))
            got_ev.set()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

    mock_srv = HTTPServer(("127.0.0.1", 0), _Receiver)
    mh, mp = mock_srv.server_address
    hook_url = f"http://{mh}:{mp}/wecom-hook"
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

        # 1) 注册启用态企业微信外发通道
        ch = ctrl.upsert_notification_channel({
            "name": "auto-bridge-wecom",
            "channel_type": "wecom",
            "webhook_url": hook_url,
            "min_severity": "warning",
            "rate_limit_per_min": 20,
        })
        assert ch["http_status"] == 201

        # 2) 通过抓图触发一次严重超温 -> RealtimeAlertHub 自动异步桥接至 Webhook 接收器
        cap = ctrl.run_ir_capture(1, driver="simulated", simulate_mode="overtemp", simulate_temp_c=93.8)
        assert cap["ok"] is True
        assert got_ev.wait(timeout=3.0) is True
        srv.alert_bridge.flush(timeout_sec=2.0)

        assert len(received) >= 1
        assert received[0]["msgtype"] == "markdown"
        assert "93.8" in received[0]["markdown"]["content"]
        assert ctrl.get_notification_bridge()["bridge"]["dispatched_events"] >= 1

        # 3) 关闭桥接后再触发告警不再外发
        assert ctrl.configure_notification_bridge(enabled=False)["bridge"]["enabled"] is False
        prev_cnt = len(received)
        ctrl.run_ir_capture(1, driver="simulated", simulate_mode="overtemp", simulate_temp_c=95.0)
        time.sleep(0.15)
        assert len(received) == prev_cnt
    finally:
        srv.shutdown(); srv.server_close(); repo.close()
        mock_srv.shutdown(); mock_srv.server_close()


def test_p292_csv_exports_roundtrip_compat_and_cabinet_summary_report():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        with tempfile.TemporaryDirectory() as tmp:
            cam_csv = os.path.join(tmp, "cams.csv")
            ir_csv = os.path.join(tmp, "ir.csv")
            ctrl.export_cameras_csv(cam_csv)
            ctrl.export_ir_hotspots_csv(ir_csv)

            cam_bytes = open(cam_csv, "rb").read()
            assert cam_bytes.startswith(b"\xef\xbb\xbf")
            # 导出的台账 CSV 保留自定义扩展列且固定“备注”置尾，可直接通过导入引擎预校验！
            rep = preview_csv_import(cam_bytes)
            assert rep.valid is True
            assert rep.headers[-1] == "备注"
            assert "安装高度" in rep.custom_fields and "发射率" in rep.custom_fields
            assert rep.total_rows == 3

            ir_bytes = open(ir_csv, "rb").read()
            assert ir_bytes.startswith(b"\xef\xbb\xbf")
            assert "82.60" in ir_bytes.decode("utf-8-sig")

        # 屏柜联合汇总报表（JSON / CSV / Markdown）
        j_rep = ctrl.fetch_cabinet_summary_report(fmt="json")
        assert j_rep["ok"] is True and j_rep["cabinet_count"] >= 2
        a1 = next(c for c in j_rep["cabinets"] if c["cabinet"] == "A1-汇集屏柜")
        assert a1["total_cameras"] == 2 and a1["offline_cameras"] == 1 and a1["max_temp_c"] == 82.6 and a1["health_status"] == "critical"

        csv_rep = ctrl.fetch_cabinet_summary_report(fmt="csv")
        assert csv_rep.startswith(b"\xef\xbb\xbf") and "A1-汇集屏柜" in csv_rep.decode("utf-8-sig")
        md_rep = ctrl.fetch_cabinet_summary_report(fmt="markdown").decode("utf-8")
        assert "# 按汇集屏柜台账与红外测温联合统计报表" in md_rep and "A1-汇集屏柜" in md_rep
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p295_62_check_v34_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 62
