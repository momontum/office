"""P220: SQLite 脱敏备份校验、红外抓图诊断引擎、打包契约与 13 项门禁回归测试"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import threading
import urllib.error
import urllib.request

import pytest

from backup_service import verify_backup_zip
from ir_capture_diagnostics import run_capture_diagnostics
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


@pytest.fixture()
def live_server():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    server = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    host, port = server.server_address
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()
    repo.close()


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


def test_p216_sqlite_meta_and_sanitized_backup_export(live_server):
    # 元信息只读查询
    code, _, raw = _http(f"{live_server}/api/v1/backup/sqlite-meta")
    meta = json.loads(raw)
    assert code == 200 and meta["quick_check"] == "ok" and meta["table_counts"]["camera_ledger"] == 3

    # 未登录导出被拦截 (405)
    code, _, _ = _http(f"{live_server}/api/v1/backup/export", method="POST")
    assert code == 405

    # 登录换取 Token 后导出脱敏 ZIP 并校验 SHA-256 与 IP 脱敏
    code, _, raw = _http(f"{live_server}/api/v1/auth/login", method="POST", body={"username": "admin", "password": fixture_secret("admin")})
    token = json.loads(raw)["access_token"]

    code, hdrs, zip_bytes = _http(
        f"{live_server}/api/v1/backup/export?mask_ips=1",
        method="POST",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert code == 200 and "x-backup-sha256" in hdrs
    ver = verify_backup_zip(zip_bytes)
    assert ver["valid"] is True
    assert ver["camera_count"] == 3
    assert all(ip.endswith(".*.*") for ip in ver["sample_ips"])


def test_p217_ir_capture_diagnostics_engine_and_active_probe():
    cameras = [
        {"id": 1, "cabinet": "A1", "channel_no": "CH-01", "camera_name": "红外1", "ip_address": "192.168.10.11", "status": "online"},
        {"id": 2, "cabinet": "A1", "channel_no": "CH-01", "camera_name": "红外2", "ip_address": "bad-ip", "status": "offline"},
    ]
    hotspots = [{"camera_name": "未登记红外9", "cabinet": "Z9", "max_temp_c": 80.0, "threshold_c": 75.0}]
    kb = [{"id": 1, "symptom": "红外相机抓图失败", "solution": "检查 RTSP 554 端口"}]

    # 模拟探测函数：所有端口均不可达
    report = run_capture_diagnostics(
        cameras=cameras,
        hotspots=hotspots,
        kb_articles=kb,
        active_probe=True,
        probe_fn=lambda host, port, timeout: (False, 1.2, "refused"),
    )
    codes = {f["code"] for f in report["findings"]}
    assert report["status"] == "action_required"
    assert {"CAMERA_OFFLINE", "INVALID_CAMERA_IP", "DUPLICATE_CABINET_CHANNEL", "CAPTURE_PORTS_UNREACHABLE", "ORPHAN_HOTSPOT_SOURCE"} <= codes
    assert len(report["recommended_kb"]) == 1


def test_p218_mcp_diagnose_tool_and_rest_endpoint(live_server):
    code, _, raw = _http(f"{live_server}/api/v1/ir/capture-diagnostics")
    assert code == 200 and json.loads(raw)["findings_count"] >= 2

    code, hdrs, _ = _http(f"{live_server}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    sid = hdrs["mcp-session-id"]
    code, _, raw = _http(
        f"{live_server}/mcp",
        method="POST",
        body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "diagnose_ir_capture", "arguments": {"active_probe": False}}},
        headers={"Mcp-Session-Id": sid},
    )
    payload = json.loads(json.loads(raw)["result"]["content"][0]["text"])
    assert code == 200 and payload["checked_cameras"] == 3


def test_p219_packaging_artifacts_exist():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    assert os.path.exists(os.path.join(root, "desktop", "main_app.py"))
    assert os.path.exists(os.path.join(root, "packaging", "momontum_office.spec"))
    assert os.path.exists(os.path.join(root, ".github", "workflows", "build-windows-exe.yml"))


def test_p220_13_check_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >=  13
