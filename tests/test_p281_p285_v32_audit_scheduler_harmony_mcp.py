"""P281–P285: v3.2.0 SQLite 审计持久化重启保留与 CSV 导出、巡检调度器热配置、鸿蒙 MCP 助手与 54 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request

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


def test_p281_audit_logs_persist_across_restart_and_export_csv():
    with tempfile.TemporaryDirectory(prefix="audit_persist_") as tmp:
        db_file = os.path.join(tmp, "audit_ops.sqlite3")

        # 第一次启动：执行登录与新增点位产生审计记录
        repo1 = OpsRepository(db_file)
        srv1 = create_test_server(("127.0.0.1", 0), repo=repo1, policy=SecurityPolicy())
        h1, p1 = srv1.server_address
        base1 = f"http://{h1}:{p1}"
        threading.Thread(target=srv1.serve_forever, daemon=True).start()
        try:
            ctrl1 = OpsWorkbenchController(base1)
            assert ctrl1.admin_login("admin", fixture_secret("admin")) is True
            assert ctrl1.create_camera({
                "cabinet": "AUD-屏柜",
                "channel_no": "CH-01",
                "camera_name": "审计持久化验证相机",
                "ip_address": "192.168.88.1",
            })["http_status"] == 201
        finally:
            srv1.shutdown(); srv1.server_close(); repo1.close()

        # 第二次重启加载同一 SQLite 文件：重启前的 cameras.create 审计记录仍在，且支持过滤与 CSV 导出
        repo2 = OpsRepository(db_file)
        srv2 = create_test_server(("127.0.0.1", 0), repo=repo2, policy=SecurityPolicy())
        h2, p2 = srv2.server_address
        base2 = f"http://{h2}:{p2}"
        threading.Thread(target=srv2.serve_forever, daemon=True).start()
        try:
            st, _, raw = _http(f"{base2}/api/v1/governance/audit-logs?action=cameras.create")
            items = json.loads(raw)["items"]
            assert st == 200 and len(items) == 1 and items[0]["detail"] == "审计持久化验证相机"

            ctrl2 = OpsWorkbenchController(base2)
            assert ctrl2.admin_login("admin", fixture_secret("admin")) is True
            csv_out = os.path.join(tmp, "audit_export.csv")
            ctrl2.export_audit_logs_csv(csv_out, action="cameras.create")
            raw_bytes = open(csv_out, "rb").read()
            assert raw_bytes.startswith(b"\xef\xbb\xbf")
            assert "审计持久化验证相机" in raw_bytes.decode("utf-8-sig")
        finally:
            srv2.shutdown(); srv2.server_close(); repo2.close()


def test_p282_patrol_scheduler_hot_config_and_background_tick():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # operator 角色有权启停周期巡检，viewer 无权 (403)
        ctrl_v = OpsWorkbenchController(base)
        assert ctrl_v.admin_login("viewer", fixture_secret("viewer")) is True
        assert ctrl_v.configure_patrol_scheduler(enabled=True, interval_sec=1.0)["http_status"] == 403

        ctrl_op = OpsWorkbenchController(base)
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True
        # 非法间隔拒绝 (422)
        assert ctrl_op.configure_patrol_scheduler(interval_sec=0.1)["http_status"] == 422
        assert ctrl_op.configure_patrol_scheduler(default_driver="unknown_drv")["http_status"] == 422

        # 开启 1 秒周期巡检，等待至少自动触发 1 轮后关闭
        r_on = ctrl_op.configure_patrol_scheduler(enabled=True, interval_sec=1.0, default_driver="simulated")
        assert r_on["http_status"] == 200 and r_on["scheduler"]["running"] is True
        time.sleep(1.35)
        r_off = ctrl_op.configure_patrol_scheduler(enabled=False)
        assert r_off["http_status"] == 200 and r_off["scheduler"]["running"] is False
        assert r_off["scheduler"]["total_runs"] >= 1
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p285_54_check_v32_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 54
