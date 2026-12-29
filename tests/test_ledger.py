from dataclasses import replace
import json
import sqlite3
import time

from openpyxl import load_workbook
import pytest

from camera_office.exchange import read_ledger, write_ledger
from camera_office.secrets_win import reveal
from camera_office.ledger import Camera, DAHUA, FIXED, HIK, OFFLINE, ONLINE, PTZ, UNKNOWN, UNTESTED


def test_csv_import_original_columns_and_password_isolation(tmp_path):
    path = tmp_path / "table.csv"
    path.write_text("点位名称,IP地址,安装位置,汇集屏柜,通道号,管理员账号,管理员密码,备注,区号,在线状态\n"
                    "入口,10.0.0.2,配电层,A,001,operator,ignore-me,有护罩,四区,在线\n", encoding="utf-8-sig")
    cam, = read_ledger(path)
    assert cam.cabinet == "A" and cam.number == "001" and cam.username == "operator"
    assert cam.extra == {"区号": "四区"} and "ignore-me" not in repr(cam)
    assert reveal(cam.protected) == "ignore-me"
    assert cam.brand == UNKNOWN and cam.current == UNTESTED and cam.matches("入口 四区 10.0.")


def test_excel_roundtrip_with_custom_fields_and_text(tmp_path):
    cam = Camera("东门", "192.168.3.12", "站外", "A2", "001", DAHUA, PTZ, 4, 443, 8554,
                 True, "technician", "=1+2", {"自定义": "值"})
    path = tmp_path / "设备.xlsx"
    write_ledger(path, [cam])
    assert read_ledger(path) == [cam]
    book = load_workbook(path)
    assert book.active["P2"].data_type == "s"
    assert book.active.freeze_panes == "B2"
    book.close()


@pytest.mark.parametrize("version", [1, 5])
def test_read_old_db_without_modification(tmp_path, version):
    path = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(path)
    custom = json.dumps({"序列号": "ABC", "品牌": "海康", "口令": "omit"})
    if version == 1:
        conn.execute("CREATE TABLE cameras(name,ip_address,location,cabinet,channel_no,admin_user,admin_password,extra_fields,remark)")
        conn.execute("INSERT INTO cameras VALUES('东门','10.0.0.3','楼顶','A','01','user','omit',?,'备注')", (custom,))
    else:
        conn.execute("CREATE TABLE camera_ledger(camera_name,ip_address,cabinet,channel_no,custom_attrs_json,deleted_at,remark)")
        conn.execute("INSERT INTO camera_ledger VALUES('东门','10.0.0.3','A','01',?,NULL,'备注')", (custom,))
        conn.execute("INSERT INTO camera_ledger VALUES('移除','','B','01','{}','2025','')")
    conn.commit()
    conn.close()
    before = path.read_bytes()
    cam, = read_ledger(path)
    assert cam.extra == {"序列号": "ABC"} and "omit" not in repr(cam)
    if version == 1:
        assert reveal(cam.protected) == "omit"
    assert cam.brand == HIK and cam.memo == "备注" and cam.number == "01"
    assert before == path.read_bytes()


@pytest.mark.parametrize("bad", ["ip", "1.0", "10.0.3.256", "http://127.0.0.1/", "a@localhost"])
def test_invalid_addresses(bad):
    with pytest.raises(ValueError):
        Camera("入口", bad).validate()


def test_atomic_add_and_different_channels(db):
    a = Camera("入口", "10.0.0.3", channel=1)
    b = replace(a, channel=2)
    db.add([a, b])
    with pytest.raises(ValueError):
        db.add([Camera("不写入"), b])
    assert [c.channel for c in db.cameras()] == [1, 2]
    with pytest.raises(ValueError):
        db.add([Camera("甲", cabinet="C", number="1"), Camera("乙", cabinet="c", number="1")])
    assert len(db.cameras()) == 2


def test_status_expiry_and_change_resets(db):
    db.add([Camera("A")])
    cam = db.update_status(db.cameras()[0], OFFLINE, "无响应")
    assert cam.current == OFFLINE
    assert replace(cam, checked=time.time()-301).current == UNTESTED
    db.edit(replace(cam, name="B"))
    db.update_status(cam, ONLINE, "过期结果")
    assert db.cameras()[0].current == UNTESTED


def test_history_integrity(db, jpg):
    db.add([Camera("A", kind=PTZ), Camera("B", kind=FIXED)])
    cam, other = [db.update_status(c, ONLINE, "") for c in db.cameras()]
    shot, path = db.capture(cam, jpg, "主码流")
    assert db.history(cam.id)[0]["result"] == "抓图" and path.read_bytes() == jpg
    valid = dict(picture=True, moved=True, motion_ok=True, shot=shot, note="", passed=True)
    for key in ["picture", "moved", "motion_ok", "shot"]:
        with pytest.raises(ValueError):
            db.record(cam, **{**valid, key: None})
    with pytest.raises(ValueError):
        db.record(other, **valid)
    with pytest.raises(ValueError):
        db.record(cam, **{**valid, "passed": False})
    db.record(cam, **valid)
    with pytest.raises(ValueError):
        db.record(cam, **valid)
    db.archive(cam)
    assert len(db.cameras()) == len(db.history()) == 1
    assert db.history()[0]["result"] == "通过"
    second, file = db.capture(other, jpg, "连续抓图")
    file.unlink()
    with pytest.raises(ValueError):
        db.record(other, **{**valid, "shot": second})
