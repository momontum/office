"""P421: bounded live camera pages, literal search, migration and HTTP contract."""
import sqlite3
import unittest

from desktop.main_app import start_embedded_server
from desktop.ops_dashboard_widgets import OpsWorkbenchController
from governance_catalog import export_openapi_spec
from schema_migrator import MIGRATIONS, apply_migrations


class CameraPaginationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.repo, cls.worker = start_embedded_server(port=0, db_path=":memory:", seed_demo=False)
        cls.ctrl = OpsWorkbenchController(f"http://127.0.0.1:{cls.server.server_port}")
        with cls.repo._lock:
            cls.repo._conn.executemany(
                "INSERT INTO camera_ledger(cabinet,channel_no,camera_name,ip_address,status,remark,deleted_at) VALUES (?,?,?,?,?,?,?)",
                (("A1" if i % 2 else "B2", f"CH-{i}", f"Camera {i}" if i != 7 else "红外%_特别",
                  f"10.0.{i // 256}.{i % 256}", "offline" if i % 2 else "online", "", "deleted" if i % 10 == 0 else None)
                 for i in range(1, 20001)),
            )
            cls.repo._conn.commit()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.worker.join(timeout=5)
        cls.server.server_close()
        cls.repo.close()

    def test_bounded_pages_and_legacy(self):
        legacy = self.ctrl.list_cameras(status="offline")
        self.assertEqual(len(legacy), 10000)
        cursor = 0
        collected = []
        while True:
            page = self.ctrl.list_cameras_page(status="offline", limit=500, after_id=cursor)
            self.assertEqual(page["total"], 10000)
            self.assertLessEqual(len(page["items"]), 500)
            collected.extend(item["id"] for item in page["items"])
            if not page["has_more"]:
                self.assertIsNone(page["next_after_id"])
                break
            cursor = page["next_after_id"]
        self.assertEqual(collected, [item["id"] for item in legacy])
        self.assertEqual(self.ctrl.list_cameras_page(after_id=20000)["items"], [])
        code, old = self.ctrl._call_json("/api/v1/cameras?cabinet=A1")
        self.assertEqual(code, 200)
        self.assertNotIn("has_more", old)
        self.assertEqual(len(old["items"]), 10000)

    def test_keyword_and_deleted(self):
        for keyword in ("红外", "%_", "CH-7", "10.0.0.7"):
            page = self.ctrl.list_cameras_page(keyword=keyword, limit=500)
            self.assertIn(7, [item["id"] for item in page["items"]])
        self.assertEqual(self.ctrl.list_cameras_page(keyword="%_")["total"], 1)
        self.assertEqual(self.ctrl.list_cameras_page(keyword="Camera 20000")["total"], 0)
        self.assertEqual(self.ctrl.list_cameras_page()["total"], 18000)
        self.assertEqual(self.ctrl.list_cameras_page(keyword="cAmErA", cabinet="A1", status="online")["total"], 0)

    def test_invalid_parameters(self):
        for params in ("limit=0", "limit=501", "limit=-1", "limit=1.5", "limit=", "limit=2&limit=3",
                       "after_id=-1", "after_id=9223372036854775808", "after_id=",
                       "after_id=" + "9" * 100, "q=" + "a" * 129, "q=a&q="):
            with self.subTest(params=params):
                code, body = self.ctrl._call_json("/api/v1/cameras?" + params)
                self.assertEqual(code, 400)
                self.assertEqual(body["code"], "INVALID_CAMERA_PAGE")

    def test_migration_indexes_and_contract(self):
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT, applied_at TEXT)")
            for version, name, fn in MIGRATIONS[:24]:
                fn(conn)
                conn.execute("INSERT INTO schema_migrations VALUES (?,?,?)", (version, name, "now"))
            conn.execute("INSERT INTO camera_ledger(cabinet,channel_no,camera_name,ip_address) VALUES ('A','1','X','127.0.0.1')")
            conn.commit()
            self.assertEqual(apply_migrations(conn)["newly_applied"], [25, 26])
            self.assertEqual(apply_migrations(conn)["newly_applied"], [])
            self.assertEqual(conn.execute("SELECT count(*) FROM camera_ledger").fetchone()[0], 1)
            plan = conn.execute("EXPLAIN QUERY PLAN SELECT id FROM camera_ledger WHERE deleted_at IS NULL AND status=? AND id>? ORDER BY id LIMIT 101", ("online", 0)).fetchall()
            self.assertIn("idx_camera_active_status_id", str(plan))
        finally:
            conn.close()
        op = export_openapi_spec()["paths"]["/api/v1/cameras"]["get"]
        self.assertEqual({p["name"] for p in op["parameters"]}, {"cabinet", "status", "q", "limit", "after_id"})
        self.assertIn("400", op["responses"])


if __name__ == "__main__":
    unittest.main()
