from dataclasses import replace
import json
import threading

from camera_office.ledger import Camera, HIK, DAHUA, ONLINE, UNTESTED, PTZ
from camera_office.relay import allowlist, Pairing, RemoteDevice


def test_gateway_photo_and_ptz(relay, simulator, jpg):
    camera = Camera("A", "127.0.0.1", brand=DAHUA, kind=PTZ, http_port=simulator.server_port)
    simulator.require_auth = True
    pair = relay(camera)
    assert Pairing.load(pair.dump(), pair.site) == pair
    assert pair.rpc("ping") == dict(count=1, source="127.0.0.1")
    assert pair.probe(camera)[0] == ONLINE
    remote = RemoteDevice(pair, camera, "test", "session-only")
    assert remote.snapshot() == jpg
    remote.nudge("Right", threading.Event())
    assert any("action=start" in req[1] and req[3] for req in simulator.calls)
    assert "action=stop" in simulator.calls[-1][1]
    remote.close()


def test_gateway_no_unapproved_targets_or_wrong_interface(relay, simulator):
    camera = Camera("A", "127.0.0.1", brand=HIK, http_port=simulator.server_port)
    pair = relay(camera)
    assert pair.probe(replace(camera, channel=2))[0] == UNTESTED
    assert replace(pair, token="x"*40).probe(camera)[0] == UNTESTED
    assert replace(pair, site="b"*32).probe(camera)[0] == UNTESTED
    status, message = relay(camera, source="127.0.0.2").probe(camera)
    assert status == UNTESTED and "网卡 2" in message
    assert simulator.calls == []


def test_allowlist_has_no_private_ledger_fields():
    cam = Camera("现场名称", "10.0.0.2", brand=HIK, username="user", protected=b"example",
                 extra={"hidden": "field"}, memo="notes")
    content = allowlist("a"*32, "厂区", [cam, cam])
    assert len(json.loads(content)["devices"]) == 1
    for secret in ("现场名称", "user", "example", "notes", "field"):
        assert secret not in content
