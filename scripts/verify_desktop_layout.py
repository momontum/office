"""Real Qt layouts with a local isolated server, including DPI scale and compact window checks."""
from __future__ import annotations

import csv
import os
from pathlib import Path
import secrets
import tempfile
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QItemSelectionModel, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QInputDialog, QLayout, QMainWindow, QMessageBox, QPushButton, QScrollArea, QTabWidget, QTableWidget, QWidget
from desktop.app_config import ConfigStore, WorkbenchConfig
from desktop.ir_history_view import CameraIrHistoryDialog
from desktop.camera_timeline_view import CameraTimelineDialog
from desktop.ledger_spreadsheet import XLSX_FILTER
from desktop.main_app import launch_desktop_gui, start_embedded_server
from desktop.ops_dashboard_widgets import CameraCaptureDialog, CameraLedgerWidget, OpsWorkbenchController, PatrolAndTicketsWidget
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
        password = secrets.token_urlsafe(24)
        server.auth.initialize_admin(password)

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
                ledger = window.findChild(CameraLedgerWidget)
                assert ledger is not None
                with repo._lock:
                    repo._conn.executemany(
                        "INSERT INTO camera_ledger(cabinet,channel_no,camera_name,ip_address) VALUES (?,?,?,?)",
                        [("P421", str(i), f"Camera {i}", f"10.0.0.{i}") for i in range(1, 121)],
                    )
                    repo._conn.commit()
                ledger.page_size_combo.setCurrentText("50")
                ledger.refresh_table()
                assert ledger.table.rowCount() == 50 and ledger.next_button.isEnabled()
                first_id = int(ledger.table.item(0, 0).text())
                ledger.next_button.click()
                assert int(ledger.table.item(0, 0).text()) > first_id and ledger.prev_button.isEnabled()
                ledger.next_button.click()
                assert ledger.table.rowCount() == 20 and not ledger.next_button.isEnabled()
                ledger.prev_button.click()
                assert ledger.table.rowCount() == 50
                # Exercise real desktop selection, preview/confirmation, commit and undo.
                assert ledger.controller.admin_login("admin", password)
                selected_ids = [int(ledger.table.item(i, 0).text()) for i in (0, 1)]
                for i in (0, 1):
                    ledger.table.selectionModel().select(
                        ledger.table.model().index(i, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
                assert ledger._selected_camera_ids() == selected_ids
                def choose_status(dlg):
                    dlg.findChildren(QComboBox)[0].setCurrentText("offline")
                    return QDialog.Accepted
                with patch.object(QDialog, "exec", choose_status), patch.object(QMessageBox, "exec", return_value=QMessageBox.No):
                    ledger._edit_batch()
                assert all(repo.get_camera(cid)["status"] == "online" for cid in selected_ids)
                with patch.object(QDialog, "exec", choose_status), patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes), patch.object(QMessageBox, "information"):
                    ledger.batch_edit_button.click()
                    assert ledger.batch_undo_button.isEnabled()
                    assert all(repo.get_camera(cid)["status"] == "offline" for cid in selected_ids)
                    with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                        ledger.batch_undo_button.click()
                    assert not ledger.batch_undo_button.isEnabled()
                    assert all(repo.get_camera(cid)["status"] == "online" for cid in selected_ids)
                # Verify that cancel writes nothing and confirm uses the previewed bytes.
                workbook_path = Path(tmp) / "template.xlsx"
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(workbook_path), XLSX_FILTER)), patch.object(QMessageBox, "information"):
                    ledger._export_template()

                def confirm_import(message):
                    assert "共 1 条" in message.text()
                    assert "CH-09" in message.detailedText()
                    workbook_path.write_bytes(b"changed after preview")
                    return QMessageBox.Yes

                with patch.object(QFileDialog, "getOpenFileName", return_value=(str(workbook_path), XLSX_FILTER)), patch.object(QMessageBox, "information"):
                    with patch.object(QMessageBox, "exec", return_value=QMessageBox.No):
                        ledger._import_ledger()
                    assert len(repo.query_cameras()) == 120
                    with patch.object(QMessageBox, "exec", confirm_import):
                        ledger._import_ledger()
                    assert len(repo.query_cameras()) == 121
                ledger.keyword_input.setText("Camera 120")
                ledger.refresh_table()
                assert ledger.table.rowCount() == 1 and not ledger.prev_button.isEnabled()
                repo.record_ir_sample({
                    "camera_name": "Camera 120", "cabinet": "P421", "max_temp_c": 81,
                    "threshold_c": 75, "sampled_at": "2026-12-25T08:00:00Z",
                })
                repo.record_ir_sample({
                    "camera_name": "Camera 120", "cabinet": "P421", "max_temp_c": 69,
                    "threshold_c": 76, "sampled_at": "=1+1",
                })
                repo.record_ir_sample({
                    "camera_name": "Camera 120", "cabinet": "other", "max_temp_c": 99,
                    "threshold_c": 75, "sampled_at": "2026-12-25T09:00:00Z",
                })
                assert not ledger.history_button.isEnabled()
                ledger.table.selectRow(0)
                assert ledger.history_button.isEnabled()
                history_path = Path(tmp) / "history.csv"

                def inspect_history(dlg):
                    dlg.show()
                    for _ in range(100):
                        if dlg.refresh.isEnabled():
                            break
                        QTest.qWait(20)
                    assert dlg.table.rowCount() == 2, dlg.notice.text()
                    assert "越限 1 条" in dlg.notice.text()
                    assert not dlg.chart.grab().isNull()
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(history_path), "CSV (*.csv)")):
                        dlg.export_button.click()
                    with history_path.open(encoding="utf-8-sig", newline="") as csv_file:
                        rows = list(csv.DictReader(csv_file))
                    assert [row["最高温（°C）"] for row in rows] == ["69.0", "81.0"]
                    assert rows[0]["采样时间"] == "'=1+1" and rows[0]["摄像头名称"] == "Camera 120"
                    dlg.close()
                    return QDialog.Rejected

                with patch.object(CameraIrHistoryDialog, "exec", inspect_history):
                    ledger.history_button.click()
                assert ledger.timeline_button.isEnabled()
                timeline_path = Path(tmp) / "timeline.csv"
                def inspect_timeline(dlg):
                    dlg.show()
                    def wait_result():
                        for _ in range(100):
                            if dlg.refresh.isEnabled():
                                return
                            QTest.qWait(20)
                        raise AssertionError("timeline query timed out")
                    wait_result()
                    dlg.kind.setCurrentIndex(dlg.kind.findData("ir_sample"))
                    wait_result()
                    assert dlg.table.rowCount() == 2, dlg.notice.text()
                    dlg.table.selectRow(0)
                    assert '"max_temp_c"' in dlg.detail.toPlainText()
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(timeline_path), "CSV (*.csv)")):
                        dlg.export_button.click()
                    with timeline_path.open(encoding="utf-8-sig", newline="") as csv_file:
                        rows = list(csv.DictReader(csv_file))
                    assert len(rows) == 2 and all(row["类型"] == "红外采样" for row in rows)
                    assert any(row["事件时间"] == "'=1+1" for row in rows)
                    dlg.kind.setCurrentIndex(dlg.kind.findData("maintenance_window"))
                    wait_result()
                    assert dlg.table.rowCount() == 0 and not dlg.export_button.isEnabled()
                    dlg.close()
                    return QDialog.Rejected
                with patch.object(CameraTimelineDialog, "exec", inspect_timeline):
                    ledger.timeline_button.click()
                # Validate actual ledger-to-ticket tab navigation, exact scope and guarded write.
                for i, (cab,name) in enumerate((("P421","Camera 120"),("other","Camera 120"))):
                    repo.ingest_alertmanager_webhook({"status":"firing","alerts":[{"fingerprint":f"p432-{i}","labels":{"alertname":"Fixture","cabinet":cab,"camera_name":name}}]})
                assert ledger.tickets_button.isEnabled()
                ledger.tickets_button.click()
                patrol = window.findChild(PatrolAndTicketsWidget)
                assert patrol is not None and tabs.currentWidget().widget() is patrol
                assert patrol.ticket_table.rowCount()==1 and "P421" in patrol.ticket_scope_label.text()
                ticket_path=Path(tmp)/"ticket-report.csv"
                with patch.object(QFileDialog,"getSaveFileName",return_value=(str(ticket_path),"CSV (*.csv)")):
                    patrol.export_tickets_button.click()
                with ticket_path.open(encoding="utf-8-sig",newline="") as f:
                    assert len(list(csv.DictReader(f)))==1
                patrol.ticket_table.selectRow(0)
                with patch.object(QInputDialog,"getText",return_value=("CI fixture",True)):
                    patrol._transition_selected("ack")
                assert patrol.ticket_table.item(0,1).text()=="acked"
                patrol.ticket_status.setCurrentText("firing")
                assert patrol.ticket_table.rowCount()==0 and not patrol.export_tickets_button.isEnabled()
                patrol.ticket_status.setCurrentIndex(0)
                patrol._clear_scope()
                assert patrol.ticket_table.rowCount()==2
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
            print(f"P420–P426 desktop layout and ledger workflows verified: {len(checked)} tab/size checks, scale={os.environ.get('QT_SCALE_FACTOR', '1')}, window placement, camera dialog")
        finally:
            server.shutdown()
            worker.join(timeout=5)
            server.server_close()
            repo.close()


if __name__ == "__main__":
    main()
