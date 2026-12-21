"""P249: 工业红外相机抓图与测温适配器（Hikvision ISAPI / RTSP-FFmpeg / 仿真驱动 + 熔断保护）"""
from __future__ import annotations

import base64
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Protocol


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
    driver: str = "simulated"  # simulated | hikvision_isapi | rtsp_ffmpeg
    username: str = ""
    password: str = ""
    rtsp_port: int = 554
    http_port: int = 80
    timeout_sec: float = 3.0
    simulate_mode: str = "normal"  # normal | overtemp | timeout | auth_error | unreachable
    simulate_temp_c: Optional[float] = None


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


class HikvisionIsapiDriver:
    """海康威视工业红外枪机 ISAPI HTTP 抓图与测温读取适配器（纯标准库）。"""

    @staticmethod
    def _extract_channel_num(channel_no: str) -> str:
        m = re.search(r"(\d+)", channel_no or "1")
        num = int(m.group(1)) if m else 1
        return f"{num}01" if num < 100 else str(num)

    def capture(self, req: CaptureRequest) -> tuple[bytes, Optional[float], Optional[float], Optional[float]]:
        ch = self._extract_channel_num(req.channel_no)
        snap_url = f"http://{req.ip_address}:{req.http_port}/ISAPI/Streaming/channels/{ch}/picture"
        headers: Dict[str, str] = {}
        if req.username:
            token = base64.b64encode(f"{req.username}:{req.password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"

        http_req = urllib.request.Request(snap_url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(http_req, timeout=req.timeout_sec) as resp:
                jpeg_bytes = resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise PermissionError(f"ISAPI HTTP {exc.code} auth failed") from exc
            raise ConnectionError(f"ISAPI HTTP {exc.code}") from exc

        # 尝试拉取测温 XML（部分可见光通道无热成像端点时降级为 None）
        max_t = min_t = avg_t = None
        therm_url = f"http://{req.ip_address}:{req.http_port}/ISAPI/Thermal/channels/2/thermometry/1/realtime"
        try:
            t_req = urllib.request.Request(therm_url, headers=headers, method="GET")
            with urllib.request.urlopen(t_req, timeout=req.timeout_sec) as tresp:
                xml_txt = tresp.read().decode("utf-8", errors="ignore")
                m_max = re.search(r"<maxTemperature>([-\d.]+)</maxTemperature>", xml_txt)
                m_min = re.search(r"<minTemperature>([-\d.]+)</minTemperature>", xml_txt)
                m_avg = re.search(r"<averageTemperature>([-\d.]+)</averageTemperature>", xml_txt)
                if m_max:
                    max_t = float(m_max.group(1))
                if m_min:
                    min_t = float(m_min.group(1))
                if m_avg:
                    avg_t = float(m_avg.group(1))
        except Exception:
            pass
        return jpeg_bytes, max_t, min_t, avg_t


class RtspFfmpegDriver:
    """通用 RTSP 抓图适配器（禁止 shell=True，防命令注入，依赖本机 PATH 中存在 ffmpeg）。"""

    @staticmethod
    def build_safe_rtsp_url(req: CaptureRequest) -> str:
        # 严禁控制字符或换行，仅允许标准 IP/通道号
        if not re.fullmatch(r"[0-9a-fA-F.:]+", req.ip_address):
            raise ValueError(f"UNSAFE_CAMERA_HOST:{req.ip_address}")
        ch_clean = re.sub(r"[^0-9A-Za-z_-]", "", req.channel_no) or "1"
        auth_part = ""
        if req.username:
            u = urllib.parse.quote(req.username, safe="")
            p = urllib.parse.quote(req.password, safe="")
            auth_part = f"{u}:{p}@"
        return f"rtsp://{auth_part}{req.ip_address}:{int(req.rtsp_port)}/Streaming/Channels/{ch_clean}"

    def capture(self, req: CaptureRequest) -> tuple[bytes, Optional[float], Optional[float], Optional[float]]:
        url = self.build_safe_rtsp_url(req)
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-rtsp_transport",
            "tcp",
            "-i",
            url,
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=req.timeout_sec, check=False)
        except FileNotFoundError as exc:
            raise RuntimeError("FFMPEG_NOT_INSTALLED") from exc
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"RTSP ffmpeg capture timeout after {req.timeout_sec}s") from exc

        if proc.returncode != 0 or not proc.stdout:
            stderr_msg = proc.stderr.decode("utf-8", errors="ignore").strip()[:200]
            if "401" in stderr_msg or "Unauthorized" in stderr_msg:
                raise PermissionError(stderr_msg or "RTSP 401 Unauthorized")
            raise ConnectionError(stderr_msg or f"ffmpeg exit={proc.returncode}")
        return proc.stdout, None, None, None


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
                fname = f"cam_{req.camera_id}_{safe_ch}_{int(time.time() * 1000)}.jpg"
                snap_path = os.path.join(self.snapshot_dir, fname)
                with open(snap_path, "wb") as f:
                    f.write(jpeg_bytes)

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
            with self._lock:
                st = self._breakers.setdefault(req.camera_id, _BreakerState())
                st.consecutive_failures += 1
                st.last_error = f"{code}: {exc}"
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
                error_detail=str(exc),
            )
