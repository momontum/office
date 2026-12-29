import time

from PySide6.QtWidgets import QMessageBox
import pytest

from camera_office.camera import JPEG
from camera_office.forms import History
from camera_office.ledger import Camera, DAHUA, FIXED, HIK, ONLINE, PTZ, UNTESTED
from camera_office.window import Window


def until(app, predicate):
    start = time.monotonic()
    while not predicate():
        app.processEvents()
        time.sleep(0.01)
        if time.monotonic() - start > 7:
            pytest.fail("no update from the simulated camera")


@pytest.fixture
def window(simulator, app, db, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    db.add([Camera("A", "127.0.0.1", cabinet="检修一组", brand=HIK, kind=PTZ,
                   http_port=simulator.server_port),
            Camera("B", "127.0.0.1", cabinet="检修二组", brand=DAHUA, kind=FIXED,
                   http_port=simulator.server_port)])
    w = Window(db)
    w.show()
    app.processEvents()
    yield w
    until(app, lambda: not w.motion)
    w.close()
    app.processEvents()


def test_current_list_only_and_repair_note(window, simulator, db, app):
    w = window
    assert not simulator.calls and not w.pass_btn.isEnabled()
    w.group.setCurrentIndex(1)
    w.batch.click()
    until(app, lambda: not w.pending)
    assert len(simulator.calls) == 1 and sorted(c.current for c in db.cameras()) == sorted([ONLINE, UNTESTED])
    assert db.history() == []
    dialog = History(w, db, w.cam)
    dialog.tests.click()
    assert len(dialog.rows) == 1 and dialog.rows[0]["result"] == "连接测试"
    dialog.reject()
    w.group.setCurrentIndex(0)
    w.filters[UNTESTED].click()
    assert len(w.visible) == 1
    assert not w.fail_btn.isEnabled()
    w.note.setText("供电故障")
    w.fail_btn.click()
    row, = db.history()
    assert row["result"] == "待返修" and not row["file"] and row["note"] == "供电故障"


@pytest.mark.parametrize("brand", [HIK, DAHUA])
def test_preview_move_capture_record(window, app, db, simulator, brand):
    w = window
    from dataclasses import replace
    db.edit(replace(w.cam, brand=brand))
    w.reload()
    simulator.require_auth = True
    w.start_preview("tech", "session-only", JPEG)
    until(app, w.fresh)
    assert w.cam.current == ONLINE and w.monitor.image.width() == 360
    assert not w.turn.isEnabled() and not w.pass_btn.isEnabled()
    w.picture.click()
    w.arrows["Right"].click()
    assert not w.items.isEnabled() and not w.capture_btn.isEnabled()
    until(app, lambda: not w.motion)
    assert w.turn.isEnabled() and not w.turn.isChecked()
    w.turn.click()
    assert not w.pass_btn.isEnabled()
    w.capture_btn.click()
    assert w.pass_btn.isEnabled()
    w.pass_btn.click()
    row, = db.history()
    assert [row[k] for k in ("picture", "motion", "result")] == ["正常", "正常", "通过"]
    assert not w.pass_btn.isEnabled()
    history = History(w, db, w.cam)
    assert history.path.is_file() and history.open_image.isEnabled()
    history.reject()
    w.capture_btn.click()
    w.search.setText("检修二组")
    assert w.cam.name == "B" and not w.password and not w.preview
    assert not w.shot and not w.moved and not w.picture.isChecked()
    assert b"session-only" not in (db.root / "maintenance.sqlite3").read_bytes()


def test_fixed_camera_and_no_stale_evidence(window, app, db):
    w = window
    w.search.setText("检修二组")
    w.start_preview("", "", JPEG)
    until(app, w.fresh)
    assert not w.turn.isEnabled() and not any(b.isEnabled() for b in w.arrows.values())
    w.picture.click()
    w.capture_btn.click()
    assert w.pass_btn.isEnabled()
    w.pass_btn.click()
    assert db.history()[0]["motion"] == FIXED
    w.last_frame -= 5
    w.capture()
    assert not w.shot


def test_unconfirmed_stop_blocks_approval_until_retry(window, app, db, simulator):
    from dataclasses import replace
    w = window
    db.edit(replace(w.cam, brand=DAHUA))
    w.reload()
    simulator.fail = "action=stop"
    w.start_preview("", "", JPEG)
    until(app, w.fresh)
    w.arrows["Down"].click()
    until(app, lambda: not w.motion)
    assert w.unconfirmed and not w.items.isEnabled() and not w.pass_btn.isEnabled()
    simulator.fail = "never"
    w.stop_btn.click()
    until(app, lambda: not w.motion)
    assert not w.unconfirmed and w.items.isEnabled() and not w.turn.isEnabled()
