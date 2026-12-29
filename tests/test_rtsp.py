"""A short H.264 stream on loopback exercises the real RTSP client and decoder."""
from fractions import Fraction
import re
from socketserver import StreamRequestHandler, ThreadingTCPServer
import struct
import threading
import time

import av
import pytest

from camera_office.camera import RTSP_MAIN, RTSP_SUB, probe
from camera_office.ledger import Camera, HIK, DAHUA, ONLINE
from camera_office.video import Preview


def units():
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width, encoder.height = 160, 96
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 25)
    encoder.options = {"preset": "ultrafast", "tune": "zerolatency", "g": "1"}
    frame = av.VideoFrame(160, 96, "yuv420p")
    for plane in frame.planes:
        plane.update(bytes([128]) * plane.buffer_size)
    frame.pts = 0
    encoded = b"".join(map(bytes, encoder.encode(frame) + encoder.encode(None)))
    return [p for p in re.split(b"\x00\x00\x00?\x01", encoded) if p and p[0] & 31 in (5, 7, 8)]


class Stream(StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        try:
            self.session()
        except (OSError, ValueError):
            pass

    def session(self):
        while True:
            line = self.rfile.readline(2048)
            if not line:
                return
            method, path, _ = line.decode().split()
            self.server.calls.append((method, path))
            headers = {}
            while field := self.rfile.readline(2048).strip():
                key, value = field.decode().split(":", 1)
                headers[key.lower()] = value.strip()
            response = "RTSP/1.0 200 OK\r\nCSeq: " + headers["cseq"] + "\r\n"
            data = ""
            if method == "OPTIONS":
                response += "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n"
            elif method == "DESCRIBE":
                data = ("v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=Test\r\nt=0 0\r\n"
                        "m=video 0 RTP/AVP 96\r\nc=IN IP4 127.0.0.1\r\n"
                        "a=rtpmap:96 H264/90000\r\na=fmtp:96 packetization-mode=1\r\n"
                        "a=control:trackID=0\r\n")
                response += f"Content-Type: application/sdp\r\nContent-Length: {len(data)}\r\n"
            elif method == "SETUP":
                response += "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\nSession: 1234\r\n"
            elif method == "PLAY":
                response += "Session: 1234\r\nRange: npt=0.000-\r\n"
            self.wfile.write((response + "\r\n" + data).encode())
            if method == "PLAY":
                break
        seq = 1
        for i in range(300):
            for unit in self.server.units:
                marker = 128 if unit[0] & 31 == 5 else 0
                rtp = struct.pack("!BBHII", 128, 96 | marker, seq, i*3600, 12345) + unit
                self.wfile.write(b"$\0" + struct.pack("!H", len(rtp)) + rtp)
                seq += 1
            if self.server.stop.wait(0.018):
                return


@pytest.mark.parametrize("brand,mode,path", [
    (HIK, RTSP_MAIN, "/Streaming/Channels/101"),
    (DAHUA, RTSP_SUB, "/cam/realmonitor?channel=1&subtype=1")])
@pytest.mark.parametrize("via_gateway", [False, True])
def test_preview_loopback(brand, mode, path, via_gateway, relay):
    with ThreadingTCPServer(("127.0.0.1", 0), Stream) as srv:
        srv.units = units()
        srv.stop = threading.Event()
        srv.calls = []
        task = threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True)
        task.start()
        local = dict(name="test", ip="127.0.0.1", rtsp_port=srv.server_address[1])
        client = None
        try:
            assert probe(Camera(**local))[0] == ONLINE
            cam = Camera(**local, brand=brand)
            client = Preview(cam, "", "", mode, relay(cam) if via_gateway else None)
            end = time.monotonic() + 8
            while client.frame is None and not client.error and time.monotonic() < end:
                time.sleep(0.01)
            assert client.frame, (client.error, srv.calls)
            assert any(m == "DESCRIBE" and p.endswith(path) for m, p in srv.calls)
            _, image = client.frame
            assert (image.width(), image.height()) == (160, 96)
            assert 100 < image.pixelColor(0, 0).red() < 160
        finally:
            if client:
                client.close()
            srv.stop.set()
            srv.shutdown()
            task.join()
            if client:
                client.worker.join(5)
                assert not client.worker.is_alive()
