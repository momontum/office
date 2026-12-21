"""P371–P375: v5.0.0 大版本里程碑 —— 一键可观测性部署 ZIP、摄像头全生命周期时间线、160 端点与 126 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server

import hashlib
import os
import tempfile
import threading
import time
import zipfile

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p371_observability_stack_bundle_zip_integrity():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        with tempfile.TemporaryDirectory() as tmp:
            out_zip = os.path.join(tmp, "obs_stack.zip")
            res = ctrl.export_observability_stack_zip(out_zip, ops_target="192.168.10.50:8765")
            assert res["ok"] is True and res["file_count"] == 7
            raw = open(out_zip, "rb").read()
            assert hashlib.sha256(raw).hexdigest() == res["bundle_sha256"]

            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                assert {"prometheus.yml", "alertmanager.yml", "alertmanager_rules_v4.yml", "grafana_dashboard_v4.json", "docker-compose.observability.yml", "README_DEPLOY.md", "SHA256SUMS.txt"} == names
                assert "192.168.10.50:8765" in zf.read("prometheus.yml").decode("utf-8")
                # 验证内部 SHA256SUMS.txt 每一行都匹配对应文件
                for line in zf.read("SHA256SUMS.txt").decode("utf-8").strip().splitlines():
                    expected_sha, fname = line.split("  ", 1)
                    assert hashlib.sha256(zf.read(fname)).hexdigest() == expected_sha
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p372_camera_lifecycle_timeline_correlates_all_domains():
    assert validate_catalog()["total"] == len(GOVERNANCE_ENDPOINTS) >= 160
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    # 制造一次台账修改、一条关联工单、一次 SLA 升级与一个计划检修窗口
    repo.update_camera(1, {"remark": "timeline_rev_test"})
    repo.create_maintenance_window({"title": "A1例行清灰", "cabinet": "A1-汇集屏柜", "duration_minutes": 30, "auto_silence": False})
    repo.ingest_alertmanager_webhook({
        "status": "firing",
        "alerts": [{"fingerprint": "fp-tl-1", "status": "firing", "labels": {"alertname": "InfraredHotspotCritical", "severity": "critical", "cabinet": "A1-汇集屏柜", "camera_name": "主变1号红外枪机"}}],
    })
    repo.evaluate_alert_escalations(now_epoch=time.time() + 1800.0, dry_run=False)

    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(f"http://{h}:{p}")
        tl = ctrl.get_camera_lifecycle_timeline(1, limit=50)
        assert tl["http_status"] == 200 and tl["ok"] is True
        cnt = tl["counts"]
        assert cnt["ir_samples"] >= 1
        assert cnt["alert_tickets"] >= 1
        assert cnt["sla_escalations"] >= 1
        assert cnt["ledger_revisions"] >= 1
        assert cnt["maintenance_windows"] >= 1
        ev_types = {e["event_type"] for e in tl["timeline"]}
        assert {"ir_sample", "alert_ticket", "sla_escalation", "ledger_revision", "maintenance_window"}.issubset(ev_types)

        assert ctrl.get_camera_lifecycle_timeline(99999)["http_status"] == 404
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p375_126_check_v50_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 126
