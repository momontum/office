"""P427: lifecycle scope, filter-before-limit, and desktop response safety."""
import unittest
from unittest.mock import patch

from desktop.main_app import start_embedded_server
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import export_openapi_spec


class CameraTimelineTest(unittest.TestCase):
    def setUp(self):
        self.server, self.repo, self.worker = start_embedded_server(port=0, db_path=":memory:", seed_demo=False)
        self.ctrl = OpsWorkbenchController(f"http://127.0.0.1:{self.server.server_port}")
        self.camera = self.repo.create_camera({"cabinet":"A10", "channel_no":"01", "camera_name":"Thermal", "ip_address":"192.0.2.1"})
        self.cid = self.camera["id"]
        with self.repo._lock:
            conn = self.repo._conn
            for cabinet, temp in (("A10", 77), ("A1", 99), ("B", 100)):
                conn.execute("INSERT INTO ir_hotspots(camera_name,cabinet,max_temp_c,threshold_c,sampled_at) VALUES (?,?,?,?,?)",
                             ("Thermal", cabinet, temp, 75, "2026-12-25T09:00:00Z"))
            for i, (cab, name) in enumerate((("A10","Thermal"),("A10",""),("A1","Thermal"),("A10","Other"),("","Thermal"))):
                conn.execute("INSERT INTO alert_tickets(fingerprint,alertname,cabinet,camera_name,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                             (f"fp{i}", f"Alert{i}", cab, name, "2026-12-24T09:00:00Z", "2026-12-24T09:00:00Z"))
            for ticket_id in (1, 3):
                conn.execute("INSERT INTO alert_escalation_logs(ticket_id,alertname,severity,target_channel,escalated_at) VALUES (?,?,?,?,?)",
                             (ticket_id, "Alarm", "critical", "local", "2026-12-26T09:00:00Z"))
            conn.commit()
        self.repo.create_maintenance_window({"title":"correct","cabinet":"A10","duration_minutes":30,"auto_silence":False})
        self.repo.create_maintenance_window({"title":"wrong","cabinet":"A1","duration_minutes":30,"auto_silence":False})
        self.repo.update_camera(self.cid, {"remark":"revision"})

    def tearDown(self):
        self.server.shutdown()
        self.worker.join(5)
        self.server.server_close()
        self.repo.close()

    def test_all_domains_and_scope(self):
        result = self.ctrl.fetch_camera_timeline(self.cid, 100)
        events = result["timeline"]
        groups = {kind: [e for e in events if e["event_type"] == kind] for kind in
                  ("ir_sample", "alert_ticket", "sla_escalation", "ledger_revision", "maintenance_window")}
        self.assertEqual(len(groups["ir_sample"]), 1)
        self.assertEqual(groups["ir_sample"][0]["detail"]["max_temp_c"], 77)
        self.assertEqual({e["ref_id"] for e in groups["alert_ticket"]}, {1, 2})
        self.assertEqual([e["detail"]["ticket_id"] for e in groups["sla_escalation"]], [1])
        self.assertEqual(len(groups["ledger_revision"]), 1)
        self.assertEqual([e["detail"]["title"] for e in groups["maintenance_window"]], ["correct"])

    def test_filter_before_global_limit_and_old_ticket_escalation(self):
        # The SLA event belongs to ticket 1, older than the newest scoped ticket 2.
        for kind in ("ir_sample", "alert_ticket", "sla_escalation", "ledger_revision", "maintenance_window"):
            events = self.ctrl.fetch_camera_timeline(self.cid, 1, kind)["timeline"]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["event_type"], kind)
        self.assertEqual(self.ctrl.fetch_camera_timeline(self.cid, 1, "sla_escalation")["timeline"][0]["detail"]["ticket_id"], 1)

    def test_bad_queries_and_contract(self):
        for query in ("limit=0", "limit=201", "limit=abc", "limit=1&limit=2", "event_type=bad", "event_type=ir_sample&event_type=alert_ticket"):
            code, body = self.ctrl._call_json(f"/api/v1/cameras/{self.cid}/timeline?{query}")
            self.assertEqual(code, 400)
            self.assertEqual(body["code"], "INVALID_TIMELINE_QUERY")
        self.assertEqual(self.ctrl._call_json("/api/v1/cameras/9223372036854775808/timeline")[0], 400)
        self.assertEqual(self.ctrl.get_camera_lifecycle_timeline(99999)["http_status"], 404)
        op = export_openapi_spec()["paths"]["/api/v1/cameras/{id}/timeline"]["get"]
        self.assertEqual({p["name"] for p in op["parameters"]}, {"id","limit","event_type"})

    def test_desktop_rejects_cross_cabinet_event(self):
        result = self.ctrl.fetch_camera_timeline(self.cid, 30, "ir_sample")
        result["timeline"][0]["detail"]["cabinet"] = "wrong"
        with patch.object(self.ctrl, "get_camera_lifecycle_timeline", return_value=result):
            with self.assertRaisesRegex(ValueError, "不匹配"):
                self.ctrl.fetch_camera_timeline(self.cid, 30, "ir_sample")
        with self.assertRaises(ValueError):
            self.ctrl.fetch_camera_timeline(self.cid, 30, "bad")


if __name__ == "__main__":
    unittest.main()
