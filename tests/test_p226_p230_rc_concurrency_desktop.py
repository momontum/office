"""P230: 全功能桌面控制器 CRUD/热备、SQLite WAL 高并发读写压测与 RC 发布文档/门禁回归"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import os
import tempfile
import threading

import pytest

from backup_service import verify_backup_zip
from concurrency_stress import run_mixed_concurrency_benchmark
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


@pytest.fixture()
def file_backed_live_server():
    """使用真实文件型 SQLite + WAL 模式，贴近 Windows 10 桌面部署并发场景。"""
    with tempfile.TemporaryDirectory(prefix="ops_rc_db_") as tmpdir:
        db_file = os.path.join(tmpdir, "ops_rc.sqlite3")
        repo = OpsRepository(db_file)
        repo.seed_demo_data()
        server = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
        host, port = server.server_address
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://{host}:{port}", tmpdir
        server.shutdown()
        server.server_close()
        repo.close()


def test_p226_p227_desktop_controller_full_crud_kb_and_backup(file_backed_live_server):
    base_url, tmpdir = file_backed_live_server
    ctrl = OpsWorkbenchController(base_url)

    assert ctrl.is_admin_authenticated is False
    assert ctrl.admin_login("admin", fixture_secret("admin")) is True
    assert ctrl.is_admin_authenticated is True

    # Camera CRUD
    c_res = ctrl.create_camera({
        "cabinet": "E1-汇集屏柜",
        "channel_no": "CH-21",
        "camera_name": "桌面新增红外相机",
        "ip_address": "192.168.20.21",
        "status": "online",
        "remark": "P226桌面测试",
    })
    assert c_res["http_status"] == 201
    cid = c_res["item"]["id"]

    u_res = ctrl.update_camera(cid, {"status": "offline", "remark": "桌面已更新"})
    assert u_res["http_status"] == 200 and u_res["item"]["status"] == "offline"
    assert any(c["id"] == cid for c in ctrl.list_cameras(cabinet="E1", status="offline"))

    d_res = ctrl.delete_camera(cid)
    assert d_res["http_status"] == 200
    assert not any(c["id"] == cid for c in ctrl.list_cameras(cabinet="E1"))

    # KB CRUD
    k_res = ctrl.create_kb_article("桌面测试现象", "桌面测试解决步骤", "desktop")
    assert k_res["http_status"] == 201
    kid = k_res["item"]["id"]
    assert len(ctrl.list_kb_articles("桌面测试")) == 1
    assert ctrl.archive_kb_article(kid)["http_status"] == 200
    assert len(ctrl.list_kb_articles("桌面测试")) == 0

    # 脱敏热备 ZIP 导出与校验
    zip_out = os.path.join(tmpdir, "rc_backup.zip")
    b_res = ctrl.export_sanitized_backup(zip_out, mask_ips=True)
    assert b_res["ok"] is True and os.path.exists(zip_out)
    with open(zip_out, "rb") as f:
        ver = verify_backup_zip(f.read())
    assert ver["valid"] is True

    # 抓图诊断 + 管理员登出
    diag = ctrl.run_capture_diagnostics(active_probe=False)
    assert diag["ok"] is True and diag["checked_cameras"] >= 3
    assert ctrl.admin_logout() is True
    assert ctrl.is_admin_authenticated is False


def test_p228_sqlite_wal_high_concurrency_zero_lock_errors(file_backed_live_server):
    base_url, _ = file_backed_live_server
    ctrl = OpsWorkbenchController(base_url)
    assert ctrl.admin_login("admin", fixture_secret("admin")) is True

    bench = run_mixed_concurrency_benchmark(
        base_url,
        admin_token=ctrl.bearer_token or "",
        workers=12,
        total_requests=96,
    )
    assert bench["passed"] is True, f"Concurrency errors: {bench['errors_sample']}"
    assert bench["error_count"] == 0
    assert bench["p95_ms"] < 500.0


def test_p229_p230_18_check_rc_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >=  18
