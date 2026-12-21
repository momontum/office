"""P301–P305: v3.6.0 知识库相关性排序检索、计划检修窗口自动静默联动、104 端点与 70 项门禁"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import threading
import urllib.error
import urllib.request

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


def _http(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
    hdrs = {"Content-Type": "application/json"} if isinstance(body, dict) else {}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def test_p301_kb_ranked_search_relevance_and_highlighting():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        res = ctrl.search_kb_ranked("抓图 RTSP")
        assert res["ok"] is True and res["total"] >= 1
        top = res["items"][0]
        assert top["matched_terms"] == 2 and top["score"] >= 6.0 and "【RTSP】" in top["snippet"]
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p302_maintenance_window_suppresses_alertmanager_and_revokes_on_complete():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl_op = OpsWorkbenchController(base)
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True

        # 1) 创建 B2 屏柜计划检修窗口（自动联动静默）
        cw = ctrl_op.create_maintenance_window({
            "title": "B2配电室热成像校准",
            "cabinet": "B2",
            "duration_minutes": 60,
            "auto_silence": True,
        })
        assert cw["http_status"] == 201 and cw["window"]["silence_id"] is not None
        wid = cw["window"]["id"]

        # 2) 检修期间 Alertmanager 推送 B2 告警应自动静默 (silenced=1)
        wh = {
            "status": "firing",
            "alerts": [{"fingerprint": "fp-mnt-b2-1", "status": "firing", "labels": {"alertname": "InfraredHotspotWarning", "cabinet": "B2-汇集屏柜"}}],
        }
        st1, _, r1 = _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh)
        assert st1 == 200 and json.loads(r1)["silenced"] == 1

        # 3) 结束检修窗口并自动撤销静默
        done = ctrl_op.complete_maintenance_window(wid, note="校准完成", revoke_silence=True)
        assert done["http_status"] == 200 and done["window"]["status"] == "completed" and done["window"]["silence_revoked"] is True

        # 4) 检修结束后新告警恢复正常 firing (silenced=0)
        wh2 = {
            "status": "firing",
            "alerts": [{"fingerprint": "fp-mnt-b2-2", "status": "firing", "labels": {"alertname": "InfraredHotspotWarning", "cabinet": "B2-汇集屏柜"}}],
        }
        st2, _, r2 = _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh2)
        assert st2 == 200 and json.loads(r2)["silenced"] == 0 and json.loads(r2)["tickets"][0]["status"] == "firing"
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p305_70_check_v36_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] == 154
