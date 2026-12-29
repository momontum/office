"""Template import/export and read-only migration of both older Office ledgers."""
import csv
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .ledger import Camera, DAHUA, HIK, UNKNOWN, FIXED, PTZ, stamp
from .secrets_win import seal

FIELDS = ("点位名称", "IP地址", "安装位置", "汇集屏柜", "通道号", "品牌", "设备类型", "视频通道",
          "HTTP端口", "RTSP端口", "HTTPS", "管理员账号", "在线状态", "检测时间")
SECRET = re.compile(r"密码|口令|密钥|令牌|password|passphrase|passwd|pwd|secret|token|凭据|rtsp地址|取流地址", re.I)
PASSWORD = "管理员密码"
PASSWORD_KEYS = {"密码", "登录密码", "管理员密码", "设备密码", "摄像机密码", "摄像头密码", "口令",
                 "password", "admin_password", "passwd", "pwd"}
ALIASES = {"摄像头名称": "点位名称", "摄像机名称": "点位名称", "IP": "IP地址",
           "账号": "管理员账号", "登录账号": "管理员账号", "设备账号": "管理员账号", "用户名": "管理员账号",
           "设备品牌": "品牌", "摄像头类型": "设备类型"}


def column(value):
    key = text(value)
    return PASSWORD if key.casefold() in PASSWORD_KEYS else ALIASES.get(key, key)


def text(value):
    return "" if value is None else str(value).strip()


def _make(row, protected=b""):
    name = row.get("点位名称", "")
    brand = row.get("品牌", "")
    kind = row.get("设备类型", "")
    secure = row.get("HTTPS", "").lower() in ("是", "1", "true", "yes")
    # Keep unrecognized manufacturer and type information for manual identification.
    extra = {k: v for k, v in row.items() if k not in FIELDS and k != "备注" and not SECRET.search(k)}
    for key in list(extra):
        if "://" in extra[key] and "@" in extra[key]:
            del extra[key]
    if "海康" in brand or "hikvision" in brand.lower():
        brand = HIK
    elif "大华" in brand or "dahua" in brand.lower():
        brand = DAHUA
    elif brand and brand != UNKNOWN:
        extra["原品牌"] = brand
        brand = UNKNOWN
    if kind in ("球机", "云台", "PTZ"):
        kind = PTZ
    elif kind in ("枪机", "固定", "定焦机"):
        kind = FIXED
    elif kind and kind not in (FIXED, PTZ, UNKNOWN):
        extra["原设备类型"] = kind
        kind = UNKNOWN
    try:
        return Camera(name=name, ip=row.get("IP地址", ""), location=row.get("安装位置", ""),
                      cabinet=row.get("汇集屏柜", ""), number=row.get("通道号", ""),
                      brand=brand or UNKNOWN, kind=kind or UNKNOWN, channel=int(row.get("视频通道") or 1),
                      http_port=int(row.get("HTTP端口") or (443 if secure else 80)),
                      rtsp_port=int(row.get("RTSP端口") or 554), https=secure,
                      username=row.get("管理员账号", ""), memo=row.get("备注", ""), extra=extra,
                      protected=protected)
    except ValueError:
        raise ValueError("端口和视频通道须为整数") from None


def _legacy(path: Path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        fields = {}
        if "camera_ledger" in tables:
            rows = db.execute("SELECT * FROM camera_ledger")
        elif "cameras" in tables:
            if "camera_field_defs" in tables:
                fields = {r[0]: "" for r in db.execute(
                    "SELECT field_name FROM camera_field_defs ORDER BY sort_order,id")}
            rows = db.execute("SELECT * FROM cameras")
        else:
            raise ValueError("没有找到旧版摄像机台账")
        for r in rows:
            data = dict(r)
            if data.get("deleted_at"):
                continue
            attrs = json.loads(data.get("custom_attrs_json") or data.get("extra_fields") or "{}")
            if not isinstance(attrs, dict):
                raise ValueError("旧台账扩展字段格式错误")
            attrs = {**fields, **attrs}
            attrs = {ALIASES.get(k, k): v for k, v in attrs.items()}
            attrs.update({"点位名称": data.get("camera_name") or data.get("name"), "IP地址": data["ip_address"],
                          "汇集屏柜": data["cabinet"], "通道号": data["channel_no"], "备注": data.get("remark")})
            if "location" in data:
                attrs.update({"安装位置": data["location"], "管理员账号": data.get("admin_user")})
            if data.get("admin_password"):
                attrs[PASSWORD] = data["admin_password"]
            yield attrs


def _sheet(rows):
    headers = [column(k) for k in next(rows, [])]
    if "点位名称" not in headers:
        raise ValueError("缺少「点位名称」或「摄像头名称」表头")
    used = [k for k in headers if k]
    if len(used) != len(set(used)):
        raise ValueError("表头有重复列，请核对模板")
    for values in rows:
        yield {k: v for k, v in zip(headers, values) if k}


def _rows(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = book["台账数据"] if "台账数据" in book.sheetnames else book.active
            yield from _sheet(sheet.iter_rows(values_only=True))
        finally:
            book.close()
    elif suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            yield from _sheet(csv.reader(f))
    elif suffix in (".sqlite3", ".sqlite", ".db"):
        yield from _legacy(path)
    else:
        raise ValueError("请选择 Excel、CSV 或旧版 SQLite 文件")


def read_ledger(path: Path) -> list[Camera]:
    result = []
    keys = set()
    for i, row in enumerate(_rows(path), 2):
        if not any(text(v) for v in row.values()):
            continue
        try:
            value = row.get(PASSWORD)
            protected = seal(str(value)) if value is not None else b""
            cam = _make({k: text(v) for k, v in row.items() if not SECRET.search(k)}, protected)
            cam.validate()
            if cam.identity in keys:
                raise ValueError("屏柜与通道号或点位重复")
            keys.add(cam.identity)
            result.append(cam)
        except ValueError as e:
            raise ValueError(f"第 {i} 行，{e}") from None
    if not result:
        raise ValueError("文件中没有设备数据")
    return result


def write_ledger(path: Path, cameras: list[Camera]):
    wb = Workbook()
    sheet = wb.active
    sheet.title = "台账数据"
    custom = list(dict.fromkeys(k for c in cameras for k in c.extra
                                if k not in FIELDS and k != "备注" and not SECRET.search(k)))
    headers = list(FIELDS)
    if not cameras:
        headers.insert(headers.index("管理员账号")+1, PASSWORD)
    sheet.append([*headers, *custom, "备注"])
    for c in cameras:
        sheet.append([c.name, c.ip, c.location, c.cabinet, c.number, c.brand, c.kind, c.channel, c.http_port,
                      c.rtsp_port, "是" if c.https else "否", c.username, c.current, stamp(c.checked),
                      *[c.extra.get(k, "") for k in custom], c.memo])
    for row in sheet:
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            if cell.row == 1:
                cell.fill = PatternFill("solid", fgColor="134956")
                cell.font = Font(bold=True, color="FFFFFF")
                sheet.column_dimensions[get_column_letter(cell.column)].width = 25 if cell.column in (1, 2, 3, 14, sheet.max_column) else 16
    sheet.row_dimensions[1].height = 26
    if not cameras:
        for key in ("通道号", "管理员账号", PASSWORD):
            sheet.column_dimensions[get_column_letter(headers.index(key)+1)].number_format = "@"
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    wb.save(path)
    wb.close()
