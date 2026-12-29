from dataclasses import replace
import socket
import threading

import pytest

from camera_office.camera import (Device, DeviceError, StopUnconfirmed, JPEG, RTSP_MAIN,
                                  picture_path, probe, rtsp_url)
from camera_office.ledger import (Camera, HIK, DAHUA, FIXED, PTZ, ONLINE, OFFLINE, UNKNOWN,
                                  UNTESTED)
from camera_office.video import Preview, _frames


def local_device(simulator, brand=DAHUA):
    return Camera("入口", "127.0.0.1", brand=brand, kind=PTZ, channel=2,
                  http_port=simulator.server_port)


@pytest.mark.parametrize("brand,path,sub", [
    (HIK, "/ISAPI/Streaming/channels/201/picture", "/Streaming/Channels/202"),
    (DAHUA, "/cgi-bin/snapshot.cgi?channel=2", "/cam/realmonitor?channel=2&subtype=1")])
def test_image_and_digest(simulator, jpg, brand, path, sub):
    cam = local_device(simulator, brand)
    assert picture_path(cam) == path
    assert rtsp_url(cam, "a:b", "x@/", True) == "rtsp://a%3Ab:x%40%2F@127.0.0.1:554" + sub
    assert probe(cam)[0] == ONLINE
    simulator.require_auth = True
    assert probe(cam)[0] == ONLINE
    assert not any(c[3] for c in simulator.calls)
    dev = Device(cam, "technician", "session-only")
    try:
        assert dev.snapshot() == jpg
        assert simulator.calls[-1] == ("GET", path, b"", True)
    finally:
        dev.close()


@pytest.mark.parametrize("direction,pan,tilt", [
    ("Left", -20, 0), ("Right", 20, 0), ("Up", 0, 20), ("Down", 0, -20)])
def test_hik_momentary_and_stop(simulator, direction, pan, tilt):
    dev = Device(local_device(simulator, HIK))
    try:
        dev.nudge(direction, threading.Event())
        action, path, body, _ = simulator.calls[0]
        assert action == "PUT" and path == "/ISAPI/PTZCtrl/channels/2/momentary"
        assert f"<pan>{pan}</pan><tilt>{tilt}</tilt>".encode() in body
        assert b"<duration>350</duration>" in body
        dev.stop(direction)
        assert simulator.calls[1][1].endswith("/continuous")
        assert b"<pan>0</pan><tilt>0</tilt>" in simulator.calls[1][2]
    finally:
        dev.close()


@pytest.mark.parametrize("fail,error", [("action=start", DeviceError), ("action=stop", StopUnconfirmed)])
def test_dahua_stop_even_on_error(simulator, fail, error):
    simulator.fail = fail
    dev = Device(local_device(simulator))
    try:
        with pytest.raises(error):
            dev.nudge("Left", threading.Event())
        assert [c[1] for c in simulator.calls] == [
            f"/cgi-bin/ptz.cgi?action={act}&channel=2&code=Left&arg1=0&arg2=2&arg3=0"
            for act in ("start", "stop")]
    finally:
        dev.close()


def test_no_unrequested_motion(simulator):
    for kind in (FIXED, UNKNOWN):
        dev = Device(replace(local_device(simulator), kind=kind))
        with pytest.raises(ValueError):
            dev.nudge("Left", threading.Event())
        dev.close()
    cancel = threading.Event()
    cancel.set()
    dev = Device(local_device(simulator))
    dev.nudge("Right", cancel)
    dev.close()
    assert not simulator.calls


def test_invalid_or_external_target(monkeypatch):
    monkeypatch.setattr(socket, "create_connection", lambda *a, **kw: pytest.fail("unexpected connection"))
    for ip in ("", "203.0.113.17", "0.0.0.0"):
        cam = Camera("点位", ip, brand=HIK)
        assert probe(cam)[0] == UNTESTED
        with pytest.raises(ValueError):
            rtsp_url(cam, "", "", False)


def test_unavailable_both_interfaces():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        cam = Camera("测试", "127.0.0.1", brand=HIK, http_port=port, rtsp_port=port)
        assert probe(cam)[0] == OFFLINE
        assert probe(replace(cam, brand=UNKNOWN))[0] == UNTESTED


def test_no_preview_from_invalid_bytes(simulator):
    simulator.image = b"\xff\xd8not an image"
    with pytest.raises(DeviceError):
        next(_frames(local_device(simulator), "", "", JPEG, threading.Event()))


def test_error_does_not_contain_url_or_password(simulator, monkeypatch):
    def error(url, **opts):
        raise RuntimeError(url)
    monkeypatch.setattr("av.open", error)
    p = Preview(local_device(simulator), "test-user", "session-only", RTSP_MAIN)
    p.worker.join(2)
    assert p.error and "session-only" not in str(p.error) and "test-user" not in str(p.error)
    p.close()
