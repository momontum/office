"""P401–P405: v5.6.0 告警自动触发 Runbook 排障、汇集屏柜 SLA/MTTR 报表、统一五调度器总览、190端点与150项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import threading
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import GOVERNANCE_ENDPOINTS, validate_catalog
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p401_runbook_auto_triggers_idempotency_and_rbac():
    assert validate_catalog()["total"] == len(GOVERNANCE_ENDPOINTS) >= 190
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    repo.ingest_alertmanager_webhook({
        "status": "firing",
        "alerts": [{
            "fingerprint": "fp-rb-auto-1",
            "status": "firing",
            "labels": {"alertname": "InfraredHotspotCritical", "severity": "critical", "cabinet": "A1-汇集屏柜", "camera_name": "主变1号红外枪机"},
        }],
    })
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl_op = OpsWorkbenchController(base)
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True
        # operator 不可增删自动触发规则 (403)
        assert ctrl_op.upsert_runbook_auto_trigger({"rule_name": "X", "alertname_pattern": "Y"})["http_status"] == 403

        # 干跑预检不写入执行记录
        dry = ctrl_op.evaluate_runbook_auto_triggers(dry_run=True)
        assert dry["dry_run"] is True and dry["triggered_count"] == 1

        # 正式触发生成 Runbook 执行记录，二次扫描幂等跳过
        ev1 = ctrl_op.evaluate_runbook_auto_triggers(dry_run=False)
        assert ev1["triggered_count"] == 1 and ev1["triggered"][0]["execution_id"] >= 1
        ev2 = ctrl_op.evaluate_runbook_auto_triggers(dry_run=False)
        assert ev2["triggered_count"] == 0 and ev2["skipped_already_triggered"] == 1

        # admin 增删规则与 422 校验
        ctrl_ad = OpsWorkbenchController(base)
        assert ctrl_ad.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl_ad.upsert_runbook_auto_trigger({"rule_name": "bad", "alertname_pattern": "X", "severity": "invalid"})["http_status"] == 422
        added = ctrl_ad.upsert_runbook_auto_trigger({"rule_name": "自定义规则", "alertname_pattern": "CustomAlert", "severity": "warning"})
        assert added["http_status"] == 201
        rid = added["rule"]["id"]
        assert ctrl_ad.delete_runbook_auto_trigger(rid)["http_status"] == 200
        assert ctrl_ad.delete_runbook_auto_trigger(rid)["http_status"] == 404
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p402_p403_cabinet_sla_mttr_schedulers_and_web_drawer():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    # 制造一条 30 分钟后解决的工单以精准校验 MTTR = 30.0 分钟
    repo._conn.execute(
        "INSERT INTO alert_tickets(fingerprint, alertname, severity, cabinet, camera_name, summary, status, labels_json, created_at, updated_at, resolved_at) "
        "VALUES ('fp-mttr-1','InfraredHotspotWarning','warning','B2-汇集屏柜','配电室热成像01','done','resolved','{}','2026-12-20T01:00:00Z','2026-12-20T01:30:00Z','2026-12-20T01:30:00Z')"
    )
    repo._conn.commit()

    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        rep = ctrl.get_cabinet_sla_report(fmt="json")
        assert rep["cabinet_count"] >= 2 and rep["overall_mttr_minutes"] == 30.0
        b2 = next(i for i in rep["items"] if i["cabinet"] == "B2-汇集屏柜")
        assert b2["availability_pct"] == 100.0 and b2["mttr_minutes"] == 30.0 and b2["sla_grade"] == "A"

        md = ctrl.get_cabinet_sla_report(fmt="markdown").decode("utf-8")
        assert "# 汇集屏柜 SLA 可用率与工单 MTTR 统计报表" in md
        csv_raw = ctrl.get_cabinet_sla_report(fmt="csv")
        assert csv_raw.startswith(b"\xef\xbb\xbf") and "B2-汇集屏柜" in csv_raw.decode("utf-8-sig")

        sched = ctrl.get_system_schedulers_overview()
        assert sched["total_schedulers"] == 5 and "report_archive" in sched["schedulers"]

        with urllib.request.urlopen(f"{base}/dashboard", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert "cabinet-sla-drawer" in html and "openCabinetSlaDrawer()" in html
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p405_150_check_v56_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 150
