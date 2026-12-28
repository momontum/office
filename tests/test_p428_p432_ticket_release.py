"""Release gate: scoped ticket counts, stale update prevention, CSV and patrol history."""
import csv
from pathlib import Path
import secrets
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest

from desktop.main_app import start_embedded_server
from desktop.ops_dashboard_widgets import OpsWorkbenchController, export_ticket_csv


class TicketReleaseTest(unittest.TestCase):
    def setUp(self):
        self.server,self.repo,self.worker = start_embedded_server(port=0, db_path=":memory:",seed_demo=False)
        self.ctrl = OpsWorkbenchController(f"http://127.0.0.1:{self.server.server_port}")
        pw = secrets.token_urlsafe(24)
        self.server.auth.initialize_admin(pw)
        self.assertTrue(self.ctrl.admin_login("admin",pw))
        self.cid = self.repo.create_camera({"cabinet":"A10","channel_no":"1","camera_name":"Cam","ip_address":"192.0.2.1"})["id"]
        for i,(cab,name) in enumerate((("A10","Cam"),("A10",""),("A1","Cam"),("A10","other"))):
            self.repo.ingest_alertmanager_webhook({"status":"firing","alerts":[{"fingerprint":f"fp{i}","labels":{"alertname":"alarm","cabinet":cab,"camera_name":name},"annotations":{"summary":"=1+1"}}]})

    def tearDown(self):
        self.server.shutdown()
        self.worker.join(5)
        self.server.server_close()
        self.repo.close()

    def test_scope_counts_filter_limit_and_export(self):
        data=self.ctrl.fetch_ticket_workbench(camera_id=self.cid,limit=1,q="=1+1")
        self.assertEqual(data["total"],2)
        self.assertEqual(data["counts"]["firing"],2)
        self.assertEqual(len(data["items"]),1)
        self.assertEqual(data["scope"]["id"],self.cid)
        self.assertEqual({x["cabinet"] for x in data["items"]},{"A10"})
        self.assertEqual(len(self.ctrl.list_alert_tickets()),4)
        self.assertEqual(self.ctrl.fetch_ticket_workbench(camera_id=self.cid,status="resolved")["total"],0)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"tickets.csv"
            export_ticket_csv(str(path),data)
            with path.open(encoding="utf-8-sig",newline="") as f:
                rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]["摘要"],"'=1+1")

    def test_optimistic_ticket_state_and_permissions(self):
        item=self.ctrl.fetch_ticket_workbench(camera_id=self.cid)["items"][0]
        unauth=OpsWorkbenchController(self.ctrl.base_url)
        self.assertIn(unauth.ack_alert_ticket(item["id"],expected_token=item["version_token"])["http_status"],(401,403,405))
        result=self.ctrl.ack_alert_ticket(item["id"],action="ack",note="checked",expected_token=item["version_token"])
        self.assertTrue(result["ok"])
        self.assertEqual(self.ctrl.ack_alert_ticket(item["id"],action="resolve",expected_token=item["version_token"])["http_status"],409)
        refreshed=next(x for x in self.ctrl.fetch_ticket_workbench(camera_id=self.cid)["items"] if x["id"]==item["id"])
        self.assertEqual(refreshed["status"],"acked")
        self.assertTrue(self.ctrl.ack_alert_ticket(item["id"],action="resolve",expected_token=refreshed["version_token"])["ok"])
        resolved=next(x for x in self.ctrl.fetch_ticket_workbench(camera_id=self.cid)["items"] if x["id"]==item["id"])
        self.assertEqual(self.ctrl.ack_alert_ticket(item["id"],action="ack",expected_token=resolved["version_token"])["http_status"],409)

    def test_concurrent_operators_cannot_overwrite_reviewed_state(self):
        item=self.ctrl.fetch_ticket_workbench(camera_id=self.cid)["items"][0]
        def act(note):
            return self.ctrl.ack_alert_ticket(item["id"],action="ack",note=note,expected_token=item["version_token"])["http_status"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(act,("one","two"))),[200,409])

    def test_invalid_and_deleted_scope(self):
        for query in ("workbench=2","workbench=1&limit=0","workbench=1&limit=201","workbench=1&status=bad","workbench=1&camera_id=9223372036854775808","workbench=1&camera_id=1&camera_id=2"):
            self.assertEqual(self.ctrl._call_json("/api/v1/alerts/tickets?"+query)[0],400)
        self.repo.delete_camera(self.cid)
        self.assertEqual(self.ctrl._call_json(f"/api/v1/alerts/tickets?workbench=1&camera_id={self.cid}")[0],404)

    def test_simulated_patrol_different_run_exports(self):
        a=self.ctrl.trigger_patrol_run(driver="simulated")
        b=self.ctrl.trigger_patrol_run(driver="simulated")
        self.assertTrue(a["ok"] and b["ok"])
        ids=[x["id"] for x in self.ctrl.list_patrol_runs(20)["items"]]
        self.assertEqual(ids[:2],[b["run"]["id"],a["run"]["id"]])
        with tempfile.TemporaryDirectory() as tmp:
            filename=Path(tmp)/"report.html"
            self.ctrl.export_patrol_report(a["run"]["id"],str(filename),fmt="html")
            self.assertGreater(filename.stat().st_size,0)


if __name__ == "__main__":
    unittest.main()
