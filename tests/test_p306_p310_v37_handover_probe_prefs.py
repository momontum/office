from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import os

import sqlite3
import tempfile
import threading

from camera_probe_service import batch_probe_cameras
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def test_p306_shift_handover_auto_inherits_tickets_windows_and_alerts():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    repo.create_maintenance_window({"title": "A1检修", "cabinet": "A1", "duration_minutes": 60, "auto_silence": False})
    repo.ingest_alertmanager_webhook({
        "status": "firing",
        "alerts": [{"fingerprint": "fp-h-1", "status": "firing", "labels": {"alertname": "InfraredHotspotCritical", "cabinet": "A1-汇集屏柜"}}],
    })

    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("operator", fixture_secret("operator")) is True

        created = ctrl.create_shift_handover(shift_name="早班->中班", incoming_actor="operator", summary_note="注意主变1号")
        assert created["http_status"] == 201
        hov = created["handover"]
        assert hov["carried_tickets_count"] == 1
        assert hov["carried_windows_count"] == 1
        assert hov["carried_alerts_count"] >= 1

        acked = ctrl.acknowledge_shift_handover(hov["id"], note="中班已核对")
        assert acked["http_status"] == 200 and acked["handover"]["status"] == "acknowledged"
        assert len(ctrl.list_shift_handovers()) == 1
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p307_batch_camera_probe_and_apply_status_rollback_safety():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE camera_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, cabinet TEXT, channel_no TEXT, camera_name TEXT, ip_address TEXT, status TEXT, remark TEXT, custom_attrs_json TEXT DEFAULT '{}', deleted_at TEXT DEFAULT NULL)")
    conn.executemany(
        "INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status) VALUES (?,?,?,?,?)",
        [
            ("A1", "CH-1", "可达相机", "10.0.0.1", "offline"),
            ("A1", "CH-2", "不可达相机", "10.0.0.2", "online"),
        ],
    )
    conn.commit()

    def fake_probe(host, port, timeout):
        if host == "10.0.0.1" and port == 554:
            return True, 2.5, "open"
        return False, 1.0, "refused"

    res = batch_probe_cameras(conn, ports=(554, 8000), apply_status=True, probe_fn=fake_probe)
    assert res["online_detected"] == 1 and res["offline_detected"] == 1 and res["updated_count"] == 2
    statuses = {r["camera_name"]: r["status"] for r in conn.execute("SELECT camera_name, status FROM camera_ledger").fetchall()}
    assert statuses == {"可达相机": "online", "不可达相机": "offline"}
    conn.close()


def test_p308_ui_preferences_persistence_and_validation():
    repo = OpsRepository(":memory:")
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = os.path.join(tmp, "pref.json")
            res = ctrl.update_ui_preferences(locale="en-US", theme="dark", config_path=cfg_file)
            assert res["http_status"] == 200 and res["locale"] == "en-US" and res["theme"] == "dark"
            assert ctrl.update_ui_preferences(locale="fr-FR", config_path=cfg_file)["http_status"] == 422
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p310_74_check_v37_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 74
