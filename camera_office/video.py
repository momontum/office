"""A single live session. The UI consumes the newest frame without a queue."""
import threading
import time

import av
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QImageReader

from .camera import Device, DeviceError, JPEG, RTSP_SUB, rtsp_url
from .relay import RemoteDevice

av.logging.set_level(av.logging.PANIC)
QImageReader.setAllocationLimit(96)


def jpeg_bytes(image):
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    if not image.save(buffer, "JPEG", 94):
        raise ValueError("无法编码图片")
    return bytes(buffer.data())


def _frames(cam, user, password, source, stop, link=None):
    if source == JPEG:
        device = RemoteDevice(link, cam, user, password) if link else Device(cam, user, password)
        try:
            while not stop.is_set():
                image = QImage.fromData(device.snapshot(), "JPEG")
                if image.isNull():
                    raise DeviceError("图像无法解码，请检查抓图接口")
                yield image
                if stop.wait(0.5):
                    return
        finally:
            device.close()
        return
    if link:
        with link.request("video", cam, user=user, password=password, sub=source == RTSP_SUB) as body:
            with av.open(body, format="mpegts", buffer_size=4096,
                         options={"probesize": "32768", "analyzeduration": "300000"}) as stream:
                yield from _decode(stream, stop)
        return
    url = rtsp_url(cam, user, password, source == RTSP_SUB)
    with av.open(url, format="rtsp", options={"rtsp_transport": "tcp", "allowed_media_types": "video",
                                              "protocol_whitelist": "tcp,rtsp", "fflags": "nobuffer"},
                 timeout=(5.0, 4.0)) as stream:
        yield from _decode(stream, stop)


def _decode(stream, stop):
    last = 0.0
    for frame in stream.decode(video=0):
        if stop.is_set():
            return
        if time.monotonic() - last < 1 / 15:
            continue
        if frame.width * frame.height > 24_000_000:
            raise DeviceError("分辨率过高，请改用子码流")
        last = time.monotonic()
        rgb = frame.reformat(format="rgb24")
        plane = rgb.planes[0]
        yield QImage(memoryview(plane), rgb.width, rgb.height, plane.line_size,
                     QImage.Format_RGB888).copy()


class Preview:
    def __init__(self, cam, user, password, source, link=None):
        self.stop = threading.Event()
        self.frame = None
        self.error = None
        self.source = source
        self.started = time.monotonic()
        self.worker = threading.Thread(target=self._read, args=(cam, user, password, link), daemon=True)
        self.worker.start()

    def _read(self, cam, user, password, link):
        try:
            for image in _frames(cam, user, password, self.source, self.stop, link):
                if self.stop.is_set():
                    return
                self.frame = (time.monotonic(), image)
            if not self.stop.is_set():
                self.error = DeviceError("画面已中断，请重新连接")
        except DeviceError as exc:
            self.error = DeviceError(str(exc), exc.status)
        except Exception:
            # Decoder exception text can contain full camera URLs. Never display it.
            self.error = DeviceError("取流失败，请核对账号、通道、RTSP 端口或改用连续抓图")

    def close(self):
        self.stop.set()
        self.frame = None
