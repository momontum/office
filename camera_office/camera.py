"""Vendor interfaces for individual ledger entries. No discovery or stored passwords."""
from __future__ import annotations

import socket
import threading
import time
from urllib.parse import quote, urlencode

import requests
from defusedxml.ElementTree import fromstring
from requests.auth import HTTPDigestAuth

from .ledger import Camera, DAHUA, HIK, OFFLINE, ONLINE, PTZ, UNKNOWN, UNTESTED

DIRECTIONS = {"Left": (-20, 0), "Right": (20, 0), "Up": (0, 20), "Down": (0, -20)}
RTSP_MAIN = "实时视频 · 主码流"
RTSP_SUB = "实时视频 · 子码流"
JPEG = "连续抓图 · HTTP"
MAX_FRAME = 12 * 1024 * 1024


class DeviceError(Exception):
    def __init__(self, message, status=UNTESTED):
        super().__init__(message)
        self.status = status


class StopUnconfirmed(DeviceError):
    pass


def picture_path(cam: Camera):
    cam.target()
    if cam.brand == HIK:
        return f"/ISAPI/Streaming/channels/{cam.channel}01/picture"
    return f"/cgi-bin/snapshot.cgi?channel={cam.channel}"


def rtsp_url(cam: Camera, user: str, password: str, sub: bool):
    cam.target()
    auth = f"{quote(user, safe='')}:{quote(password, safe='')}@" if user else ""
    if cam.brand == HIK:
        path = f"/Streaming/Channels/{cam.channel}0{2 if sub else 1}"
    else:
        path = f"/cam/realmonitor?channel={cam.channel}&subtype={int(sub)}"
    return f"rtsp://{auth}{cam.ip}:{cam.rtsp_port}{path}"


class _BoundAdapter(requests.adapters.HTTPAdapter):
    def __init__(self, source):
        self.source = source
        super().__init__()

    def init_poolmanager(self, connections, maxsize, block=False, **opts):
        super().init_poolmanager(connections, maxsize, block, source_address=(self.source, 0), **opts)


class Device:
    def __init__(self, cam: Camera, user="", password="", *, source=None):
        cam.target()
        self.cam = cam
        self.base = f"{'https' if cam.https else 'http'}://{cam.ip}:{cam.http_port}"
        self.session = requests.Session()
        self.session.trust_env = False
        if source:
            self.session.mount(self.base, _BoundAdapter(source))
        if user:
            self.session.auth = HTTPDigestAuth(user, password)

    def close(self):
        self.session.close()

    def request(self, path, xml=None, *, limit=65536, probe=False):
        try:
            with self.session.request(
                "GET" if xml is None else "PUT", self.base + path,
                data=xml, headers={"Content-Type": "application/xml"} if xml is not None else {},
                timeout=(2, 2 if probe or xml is not None else 4), stream=True, allow_redirects=False,
            ) as response:
                if response.status_code in (401, 403):
                    raise DeviceError("设备有响应，请核对账号、密码和通道权限", ONLINE)
                if response.status_code != 200:
                    raise DeviceError(f"HTTP {response.status_code}，请核对品牌、通道及设备接口")
                if probe:
                    return next(response.iter_content(32), b"")
                buf = bytearray()
                start = time.monotonic()
                for chunk in response.iter_content(65536):
                    if len(buf) + len(chunk) > limit or time.monotonic() - start > 6:
                        raise DeviceError("响应过大或传输超时")
                    buf.extend(chunk)
                return bytes(buf)
        except requests.exceptions.SSLError:
            raise DeviceError("证书校验未通过，请核对 HTTPS 配置") from None
        except (requests.ConnectionError, requests.Timeout):
            raise DeviceError("设备接口无响应，请核对供电、网络和端口", OFFLINE) from None
        except requests.RequestException:
            raise DeviceError("设备接口返回异常，请核对配置") from None

    def snapshot(self):
        data = self.request(picture_path(self.cam), limit=MAX_FRAME)
        if not data.startswith(b"\xff\xd8"):
            raise DeviceError("未收到 JPEG，请确认抓图接口和视频通道")
        return data

    def _hik(self, action, x, y):
        duration = "<Momentary><duration>350</duration></Momentary>" if action == "momentary" else ""
        xml = ('<PTZData version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">'
               f"<pan>{x}</pan><tilt>{y}</tilt><zoom>0</zoom>{duration}</PTZData>")
        body = self.request(f"/ISAPI/PTZCtrl/channels/{self.cam.channel}/{action}", xml.encode())
        try:
            code = fromstring(body).findtext(".//{*}statusCode")
        except Exception:
            code = None
        if code != "1":
            raise DeviceError("海康未确认云台指令，请检查 ISAPI 权限或机型")

    def _dahua(self, action, direction):
        params = urlencode(dict(action=action, channel=self.cam.channel, code=direction,
                                arg1=0, arg2=2, arg3=0))
        if self.request("/cgi-bin/ptz.cgi?" + params).strip() != b"OK":
            raise DeviceError("大华未确认云台指令，请检查 CGI 权限或机型")

    def stop(self, direction):
        if direction not in DIRECTIONS:
            raise ValueError("没有可停止的动作")
        try:
            if self.cam.brand == DAHUA:
                self._dahua("stop", direction)
            else:
                self._hik("continuous", 0, 0)
        except DeviceError:
            raise StopUnconfirmed("未确认停止，请再次按停止并在现场核对云台") from None

    def nudge(self, direction, cancel: threading.Event):
        if self.cam.kind != PTZ or direction not in DIRECTIONS:
            raise ValueError("仅云台机可点动")
        if cancel.is_set():
            return
        if self.cam.brand == HIK:
            self._hik("momentary", *DIRECTIONS[direction])
            if cancel.wait(0.35):
                self.stop(direction)
            return
        # Even a timed-out start may have reached the motor.
        try:
            self._dahua("start", direction)
            cancel.wait(0.35)
        finally:
            self.stop(direction)


def _rtsp_status(cam, source=None):
    # Test only the configured RTSP interface. OPTIONS never starts playback or PTZ.
    try:
        with socket.create_connection((cam.ip, cam.rtsp_port), timeout=2,
                                      source_address=(source, 0) if source else None) as sock:
            sock.sendall(b"OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n")
            with sock.makefile("rb") as stream:
                status = stream.readline(256).split()
        if len(status) >= 2 and status[0].startswith(b"RTSP/") and status[1].isdigit():
            return ONLINE, "视频接口有响应，请连接预览核对画面"
        return UNTESTED, "未识别到视频接口，请核对端口"
    except OSError:
        return OFFLINE, "视频接口无响应，请核对端口"


def probe(cam: Camera, source=None):
    """Use only anonymous requests to the selected device, with no login attempts."""
    try:
        cam.target(require_brand=False)
    except ValueError as e:
        return UNTESTED, str(e)
    if cam.brand == UNKNOWN:
        status, msg = _rtsp_status(cam, source)
        if status != ONLINE:
            return UNTESTED, "请补全品牌后检测抓图接口"
        return status, msg
    device = Device(cam, source=source)
    try:
        prefix = device.request(picture_path(cam), probe=True)
        if prefix.startswith(b"\xff\xd8"):
            return ONLINE, "抓图接口有响应"
        http = UNTESTED, "有响应，未识别到摄像机图像"
    except DeviceError as e:
        if e.status == ONLINE:
            return ONLINE, "设备有响应，预览需登录"
        http = e.status, str(e)
    finally:
        device.close()
    video = _rtsp_status(cam, source)
    if video[0] == ONLINE or http[0] == OFFLINE and video[0] == UNTESTED:
        return video
    return http
