"""Single-user local ledger. Existing Office databases are never opened for writes."""
from __future__ import annotations

import ipaddress
import json
import sqlite3
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

HIK, DAHUA, UNKNOWN = "海康威视", "大华", "待确认"
PTZ, FIXED = "云台机", "固定机"
UNTESTED, ONLINE, OFFLINE = "待测", "在线", "离线"
FRESH_SECONDS = 300
NETWORKS = tuple(ipaddress.ip_network(cidr) for cidr in
                 ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))


def stamp(when: float) -> str:
    return datetime.fromtimestamp(when).strftime("%Y-%m-%d %H:%M:%S") if when else "未检测"


@dataclass(frozen=True)
class Camera:
    name: str
    ip: str = ""
    location: str = ""
    cabinet: str = ""
    number: str = ""
    brand: str = UNKNOWN
    kind: str = UNKNOWN
    channel: int = 1
    http_port: int = 80
    rtsp_port: int = 554
    https: bool = False
    username: str = ""
    memo: str = ""
    extra: dict[str, str] = field(default_factory=dict)
    id: int = 0
    status: str = UNTESTED
    checked: float = 0
    detail: str = ""
    protected: bytes = field(default=b"", repr=False, compare=False)

    @property
    def endpoint(self):
        return self.ip, self.channel, self.http_port, self.rtsp_port, self.https

    def validate(self):
        if not self.name.strip():
            raise ValueError("请填写点位名称")
        if self.ip:
            try:
                ipaddress.IPv4Address(self.ip)
            except ValueError:
                raise ValueError("请填写正确的 IPv4 地址，未分配时可留空") from None
        if self.brand not in (HIK, DAHUA, UNKNOWN) or self.kind not in (PTZ, FIXED, UNKNOWN):
            raise ValueError("请选择设备品牌与类型")
        if not 1 <= self.channel <= 512 or not all(1 <= p <= 65535 for p in (self.http_port, self.rtsp_port)):
            raise ValueError("请核对视频通道及端口号")

    def target(self, *, require_brand=True):
        self.validate()
        if not self.ip:
            raise ValueError("请先填写设备 IP")
        if not any(ipaddress.ip_address(self.ip) in net for net in NETWORKS):
            raise ValueError("仅允许连接台账中的局域网摄像机")
        if require_brand and self.brand == UNKNOWN:
            raise ValueError("请先在台账里确认品牌")

    @property
    def identity(self) -> str:
        # A recorder may have many logical channels at one IP.
        key = (self.cabinet, self.number) if self.cabinet and self.number else (
            self.location, self.name, self.ip, self.channel)
        return json.dumps(key, ensure_ascii=False).casefold()

    @property
    def current(self) -> str:
        return self.status if 0 <= time.time() - self.checked <= FRESH_SECONDS else UNTESTED

    def matches(self, keyword: str) -> bool:
        haystack = " ".join([self.name, self.ip, self.location, self.number, str(self.channel),
                             self.cabinet, self.brand, self.memo, *self.extra.values()]).casefold()
        return all(k in haystack for k in keyword.casefold().split())


class Ledger:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(root / "maintenance.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS devices(
            id INTEGER PRIMARY KEY, identity TEXT UNIQUE NOT NULL, profile TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '待测', checked REAL DEFAULT 0, detail TEXT DEFAULT '',
            archived INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS shots(
            id INTEGER PRIMARY KEY, device INTEGER REFERENCES devices(id), at REAL,
            file TEXT UNIQUE, source TEXT, profile TEXT);
        CREATE TABLE IF NOT EXISTS checks(
            id INTEGER PRIMARY KEY, device INTEGER REFERENCES devices(id), at REAL,
            profile TEXT, connection TEXT, picture TEXT, motion TEXT, result TEXT,
            note TEXT, shot INTEGER REFERENCES shots(id));
        CREATE INDEX IF NOT EXISTS shots_by_device ON shots(device,at);
        CREATE INDEX IF NOT EXISTS checks_by_device ON checks(device,at);
        CREATE UNIQUE INDEX IF NOT EXISTS checked_shot ON checks(shot) WHERE shot IS NOT NULL;
        """)
        if "secret" not in {r[1] for r in self.db.execute("PRAGMA table_info(devices)")}:
            with self.db:
                self.db.execute("ALTER TABLE devices ADD COLUMN secret BLOB NOT NULL DEFAULT X''")

    @staticmethod
    def profile(cam: Camera) -> str:
        data = asdict(cam)
        for key in ("id", "status", "checked", "detail", "protected"):
            del data[key]
        return json.dumps(data, ensure_ascii=False)

    def cameras(self) -> list[Camera]:
        return [Camera(**json.loads(row["profile"]), id=row["id"], status=row["status"],
                       checked=row["checked"], detail=row["detail"], protected=row["secret"])
                for row in self.db.execute("SELECT * FROM devices WHERE archived=0 ORDER BY identity")]

    def add(self, cams: list[Camera]) -> int:
        if not cams:
            raise ValueError("没有可导入的设备")
        with self.db:
            for cam in cams:
                cam.validate()
                try:
                    cur = self.db.execute("INSERT INTO devices(identity,profile,secret) VALUES(?,?,?)",
                                          (cam.identity, self.profile(cam), cam.protected))
                except sqlite3.IntegrityError:
                    raise ValueError(f"点位「{cam.name}」与现有记录重复，请核对屏柜与通道号。未写入任何行。") from None
        return cur.lastrowid

    def import_plan(self, cams):
        current = {c.identity: c for c in self.cameras()}
        additions, updates = [], []
        for c in cams:
            prev = current.get(c.identity)
            if prev is None:
                additions.append(c)
            elif not c.protected:
                continue
            elif c.endpoint != prev.endpoint or not c.ip or (
                    prev.brand != UNKNOWN and c.brand not in (prev.brand, UNKNOWN)):
                raise ValueError(f"点位「{c.name}」地址、品牌或通道不符，无法更新密码，请核对台账")
            else:
                updates.append(replace(prev, username=c.username or prev.username, protected=c.protected))
        if not additions and not updates:
            raise ValueError("该厂区已存在这些点位，且没有需要更新的密码")
        return additions, updates

    def import_rows(self, cams):
        additions, updates = self.import_plan(cams)
        with self.db:
            for c in updates:
                self.db.execute("""UPDATE devices SET profile=?,secret=? WHERE id=? AND archived=0""",
                                (self.profile(c), c.protected, c.id))
            if additions:
                # Keep all changes in the outer transaction.
                for c in additions:
                    c.validate()
                    cur = self.db.execute("INSERT INTO devices(identity,profile,secret) VALUES(?,?,?)",
                                          (c.identity, self.profile(c), c.protected))
                return cur.lastrowid
            return updates[0].id

    def reset_status(self):
        with self.db:
            self.db.execute("UPDATE devices SET checked=0,status='待测',detail=''")

    def edit(self, cam: Camera):
        cam.validate()
        try:
            with self.db:
                self.db.execute("""UPDATE devices SET identity=?,profile=?,secret=?,checked=0,status='待测',detail=''
                                WHERE id=?""", (cam.identity, self.profile(cam), cam.protected, cam.id))
        except sqlite3.IntegrityError:
            raise ValueError("已存在相同的屏柜和通道号或点位") from None

    def archive(self, cam: Camera):
        with self.db:
            self.db.execute("UPDATE devices SET archived=1,identity=?,secret=X'' WHERE id=?",
                            (f"archived:{cam.id}", cam.id))

    def update_status(self, cam: Camera, status: str, detail: str, event: str = "") -> Camera:
        when = time.time()
        with self.db:
            cur = self.db.execute("""UPDATE devices SET status=?,checked=?,detail=?
                                  WHERE id=? AND profile=? AND archived=0""",
                                  (status, when, detail, cam.id, self.profile(cam)))
            if cur.rowcount and event:
                self.db.execute("""INSERT INTO checks(device,at,profile,connection,picture,motion,result,note)
                                   VALUES(?,?,?,?,?,?,?,?)""",
                                (cam.id, when, self.profile(cam), status, "", "", event, detail))
        return replace(cam, status=status, checked=when, detail=detail)

    def capture(self, cam: Camera, jpeg: bytes, source: str) -> tuple[int, Path]:
        if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
            raise ValueError("抓图失败，请重新连接")
        now = datetime.now()
        file = Path("抓图") / now.strftime("%Y-%m-%d") / f"{now:%H%M%S}_{cam.id}_{uuid4().hex[:8]}.jpg"
        path = self.root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as dest:
            dest.write(jpeg)
        try:
            with self.db:
                cur = self.db.execute("INSERT INTO shots(device,at,file,source,profile) VALUES(?,?,?,?,?)",
                                      (cam.id, now.timestamp(), file.as_posix(), source, self.profile(cam)))
        except sqlite3.Error:
            path.unlink(missing_ok=True)
            raise
        return cur.lastrowid, path

    def record(self, cam: Camera, *, picture: bool, moved: bool, motion_ok: bool,
               shot: int | None, note: str, passed: bool):
        active = self.db.execute("SELECT status,checked FROM devices WHERE id=? AND profile=? AND archived=0",
                                 (cam.id, self.profile(cam))).fetchone()
        if not active:
            raise ValueError("设备信息已变更，请重新打开台账")
        cam = replace(cam, status=active["status"], checked=active["checked"])
        if shot is not None:
            row = self.db.execute("""SELECT file FROM shots WHERE id=? AND device=? AND profile=?
                                  AND NOT EXISTS(SELECT 1 FROM checks WHERE shot=shots.id)""",
                                  (shot, cam.id, self.profile(cam))).fetchone()
            if not row or not (self.root / row[0]).is_file():
                raise ValueError("本次抓图不可用，请重新抓图")
        fixed = cam.kind == FIXED
        motion_ok = cam.kind == PTZ and moved and motion_ok
        if passed and not (cam.current == ONLINE and picture and (motion_ok or fixed) and shot):
            raise ValueError("通过验收需设备在线、画面正常、完成抓图，并确认云台转动或登记为固定机")
        if not passed and not note.strip():
            raise ValueError("请填写仍需维修的问题")
        with self.db:
            self.db.execute("""INSERT INTO checks(device,at,profile,connection,picture,motion,result,note,shot)
                           VALUES(?,?,?,?,?,?,?,?,?)""", (
                cam.id, time.time(), self.profile(cam), cam.current,
                "正常" if picture else "未确认", "固定机" if fixed else ("正常" if motion_ok else "未确认"),
                "通过" if passed else "待返修", note.strip(), shot))

    def history(self, device: int | None = None, include_tests: bool = False):
        return list(self.db.execute("""
            SELECT c.device,c.at,c.profile,c.result,c.connection,c.picture,c.motion,c.note,s.file
              FROM checks c LEFT JOIN shots s ON c.shot=s.id WHERE (? IS NULL OR c.device=?)
              AND (? OR c.result IN ('通过','待返修'))
            UNION ALL
            SELECT s.device,s.at,s.profile,'抓图','','','',s.source,s.file FROM shots s
              WHERE (? IS NULL OR s.device=?) AND NOT EXISTS(SELECT 1 FROM checks WHERE shot=s.id)
            ORDER BY at DESC""", (device, device, include_tests, device, device)))
