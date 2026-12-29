"""Camera-specific HTTPS client. No generic proxy or client-selected remote URL."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import http.client
import ipaddress
import json
import ssl

from .camera import DeviceError, MAX_FRAME, StopUnconfirmed
from .ledger import NETWORKS, UNTESTED

ATTRS = ("ip", "brand", "kind", "http_port", "rtsp_port", "channel", "https")


def private_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in net for net in NETWORKS):
        raise ValueError("服务器地址必须是内网 IPv4")
    return str(ip)


def target(cam):
    cam.target(require_brand=False)
    return {k: getattr(cam, k) for k in ATTRS}


def allowlist(site_id, name, cameras):
    rows = []
    for cam in cameras:
        if cam.ip:
            item = target(cam)
            if item not in rows:
                rows.append(item)
    if not rows:
        raise ValueError("请先录入带 IP 的设备")
    return json.dumps(dict(site=site_id, name=name, devices=rows), ensure_ascii=False, indent=2)


@dataclass(frozen=True)
class Pairing:
    site: str
    host: str
    port: int
    cert: str = field(repr=False)
    token: str = field(repr=False)

    def dump(self):
        return json.dumps(asdict(self))

    @classmethod
    def load(cls, raw, site):
        try:
            item = cls(**json.loads(raw))
            private_ip(item.host)
            if not (1024 <= item.port <= 65535 and 32 <= len(item.token) <= 256 and
                    item.token.isascii() and item.token.isprintable()):
                raise ValueError
            item.context()
        except (ValueError, TypeError, AttributeError, OSError):
            raise ValueError("服务器配对文件无效，请重新生成") from None
        if item.site != site:
            raise ValueError("配对文件属于其他厂区，请切换台账后重试")
        return item

    def context(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_verify_locations(cadata=self.cert)
        return ctx

    @contextmanager
    def request(self, action, cam=None, **values):
        body = json.dumps(dict(site=self.site, action=action, camera=target(cam) if cam else None,
                               **values)).encode()
        conn = http.client.HTTPSConnection(self.host, self.port, timeout=12, context=self.context())
        try:
            conn.request("POST", "/camera", body, {"Authorization": "Bearer " + self.token,
                                                    "Content-Type": "application/json"})
            with conn.getresponse() as r:
                if r.status != 200:
                    if r.status == 403:
                        raise DeviceError("厂区或来源未获中转授权，请核对配对文件及清单")
                    if r.status == 409:
                        raise DeviceError("服务器到设备的出口与网卡 2 不符，请检查路由")
                    if r.status == 423:
                        raise StopUnconfirmed("未确认停止，请再次按停止并现场核对")
                    if r.status == 502:
                        result = json.loads(r.read(2048))
                        raise DeviceError(result["message"], result.get("status", UNTESTED))
                    raise DeviceError("中转服务暂不可用，请检查服务器")
                yield r
        except ssl.SSLError:
            raise DeviceError("中转证书校验失败，请核对服务器配对文件") from None
        except (OSError, http.client.HTTPException, ValueError, KeyError):
            raise DeviceError("中转连接异常，请检查服务器网卡 1 和服务状态") from None
        finally:
            conn.close()

    def rpc(self, action, cam=None, **values):
        with self.request(action, cam, **values) as r:
            return json.loads(r.read(4096))

    def probe(self, cam):
        try:
            data = self.rpc("probe", cam)
            return data["status"], data["message"]
        except (DeviceError, ValueError) as e:
            return UNTESTED, str(e)


class RemoteDevice:
    def __init__(self, link, cam, user, password):
        self.link = link
        self.cam = cam
        self.auth = dict(user=user, password=password)

    def close(self):
        self.auth.clear()

    def snapshot(self):
        with self.link.request("picture", self.cam, **self.auth) as r:
            data = r.read(MAX_FRAME + 1)
            if len(data) > MAX_FRAME or not data.startswith(b"\xff\xd8"):
                raise DeviceError("中转未返回有效图片")
            return data

    def nudge(self, direction, cancel):
        if cancel.is_set():
            return
        try:
            self.link.rpc("move", self.cam, direction=direction, **self.auth)
        except DeviceError as e:
            raise StopUnconfirmed("无法确认云台已停止，请按停止并在现场核对。" + str(e)) from None
        if cancel.is_set():
            self.stop(direction)

    def stop(self, direction):
        try:
            self.link.rpc("stop", self.cam, direction=direction, **self.auth)
        except DeviceError:
            raise StopUnconfirmed("未确认停止，请再次按停止并在现场核对") from None
