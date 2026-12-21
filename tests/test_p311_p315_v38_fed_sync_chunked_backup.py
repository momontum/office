"""P311–P315: v3.8.0 联邦周期同步调度、分卷备份导出与篡改校验、桌面 Tab 8 与 78 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import io
import json
import os
import tempfile
import threading
import time
import zipfile

from chunked_backup_service import reassemble_and_verify_chunked_archive
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p311_federation_sync_scheduler_background_and_snapshots():
    repo_a = OpsRepository(":memory:")
    repo_a.seed_demo_data()
    srv_a = create_test_server(("127.0.0.1", 0), repo=repo_a, policy=SecurityPolicy())
    ha, pa = srv_a.server_address
    url_a = f"http://{ha}:{pa}"
    threading.Thread(target=srv_a.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(url_a)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl.register_federation_node("主站-A", url_a, "武汉")["http_status"] == 201

        r_on = ctrl.configure_federation_sync({"enabled": True, "interval_sec": 1.0, "keep_snapshots": 3, "run_now": True})
        assert r_on["http_status"] == 200 and r_on["scheduler"]["running"] is True
        time.sleep(1.35)
        r_off = ctrl.configure_federation_sync({"enabled": False})
        assert r_off["scheduler"]["running"] is False and r_off["scheduler"]["total_syncs"] >= 2

        st = ctrl.get_federation_sync_status()
        assert 1 <= len(st["snapshots"]) <= 3
    finally:
        srv_a.shutdown(); srv_a.server_close(); repo_a.close()


def test_p312_chunked_backup_export_reassemble_and_part_tamper_detection():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        with tempfile.TemporaryDirectory() as tmp:
            arc_path = os.path.join(tmp, "chunked.zip")
            exp = ctrl.export_chunked_backup(arc_path, chunk_size_kb=1, mask_ips=True)
            assert exp["ok"] is True and int(exp["parts"]) >= 2

            ver = ctrl.verify_chunked_backup(arc_path)
            assert ver["http_status"] == 200 and ver["valid"] is True and ver["source_sha256"] == exp["source_sha256"]

            # 篡改分片 0 的内容后必须检出 PART_SHA256_MISMATCH
            tampered_path = os.path.join(tmp, "tampered.zip")
            buf = io.BytesIO()
            with zipfile.ZipFile(arc_path, "r") as zin, zipfile.ZipFile(buf, "w") as zout:
                for name in zin.namelist():
                    data = zin.read(name)
                    if name == "parts/part_0000.bin":
                        data = b"CORRUPTED" + data[9:]
                    zout.writestr(name, data)
            open(tampered_path, "wb").write(buf.getvalue())
            bad = ctrl.verify_chunked_backup(tampered_path)
            assert bad["http_status"] == 422 and str(bad.get("error", "")).startswith("PART_SHA256_MISMATCH")
            assert reassemble_and_verify_chunked_archive(buf.getvalue())["valid"] is False
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p315_78_check_v38_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 78
