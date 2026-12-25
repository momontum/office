"""P416: safe desktop result presentation and snapshot persistence."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from desktop.main_app import start_embedded_server
from desktop.ops_dashboard_widgets import (OpsWorkbenchController, camera_capture_result_summary,
                                           local_capture_origin)
from tests.accounts import fixture_secret


class CaptureWorkbenchTest(unittest.TestCase):
    def test_capture_result_only_displays_validated_fields(self):
        capture = {"camera_id": 7, "driver": "hikvision_isapi", "ok": True,
                   "snapshot_bytes": 321, "elapsed_ms": 123.0, "max_temp_c": 76.5,
                   "min_temp_c": 20, "avg_temp_c": None, "snapshot_path": "private-path"}
        packet = {"http_status": 200, "ok": True, "capture": capture,
                  "recorded_sample": {"max_temp_c": 76.5}}
        shown = camera_capture_result_summary(packet, 7, "hikvision_isapi")
        self.assertIn("抓图成功", shown)
        self.assertIn("76.50", shown)
        self.assertIn("已写入测温历史", shown)
        self.assertNotIn("private-path", shown)
        self.assertIn("无法确认", camera_capture_result_summary(packet, 6, "hikvision_isapi"))
        unrecorded = {**packet, "recorded_sample": None, "sample_error": "SAMPLE_REJECTED"}
        self.assertIn("未写入测温历史", camera_capture_result_summary(unrecorded, 7, "hikvision_isapi"))
        no_temp = {**packet, "capture": {**capture, "max_temp_c": None, "min_temp_c": None},
                   "recorded_sample": None}
        self.assertIn("未读取最高温度", camera_capture_result_summary(no_temp, 7, "hikvision_isapi"))
        failed = {**packet, "ok": False, "capture": {**capture, "ok": False,
                  "error_code": "CAPTURE_AUTH_FAILED", "error_detail": "rtsp://user:private-password@host"}}
        shown = camera_capture_result_summary(failed, 7, "hikvision_isapi")
        self.assertIn("设备认证失败", shown)
        self.assertNotIn("private-password", shown)
        self.assertNotIn("抓图成功", shown)
        self.assertIn("无法确认", camera_capture_result_summary({**packet, "capture": {**capture, "snapshot_bytes": -1}}, 7, "hikvision_isapi"))

    def test_local_only_credentials(self):
        for url in ("http://127.0.0.1:8765", "https://[::1]:443"):
            self.assertTrue(local_capture_origin(url))
        for url in ("http://192.168.1.2:8765", "http://127.0.0.1.evil.test:8765",
                    "http://user:pass@127.0.0.1:8765", "http://127.0.0.1:8765/redirect",
                    "http://127.0.0.1:bad", "http://127.0.0.1:8765?x=1"):
            self.assertFalse(local_capture_origin(url))

    def test_local_capture_does_not_follow_redirect_or_proxy(self):
        paths = []
        class RedirectServer(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass
            def do_POST(self):
                paths.append(self.path)
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/redirected")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
            def do_GET(self):
                paths.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
        server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectServer)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            client = OpsWorkbenchController(f"http://127.0.0.1:{server.server_port}")
            # A deliberately unavailable proxy must not receive the local request.
            with patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "no_proxy": ""}):
                result = client.run_ir_capture(1, driver="hikvision_isapi", username="mock",
                                               password=fixture_secret("p416-redirect"))
            self.assertEqual(result["http_status"], 302)
            self.assertEqual(paths, ["/api/v1/ir/capture/run"])
        finally:
            server.shutdown()
            worker.join(5)
            server.server_close()

    def test_embedded_persistent_capture_and_out_of_range_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "office.sqlite3"
            server, repo, worker = start_embedded_server(port=0, db_path=str(db))
            try:
                server.auth.set_user_password("operator", fixture_secret("p416-op"), role="operator")
                client = OpsWorkbenchController(f"http://127.0.0.1:{server.server_port}")
                self.assertTrue(client.admin_login("operator", fixture_secret("p416-op")))
                good = client.run_ir_capture(1, simulate_temp_c=76.5)
                self.assertTrue(good["ok"])
                path = Path(good["capture"]["snapshot_path"])
                self.assertEqual(path.parent, Path(tmp) / "snapshots" / db.name)
                self.assertTrue(path.read_bytes().startswith(b"\xff\xd8"))
                rejected = client.run_ir_capture(1, simulate_temp_c=600.0)
                self.assertTrue(rejected["ok"])
                self.assertEqual(rejected["sample_error"], "SAMPLE_REJECTED")
                self.assertIsNone(rejected["recorded_sample"])
                self.assertTrue(Path(rejected["capture"]["snapshot_path"]).is_file())
            finally:
                server.shutdown()
                worker.join(5)
                server.server_close()
                repo.close()


if __name__ == "__main__":
    unittest.main()
