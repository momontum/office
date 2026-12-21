"""P391–P395: v5.4.0 运维报告自动归档检索、摄像头批量标签管理/按标签测活与导出、180端点与142项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import os
import tempfile
import threading

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p391_ops_report_archives_auto_build_and_search():
    assert validate_catalog()["total"] == len(GOVERNANCE_ENDPOINTS) >= 180
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("operator", fixture_secret("operator")) is True

        # 自动归档 ops_digest 与 firmware_plan
        a1 = ctrl.create_report_archive({"report_type": "ops_digest", "period_label": "2026-12-白班"})
        assert a1["http_status"] == 201 and len(a1["archive"]["sha256"]) == 64
        assert "全量运维合集报告" in a1["archive"]["content_md"]

        a2 = ctrl.create_report_archive({"report_type": "firmware_plan", "period_label": "2026-12-整改"})
        assert a2["http_status"] == 201 and "固件与配置基线" in a2["archive"]["content_md"]

        # 非法类型返回 422
        assert ctrl.create_report_archive({"report_type": "invalid_type", "title": "x", "content_md": "y"})["http_status"] == 422

        # 按类型与关键词检索
        found = ctrl.list_report_archives(report_type="ops_digest", query="白班")
        assert len(found) == 1 and found[0]["id"] == a1["archive"]["id"]

        detail = ctrl.get_report_archive(a1["archive"]["id"])
        assert detail["http_status"] == 200 and detail["archive"]["sha256"] == a1["archive"]["sha256"]
        assert ctrl.get_report_archive(99999)["http_status"] == 404
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p392_camera_tags_add_replace_remove_probe_and_csv():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("operator", fixture_secret("operator")) is True

        # 批量打标
        r1 = ctrl.batch_update_camera_tags(camera_ids=[1, 2], tags=["主变核心", "冬保重点"], mode="add")
        assert r1["http_status"] == 200 and r1["affected_cameras"] == 2 and r1["applied_links"] == 4

        # 筛选标签
        s1 = ctrl.list_camera_tags(tag_filter="主变核心")
        assert s1["total_tags"] == 2 and len(s1["matched_cameras"]) == 2

        # 按标签批量测活与 CSV 导出
        pr = ctrl.probe_cameras_by_tag("主变核心", ports=[554], timeout_sec=0.05, apply_status=False)
        assert pr["http_status"] == 200 and pr["total_probed"] == 2

        with tempfile.TemporaryDirectory() as tmp:
            out_csv = os.path.join(tmp, "tag_export.csv")
            ctrl.export_cameras_by_tag_csv("主变核心", out_csv)
            raw = open(out_csv, "rb").read()
            assert raw.startswith(b"\xef\xbb\xbf") and "主变核心" in raw.decode("utf-8-sig")

        # replace 替换相机 2 标签并验证 remove
        r2 = ctrl.batch_update_camera_tags(camera_ids=[2], tags=["备用巡视"], mode="replace")
        assert r2["removed_links"] == 2 and r2["applied_links"] == 1
        assert len(ctrl.list_camera_tags(tag_filter="主变核心")["matched_cameras"]) == 1

        r3 = ctrl.batch_update_camera_tags(camera_ids=[1], tags=["冬保重点"], mode="remove")
        assert r3["removed_links"] == 1
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p395_142_check_v54_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 142
