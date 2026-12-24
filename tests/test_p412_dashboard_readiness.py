"""P412 regression: UI button scope and real read-only dashboard API."""
from __future__ import annotations

import json
from pathlib import Path
import symtable
import threading
import unittest
import urllib.request

from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy
from tests.accounts import create_test_server


class DashboardReadinessTests(unittest.TestCase):
    def test_no_unbound_button_references_in_desktop_tab_setup(self):
        # PySide6 is optional in offline testing. Catch accidental copied signal
        # connections even without a GUI, in addition to the actual GUI CI probe.
        source = Path(__file__).resolve().parents[1] / "desktop" / "ops_dashboard_widgets.py"
        table = symtable.symtable(source.read_text(encoding="utf-8"), str(source), "exec")
        setups = []

        def check(scope, path=()):
            for child in scope.get_children():
                current = (*path, child.get_name())
                if child.get_name() == "_init_ui":
                    setups.append(current)
                    stray = [
                        symbol.get_name()
                        for symbol in child.get_symbols()
                        if symbol.get_name().startswith("btn_")
                        and symbol.is_referenced()
                        and not symbol.is_local()
                    ]
                    self.assertEqual(stray, [], ".".join(current))
                check(child, current)

        check(table)
        self.assertGreaterEqual(len(setups), 9)

    def test_periodic_report_and_scheduler_are_read_only_lan_routes(self):
        repo = OpsRepository(":memory:")
        server = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urllib.request.urlopen(base + "/dashboard", timeout=5) as response:
                page = response.read().decode("utf-8")
                self.assertIn("periodic-report-drawer", page)
                self.assertIn("scheduler-grid", page)
                self.assertIn("refreshSchedulerStatus", page)
                self.assertIn("Content-Security-Policy", response.headers)
            for period in ("weekly", "monthly"):
                with urllib.request.urlopen(
                    base + f"/api/v1/reports/periodic?period={period}&format=markdown", timeout=5
                ) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn("text/markdown", response.headers["Content-Type"])
                    self.assertTrue(response.read().decode("utf-8").strip())
            with urllib.request.urlopen(base + "/api/v1/system/schedulers", timeout=5) as response:
                status = json.load(response)
            self.assertEqual(status["total_schedulers"], 5)
            self.assertEqual(set(status["schedulers"]), {
                "patrol", "backup", "federation_sync", "alert_escalation", "report_archive"
            })
            self.assertEqual(status["running_count"], sum(d["running"] for d in status["schedulers"].values()))
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()
            repo.close()


if __name__ == "__main__":
    unittest.main()
