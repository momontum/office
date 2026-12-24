"""Exercise the real PySide6 dashboard and HTTP controller without a display."""
from __future__ import annotations

import os
from pathlib import Path
import secrets
import tempfile
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QInputDialog, QMainWindow, QMessageBox, QPushButton, QTabWidget,
)

from desktop.app_config import ConfigStore
from desktop.main_app import launch_desktop_gui, start_embedded_server
from desktop.ops_dashboard_widgets import AdminLoginDialog, SchedulerAndReportControls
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
            inspected.append(tabs.count())
        except Exception as exc:
            errors.append(exc)
        finally:
            app.quit()

    with tempfile.TemporaryDirectory() as tmp:
        cfg = ConfigStore(str(Path(tmp) / "config.json"))
        dest = Path(tmp) / "diagnostics.zip"
        server, repo, worker = start_embedded_server(port=0, db_path=":memory:")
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
            print("Desktop verified: first-run setup, 10 tabs, admin login, v2 diagnostic export, scheduler confirmation and periodic reports")
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()
            repo.close()


if __name__ == "__main__":
    main()
