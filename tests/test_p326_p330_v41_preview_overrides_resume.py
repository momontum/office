"""P326–P330: v4.1.0 同步预览会话与哈希防篡改合并、屏柜阈值覆写、分卷断点续传修复与 90 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import base64
import io
import os
import tempfile
import threading
import zipfile

from chunked_backup_service import reassemble_and_verify_chunked_archive
from chunked_resume_service import inspect_chunk_manifest, repair_and_reassemble_chunks
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p326_sync_preview_session_prevents_stale_apply_and_double_apply():
    repo_a = OpsRepository(":memory:")
    repo_a.seed_demo_data()
    repo_a.create_camera({"cabinet": "H1-柜", "channel_no": "CH-1", "camera_name": "同步相机", "ip_address": "192.168.70.1", "status": "online"})
    srv_a = create_test_server(("127.0.0.1", 0), repo=repo_a, policy=SecurityPolicy())
    ha, pa = srv_a.server_address

    repo_b = OpsRepository(":memory:")
    srv_b = create_test_server(("127.0.0.1", 0), repo=repo_b, policy=SecurityPolicy())
    hb, pb = srv_b.server_address

    threading.Thread(target=srv_a.serve_forever, daemon=True).start()
    threading.Thread(target=srv_b.serve_forever, daemon=True).start()
    try:
        ctrl_a = OpsWorkbenchController(f"http://{ha}:{pa}")
        ctrl_b = OpsWorkbenchController(f"http://{hb}:{pb}")
        assert ctrl_a.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl_b.admin_login("admin", fixture_secret("admin")) is True

        with tempfile.TemporaryDirectory() as tmp:
            pkg1 = os.path.join(tmp, "p1.opsync")
            pkg2 = os.path.join(tmp, "p2.opsync")
            assert ctrl_a.export_encrypted_sync(pkg1, passphrase=fixture_secret("sync_sess"), source_node="A")["ok"] is True
            assert ctrl_a.export_encrypted_sync(pkg2, passphrase=fixture_secret("sync_sess"), source_node="A")["ok"] is True

            prev = ctrl_b.create_sync_preview_session(pkg1, passphrase=fixture_secret("sync_sess"))
            assert prev["http_status"] == 201 and prev["status"] == "pending"
            pid = prev["preview_id"]
            assert len(ctrl_b.list_sync_preview_sessions()) == 1

            # 用不同包执行 apply 应被拒绝 (422 ENVELOPE_SHA256_MISMATCH_WITH_PREVIEW)
            mismatch = ctrl_b.apply_sync_preview_session(pid, pkg2, passphrase=fixture_secret("sync_sess"))
            assert mismatch["http_status"] == 422

            # 用原包执行 apply 成功，重复 apply 被拒绝 (422 SYNC_PREVIEW_ALREADY_APPLIED)
            ok_apply = ctrl_b.apply_sync_preview_session(pid, pkg1, passphrase=fixture_secret("sync_sess"))
            assert ok_apply["http_status"] == 200 and ok_apply["status"] == "applied"
            dup_apply = ctrl_b.apply_sync_preview_session(pid, pkg1, passphrase=fixture_secret("sync_sess"))
            assert dup_apply["http_status"] == 422
    finally:
        srv_a.shutdown(); srv_a.server_close(); repo_a.close()
        srv_b.shutdown(); srv_b.server_close(); repo_b.close()


def test_p327_cabinet_threshold_override_and_remove():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        ov = ctrl.set_cabinet_threshold_override("A1", 88.0, reason="变压器重载")
        assert ov["http_status"] == 201 and ov["override"]["threshold_c"] == 88.0
        assert len(ctrl.list_cabinet_threshold_overrides()) == 1

        rem = ctrl.remove_cabinet_threshold_override("A1")
        assert rem["http_status"] == 200 and rem["removed"] is True
        assert len(ctrl.list_cabinet_threshold_overrides()) == 0
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p328_chunked_resume_detects_missing_part_and_repairs():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        with tempfile.TemporaryDirectory() as tmp:
            arc = os.path.join(tmp, "chunks.zip")
            exp = ctrl.export_chunked_backup(arc, chunk_size_kb=1)
            assert int(exp["parts"]) >= 2

            # 删除 parts/part_0001.bin 模拟传输丢片
            missing_arc = os.path.join(tmp, "missing.zip")
            removed_bytes = b""
            buf = io.BytesIO()
            with zipfile.ZipFile(arc, "r") as zin, zipfile.ZipFile(buf, "w") as zout:
                for name in zin.namelist():
                    data = zin.read(name)
                    if name == "parts/part_0001.bin":
                        removed_bytes = data
                        continue
                    zout.writestr(name, data)
            open(missing_arc, "wb").write(buf.getvalue())

            insp = ctrl.resume_chunked_backup(missing_arc, inspect_only=True)
            assert insp["resume_needed"] is True and insp["missing_indices"] == [1]

            rep = ctrl.resume_chunked_backup(missing_arc, patch_parts={1: removed_bytes}, inspect_only=False)
            assert rep["http_status"] == 200 and rep["valid"] is True and rep["patched_indices"] == [1]
            assert rep["source_sha256"] == exp["source_sha256"]
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p330_90_check_v41_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 90
