"""Check scoped legacy temperature readings over the normal desktop HTTP path."""
import unittest
from unittest.mock import patch

from desktop.main_app import start_embedded_server
from desktop.ops_dashboard_widgets import OpsWorkbenchController


class CameraIrHistoryTest(unittest.TestCase):
    def test_same_name_in_other_cabinet_does_not_fill_history_limit(self):
        server, repo, worker = start_embedded_server(port=0, db_path=":memory:", seed_demo=False)
        controller = OpsWorkbenchController(f"http://127.0.0.1:{server.server_port}")
        try:
            selected = repo.create_camera({
                "cabinet": "A", "channel_no": "01", "camera_name": "Thermal", "ip_address": "192.0.2.1",
            })
            empty = repo.create_camera({
                "cabinet": "C", "channel_no": "01", "camera_name": "Thermal", "ip_address": "192.0.2.3",
            })
            for cabinet, day, temperature in (("B", 4, 100), ("A", 2, 80), ("A", 1, 60), ("A", 2, 82)):
                repo.record_ir_sample({
                    "camera_name": "Thermal", "cabinet": cabinet, "max_temp_c": temperature,
                    "threshold_c": 75, "sampled_at": f"2026-12-{day:02}T12:00:00Z",
                })
            result = controller.fetch_camera_ir_history(selected["id"], 2)
            readings = result["points"]
            self.assertEqual([p["max_temp_c"] for p in readings], [82, 80])
            self.assertEqual([p["is_alert"] for p in readings], [1, 1])
            self.assertEqual(controller.fetch_camera_ir_history(empty["id"], 30)["points"], [])
            repo.delete_camera(selected["id"])
            with self.assertRaisesRegex(LookupError, "点位已不存在"):
                controller.fetch_camera_ir_history(selected["id"], 2)
        finally:
            server.shutdown()
            worker.join(5)
            server.server_close()
            repo.close()

    def test_controller_rejects_cross_cabinet_response_instead_of_showing_it(self):
        controller = OpsWorkbenchController()
        mismatched = {
            "ok": True, "camera_id": 10, "camera_name": "Thermal", "cabinet": "A", "channel_no": "01",
            "points": [{"camera_name": "Thermal", "cabinet": "B", "sampled_at": "now",
                        "max_temp_c": 100, "threshold_c": 75, "is_alert": 1}],
        }
        with patch.object(controller, "_call_json", return_value=(200, mismatched)):
            with self.assertRaisesRegex(ValueError, "不匹配"):
                controller.fetch_camera_ir_history(10, 30)
        for camera_id, limit in [(0, 30), (10, 0), (10, 201), (True, 30), (10, 1.5)]:
            with self.subTest(camera_id=camera_id, limit=limit):
                with self.assertRaisesRegex(ValueError, "查询参数无效"):
                    controller.fetch_camera_ir_history(camera_id, limit)
