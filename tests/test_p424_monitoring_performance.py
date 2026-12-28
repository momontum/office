"""Verify the live monitoring queries and the in-place SQLite upgrade."""
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from mcp_http_server import OpsRepository
from schema_migrator import MIGRATIONS, apply_migrations


INSERT_SAMPLE = (
    "INSERT INTO ir_hotspots(camera_name, cabinet, max_temp_c, threshold_c, sampled_at) "
    "VALUES (?,?,?,?,?)"
)


class MonitoringPerformanceTest(unittest.TestCase):
    def test_indexed_ranking_includes_equal_threshold_and_preserves_ties(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            with sqlite3.connect(path) as conn:
                previous_schema = MIGRATIONS[:-1]
                conn.execute(
                    "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT, applied_at TEXT)"
                )
                for version, name, migration in previous_schema:
                    migration(conn)
                    conn.execute("INSERT INTO schema_migrations VALUES (?,?,?)", (version, name, "then"))
                conn.executemany(INSERT_SAMPLE, [
                    ("high", "A", 95.0, 100.0, "3"),
                    ("first", "B", 75.0, 75.0, "2"),
                    ("second", "B", 75.0, 74.0, "1"),
                    ("normal", "C", 60.0, 65.0, "4"),
                ])
            conn.close()

            repo = OpsRepository(str(path))
            try:
                self.assertEqual(repo.migration_report["newly_applied"], [26])
                backup_path = repo.migration_report["backup_file"]
                self.assertTrue(backup_path and Path(backup_path).is_file())
                self.assertEqual(apply_migrations(repo._conn)["newly_applied"], [])
                statements = []
                repo._conn.set_trace_callback(statements.append)
                try:
                    ranked = repo.query_top_hotspots(limit=5)
                    alerts = repo.query_top_hotspots(limit=5, alerts_only=True)
                finally:
                    repo._conn.set_trace_callback(None)
                self.assertEqual([row["camera_name"] for row in ranked], ["high", "first", "second", "normal"])
                self.assertEqual([row["camera_name"] for row in alerts], ["first", "second"])
                self.assertEqual([row["is_alert"] for row in ranked], [0, 1, 1, 0])
                for statement, index in zip(statements, (
                    "idx_ir_hotspots_temperature", "idx_ir_hotspots_alert_temperature"
                ), strict=True):
                    plan = str([tuple(row) for row in repo._conn.execute("EXPLAIN QUERY PLAN " + statement)])
                    self.assertIn(index, plan)
                    self.assertNotIn("TEMP B-TREE", plan)
            finally:
                repo.close()

    def test_streamed_trends_keep_write_order_and_stop_after_camera_limit(self):
        repo = OpsRepository(":memory:")
        try:
            repo._conn.executemany(INSERT_SAMPLE, [
                ("Alpha", "A", 40.0, 75.0, "2026-12-25T09:00:00Z"),
                ("Alpha", "A", 55.0, 75.0, "2026-12-25T08:00:00Z"),
                ("Alpha", "B", 49.0, 50.0, "2026-12-25T07:00:00Z"),
                ("Beta", "B", 200.0, 75.0, "2026-12-25T09:00:00Z"),
            ])
            repo._conn.executemany(INSERT_SAMPLE, (
                ("Other", "C", 30.0, 75.0, "2026-12-25T09:00:00Z") for _ in range(20_000)
            ))
            repo._conn.commit()
            steps = []

            def observe_steps():
                steps.append(1)
                return 0

            repo._conn.set_progress_handler(observe_steps, 100)
            try:
                report = repo.analyze_ir_trends(limit_cameras=1)
            finally:
                repo._conn.set_progress_handler(None, 0)
            self.assertLess(len(steps), 10, "trend query visits samples outside the camera limit")
            self.assertEqual(report["total_cameras_analyzed"], 1)
            self.assertEqual(report["anomaly_count"], 1)
            self.assertEqual(report["trends"][0], {
                "camera_name": "Alpha", "cabinet": "B", "sample_count": 3, "first_temp_c": 40.0,
                "latest_temp_c": 49.0, "threshold_c": 50.0, "total_delta_c": 9.0,
                "max_step_jump_c": 15.0, "headroom_to_threshold_c": 1.0, "direction": "rapid_rise",
                "risk_level": "warning", "latest_sampled_at": "2026-12-25T07:00:00Z",
            })
        finally:
            repo.close()
