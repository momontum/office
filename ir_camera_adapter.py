"""P249: 工业红外相机抓图与测温适配器（Hikvision ISAPI / RTSP-FFmpeg / 仿真驱动 + 熔断保护）"""
from __future__ import annotations

import ipaddress
import math
import os
import re
import subprocess
import tempfile
import uuid
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional, Protocol

from security_headers import SecurityPolicy


# 最小合法 1x1 JPEG 字节头（用于仿真器离线落盘测试，避免引入 Pillow 依赖）
_MINIMAL_JPEG_BYTES = bytes.fromhex(
    "ffd8ffe000104a46494600010101004800480000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f"
    "141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100"
    "ffc40014000100000000000000000000000000000009ffc40014100100000000000000000000000000000000ffda0008010100003f007f00ffd9"
)


@dataclass
class CaptureRequest:
    camera_id: int
    camera_name: str
    cabinet: str
    channel_no: str
    ip_address: str
    driver: str = "simulated"  # simulated | hikvision_isapi | dahua_http | rtsp_ffmpeg
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)
    rtsp_port: int = 554
    http_port: int = 80
    timeout_sec: float = 3.0
    simulate_mode: str = "normal"  # normal | overtemp | timeout | auth_error | unreachable
    simulate_temp_c: Optional[float] = None
    auth_mode: str = "digest"  # digest | basic (explicit legacy fallback)
    rtsp_profile: str = "hikvision"  # hikvision | dahua | legacy
    rtsp_stream: int = 0  # 0 main, 1 sub
    max_retries: int = 0  # RTSP only, additional attempts
    retry_delay_sec: float = 0.25
    thermal_channel: int = 2


@dataclass
class CaptureResult:
    ok: bool
    camera_id: int
    camera_name: str
    cabinet: str
    driver: str
    max_temp_c: Optional[float] = None
    min_temp_c: Optional[float] = None
    avg_temp_c: Optional[float] = None
    snapshot_path: Optional[str] = None
    snapshot_bytes: int = 0
    elapsed_ms: float = 0.0
    error_code: Optional[str] = None
    error_detail: str = ""
    captured_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class CameraDriver(Protocol):
    def capture(self, req: CaptureRequest) -> tuple[bytes, Optional[float], Optional[float], Optional[float]]: ...


class SimulatedThermalDriver:
    """用于无硬件 CI 与桌面离线演示的可控热成像驱动（支持正常/超温/超时/鉴权失败注入）。"""

    def capture(self, req: CaptureRequest) -> tuple[bytes, Optional[float], Optional[float], Optional[float]]:
        mode = req.simulate_mode.lower()
        if mode == "timeout":
            raise TimeoutError(f"Simulated capture timeout on {req.ip_address}:{req.rtsp_port}")
        if mode == "auth_error":
            raise PermissionError("Simulated 401 Unauthorized from thermal camera ISAPI")
        if mode == "unreachable":
            raise ConnectionError(f"Simulated TCP unreachable {req.ip_address}")

        if req.simulate_temp_c is not None:
            max_t = float(req.simulate_temp_c)
        elif mode == "overtemp":
            max_t = 88.4
        else:
            max_t = 64.2
        return _MINIMAL_JPEG_BYTES, max_t, round(max_t - 18.5, 2), round(max_t - 8.2, 2)


MAX_JPEG_BYTES = 16 * 1024 * 1024
MAX_XML_BYTES = 256 * 1024
REAL_DRIVERS = ("hikvision_isapi", "dahua_http", "rtsp_ffmpeg")


def _camera_host(ip: str) -> str:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        raise ValueError("INVALID_CAMERA_IP") from None
    if "%" in ip or not SecurityPolicy().is_ip_allowed(str(addr)):
        raise ValueError("CAMERA_IP_OUTSIDE_LAN")
    return f"[{addr}]" if addr.version == 6 else str(addr)


def validate_capture_request(req: CaptureRequest) -> None:
    """Bound capture settings before network I/O, and reject ambiguous values."""
    if req.driver not in ("simulated", *REAL_DRIVERS):
        raise ValueError("UNKNOWN_DRIVER")
    if type(req.timeout_sec) not in (int, float) or not math.isfinite(req.timeout_sec) or not 0.2 <= req.timeout_sec <= 10:
        raise ValueError("INVALID_CAPTURE_TIMEOUT")
    for port in (req.http_port, req.rtsp_port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("INVALID_CAMERA_PORT")
    if req.auth_mode not in ("digest", "basic"):
        raise ValueError("INVALID_CAMERA_AUTH_MODE")
    if req.rtsp_profile not in ("hikvision", "dahua", "legacy"):
        raise ValueError("INVALID_RTSP_PROFILE")
    if type(req.rtsp_stream) is not int or req.rtsp_stream not in (0, 1):
        raise ValueError("INVALID_RTSP_STREAM")
    if type(req.max_retries) is not int or not 0 <= req.max_retries <= 2:
        raise ValueError("INVALID_CAPTURE_RETRIES")
    if type(req.retry_delay_sec) not in (int, float) or not math.isfinite(req.retry_delay_sec) or not 0 <= req.retry_delay_sec <= 1:
        raise ValueError("INVALID_RETRY_DELAY")
    if type(req.thermal_channel) is not int or not 1 <= req.thermal_channel <= 999:
        raise ValueError("INVALID_THERMAL_CHANNEL")
    if req.simulate_temp_c is not None and (type(req.simulate_temp_c) not in (int, float) or not math.isfinite(req.simulate_temp_c)):
        raise ValueError("INVALID_SIMULATED_TEMPERATURE")
    if req.driver in REAL_DRIVERS:
        _camera_host(req.ip_address)
        for value in (req.username, req.password):
            if len(value) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in value):
                raise ValueError("INVALID_CAMERA_CREDENTIALS")
        if not req.username and req.password:
            raise ValueError("INVALID_CAMERA_CREDENTIALS")


def _channel_number(channel_no: str) -> int:
    m = re.search(r"(\d+)", channel_no or "1")
    num = int(m.group(1)) if m else 1
    if not 1 <= num <= 9999:
        raise ValueError("INVALID_CAMERA_CHANNEL")
    return num


def _jpeg(data: bytes) -> bytes:
    if len(data) < 4 or len(data) > MAX_JPEG_BYTES or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise ValueError("INVALID_CAPTURE_JPEG")
    return data


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _SingleDigestChallenge(urllib.request.HTTPDigestAuthHandler):
    def http_error_401(self, req, fp, code, msg, headers):
        # Never replay rejected credentials repeatedly (device account lockout).
        if req.has_header("Authorization"):
            return None
        return super().http_error_401(req, fp, code, msg, headers)


class _CameraHttp:
    def __init__(self, req: CaptureRequest):
        self.req = req
        self.origin = f"http://{_camera_host(req.ip_address)}:{req.http_port}"
        # Scope credentials to this camera, disable proxies and reject redirects.
        handlers = [urllib.request.ProxyHandler({}), _NoRedirect()]
        if req.username:
            passwords = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            passwords.add_password(None, self.origin + "/", req.username, req.password)
            auth = _SingleDigestChallenge if req.auth_mode == "digest" else urllib.request.HTTPBasicAuthHandler
            handlers.append(auth(passwords))
        self.opener = urllib.request.build_opener(*handlers)

    def get(self, path: str, limit: int) -> bytes:
        try:
            with self.opener.open(self.origin + path, timeout=self.req.timeout_sec) as response:
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("CAMERA_RESPONSE_TOO_LARGE")
                return data
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            if status in (401, 403):
                raise PermissionError(f"CAMERA_HTTP_{status}_AUTH_FAILED") from None
            if 300 <= status < 400:
                raise ValueError("CAMERA_REDIRECT_BLOCKED") from None
            raise ConnectionError(f"CAMERA_HTTP_{status}") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise TimeoutError("CAMERA_HTTP_TIMEOUT") from None
            raise ConnectionError("CAMERA_HTTP_UNREACHABLE") from None
        except TimeoutError:
            raise TimeoutError("CAMERA_HTTP_TIMEOUT") from None


class HikvisionIsapiDriver:
    """海康 ISAPI 抓图；测温端点不可用时仅返回图像，不制造测温数据。"""

    @staticmethod
    def _extract_channel_num(channel_no: str) -> str:
        num = _channel_number(channel_no)
        return f"{num}01" if num < 100 else str(num)

    def capture(self, req: CaptureRequest) -> tuple[bytes, Optional[float], Optional[float], Optional[float]]:
        validate_capture_request(req)
        http = _CameraHttp(req)
        ch = self._extract_channel_num(req.channel_no)
        jpeg_bytes = _jpeg(http.get(f"/ISAPI/Streaming/channels/{ch}/picture", MAX_JPEG_BYTES))
        try:
            xml = http.get(f"/ISAPI/Thermal/channels/{req.thermal_channel}/thermometry/1/realtime", MAX_XML_BYTES)
            if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
                raise ValueError("INVALID_THERMAL_XML")
            root = ET.fromstring(xml)
            fields = {}
            for node in root.iter():
                key = node.tag.rsplit("}", 1)[-1]
                if key in ("maxTemperature", "minTemperature", "averageTemperature"):
                    value = float(node.text or "")
                    if not math.isfinite(value):
                        raise ValueError("INVALID_THERMAL_TEMPERATURE")
                    fields[key] = value
            return jpeg_bytes, fields.get("maxTemperature"), fields.get("minTemperature"), fields.get("averageTemperature")
        except (ValueError, OSError, ET.ParseError):
            return jpeg_bytes, None, None, None


class DahuaHttpDriver:
    """大华常见 CGI 抓图入口；不推断未读取的红外温度。"""

    def capture(self, req: CaptureRequest) -> tuple[bytes, Optional[float], Optional[float], Optional[float]]:
        validate_capture_request(req)
        ch = _channel_number(req.channel_no)
        data = _CameraHttp(req).get(f"/cgi-bin/snapshot.cgi?channel={ch}", MAX_JPEG_BYTES)
        return _jpeg(data), None, None, None


class RtspFfmpegDriver:
    """RTSP 抓图（本机 ffmpeg，不使用 shell）；仅短暂网络失败时有限重试。"""

    @staticmethod
    def build_safe_rtsp_url(req: CaptureRequest) -> str:
        host = _camera_host(req.ip_address)
        validate_capture_request(req)
        num = _channel_number(req.channel_no)
        if req.rtsp_profile == "dahua":
            path = f"/cam/realmonitor?channel={num}&subtype={req.rtsp_stream}"
        elif req.rtsp_profile == "legacy":
            ch = re.sub(r"[^0-9A-Za-z_-]", "", req.channel_no) or "1"
            path = f"/Streaming/Channels/{ch}"
        else:
            # A ledger channel CH-01 becomes 101/102; a preformatted 101
            # denotes physical channel 1. The explicit stream flag wins.
            physical = num // 100 if num >= 100 else num
            path = f"/Streaming/Channels/{physical * 100 + req.rtsp_stream + 1}"
        auth_part = ""
        if req.username:
            u = urllib.parse.quote(req.username, safe="")
            p = urllib.parse.quote(req.password, safe="")
            auth_part = f"{u}:{p}@"
        return f"rtsp://{auth_part}{host}:{req.rtsp_port}{path}"

    def _capture_once(self, req: CaptureRequest, url: str) -> bytes:
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-rtsp_transport", "tcp", "-i", url, "-frames:v", "1",
            "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=req.timeout_sec, check=False)
        except FileNotFoundError:
            raise RuntimeError("FFMPEG_NOT_INSTALLED") from None
        except subprocess.TimeoutExpired:
            raise TimeoutError("RTSP_CAPTURE_TIMEOUT") from None
        if proc.returncode != 0 or not proc.stdout:
            # FFmpeg prints the credential-bearing input URL. Never return stderr.
            detail = proc.stderr.decode("utf-8", errors="ignore").lower()
            if re.search(r"\b(401|403)\b", detail) or "unauthorized" in detail or "forbidden" in detail:
                raise PermissionError("RTSP_AUTH_FAILED")
            if "timed out" in detail or "timeout" in detail:
                raise TimeoutError("RTSP_CAPTURE_TIMEOUT")
            raise ConnectionError("RTSP_CAPTURE_FAILED")
        return _jpeg(proc.stdout)

    def capture(self, req: CaptureRequest) -> tuple[bytes, Optional[float], Optional[float], Optional[float]]:
        validate_capture_request(req)
        url = self.build_safe_rtsp_url(req)
        for attempt in range(req.max_retries + 1):
            try:
                return self._capture_once(req, url), None, None, None
            except (TimeoutError, ConnectionError):
                if attempt >= req.max_retries:
                    raise
                time.sleep(req.retry_delay_sec)
        raise RuntimeError("RTSP_CAPTURE_FAILED")  # unreachable


@dataclass
class _BreakerState:
    consecutive_failures: int = 0
    open_until: float = 0.0
    last_error: str = ""


class CameraCaptureManager:
    """带熔断保护、故障自动分类与快照落盘的红外相机抓图调度器。"""

    def __init__(
        self,
        *,
        snapshot_dir: Optional[str] = None,
        failure_threshold: int = 3,
        cooldown_sec: float = 30.0,
    ) -> None:
        self.snapshot_dir = snapshot_dir
        self.failure_threshold = failure_threshold
        self.cooldown_sec = cooldown_sec
        self._lock = threading.Lock()
        self._breakers: Dict[int, _BreakerState] = {}
        self._drivers: Dict[str, CameraDriver] = {
            "simulated": SimulatedThermalDriver(),
            "hikvision_isapi": HikvisionIsapiDriver(),
            "dahua_http": DahuaHttpDriver(),
            "rtsp_ffmpeg": RtspFfmpegDriver(),
        }

    def register_driver(self, name: str, driver: CameraDriver) -> None:
        self._drivers[name] = driver

    def breaker_status(self, camera_id: int) -> Dict[str, Any]:
        with self._lock:
            st = self._breakers.get(camera_id, _BreakerState())
            now = time.time()
            is_open = st.open_until > now
            return {
                "camera_id": camera_id,
                "state": "open" if is_open else "closed",
                "consecutive_failures": st.consecutive_failures,
                "retry_after_sec": round(max(0.0, st.open_until - now), 2),
                "last_error": st.last_error,
            }

    def reset_breaker(self, camera_id: int) -> None:
        with self._lock:
            self._breakers.pop(camera_id, None)

    @staticmethod
    def _classify_error(exc: Exception) -> str:
        if isinstance(exc, TimeoutError):
            return "CAPTURE_TIMEOUT"
        if isinstance(exc, PermissionError):
            return "CAPTURE_AUTH_FAILED"
        if isinstance(exc, ConnectionError):
            return "CAPTURE_UNREACHABLE"
        if isinstance(exc, ValueError):
            return "CAPTURE_INVALID_PARAM"
        return "CAPTURE_DRIVER_ERROR"

    def capture(self, req: CaptureRequest) -> CaptureResult:
        t0 = time.perf_counter()
        with self._lock:
            st = self._breakers.setdefault(req.camera_id, _BreakerState())
            if st.open_until > time.time():
                return CaptureResult(
                    ok=False,
                    camera_id=req.camera_id,
                    camera_name=req.camera_name,
                    cabinet=req.cabinet,
                    driver=req.driver,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                    error_code="CAPTURE_CIRCUIT_OPEN",
                    error_detail=f"连续失败 {st.consecutive_failures} 次已触发熔断，最后错误: {st.last_error}",
                )

        driver = self._drivers.get(req.driver)
        if not driver:
            return CaptureResult(
                ok=False,
                camera_id=req.camera_id,
                camera_name=req.camera_name,
                cabinet=req.cabinet,
                driver=req.driver,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                error_code="UNKNOWN_DRIVER",
                error_detail=f"Unsupported capture driver: {req.driver}",
            )

        try:
            jpeg_bytes, max_t, min_t, avg_t = driver.capture(req)
            snap_path = None
            if self.snapshot_dir and jpeg_bytes:
                os.makedirs(self.snapshot_dir, exist_ok=True)
                safe_ch = re.sub(r"[^0-9A-Za-z_-]", "_", req.channel_no)
                fname = f"cam_{req.camera_id}_{safe_ch[:48]}_{int(time.time() * 1000)}_{uuid.uuid4().hex}.jpg"
                snap_path = os.path.join(self.snapshot_dir, fname)
                pending = None
                try:
                    with tempfile.NamedTemporaryFile(mode="wb", suffix=".tmp", dir=self.snapshot_dir, delete=False) as f:
                        pending = f.name
                        f.write(jpeg_bytes)
                    os.replace(pending, snap_path)
                    pending = None
                finally:
                    if pending is not None:
                        os.unlink(pending)

            with self._lock:
                self._breakers[req.camera_id] = _BreakerState()

            return CaptureResult(
                ok=True,
                camera_id=req.camera_id,
                camera_name=req.camera_name,
                cabinet=req.cabinet,
                driver=req.driver,
                max_temp_c=max_t,
                min_temp_c=min_t,
                avg_temp_c=avg_t,
                snapshot_path=snap_path,
                snapshot_bytes=len(jpeg_bytes),
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
            )
        except Exception as exc:
            code = self._classify_error(exc)
            detail = str(exc)
            if req.driver != "simulated":
                # Only allow constant error tokens generated by our drivers;
                # never propagate an arbitrary exception containing a URL or credentials.
                if not re.fullmatch(r"(?:CAMERA|RTSP|INVALID|FFMPEG)_[A-Z0-9_]+", detail):
                    detail = code
            with self._lock:
                st = self._breakers.setdefault(req.camera_id, _BreakerState())
                st.consecutive_failures += 1
                st.last_error = f"{code}: {detail}"
                if st.consecutive_failures >= self.failure_threshold:
                    st.open_until = time.time() + self.cooldown_sec
            return CaptureResult(
                ok=False,
                camera_id=req.camera_id,
                camera_name=req.camera_name,
                cabinet=req.cabinet,
                driver=req.driver,
                elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
                error_code=code,
                error_detail=detail,
            )
