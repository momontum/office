"""P415 mock device tests: no real camera, credentials or external network."""
from dataclasses import replace
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
import threading
import unittest
from unittest.mock import patch
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from ir_camera_adapter import (CameraCaptureManager, CaptureRequest, DahuaHttpDriver,
                               HikvisionIsapiDriver, RtspFfmpegDriver, _MINIMAL_JPEG_BYTES)
from mcp_http_server import OpsRepository
from tests.accounts import create_test_server, fixture_secret


USER = "camera-test"
PASSWORD = fixture_secret("camera-test")
REALM = "local-mock"
NONCE = "0123456789abcdef"


def md5(text):
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


class MockCamera(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.server.paths.append(self.path)
        if self.server.redirect:
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/redirected")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        auth = self.headers.get("Authorization", "")
        valid = False
        if auth.startswith("Digest "):
            self.server.auth_attempts += 1
            fields = urllib.request.parse_keqv_list(urllib.request.parse_http_list(auth[7:]))
            ha1 = md5(f"{USER}:{REALM}:{PASSWORD}")
            ha2 = md5(f"GET:{self.path}")
            digest = md5(f"{ha1}:{NONCE}:{fields.get('nc')}:{fields.get('cnonce')}:auth:{ha2}")
            valid = (fields.get("username") == USER and fields.get("uri") == self.path
                     and fields.get("response") == digest and fields.get("qop") == "auth")
        if not valid:
            self.send_response(401)
            self.send_header("WWW-Authenticate", f'Digest realm="{REALM}", nonce="{NONCE}", algorithm=MD5, qop="auth"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if "thermometry" in self.path:
            content = b'<t:temperature xmlns:t="urn:test"><t:maxTemperature>75.5</t:maxTemperature><t:minTemperature>20</t:minTemperature><t:averageTemperature>40</t:averageTemperature></t:temperature>'
        else:
            content = self.server.jpeg
        self.send_response(200)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


class P415CameraTest(unittest.TestCase):
    def setUp(self):
        self.camera = ThreadingHTTPServer(("127.0.0.1", 0), MockCamera)
        self.camera.paths = []
        self.camera.auth_attempts = 0
        self.camera.redirect = False
        self.camera.jpeg = _MINIMAL_JPEG_BYTES
        self.worker = threading.Thread(target=self.camera.serve_forever, daemon=True)
        self.worker.start()
        self.req = CaptureRequest(1, "mock", "A1", "CH-01", "127.0.0.1",
                                  driver="hikvision_isapi", username=USER, password=PASSWORD,
                                  http_port=self.camera.server_port, thermal_channel=3)

    def tearDown(self):
        self.camera.shutdown()
        self.worker.join(5)
        self.camera.server_close()

    def test_digest_hikvision_and_dahua(self):
        data, high, low, avg = HikvisionIsapiDriver().capture(self.req)
        self.assertEqual(data, _MINIMAL_JPEG_BYTES)
        self.assertEqual((high, low, avg), (75.5, 20, 40))
        self.assertEqual(self.camera.auth_attempts, 2)
        self.assertIn("/ISAPI/Streaming/channels/101/picture", self.camera.paths)
        self.assertIn("/ISAPI/Thermal/channels/3/thermometry/1/realtime", self.camera.paths)
        self.assertEqual(DahuaHttpDriver().capture(replace(self.req, driver="dahua_http")),
                         (_MINIMAL_JPEG_BYTES, None, None, None))
        self.assertIn("/cgi-bin/snapshot.cgi?channel=1", self.camera.paths)

    def test_auth_failure_redirect_and_invalid_jpeg(self):
        manager = CameraCaptureManager()
        wrong = fixture_secret("wrong-camera-test")
        result = manager.capture(replace(self.req, password=wrong))
        self.assertEqual(result.error_code, "CAPTURE_AUTH_FAILED")
        self.assertEqual(self.camera.auth_attempts, 1)
        self.assertNotIn(wrong, json.dumps(result.to_dict()))
        self.assertNotIn(wrong, repr(replace(self.req, password=wrong)))
        manager.reset_breaker(1)
        self.camera.redirect = True
        self.camera.paths.clear()
        result = manager.capture(self.req)
        self.assertEqual(result.error_detail, "CAMERA_REDIRECT_BLOCKED")
        self.assertEqual(len(self.camera.paths), 1)
        self.camera.redirect = False
        self.camera.jpeg = b"<html>Not a camera image</html>"
        self.assertEqual(manager.capture(self.req).error_detail, "INVALID_CAPTURE_JPEG")

    def test_rtsp_profiles_retries_and_credential_redaction(self):
        req = replace(self.req, driver="rtsp_ffmpeg", max_retries=2, retry_delay_sec=0, rtsp_stream=1)
        driver = RtspFfmpegDriver()
        self.assertTrue(driver.build_safe_rtsp_url(req).endswith("/Streaming/Channels/102"))
        self.assertTrue(driver.build_safe_rtsp_url(replace(req, rtsp_profile="dahua")).endswith("/cam/realmonitor?channel=1&subtype=1"))
        self.assertIn("@[::1]:554", driver.build_safe_rtsp_url(replace(req, ip_address="::1")))
        with self.assertRaises(ValueError):
            driver.build_safe_rtsp_url(replace(req, ip_address="169.254.169.254"))
        success = subprocess.CompletedProcess([], 0, _MINIMAL_JPEG_BYTES, b"")
        with patch("ir_camera_adapter.subprocess.run", side_effect=[subprocess.TimeoutExpired(["ffmpeg", PASSWORD], 3), success]) as run:
            self.assertEqual(driver.capture(req)[0], _MINIMAL_JPEG_BYTES)
            self.assertEqual(run.call_count, 2)
            self.assertFalse(run.call_args.kwargs.get("shell", False))
        failure = subprocess.CompletedProcess([], 1, b"", f"401 Unauthorized rtsp://{USER}:{PASSWORD}@127.0.0.1".encode())
        manager = CameraCaptureManager()
        with patch("ir_camera_adapter.subprocess.run", return_value=failure) as run:
            result = manager.capture(req)
            self.assertEqual(result.error_code, "CAPTURE_AUTH_FAILED")
            self.assertEqual(run.call_count, 1)
        self.assertNotIn(PASSWORD, json.dumps(result.to_dict()))
        self.assertNotIn(PASSWORD, json.dumps(manager.breaker_status(1)))
        manager.reset_breaker(1)
        with patch("ir_camera_adapter.subprocess.run", side_effect=subprocess.TimeoutExpired(["ffmpeg", PASSWORD], 3)) as run:
            result = manager.capture(req)
            self.assertEqual(result.error_code, "CAPTURE_TIMEOUT")
            self.assertEqual(run.call_count, 3)
            self.assertEqual(manager.breaker_status(1)["consecutive_failures"], 1)

    def test_existing_http_endpoint_integration_and_validation(self):
        repo = OpsRepository()
        repo.seed_demo_data()
        repo.update_camera(1, {"ip_address": "127.0.0.1"})
        server = create_test_server(("127.0.0.1", 0), repo=repo)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            client = OpsWorkbenchController(f"http://127.0.0.1:{server.server_port}")
            self.assertTrue(client.admin_login("operator", fixture_secret("operator")))
            result = client.run_ir_capture(1, driver="hikvision_isapi", username=USER, password=PASSWORD,
                                           http_port=self.camera.server_port, thermal_channel=3)
            self.assertEqual(result["http_status"], 200)
            self.assertTrue(result["ok"])
            self.assertEqual(result["recorded_sample"]["max_temp_c"], 75.5)
            self.assertNotIn(PASSWORD, json.dumps(result))
            result = client.run_ir_capture(1, driver="dahua_http", username=USER, password=PASSWORD,
                                           http_port=self.camera.server_port)
            self.assertTrue(result["ok"])
            self.assertIsNone(result["recorded_sample"])
            count = len(self.camera.paths)
            for params in ({"timeout_sec": float("nan")}, {"max_retries": 99}, {"http_port": 0},
                           {"thermal_channel": 0}, {"rtsp_stream": 3}, {"auth_mode": "auto"}):
                response = client.run_ir_capture(1, driver="hikvision_isapi", **params)
                self.assertEqual(response["http_status"], 422)
            self.assertEqual(len(self.camera.paths), count)
        finally:
            server.shutdown()
            worker.join(5)
            server.server_close()
            repo.close()


if __name__ == "__main__":
    unittest.main()
