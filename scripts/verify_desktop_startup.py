"""Exercise the real PySide6 dashboard and HTTP controller without a display."""
from __future__ import annotations

import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QInputDialog, QMainWindow, QMessageBox, QPushButton, QTabWidget,
)

from app_version import APP_VERSION
from desktop.app_config import ConfigStore
from desktop.main_app import launch_desktop_gui, start_embedded_server
from desktop.ops_dashboard_widgets import AdminLoginDialog, CameraCaptureDialog, SchedulerAndReportControls
from ir_camera_adapter import _MINIMAL_JPEG_BYTES
from tests.test_p415_camera_integration import MockCamera, USER, PASSWORD
from support_bundle import verify_support_bundle_zip


def main() -> None:
    app = QApplication([])
    password = secrets.token_urlsafe(24)
    errors = []
    inspected = []

    def fail(_parent, title, message, *_args):
        raise RuntimeError(f"{title}: {message}")

    def sign_in(dialog):
        dialog.password_edit.setText(password)
        dialog._attempt_login()
        return dialog.result()

    def inspect():
        try:
            window, = (w for w in app.topLevelWidgets() if isinstance(w, QMainWindow))
            tabs = window.findChild(QTabWidget)
            assert tabs.count() == 10 and window.isVisible()
            assert f"v{APP_VERSION}" in window.windowTitle()
            assert repo.query_cameras() == []
            repo.seed_demo_data()  # isolated GUI fixture only
            repo.update_camera(1, {"ip_address": "127.0.0.1"})
            buttons = {b.text(): b for b in window.findChildren(QPushButton)}
            buttons["管理员登录"].click()
            assert buttons["管理员登录"].text() == "退出管理员"
            buttons["一键诊断支持包"].click()
            report = verify_support_bundle_zip(dest.read_bytes())
            assert report["valid"] and report["format"] == "ops-support-bundle-v2"
            for tab_index in (5, 9):
                controls = tabs.widget(tab_index).findChild(SchedulerAndReportControls)
                assert controls is not None
                actions = {b.text(): b for b in controls.findChildren(QPushButton)}
                controls.profile.setCurrentIndex(controls.profile.findData("all_paused"))
                with patch.object(controls.controller, "apply_scheduler_profile", wraps=controls.controller.apply_scheduler_profile) as apply:
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                        actions["预检并切换模式"].click()
                    assert [c.kwargs["dry_run"] for c in apply.call_args_list] == [True]
                    apply.reset_mock()
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                        actions["预检并切换模式"].click()
                    assert [c.kwargs["dry_run"] for c in apply.call_args_list] == [True, False]
                assert "0/5" in controls.status.text()
                for label, period in (("周", "weekly"), ("月", "monthly")):
                    output = Path(tmp) / f"{tab_index}_{period}.md"
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(output), "")):
                        actions[f"导出{label}报 MD"].click()
                    assert f"全站运维{label}报" in output.read_text(encoding="utf-8")
            # Exercise the real dialog and real HTTP API against a local Digest mock.
            original_exec = CameraCaptureDialog.exec
            capture_checked = []
            def exercise_capture(dialog):
                def configure():
                    try:
                        assert not dialog.run_button.isEnabled()
                        dialog.camera.setCurrentIndex(dialog.camera.findData(1))
                        dialog.driver.setCurrentIndex(dialog.driver.findData("hikvision_isapi"))
                        dialog.username.setText(USER)
                        dialog.password.setText(PASSWORD)
                        dialog.http_port.setValue(camera.server_port)
                        dialog.thermal_channel.setValue(3)
                        assert dialog.run_button.isEnabled()
                        assert not dialog.rtsp_port.isEnabled()
                        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                            dialog.run_button.click()
                        assert dialog._pending is None and not camera.paths
                        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                            dialog.run_button.click()
                        assert dialog._pending is not None and not dialog.run_button.isEnabled()
                        assert not dialog.close_button.isEnabled() and not dialog.password.text()
                        deadline = time.monotonic() + 12
                        def check_done():
                            try:
                                if dialog._pending is not None:
                                    assert time.monotonic() < deadline, "camera worker timeout"
                                    QTimer.singleShot(30, check_done)
                                    return
                                text = dialog.result.text()
                                assert "抓图成功" in text and "75.50" in text and "已写入测温历史" in text
                                assert PASSWORD not in text
                                assert dialog.run_button.isEnabled() and dialog.close_button.isEnabled()
                                assert list(Path(tmp, "camera_snapshots").glob("*.jpg"))
                                assert camera.auth_attempts == 2
                                capture_checked.append(True)
                                dialog.reject()
                            except Exception as exc:
                                errors.append(exc)
                                dialog.done(0)
                        QTimer.singleShot(30, check_done)
                    except Exception as exc:
                        errors.append(exc)
                        dialog.done(0)
                QTimer.singleShot(0, configure)
                return original_exec(dialog)
            with patch.object(CameraCaptureDialog, "exec", exercise_capture):
                buttons["真实相机抓图与测温"].click()
            assert capture_checked == [True]
            inspected.append(tabs.count())
        except Exception as exc:
            errors.append(exc)
        finally:
            app.quit()

    with tempfile.TemporaryDirectory() as tmp:
        cfg = ConfigStore(str(Path(tmp) / "config.json"))
        dest = Path(tmp) / "diagnostics.zip"
        camera = ThreadingHTTPServer(("127.0.0.1", 0), MockCamera)
        camera.paths = []
        camera.auth_attempts = 0
        camera.redirect = False
        camera.jpeg = _MINIMAL_JPEG_BYTES
        camera_worker = threading.Thread(target=camera.serve_forever, daemon=True)
        camera_worker.start()
        server, repo, worker = start_embedded_server(port=0, db_path=":memory:", seed_demo=False, snapshot_dir=str(Path(tmp) / "camera_snapshots"))
        try:
            with (
                patch.object(QInputDialog, "getText", return_value=(password, True)),
                patch.object(AdminLoginDialog, "exec", sign_in),
                patch.object(QFileDialog, "getSaveFileName", return_value=(str(dest), "")),
                patch.object(QMessageBox, "warning", fail),
                patch.object(QMessageBox, "critical", fail),
                patch.object(QMessageBox, "information", return_value=QMessageBox.Ok),
            ):
                QTimer.singleShot(0, inspect)
                launch_desktop_gui(f"http://127.0.0.1:{server.server_port}", cfg, cfg.load(), auth=server.auth)
            if errors:
                raise errors[0]
            assert inspected == [10]
            print("Desktop verified: first-run setup, 10 tabs, admin login, v2 diagnostic export, scheduler confirmation and periodic reports, real camera dialog + mock Digest capture")
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()
            repo.close()
            camera.shutdown()
            camera_worker.join(timeout=5)
            camera.server_close()


if __name__ == "__main__":
    main()
