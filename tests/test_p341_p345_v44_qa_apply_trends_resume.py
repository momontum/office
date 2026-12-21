"""P341–P345: v4.4.0 质量补录一键入库、联邦同步趋势、分卷续传状态留存、139 端点与 102 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import io
import json
import os
import tempfile
import threading
import zipfile

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p341_qa_orphan_batch_apply_dry_run_and_commit():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    repo.record_ir_sample({"camera_name": "待补录红外A", "cabinet": "K1", "max_temp_c": 61.0})
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        before_cnt = len(ctrl.list_cameras())
        dry = ctrl.apply_quality_remediation_drafts(dry_run=True)
        assert dry["dry_run"] is True and dry["candidates_count"] >= 1 and len(ctrl.list_cameras()) == before_cnt

        applied = ctrl.apply_quality_remediation_drafts(dry_run=False)
        assert applied["dry_run"] is False and applied["inserted_count"] >= 1
        assert any(c["camera_name"] == "待补录红外A" for c in ctrl.list_cameras())

        # 二次执行应跳过已入账点位
        second = ctrl.apply_quality_remediation_drafts(dry_run=False)
        assert second["inserted_count"] == 0 and second["skipped_count"] == second["candidates_count"]
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p342_p343_federation_trends_and_chunk_resume_states_persisted():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        ctrl.register_federation_node("n-main", base, "武汉")
        ctrl.configure_federation_sync({"enabled": False, "run_now": True})

        tr = ctrl.get_federation_sync_trends()
        assert tr["snapshot_count"] == 1 and tr["stability"] == "healthy"

        with tempfile.TemporaryDirectory() as tmp:
            arc = os.path.join(tmp, "c.zip")
            exp = ctrl.export_chunked_backup(arc, chunk_size_kb=1)
            # 触发一次修复调用写入 chunk_resume_states
            buf = io.BytesIO()
            removed = b""
            with zipfile.ZipFile(arc, "r") as zin, zipfile.ZipFile(buf, "w") as zout:
                for name in zin.namelist():
                    data = zin.read(name)
                    if name == "parts/part_0000.bin":
                        removed = data
                        continue
                    zout.writestr(name, data)
            bad_arc = os.path.join(tmp, "bad.zip")
            open(bad_arc, "wb").write(buf.getvalue())
            rep = ctrl.resume_chunked_backup(bad_arc, patch_parts={0: removed})
            assert rep["valid"] is True

        states = ctrl.list_chunk_resume_states()
        assert states["total"] == 1 and states["items"][0]["patched_count"] == 1 and states["items"][0]["status"] == "verified"

        cm = ctrl.get_capabilities_matrix()
        assert cm["endpoints"]["total"] == 200 and cm["mcp"]["tools"] == 38
        _ = exp
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p345_102_check_v44_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 102
