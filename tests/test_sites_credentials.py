from dataclasses import replace
import json
import sqlite3
import time

from openpyxl import load_workbook
from PySide6.QtWidgets import QMessageBox
import pytest

from camera_office.camera import JPEG
from camera_office.exchange import read_ledger, write_ledger
from camera_office.forms import CameraForm
from camera_office.ledger import Camera, HIK, DAHUA, FIXED, Ledger
from camera_office.relay import Pairing
from camera_office.secrets_win import seal, reveal
from camera_office.sites import Sites
from camera_office.window import Window


def test_upgrade_in_place_and_fill_existing_credentials(tmp_path):
    old = Camera("东门", "10.0.0.1", "楼下", "A", "01", HIK, FIXED, memo="原记录")
    conn = sqlite3.connect(tmp_path / "maintenance.sqlite3")
    conn.execute("""CREATE TABLE devices(id INTEGER PRIMARY KEY,identity TEXT UNIQUE,profile TEXT,
                 status DEFAULT '待测',checked DEFAULT 0,detail DEFAULT '',archived DEFAULT 0)""")
    conn.execute("INSERT INTO devices(identity,profile) VALUES(?,?)", (old.identity, Ledger.profile(old)))
    conn.commit()
    conn.close()
    sites = Sites(tmp_path)
    store = sites.open()
    try:
        assert store.cameras()[0].name == old.name
        store.import_rows([replace(old, username="tech", protected=seal("temporary value"), memo="新记录")])
        cam, = store.cameras()
        assert reveal(cam.protected) == "temporary value" and cam.username == "tech"
        assert cam.memo == "原记录"
        with pytest.raises(ValueError):
            store.import_rows([Camera("未写入"), replace(cam, ip="10.0.0.2")])
        assert len(store.cameras()) == 1
        store.archive(cam)
        assert store.db.execute("SELECT secret FROM devices").fetchone()[0] == b""
    finally:
        store.db.close()


def test_xlsx_protected_roundtrip_and_export(db, tmp_path, jpg):
    path = tmp_path / "template.xlsx"
    write_ledger(path, [])
    book = load_workbook(path)
    sheet = book.active
    names = {v.value: v.column for v in sheet[1]}
    for k, v in {"点位名称": "西门", "管理员账号": "user", "管理员密码": " 001 临时! # "}.items():
        sheet.cell(2, names[k], v)
    book.save(path)
    book.close()
    cam, = read_ledger(path)
    assert reveal(cam.protected) == " 001 临时! # "
    db.import_rows([cam])
    cam, = db.cameras()
    db.capture(cam, jpg, "test")
    assert "protected" not in json.loads(db.history()[0]["profile"])
    assert "临时" not in repr(cam)
    assert "临时".encode() not in (tmp_path / "maintenance.sqlite3").read_bytes()
    out = tmp_path / "export.xlsx"
    write_ledger(out, [cam])
    assert not read_ledger(out)[0].protected
    book = load_workbook(out)
    assert "管理员密码" not in [v.value for v in book.active[1]]
    book.close()


@pytest.mark.parametrize("header", ["密码", "设备密码", "管理员密码", "Password", "登录密码"])
def test_password_headers_preserve_leading_zero(header, tmp_path):
    path = tmp_path / "in.csv"
    path.write_text(f"点位名称,账号,{header}\n西门,tech,001234\n", encoding="utf-8-sig")
    cam, = read_ledger(path)
    assert cam.username == "tech" and reveal(cam.protected) == "001234"
    assert not cam.extra


def test_independent_sites_and_credential_boundary(tmp_path, relay, jpg):
    sites = Sites(tmp_path)
    first = sites.current
    sites.save("一厂", rename=True)
    with pytest.raises(ValueError):
        sites.save("一厂")
    second = sites.save("二厂")
    a = Camera("同名", "127.0.0.1", brand=HIK, username="a", protected=seal("one"))
    pair = replace(relay(a), site=first)
    sites.save_link(pair)
    assert pair.token.encode() not in sites.file.read_bytes()
    one = sites.open()
    one.add([a])
    one.capture(one.cameras()[0], jpg, "test")
    one.db.close()
    two = sites.open(second)
    assert sites.link() is None
    with pytest.raises(ValueError):
        sites.save_link(pair)
    with pytest.raises(ValueError):
        Pairing.load(pair.dump(), second)
    two.add([replace(a, protected=seal("two"))])
    assert not two.history() and two.root != one.root and Sites(tmp_path).name == "二厂"
    two.db.close()
    one = sites.open(first)
    assert sites.link() == pair
    assert len(one.history()) == 1 and reveal(one.cameras()[0].protected) == "one"
    one.db.close()


def test_saved_password_one_click_via_gateway_and_switch(tmp_path, simulator, app, relay, monkeypatch):
    sites = Sites(tmp_path)
    store = sites.open()
    simulator.require_auth = True
    cam = Camera("设备", "127.0.0.1", brand=DAHUA, kind=FIXED, username="tech",
                 protected=seal("test data"), http_port=simulator.server_port)
    store.add([cam])
    sites.save_link(relay(cam, site=sites.current))
    site = sites.current
    second = sites.save("厂区 B")
    monkeypatch.setattr("camera_office.window.ConnectDialog", lambda *_: pytest.fail("unexpected prompt"))
    w = Window(store, sites)
    try:
        w.mode = JPEG
        w.connect_btn.click()
        end = time.monotonic() + 6
        while not w.fresh() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        assert w.fresh() and any(c[3] for c in simulator.calls)
        w.capture_btn.click()
        assert w.shot
        w.site_box.setCurrentIndex(w.site_box.findData(second))
        assert w.cam is None and w.preview is None and not w.password and not w.link and not w.shot
        assert not w.store.history()
        w.site_box.setCurrentIndex(w.site_box.findData(site))
        assert w.link and w.cam.name == "设备" and not w.preview and w.store.history()
    finally:
        w.close()
        w.store.db.close()


def test_edit_password_clear_and_endpoint_change(app, db, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    win = Window(db)
    try:
        c = Camera("编辑", "10.1.1.1", protected=seal("sample"))
        form = CameraForm(win, c)
        assert not form.password.text()
        form.edits["ip"].setText("10.1.1.2")
        form.accept()
        assert not form.cam.protected
        form = CameraForm(win, c)
        form.erase.setChecked(True)
        form.accept()
        assert not form.cam.protected
    finally:
        win.close()
