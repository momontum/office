"""P413 regression: exercise the actual HTTP endpoints, not mocked success."""
import copy
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from desktop.ops_dashboard_widgets import OpsWorkbenchController, scheduler_profile_preview, scheduler_status_count
from mcp_http_server import OpsRepository
from tests.accounts import create_test_server, fixture_secret


class ClientCoordinationTest(unittest.TestCase):
    def setUp(self):
        self.repo = OpsRepository()
        self.server = create_test_server(("127.0.0.1", 0), repo=self.repo)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.client = OpsWorkbenchController(f"http://127.0.0.1:{self.server.server_port}")

    def tearDown(self):
        self.server.shutdown()
        self.worker.join(5)
        self.server.server_close()
        self.repo.close()

    def test_preview_readback_and_permissions(self):
        self.assertIn(self.client.apply_scheduler_profile("all_paused")["http_status"], (401, 403, 405))
        self.assertTrue(self.client.admin_login("operator", fixture_secret("operator")))
        initial = self.client.get_system_schedulers_overview()
        preview = self.client.apply_scheduler_profile("maintenance_quiet", dry_run=True)
        self.assertIn("预期 2/5", scheduler_profile_preview(preview, "maintenance_quiet"))
        self.assertEqual(scheduler_status_count(preview["schedulers"]), initial["running_count"])
        self.assertEqual(self.client.get_system_schedulers_overview()["running_count"], initial["running_count"])
        broken = copy.deepcopy(preview)
        broken["applied"]["backup"]["interval_sec"] = float("nan")
        with self.assertRaises(ValueError):
            scheduler_profile_preview(broken, "maintenance_quiet")
        result = self.client.apply_scheduler_profile("all_paused")
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(scheduler_status_count(result["schedulers"]), 0)

    def test_periodic_activity_and_atomic_export(self):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.repo._conn as conn:
            conn.execute("INSERT INTO patrol_runs(trigger, status, finished_at) VALUES ('manual','ok',?)", (now,))
            conn.execute("INSERT INTO patrol_runs(trigger, status, finished_at) VALUES ('manual','ok','2000-01-01T00:00:00Z')")
        with tempfile.TemporaryDirectory() as tmp:
            for period in ("weekly", "monthly"):
                activity = self.client.get_periodic_ops_summary(period=period)["activity"]
                self.assertEqual(activity["period"], period)
                self.assertEqual(activity["patrol_runs"], 1)
                target = Path(tmp) / f"{period}.md"
                self.client.export_periodic_ops_markdown(period, str(target))
                original = target.read_text(encoding="utf-8")
                self.assertIn("周期内巡检结束：**1**", original)
                self.assertIn("当前全站状态快照", original)
                with patch.object(self.client, "get_periodic_ops_report", return_value=""):
                    with self.assertRaises(ValueError):
                        self.client.export_periodic_ops_markdown(period, str(target))
                self.assertEqual(target.read_text(encoding="utf-8"), original)
            with self.assertRaises(ValueError):
                self.client.export_periodic_ops_markdown("invalid", str(target))
