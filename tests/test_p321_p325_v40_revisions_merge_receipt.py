"""P321–P325: v4.0.0 台账快照历史与原子回滚、联邦冲突合并策略与回执、122 端点与 86 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import os
import tempfile
import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p321_ledger_revision_history_and_atomic_rollback():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        orig_cams = {c["id"]: c for c in ctrl.list_cameras()}
        orig_ip = orig_cams[1]["ip_address"]

        # 修改 #1 相机并记录快照，再执行回滚恢复原 IP
        assert ctrl.update_camera(1, {"ip_address": "192.168.10.250", "remark": "误改"})["http_status"] == 200
        revs = ctrl.list_ledger_revisions(camera_id=1)
        assert len(revs) >= 1 and revs[0]["op"] == "update"

        rb = ctrl.rollback_ledger_revision(revs[0]["id"])
        assert rb["http_status"] == 200 and rb["camera"]["ip_address"] == orig_ip
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p322_federation_merge_strategies_and_receipt_sha256():
    repo_a = OpsRepository(":memory:")
    repo_a.seed_demo_data()
    repo_a._conn.execute("UPDATE camera_ledger SET ip_address=?, status=? WHERE id=?", ("192.168.10.222", "online", 2))
    repo_a._conn.commit()
    srv_a = create_test_server(("127.0.0.1", 0), repo=repo_a, policy=SecurityPolicy())
    ha, pa = srv_a.server_address

    repo_b = OpsRepository(":memory:")
    repo_b.seed_demo_data()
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
            pkg = os.path.join(tmp, "m.opsync")
            assert ctrl_a.export_encrypted_sync(pkg, passphrase=fixture_secret("merge_pass"), source_node="site-A")["ok"] is True

            # local_wins 保留站点 B 原 IP 192.168.10.12
            m1 = ctrl_b.merge_encrypted_sync(pkg, passphrase=fixture_secret("merge_pass"), strategy="local_wins")
            assert m1["http_status"] == 200 and m1["skipped_conflict"] == 1 and len(m1["receipt_sha256"]) == 64
            cam2_b = next(c for c in ctrl_b.list_cameras() if c["id"] == 2)
            assert cam2_b["ip_address"] == "192.168.10.12"

            # remote_wins 应用站点 A 新 IP 192.168.10.222
            m2 = ctrl_b.merge_encrypted_sync(pkg, passphrase=fixture_secret("merge_pass"), strategy="remote_wins")
            assert m2["http_status"] == 200 and m2["updated"] >= 1
            cam2_b2 = next(c for c in ctrl_b.list_cameras() if c["id"] == 2)
            assert cam2_b2["ip_address"] == "192.168.10.222"

            # 摘要端点验证
            dig_sum = ctrl_b.get_ops_digest_summary()
            assert "health_score" in dig_sum and "markdown" not in dig_sum
    finally:
        srv_a.shutdown(); srv_a.server_close(); repo_a.close()
        srv_b.shutdown(); srv_b.server_close(); repo_b.close()


def test_p325_86_check_v40_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 86
