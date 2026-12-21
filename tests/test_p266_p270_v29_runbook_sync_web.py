"""P266–P270: v2.9.0 自动化 Runbook 工作流、双站点认证加密离线同步、局域网 Web 大盘与 42 项门禁回归"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import tempfile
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


def test_p266_runbook_triggered_by_alert_ticket_and_camera():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        # 先注入一条 Alertmanager 工单，再基于工单触发自动化 Runbook
        wh = {
            "status": "firing",
            "alerts": [{
                "fingerprint": "fp-rb-001",
                "status": "firing",
                "labels": {"alertname": "InfraredHotspotCritical", "severity": "critical", "cabinet": "A1-汇集屏柜", "camera_name": "主变1号红外枪机"},
                "annotations": {"summary": "超温触发Runbook"},
            }],
        }
        c_w, _, r_w = _http(f"{base}/api/v1/webhooks/alertmanager", "POST", wh)
        assert c_w == 200
        tid = json.loads(r_w)["tickets"][0]["id"]

        rb = ctrl.execute_runbook(ticket_id=tid, run_capture_verify=True, simulate_mode="overtemp")
        assert rb["http_status"] == 201 and rb["execution"]["verdict"] == "escalate_field_check"
        assert "运维自动化排障处置单" in rb["execution"]["draft_md"]
        assert len(rb["execution"]["steps"]) == 4
        assert len(ctrl.list_runbook_executions()) == 1
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p267_two_site_encrypted_offline_sync_and_tamper_rejection():
    # 站点 A 有额外新增摄像头与知识库，加密导出后摆渡导入到空白站点 B
    repo_a = OpsRepository(":memory:")
    repo_a.seed_demo_data()
    repo_a.create_camera({
        "cabinet": "F9-跨机房屏柜",
        "channel_no": "CH-66",
        "camera_name": "摆渡同步红外66",
        "ip_address": "192.168.66.66",
        "status": "online",
        "remark": "来自站点A",
    })
    repo_a.create_kb_article({"symptom": "跨机房摆渡测试", "solution": "核对HMAC签名", "category": "sync"})
    srv_a = create_test_server(("127.0.0.1", 0), repo=repo_a, policy=SecurityPolicy())
    ha, pa = srv_a.server_address
    url_a = f"http://{ha}:{pa}"

    repo_b = OpsRepository(":memory:")
    srv_b = create_test_server(("127.0.0.1", 0), repo=repo_b, policy=SecurityPolicy())
    hb, pb = srv_b.server_address
    url_b = f"http://{hb}:{pb}"

    threading.Thread(target=srv_a.serve_forever, daemon=True).start()
    threading.Thread(target=srv_b.serve_forever, daemon=True).start()
    try:
        ctrl_a = OpsWorkbenchController(url_a)
        ctrl_b = OpsWorkbenchController(url_b)
        assert ctrl_a.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl_b.admin_login("admin", fixture_secret("admin")) is True

        with tempfile.TemporaryDirectory() as tmp:
            sync_file = os.path.join(tmp, "site_a.opsync")
            # 口令过短应返回 422
            assert ctrl_a.export_encrypted_sync(sync_file, passphrase="short")["http_status"] == 422
            # 正常加密导出
            exp = ctrl_a.export_encrypted_sync(sync_file, passphrase="CrossSite#Secret2026", source_node="site-A")
            assert exp["ok"] is True and os.path.exists(sync_file)

            # 错误口令导入站点 B -> 403 MAC 校验失败
            bad_pass = ctrl_b.import_encrypted_sync(sync_file, passphrase="Wrong#Secret2026", dry_run=False)
            assert bad_pass["http_status"] == 403 and bad_pass["code"] == "SYNC_MAC_VERIFICATION_FAILED"

            # 篡改密文单字节 -> 403 MAC 校验失败
            tampered = os.path.join(tmp, "tampered.opsync")
            env_obj = json.loads(open(sync_file, encoding="utf-8").read())
            ct = env_obj["ciphertext_b64"]
            env_obj["ciphertext_b64"] = ("A" if ct[0] != "A" else "B") + ct[1:]
            open(tampered, "w", encoding="utf-8").write(json.dumps(env_obj))
            assert ctrl_b.import_encrypted_sync(tampered, passphrase="CrossSite#Secret2026")["http_status"] == 403

            # 正常导入站点 B：首次全量写入，二次导入幂等零重复新增
            imp1 = ctrl_b.import_encrypted_sync(sync_file, passphrase="CrossSite#Secret2026", dry_run=False)
            assert imp1["ok"] is True and imp1["cameras_inserted"] == 4 and imp1["kb_inserted"] == 4
            imp2 = ctrl_b.import_encrypted_sync(sync_file, passphrase="CrossSite#Secret2026", dry_run=False)
            assert imp2["ok"] is True and imp2["cameras_inserted"] == 0 and imp2["cameras_updated"] == 4
            assert any(c["camera_name"] == "摆渡同步红外66" for c in ctrl_b.list_cameras())
    finally:
        srv_a.shutdown(); srv_a.server_close(); repo_a.close()
        srv_b.shutdown(); srv_b.server_close(); repo_b.close()


def test_p268_web_readonly_dashboard_security_headers():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st, hdrs, raw = _http(f"http://{h}:{p}/dashboard")
        assert st == 200
        assert "text/html" in hdrs["content-type"]
        assert hdrs["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in hdrs["content-security-policy"]
        assert "EventSource('/api/v1/events/stream')" in raw.decode("utf-8")
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p270_42_check_v29_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 42
