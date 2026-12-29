"""Windows desktop entry point. The workbench does not start a management server."""
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from camera_office import VERSION
from camera_office.ledger import Ledger
from camera_office.sites import Sites
from camera_office.window import Window


def self_test(app, folder):
    import av
    from PySide6.QtGui import QImage
    from camera_office.exchange import read_ledger, write_ledger
    from camera_office.forms import CameraForm, ConnectDialog, History, LinkDialog
    from camera_office.ledger import Camera, HIK, FIXED
    from camera_office.camera import RTSP_MAIN
    from camera_office.video import jpeg_bytes

    workbook = folder / "test.xlsx"
    write_ledger(workbook, [Camera("自检", "127.0.0.1", brand=HIK, kind=FIXED)])
    store = Ledger(folder)
    store.add(read_ledger(workbook))
    win = Window(store)
    try:
        win.show()
        app.processEvents()
        assert win.cam.name == "自检" and not win.pass_btn.isEnabled()
        assert not win.grab().isNull()
        for dialog in (CameraForm(win, win.cam), ConnectDialog(win, win.cam, RTSP_MAIN),
                       History(win, store, win.cam), LinkDialog(win)):
            dialog.show()
            app.processEvents()
            assert not dialog.grab().isNull()
            dialog.reject()
        frame = QImage(320, 180, QImage.Format_RGB32)
        frame.fill(0xff21807a)
        data = jpeg_bytes(frame)
        _, file = store.capture(win.cam, data, "自检")
        assert QImage(str(file)).size() == frame.size()
        assert av.Codec("h264", "r") and av.Codec("hevc", "r")
    finally:
        win.close()
        store.db.close()


def main():
    smoke = "--self-test" in sys.argv
    if smoke:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(sys.argv)
    app.setApplicationName("OfficeCamera")
    app.setApplicationVersion(VERSION)
    app.setStyle("Fusion")
    if smoke:
        with TemporaryDirectory(prefix="office-check-") as folder:
            self_test(app, Path(folder))
        return 0
    root = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
    try:
        sites = Sites(root)
        store = sites.open()
        window = Window(store, sites)
    except Exception:
        QMessageBox.critical(None, "无法打开台账", f"请检查以下目录是否可写，或数据库是否被占用。\n{root}")
        return 1
    try:
        window.show()
        return app.exec()
    finally:
        window.store.db.close()


if __name__ == "__main__":
    sys.exit(main())
