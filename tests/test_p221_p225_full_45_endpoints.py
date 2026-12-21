"""P225: 全量 45/45 治理端点实时路由矩阵、CRUD/红外阈值业务流、NetOps Desk 契约与 16 项门禁回归"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
from tests.arkts_routes import client_paths
import threading
import urllib.error
import urllib.request

import pytest

from governance_catalog import GOVERNANCE_ENDPOINTS
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy


@pytest.fixture()
def live_server():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    server = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    host, port = server.server_address
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()
    repo.close()


def _http(url, method="GET", body=None, headers=None):
    if isinstance(body, dict):
        data = json.dumps(body).encode("utf-8")
        hdrs = {"Content-Type": "application/json"}
    elif isinstance(body, (bytes, bytearray)):
        data = bytes(body)
        hdrs = {}
    else:
        data = None
        hdrs = {}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def test_p221_p223_all_45_governance_endpoints_live_routed(live_server):
    """逐一实测 45 端点治理目录中的每一个 (method, path)，确保 45/45 全部存活且非 404。"""
    # 1. 登录获取管理员 Token
    code, _, raw = _http(f"{live_server}/api/v1/auth/login", "POST", {"username": "admin", "password": fixture_secret("admin")})
    assert code == 200
    token = json.loads(raw)["access_token"]
    auth_hdr = {"Authorization": f"Bearer {token}"}

    # 2. 创建用于 DELETE 测试的临时摄像头与临时知识库条目，避免影响基线 id=1
    c_cam, _, r_cam = _http(
        f"{live_server}/api/v1/cameras",
        "POST",
        {"cabinet": "T1-测试柜", "channel_no": "CH-77", "camera_name": "测试相机77", "ip_address": "192.168.77.7", "status": "online"},
        auth_hdr,
    )
    assert c_cam == 201
    del_cam_id = json.loads(r_cam)["item"]["id"]

    c_kb, _, r_kb = _http(
        f"{live_server}/api/v1/kb/articles",
        "POST",
        {"symptom": "测试现象", "solution": "测试方案", "category": "test"},
        auth_hdr,
    )
    assert c_kb == 201
    del_kb_id = json.loads(r_kb)["item"]["id"]

    # 3. 建立 MCP Session
    c_mcp, h_mcp, _ = _http(f"{live_server}/mcp", "POST", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert c_mcp == 200
    mcp_sid = h_mcp["mcp-session-id"]

    csv_valid = (
        "\ufeff汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\n"
        "M1-汇集屏柜,CH-88,矩阵导入相机,192.168.88.8,online,矩阵校验\r\n"
    ).encode("utf-8")

    # 4. 遍历全部 45 个端点（logout 放到最后执行，避免提前吊销 token）
    ordered = [ep for ep in GOVERNANCE_ENDPOINTS if ep.path != "/api/v1/auth/logout"] + [
        ep for ep in GOVERNANCE_ENDPOINTS if ep.path == "/api/v1/auth/logout"
    ]
    assert len(ordered) == len(GOVERNANCE_ENDPOINTS) and len(ordered) >= 45

    checked = 0
    for ep in ordered:
        headers = dict(auth_hdr) if ep.auth.startswith("bearer_") else {}
        path = ep.path
        body = None

        if path == "/api/v1/cameras/{id}":
            path = f"/api/v1/cameras/{del_cam_id if ep.method == 'DELETE' else 1}"
            if ep.method == "PUT":
                body = {"remark": "matrix_updated"}
        elif path == "/api/v1/kb/articles/{id}":
            path = f"/api/v1/kb/articles/{del_kb_id if ep.method == 'DELETE' else 1}"
            if ep.method == "PUT":
                body = {"solution": "matrix_kb_updated"}
        elif path == "/api/v1/ir/cameras/{id}/history":
            path = "/api/v1/ir/cameras/1/history"
        elif path == "/api/v1/ir/thresholds/{id}":
            path = "/api/v1/ir/thresholds/1"
            body = {"threshold_c": 79.5}
        elif path == "/api/v1/cameras" and ep.method == "POST":
            body = {"cabinet": "T2-测试柜", "channel_no": "CH-78", "camera_name": "测试相机78", "ip_address": "192.168.77.8"}
        elif path == "/api/v1/kb/articles" and ep.method == "POST":
            body = {"symptom": "矩阵现象", "solution": "矩阵方案", "category": "matrix"}
        elif path == "/api/v1/ir/samples" and ep.method == "POST":
            body = {"camera_name": "主变1号红外枪机", "cabinet": "A1-汇集屏柜", "max_temp_c": 84.0}
        elif path in ("/api/v1/cameras/import/preview", "/api/v1/cameras/import/commit"):
            body = csv_valid
            headers["Content-Type"] = "text/csv; charset=utf-8"
        elif path == "/api/v1/auth/login":
            body = {"username": "admin", "password": fixture_secret("admin")}
        elif path == "/mcp" and ep.method == "POST":
            body = {"jsonrpc": "2.0", "id": 99, "method": "ping"}
            headers["Mcp-Session-Id"] = mcp_sid
        elif path == "/api/v1/ir/capture/run":
            body = {"camera_id": 1, "driver": "simulated", "simulate_mode": "normal"}
        elif path == "/api/v1/events/stream":
            path = "/api/v1/events/stream?once=1&wait_sec=0.05"
        elif path == "/api/v1/federation/nodes" and ep.method == "POST":
            body = {"node_name": "matrix-peer", "base_url": live_server, "region": "test"}
        elif path == "/api/v1/federation/nodes/{id}":
            _, _, rf = _http(f"{live_server}/api/v1/federation/nodes", "POST", {"node_name": "del-peer", "base_url": live_server}, auth_hdr)
            path = f"/api/v1/federation/nodes/{json.loads(rf)['item']['id']}"
        elif path == "/api/v1/patrol/run":
            body = {"driver": "simulated", "simulate_mode": "normal"}
        elif path == "/api/v1/patrol/runs/{id}/report":
            _, _, rp = _http(f"{live_server}/api/v1/patrol/run", "POST", {"driver": "simulated"}, auth_hdr)
            path = f"/api/v1/patrol/runs/{json.loads(rp)['run']['id']}/report?format=markdown"
        elif path == "/api/v1/webhooks/alertmanager":
            body = {"status": "firing", "alerts": [{"fingerprint": "fp-m225", "status": "firing", "labels": {"alertname": "InfraredHotspotWarning", "cabinet": "A1"}, "annotations": {"summary": "matrix alert"}}]}
        elif path == "/api/v1/alerts/tickets/{id}/ack":
            _, _, rw = _http(f"{live_server}/api/v1/webhooks/alertmanager", "POST", {"status": "firing", "alerts": [{"fingerprint": "fp-ack-225", "status": "firing", "labels": {"alertname": "InfraredHotspotWarning", "cabinet": "A1"}}]}, {})
            path = f"/api/v1/alerts/tickets/{json.loads(rw)['tickets'][0]['id']}/ack"
            body = {"action": "ack", "note": "matrix ack"}
        elif path == "/api/v1/alerts/silences" and ep.method == "POST":
            body = {"alertname": "TestSilence", "cabinet": "Z9", "duration_minutes": 10, "reason": "matrix"}
        elif path == "/api/v1/storage/retention/cleanup":
            body = {"dry_run": True}
        elif path == "/api/v1/patrol/latest/report":
            _http(f"{live_server}/api/v1/patrol/run", "POST", {"driver": "simulated"}, auth_hdr)
            path = "/api/v1/patrol/latest/report?format=markdown"
        elif path == "/api/v1/alerts/silences/{id}":
            _, _, rs = _http(f"{live_server}/api/v1/alerts/silences", "POST", {"alertname": "DelSil", "duration_minutes": 5}, auth_hdr)
            path = f"/api/v1/alerts/silences/{json.loads(rs)['silence']['id']}"
        elif path == "/api/v1/runbooks/execute":
            body = {"camera_id": 1, "run_capture_verify": True}
        elif path == "/api/v1/runbooks/executions/{id}":
            _, _, rrb = _http(f"{live_server}/api/v1/runbooks/execute", "POST", {"camera_id": 1}, auth_hdr)
            path = f"/api/v1/runbooks/executions/{json.loads(rrb)['execution']['id']}"
        elif path == "/api/v1/sync/export":
            body = {"passphrase": fixture_secret("sync_matrix_pass"), "source_node": "m225"}
        elif path == "/api/v1/sync/import":
            _, _, sbytes = _http(f"{live_server}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("sync_matrix_pass")}, auth_hdr)
            path = "/api/v1/sync/import?dry_run=1"
            body = sbytes
            headers["Content-Type"] = "application/octet-stream"
            headers["X-Sync-Passphrase"] = fixture_secret("sync_matrix_pass")
        elif path == "/api/v1/auth/users" and ep.method == "POST":
            body = {"username": "ops_temp_225", "password": fixture_secret("temp_pass"), "role": "operator"}
        elif path == "/api/v1/auth/unlock":
            body = {"username": "viewer"}
        elif path == "/api/v1/patrol/scheduler" and ep.method == "POST":
            body = {"enabled": False, "interval_sec": 120.0}
        elif path == "/api/v1/notifications/channels" and ep.method == "POST":
            body = {"name": "matrix-wecom", "channel_type": "wecom", "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=demo", "enabled": False}
        elif path == "/api/v1/notifications/channels/{id}":
            _, _, rn = _http(f"{live_server}/api/v1/notifications/channels", "POST", {"name": "del-ntf-225", "channel_type": "generic", "webhook_url": "http://127.0.0.1:9/hook", "enabled": False}, auth_hdr)
            path = f"/api/v1/notifications/channels/{json.loads(rn)['item']['id']}"
        elif path == "/api/v1/notifications/test":
            body = {"message": "matrix test"}
        elif path == "/api/v1/backup/scheduler" and ep.method == "POST":
            body = {"enabled": False, "keep_last": 5}
        elif path == "/api/v1/notifications/bridge" and ep.method == "POST":
            body = {"enabled": True, "min_severity": "warning"}
        elif path == "/api/v1/mcp/sessions/prune":
            body = {"force_all": False}
        elif path == "/api/v1/maintenance/windows" and ep.method == "POST":
            body = {"title": "矩阵计划检修", "cabinet": "M1", "duration_minutes": 30, "auto_silence": False}
        elif path == "/api/v1/maintenance/windows/{id}/complete":
            _, _, rmw = _http(f"{live_server}/api/v1/maintenance/windows", "POST", {"title": "待完成检修", "cabinet": "M2", "duration_minutes": 30, "auto_silence": False}, auth_hdr)
            path = f"/api/v1/maintenance/windows/{json.loads(rmw)['window']['id']}/complete"
            body = {"note": "matrix done"}
        elif path == "/api/v1/handovers" and ep.method == "POST":
            body = {"shift_name": "M225-SHIFT", "incoming_actor": "operator", "summary_note": "matrix"}
        elif path == "/api/v1/handovers/{id}/ack":
            _, _, rh = _http(f"{live_server}/api/v1/handovers", "POST", {"shift_name": "ACK-SHIFT", "incoming_actor": "operator"}, auth_hdr)
            path = f"/api/v1/handovers/{json.loads(rh)['handover']['id']}/ack"
            body = {"note": "matrix ack"}
        elif path == "/api/v1/cameras/probe-batch":
            body = {"apply_status": False}
        elif path == "/api/v1/system/ui-preferences":
            body = {"locale": "zh-CN", "theme": "light"}
        elif path == "/api/v1/federation/sync" and ep.method == "POST":
            body = {"enabled": False, "run_now": True}
        elif path == "/api/v1/backup/export-chunked":
            body = {"chunk_size_kb": 16, "mask_ips": True}
        elif path == "/api/v1/backup/verify-chunked":
            _, _, cbytes = _http(f"{live_server}/api/v1/backup/export-chunked", "POST", {"chunk_size_kb": 16}, auth_hdr)
            body = cbytes
            headers["Content-Type"] = "application/zip"
        elif path == "/api/v1/sync/diff-preview":
            _, _, sbytes = _http(f"{live_server}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("sync_diff_pass")}, auth_hdr)
            body = sbytes
            headers["Content-Type"] = "application/octet-stream"
            headers["X-Sync-Passphrase"] = fixture_secret("sync_diff_pass")
        elif path == "/api/v1/ir/profiles/apply":
            body = {"profile_key": "winter_normal"}
        elif path == "/api/v1/cameras/revisions/{id}/rollback":
            _http(f"{live_server}/api/v1/cameras/1", "PUT", {"remark": "rev_test"}, auth_hdr)
            _, _, rrev = _http(f"{live_server}/api/v1/cameras/revisions?camera_id=1&limit=1")
            rev_id = json.loads(rrev)["items"][0]["id"]
            path = f"/api/v1/cameras/revisions/{rev_id}/rollback"
        elif path == "/api/v1/sync/merge":
            _, _, sbytes = _http(f"{live_server}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("merge_pass")}, auth_hdr)
            body = sbytes
            path = "/api/v1/sync/merge?strategy=merge_prefer_online"
            headers["Content-Type"] = "application/octet-stream"
            headers["X-Sync-Passphrase"] = fixture_secret("merge_pass")
        elif path == "/api/v1/sync/preview-sessions" and ep.method == "POST":
            _, _, sbytes = _http(f"{live_server}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("prev_pass")}, auth_hdr)
            body = sbytes
            headers["Content-Type"] = "application/octet-stream"
            headers["X-Sync-Passphrase"] = fixture_secret("prev_pass")
        elif path == "/api/v1/sync/preview-sessions/{id}/apply":
            _, _, sbytes = _http(f"{live_server}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("prev_pass")}, auth_hdr)
            _, _, rp = _http(f"{live_server}/api/v1/sync/preview-sessions", "POST", sbytes, {**auth_hdr, "Content-Type": "application/octet-stream", "X-Sync-Passphrase": fixture_secret("prev_pass")})
            pid = json.loads(rp)["preview_id"]
            path = f"/api/v1/sync/preview-sessions/{pid}/apply?strategy=merge_prefer_online"
            body = sbytes
            headers["Content-Type"] = "application/octet-stream"
            headers["X-Sync-Passphrase"] = fixture_secret("prev_pass")
        elif path == "/api/v1/ir/profiles/cabinet-overrides" and ep.method == "POST":
            body = {"cabinet": "A1", "threshold_c": 77.0, "reason": "matrix"}
        elif path == "/api/v1/backup/resume-chunked":
            import base64
            _, _, cbytes = _http(f"{live_server}/api/v1/backup/export-chunked", "POST", {"chunk_size_kb": 16}, auth_hdr)
            body = {"archive_b64": base64.b64encode(cbytes).decode("ascii"), "inspect_only": True}
        elif path == "/api/v1/cameras/field-rules" and ep.method == "POST":
            body = {"field_name": "发射率", "rule_type": "regex", "pattern_or_values": r"0\.[0-9]{1,2}"}
        elif path == "/api/v1/cameras/field-rules/remediate":
            body = {"dry_run": True}
        elif path == "/api/v1/cameras/field-rules/{id}":
            _, _, rfr = _http(f"{live_server}/api/v1/cameras/field-rules", "POST", {"field_name": "del_fr_225", "rule_type": "required"}, auth_hdr)
            path = f"/api/v1/cameras/field-rules/{json.loads(rfr)['rule']['id']}"
        elif path == "/api/v1/alerts/escalation/rules" and ep.method == "POST":
            body = {"severity": "warning", "timeout_minutes": 45.0, "target_channel": "matrix-oncall"}
        elif path == "/api/v1/alerts/escalation/evaluate":
            body = {"dry_run": True}
        elif path == "/api/v1/alerts/escalation/scheduler" and ep.method == "POST":
            body = {"enabled": False, "interval_sec": 60.0}
        elif path == "/api/v1/cameras/{id}/timeline":
            path = "/api/v1/cameras/1/timeline"
        elif path == "/api/v1/oncall/shifts" and ep.method == "POST":
            body = {"shift_name": "M225值守", "oncall_actor": "operator", "channel_name": "m-im", "start_hour": 8, "end_hour": 20}
        elif path == "/api/v1/oncall/shifts/{id}":
            _, _, rsh = _http(f"{live_server}/api/v1/oncall/shifts", "POST", {"shift_name": "del_sh_225", "oncall_actor": "operator"}, auth_hdr)
            path = f"/api/v1/oncall/shifts/{json.loads(rsh)['shift']['id']}"
        elif path == "/api/v1/cameras/firmware-audit" and ep.method == "POST":
            body = {"items": [{"camera_id": 1, "firmware_version": "V5.7.15", "target_version": "V5.7.15"}]}
        elif path == "/api/v1/oncall/dispatch":
            body = {"hour": 10, "severity": "warning", "message": "matrix test", "dry_run": True}
        elif path == "/api/v1/cameras/firmware-audit/tickets":
            body = {"dry_run": True}
        elif path == "/api/v1/cameras/firmware-audit/schedule-maintenance":
            body = {"auto_silence": False, "dry_run": True}
        elif path == "/api/v1/reports/archives" and ep.method == "POST":
            body = {"report_type": "ops_digest", "period_label": "M225"}
        elif path == "/api/v1/reports/archives/{id}":
            _, _, rarc = _http(f"{live_server}/api/v1/reports/archives", "POST", {"report_type": "custom", "title": "m225", "content_md": "ok"}, auth_hdr)
            path = f"/api/v1/reports/archives/{json.loads(rarc)['archive']['id']}"
        elif path == "/api/v1/cameras/tags/batch":
            body = {"camera_ids": [1], "tags": ["m225-tag"], "mode": "add"}
        elif path == "/api/v1/cameras/tags/{tag}/probe":
            path = "/api/v1/cameras/tags/m225-tag/probe"
            body = {"ports": [554], "timeout_sec": 0.05, "apply_status": False}
        elif path == "/api/v1/cameras/tags/{tag}/export/csv":
            path = "/api/v1/cameras/tags/m225-tag/export/csv"
        elif path == "/api/v1/reports/archives/scheduler" and ep.method == "POST":
            body = {"enabled": False, "report_type": "ops_digest", "keep_archives": 30}
        elif path == "/api/v1/reports/archives/{id}" and ep.method == "DELETE":
            _, _, rarc_d = _http(f"{live_server}/api/v1/reports/archives", "POST", {"report_type": "custom", "title": "del_m225", "content_md": "ok"}, auth_hdr)
            path = f"/api/v1/reports/archives/{json.loads(rarc_d)['archive']['id']}"
        elif path == "/api/v1/runbooks/auto-triggers" and ep.method == "POST":
            body = {"rule_name": "m225_rb", "alertname_pattern": "TestAlert", "severity": "warning"}
        elif path == "/api/v1/runbooks/auto-triggers/{id}":
            _, _, rrb = _http(f"{live_server}/api/v1/runbooks/auto-triggers", "POST", {"rule_name": "del_rb_225", "alertname_pattern": "X"}, auth_hdr)
            path = f"/api/v1/runbooks/auto-triggers/{json.loads(rrb)['rule']['id']}"
        elif path == "/api/v1/runbooks/auto-triggers/evaluate":
            body = {"dry_run": True}
        elif path == "/api/v1/system/schedulers/apply-profile":
            body = {"profile": "all_paused", "dry_run": True}
        elif path == "/api/v1/system/schedulers/batch":
            body = {"schedulers": {"patrol": {"enabled": False}}, "dry_run": True}
        elif path == "/api/v1/reports/periodic/archive":
            body = {"period": "weekly"}
        elif path == "/mcp" and ep.method == "DELETE":
            headers["Mcp-Session-Id"] = mcp_sid

        status, _, resp_raw = _http(f"{live_server}{path}", method=ep.method, body=body, headers=headers)
        assert status in (200, 201, 202), f"Endpoint {ep.id} ({ep.method} {ep.path}) failed: status={status}, body={resp_raw[:200]}"
        checked += 1

    assert checked == len(ordered)


def test_p224_harmonyos_client_and_netops_page_routes_valid():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    client_path = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "network", "OpsGovernanceClient.ets")
    page_path = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "NetOpsDeskDiagnosticsPage.ets")
    with open(client_path, "r", encoding="utf-8") as f:
        client_src = f.read()
    with open(page_path, "r", encoding="utf-8") as f:
        page_src = f.read()

    used_paths = client_paths(client_src)
    registered = {ep.path for ep in GOVERNANCE_ENDPOINTS}
    assert used_paths and used_paths <= registered
    assert "getCaptureDiagnostics" in page_src and "getGovernancePolicy" in page_src and "getSqliteMeta" in page_src


def test_p225_16_check_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >=  16
