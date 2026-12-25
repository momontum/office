"""Real Qt layouts with a local isolated server, including DPI scale and compact window checks."""
from __future__ import annotations

import os
from pathlib import Path
import secrets
import tempfile
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLayout, QMainWindow, QMessageBox, QPushButton, QScrollArea, QTabWidget, QTableWidget, QWidget
from desktop.app_config import ConfigStore, WorkbenchConfig
from desktop.main_app import launch_desktop_gui, start_embedded_server
from desktop.ops_dashboard_widgets import CameraCaptureDialog, OpsWorkbenchController
from desktop.ui_layout import FlowLayout


def check_flow(flow: FlowLayout) -> int:
    geometries = []
    for i in range(flow.count()):
        item = flow.itemAt(i)
        if item.isEmpty():
            continue
        geometry = item.geometry()
        assert geometry.width() > 0 and geometry.height() > 0
        assert flow.geometry().contains(geometry), (flow.geometry(), geometry)
        assert all(not geometry.intersects(old) for old in geometries), "toolbar controls overlap"
        geometries.append(geometry)
    return len(geometries)


def main() -> None:
    app = QApplication([])
    errors = []
    checked = []

    def fail(_parent, title, message, *_args):
        raise RuntimeError(f"{title}: {message}")

    with tempfile.TemporaryDirectory() as tmp:
        store = ConfigStore(str(Path(tmp) / "config.json"))
        cfg = WorkbenchConfig(minimize_to_tray_on_close=False, window_bounds=[99999, 99999, 1200, 800])
        server, repo, worker = start_embedded_server(port=0, db_path=":memory:", seed_demo=False)
        server.auth.initialize_admin(secrets.token_urlsafe(24))

        def inspect():
            try:
                window, = (w for w in app.topLevelWidgets() if isinstance(w, QMainWindow))
                available = app.primaryScreen().availableGeometry()
                assert available.contains(window.geometry().topLeft()), "stale monitor geometry not recovered"
                tabs = window.findChild(QTabWidget, "officeMainTabs")
                assert tabs.count() == 10 and tabs.usesScrollButtons()
                # Independent control test: same items wrap into more rows at narrower width.
                host = QWidget()
                flow = FlowLayout()
                host.setLayout(flow)
                for i in range(6):
                    flow.addWidget(QPushButton(f"操作 {i} - 测试按钮"))
                assert flow.heightForWidth(300) > flow.heightForWidth(1440)
                host.resize(320, flow.heightForWidth(320))
                host.show()
                app.processEvents()
                # Explicitly exercise the layout algorithm; offscreen platforms may
                # defer layout requests from a newly shown auxiliary window.
                flow.setGeometry(host.rect())
                assert check_flow(flow) == 6
                host.close()
                for width, height in [(640, 480), (1024, 640), (1520, 900)]:
                    window.resize(width, height)
                    app.processEvents()
                    assert window.width() == width and window.height() == height, (width, height, window.size())
                    for index in range(tabs.count()):
                        tabs.setCurrentIndex(index)
                        app.processEvents()
                        page = tabs.widget(index)
                        assert isinstance(page, QScrollArea) and page.widgetResizable()
                        # Activate the visible page's actual layout before comparing
                        # item geometry; do not assign its toolbar geometry in tests.
                        page.widget().layout().activate()
                        app.processEvents()
                        flows = [layout for layout in page.findChildren(QLayout) if isinstance(layout, FlowLayout)]
                        assert flows, index
                        assert sum(check_flow(layout) for layout in flows) > 0
                        for table in page.findChildren(QTableWidget):
                            assert table.alternatingRowColors()
                            assert table.horizontalHeader().minimumSectionSize() >= 44
                        checked.append((width, index))
                dialog = CameraCaptureDialog(
                    OpsWorkbenchController(f"http://127.0.0.1:{server.server_port}"), [], window)
                # No device selected, no HTTP request; ensure fields are in scrollable content.
                assert dialog.findChild(QScrollArea) is not None
                dialog.show()
                app.processEvents()
                assert dialog.close_button.isVisible()
                dialog.close()
                window.close()
                restored = store.load()
                assert restored.window_bounds is not None and restored.window_bounds[2:] == [1520, 900]
            except Exception as exc:
                errors.append(exc)
            finally:
                app.quit()

        try:
            with patch.object(QMessageBox, "warning", fail):
                QTimer.singleShot(0, inspect)
                launch_desktop_gui(f"http://127.0.0.1:{server.server_port}", store, cfg, auth=server.auth)
            if errors:
                raise errors[0]
            assert len(checked) == 30
            print(f"P420 desktop layout verified: {len(checked)} tab/size checks, scale={os.environ.get('QT_SCALE_FACTOR', '1')}, window placement, camera dialog")
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()
            repo.close()


if __name__ == "__main__":
    main()
