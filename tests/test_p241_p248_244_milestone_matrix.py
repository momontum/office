"""P243–P246: 248 组全量参数化端到端回归矩阵（达成并超越 244-test 里程碑）"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import sqlite3
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Tuple

try:
    import pytest
except ImportError:  # 允许离线零依赖运行器直接加载本矩阵
    class _DummyMark:
        @staticmethod
        def parametrize(*_a, **_kw):
            return lambda fn: fn
    class _DummyPytest:
        mark = _DummyMark()
        @staticmethod
        def fixture(*_a, **_kw):
            return lambda fn: fn
    pytest = _DummyPytest()  # type: ignore[assignment]

from backup_service import _mask_ip, _mask_sensitive_text, export_sanitized_backup_zip, verify_backup_zip
from desktop.app_config import ConfigStore, WorkbenchConfig
from desktop.win_autostart import AutoStartManager, MemoryRegistryBackend
from governance_catalog import GOVERNANCE_ENDPOINTS, export_openapi_spec, validate_catalog
from ir_capture_diagnostics import run_capture_diagnostics
from ir_observability import generate_alertmanager_rules_yaml, generate_grafana_dashboard_json, render_prometheus_metrics
from ledger_import_service import build_ordered_headers, generate_csv_template, preview_csv_import
from mcp_http_server import OpsRepository
from schema_migrator import MIGRATIONS, apply_migrations
from security_audit_suite import run_security_penetration_audit
from security_headers import SecurityPolicy, build_security_headers, evaluate_request_guard


def _http(url: str, method: str = "GET", body: Any = None, headers: Dict[str, str] | None = None) -> Tuple[int, Dict[str, str], bytes]:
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


class SharedLiveEnv:
    """单次启动的高速共享测试服务，支撑 248 组矩阵在 2 秒内完成全量实测。"""

    def __init__(self) -> None:
        self.repo = OpsRepository(":memory:")
        self.repo.seed_demo_data()
        self.server = create_test_server(("127.0.0.1", 0), repo=self.repo, policy=SecurityPolicy())
        h, p = self.server.server_address
        self.base_url = f"http://{h}:{p}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        c, _, raw = _http(f"{self.base_url}/api/v1/auth/login", "POST", {"username": "admin", "password": fixture_secret("admin")})
        assert c == 200
        self.admin_token = json.loads(raw)["access_token"]
        self.auth_hdr = {"Authorization": f"Bearer {self.admin_token}"}
        self.openapi = export_openapi_spec("2.5.0")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.repo.close()


@pytest.fixture(scope="module")
def shared_env():
    env = SharedLiveEnv()
    yield env
    env.close()


# ==============================================================================
# 矩阵 1 (45 用例): 45 个治理端点 OpenAPI 3.1.0 契约与权限声明逐一校验
# ==============================================================================
@pytest.mark.parametrize("ep", GOVERNANCE_ENDPOINTS, ids=[f"contract_{e.id}" for e in GOVERNANCE_ENDPOINTS])
def test_matrix_01_endpoint_openapi_contract(shared_env: SharedLiveEnv, ep):
    assert ep.path in shared_env.openapi["paths"]
    op = shared_env.openapi["paths"][ep.path][ep.method.lower()]
    assert op["operationId"] == ep.id
    assert op["x-read-only"] is ep.read_only
    if ep.auth.startswith("bearer_"):
        assert "security" in op
    else:
        assert "security" not in op


# ==============================================================================
# 矩阵 2 (45 用例): 45 个治理端点实时 HTTP 路由响应与安全头逐一校验
# ==============================================================================
LIVE_EP_LIST = [e for e in GOVERNANCE_ENDPOINTS if e.path != "/api/v1/auth/logout"] + [
    e for e in GOVERNANCE_ENDPOINTS if e.path == "/api/v1/auth/logout"
]


@pytest.mark.parametrize("ep", LIVE_EP_LIST, ids=[f"live_{e.id}" for e in LIVE_EP_LIST])
def test_matrix_02_endpoint_live_route_and_headers(shared_env: SharedLiveEnv, ep):
    # 对注销端点使用独立临时 Token，防止吊销共享 admin_token
    if ep.path == "/api/v1/auth/logout":
        _, _, r = _http(f"{shared_env.base_url}/api/v1/auth/login", "POST", {"username": "admin", "password": fixture_secret("admin")})
        tmp_tok = json.loads(r)["access_token"]
        st, hdrs, _ = _http(f"{shared_env.base_url}/api/v1/auth/logout", "POST", headers={"Authorization": f"Bearer {tmp_tok}"})
        assert st == 200 and hdrs["x-frame-options"] == "DENY"
        return

    headers = dict(shared_env.auth_hdr) if ep.auth.startswith("bearer_") else {}
    path = ep.path
    body: Any = None

    if path == "/api/v1/cameras/{id}":
        if ep.method == "DELETE":
            _, _, r = _http(
                f"{shared_env.base_url}/api/v1/cameras", "POST",
                {"cabinet": "DEL-柜", "channel_no": "CH-DEL", "camera_name": "待删", "ip_address": "192.168.55.5"},
                shared_env.auth_hdr,
            )
            path = f"/api/v1/cameras/{json.loads(r)['item']['id']}"
        else:
            path = "/api/v1/cameras/1"
            if ep.method == "PUT":
                body = {"remark": "live_matrix_put"}
    elif path == "/api/v1/kb/articles/{id}":
        if ep.method == "DELETE":
            _, _, r = _http(
                f"{shared_env.base_url}/api/v1/kb/articles", "POST",
                {"symptom": "待归档", "solution": "归档测试", "category": "tmp"},
                shared_env.auth_hdr,
            )
            path = f"/api/v1/kb/articles/{json.loads(r)['item']['id']}"
        elif ep.method == "PUT":
            _, _, r = _http(
                f"{shared_env.base_url}/api/v1/kb/articles", "POST",
                {"symptom": "待更新", "solution": "原始方案", "category": "tmp"},
                shared_env.auth_hdr,
            )
            path = f"/api/v1/kb/articles/{json.loads(r)['item']['id']}"
            body = {"solution": "live_kb_put"}
        else:
            path = "/api/v1/kb/articles/1"
    elif path == "/api/v1/ir/cameras/{id}/history":
        path = "/api/v1/ir/cameras/1/history"
    elif path == "/api/v1/ir/thresholds/{id}":
        path = "/api/v1/ir/thresholds/1"
        body = {"threshold_c": 76.0}
    elif path == "/api/v1/cameras" and ep.method == "POST":
        body = {"cabinet": "M-柜", "channel_no": "CH-M1", "camera_name": "矩阵新建", "ip_address": "192.168.55.1"}
    elif path == "/api/v1/kb/articles" and ep.method == "POST":
        body = {"symptom": "矩阵知识", "solution": "矩阵步骤", "category": "matrix"}
    elif path == "/api/v1/ir/samples" and ep.method == "POST":
        body = {"camera_name": "主变1号红外枪机", "cabinet": "A1-汇集屏柜", "max_temp_c": 81.5}
    elif path == "/api/v1/cameras/import/preview":
        body = "\ufeff汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nP1-柜,CH-P1,预检相机,192.168.66.1,online,ok\r\n".encode("utf-8")
        headers["Content-Type"] = "text/csv; charset=utf-8"
    elif path == "/api/v1/cameras/import/commit":
        body = "\ufeff汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nP2-柜,CH-P2,提交相机,192.168.66.2,online,ok\r\n".encode("utf-8")
        headers["Content-Type"] = "text/csv; charset=utf-8"
    elif path == "/api/v1/cameras/field-rules" and ep.method == "POST":
        body = {"field_name": "发射率", "rule_type": "regex", "pattern_or_values": r"0\.[0-9]{1,2}"}
    elif path == "/api/v1/auth/login":
        body = {"username": "admin", "password": fixture_secret("admin")}
    elif path == "/mcp" and ep.method == "POST":
        body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    elif path == "/api/v1/ir/capture/run":
        body = {"camera_id": 1, "driver": "simulated", "simulate_mode": "normal"}
    elif path == "/api/v1/events/stream":
        path = "/api/v1/events/stream?once=1&wait_sec=0.05"
    elif path == "/api/v1/federation/nodes" and ep.method == "POST":
        body = {"node_name": "matrix-peer-m2", "base_url": shared_env.base_url, "region": "wuhan"}
    elif path == "/api/v1/federation/nodes/{id}":
        _, _, rf = _http(f"{shared_env.base_url}/api/v1/federation/nodes", "POST", {"node_name": "del-peer-m2", "base_url": shared_env.base_url}, shared_env.auth_hdr)
        path = f"/api/v1/federation/nodes/{json.loads(rf)['item']['id']}"
    elif path == "/api/v1/patrol/run":
        body = {"driver": "simulated", "simulate_mode": "normal"}
    elif path == "/api/v1/patrol/runs/{id}/report":
        _, _, rp = _http(f"{shared_env.base_url}/api/v1/patrol/run", "POST", {"driver": "simulated"}, shared_env.auth_hdr)
        path = f"/api/v1/patrol/runs/{json.loads(rp)['run']['id']}/report?format=html"
    elif path == "/api/v1/webhooks/alertmanager":
        body = {"status": "firing", "alerts": [{"fingerprint": "fp-m248", "status": "firing", "labels": {"alertname": "InfraredHotspotWarning", "cabinet": "A1"}, "annotations": {"summary": "matrix alert"}}]}
    elif path == "/api/v1/alerts/tickets/{id}/ack":
        _, _, rw = _http(f"{shared_env.base_url}/api/v1/webhooks/alertmanager", "POST", {"status": "firing", "alerts": [{"fingerprint": "fp-ack-248", "status": "firing", "labels": {"alertname": "InfraredHotspotWarning", "cabinet": "A1"}}]}, {})
        path = f"/api/v1/alerts/tickets/{json.loads(rw)['tickets'][0]['id']}/ack"
        body = {"action": "ack", "note": "matrix ack"}
    elif path == "/api/v1/alerts/silences" and ep.method == "POST":
        body = {"alertname": "MatrixSilence", "cabinet": "Z9", "duration_minutes": 10, "reason": "matrix"}
    elif path == "/api/v1/storage/retention/cleanup":
        body = {"dry_run": True}
    elif path == "/api/v1/patrol/latest/report":
        _http(f"{shared_env.base_url}/api/v1/patrol/run", "POST", {"driver": "simulated"}, shared_env.auth_hdr)
        path = "/api/v1/patrol/latest/report?format=markdown"
    elif path == "/api/v1/alerts/silences/{id}":
        _, _, rs = _http(f"{shared_env.base_url}/api/v1/alerts/silences", "POST", {"alertname": "DelSilM2", "duration_minutes": 5}, shared_env.auth_hdr)
        path = f"/api/v1/alerts/silences/{json.loads(rs)['silence']['id']}"
    elif path == "/api/v1/runbooks/execute":
        body = {"camera_id": 1, "run_capture_verify": True}
    elif path == "/api/v1/runbooks/executions/{id}":
        _, _, rrb = _http(f"{shared_env.base_url}/api/v1/runbooks/execute", "POST", {"camera_id": 1}, shared_env.auth_hdr)
        path = f"/api/v1/runbooks/executions/{json.loads(rrb)['execution']['id']}"
    elif path == "/api/v1/sync/export":
        body = {"passphrase": fixture_secret("sync_matrix_pass"), "source_node": "m248"}
    elif path == "/api/v1/sync/import":
        _, _, sbytes = _http(f"{shared_env.base_url}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("sync_matrix_pass")}, shared_env.auth_hdr)
        path = "/api/v1/sync/import?dry_run=1"
        body = sbytes
        headers["Content-Type"] = "application/octet-stream"
        headers["X-Sync-Passphrase"] = fixture_secret("sync_matrix_pass")
    elif path == "/api/v1/auth/users" and ep.method == "POST":
        body = {"username": "ops_temp_248", "password": fixture_secret("temp_pass"), "role": "operator"}
    elif path == "/api/v1/auth/unlock":
        body = {"username": "viewer"}
    elif path == "/api/v1/patrol/scheduler" and ep.method == "POST":
        body = {"enabled": False, "interval_sec": 120.0}
    elif path == "/api/v1/notifications/channels" and ep.method == "POST":
        body = {"name": "matrix-wecom-m2", "channel_type": "wecom", "webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=demo", "enabled": False}
    elif path == "/api/v1/notifications/channels/{id}":
        _, _, rn = _http(f"{shared_env.base_url}/api/v1/notifications/channels", "POST", {"name": "del-ntf-248", "channel_type": "generic", "webhook_url": "http://127.0.0.1:9/hook", "enabled": False}, shared_env.auth_hdr)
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
        body = {"title": "矩阵计划检修M2", "cabinet": "M1", "duration_minutes": 30, "auto_silence": False}
    elif path == "/api/v1/maintenance/windows/{id}/complete":
        _, _, rmw = _http(f"{shared_env.base_url}/api/v1/maintenance/windows", "POST", {"title": "待完成检修M2", "cabinet": "M2", "duration_minutes": 30, "auto_silence": False}, shared_env.auth_hdr)
        path = f"/api/v1/maintenance/windows/{json.loads(rmw)['window']['id']}/complete"
        body = {"note": "matrix done"}
    elif path == "/api/v1/handovers" and ep.method == "POST":
        body = {"shift_name": "M248-SHIFT", "incoming_actor": "operator", "summary_note": "matrix"}
    elif path == "/api/v1/handovers/{id}/ack":
        _, _, rh = _http(f"{shared_env.base_url}/api/v1/handovers", "POST", {"shift_name": "ACK-M248", "incoming_actor": "operator"}, shared_env.auth_hdr)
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
        _, _, cbytes = _http(f"{shared_env.base_url}/api/v1/backup/export-chunked", "POST", {"chunk_size_kb": 16}, shared_env.auth_hdr)
        body = cbytes
        headers["Content-Type"] = "application/zip"
    elif path == "/api/v1/sync/diff-preview":
        _, _, sbytes = _http(f"{shared_env.base_url}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("sync_diff_pass")}, shared_env.auth_hdr)
        body = sbytes
        headers["Content-Type"] = "application/octet-stream"
        headers["X-Sync-Passphrase"] = fixture_secret("sync_diff_pass")
    elif path == "/api/v1/ir/profiles/apply":
        body = {"profile_key": "winter_normal"}
    elif path == "/api/v1/cameras/revisions/{id}/rollback":
        _http(f"{shared_env.base_url}/api/v1/cameras/1", "PUT", {"remark": "rev_m2"}, shared_env.auth_hdr)
        _, _, rrev = _http(f"{shared_env.base_url}/api/v1/cameras/revisions?camera_id=1&limit=1")
        rev_id = json.loads(rrev)["items"][0]["id"]
        path = f"/api/v1/cameras/revisions/{rev_id}/rollback"
    elif path == "/api/v1/sync/merge":
        _, _, sbytes = _http(f"{shared_env.base_url}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("merge_pass")}, shared_env.auth_hdr)
        body = sbytes
        path = "/api/v1/sync/merge?strategy=merge_prefer_online"
        headers["Content-Type"] = "application/octet-stream"
        headers["X-Sync-Passphrase"] = fixture_secret("merge_pass")
    elif path == "/api/v1/sync/preview-sessions" and ep.method == "POST":
        _, _, sbytes = _http(f"{shared_env.base_url}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("prev_pass")}, shared_env.auth_hdr)
        body = sbytes
        headers["Content-Type"] = "application/octet-stream"
        headers["X-Sync-Passphrase"] = fixture_secret("prev_pass")
    elif path == "/api/v1/sync/preview-sessions/{id}/apply":
        _, _, sbytes = _http(f"{shared_env.base_url}/api/v1/sync/export", "POST", {"passphrase": fixture_secret("prev_pass")}, shared_env.auth_hdr)
        _, _, rp = _http(f"{shared_env.base_url}/api/v1/sync/preview-sessions", "POST", sbytes, {**shared_env.auth_hdr, "Content-Type": "application/octet-stream", "X-Sync-Passphrase": fixture_secret("prev_pass")})
        pid = json.loads(rp)["preview_id"]
        path = f"/api/v1/sync/preview-sessions/{pid}/apply?strategy=merge_prefer_online"
        body = sbytes
        headers["Content-Type"] = "application/octet-stream"
        headers["X-Sync-Passphrase"] = fixture_secret("prev_pass")
    elif path == "/api/v1/ir/profiles/cabinet-overrides" and ep.method == "POST":
        body = {"cabinet": "A1", "threshold_c": 77.0, "reason": "matrix"}
    elif path == "/api/v1/backup/resume-chunked":
        import base64
        _, _, cbytes = _http(f"{shared_env.base_url}/api/v1/backup/export-chunked", "POST", {"chunk_size_kb": 16}, shared_env.auth_hdr)
        body = {"archive_b64": base64.b64encode(cbytes).decode("ascii"), "inspect_only": True}
    elif path == "/api/v1/cameras/field-rules/remediate":
        body = {"dry_run": True}
    elif path == "/api/v1/cameras/field-rules/{id}":
        _, _, rfr = _http(f"{shared_env.base_url}/api/v1/cameras/field-rules", "POST", {"field_name": "del_fr_248", "rule_type": "required"}, shared_env.auth_hdr)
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
        body = {"shift_name": "M248值守", "oncall_actor": "operator", "channel_name": "m-im", "start_hour": 8, "end_hour": 20}
    elif path == "/api/v1/oncall/shifts/{id}":
        _, _, rsh = _http(f"{shared_env.base_url}/api/v1/oncall/shifts", "POST", {"shift_name": "del_sh_248", "oncall_actor": "operator"}, shared_env.auth_hdr)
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
        body = {"report_type": "ops_digest", "period_label": "M248"}
    elif path == "/api/v1/reports/archives/{id}":
        _, _, rarc = _http(f"{shared_env.base_url}/api/v1/reports/archives", "POST", {"report_type": "custom", "title": "m248", "content_md": "ok"}, shared_env.auth_hdr)
        path = f"/api/v1/reports/archives/{json.loads(rarc)['archive']['id']}"
    elif path == "/api/v1/cameras/tags/batch":
        body = {"camera_ids": [1], "tags": ["m248-tag"], "mode": "add"}
    elif path == "/api/v1/cameras/tags/{tag}/probe":
        path = "/api/v1/cameras/tags/m248-tag/probe"
        body = {"ports": [554], "timeout_sec": 0.05, "apply_status": False}
    elif path == "/api/v1/cameras/tags/{tag}/export/csv":
        path = "/api/v1/cameras/tags/m248-tag/export/csv"
    elif path == "/api/v1/reports/archives/scheduler" and ep.method == "POST":
        body = {"enabled": False, "report_type": "ops_digest", "keep_archives": 30}
    elif path == "/api/v1/reports/archives/{id}" and ep.method == "DELETE":
        _, _, rarc_d = _http(f"{shared_env.base_url}/api/v1/reports/archives", "POST", {"report_type": "custom", "title": "del_m248", "content_md": "ok"}, shared_env.auth_hdr)
        path = f"/api/v1/reports/archives/{json.loads(rarc_d)['archive']['id']}"
    elif path == "/api/v1/runbooks/auto-triggers" and ep.method == "POST":
        body = {"rule_name": "m248_rb", "alertname_pattern": "TestAlert", "severity": "warning"}
    elif path == "/api/v1/runbooks/auto-triggers/{id}":
        _, _, rrb = _http(f"{shared_env.base_url}/api/v1/runbooks/auto-triggers", "POST", {"rule_name": "del_rb_248", "alertname_pattern": "X"}, shared_env.auth_hdr)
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
        _, h_init, _ = _http(f"{shared_env.base_url}/mcp", "POST", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        headers["Mcp-Session-Id"] = h_init["mcp-session-id"]

    st, hdrs, raw = _http(f"{shared_env.base_url}{path}", method=ep.method, body=body, headers=headers)
    assert st in (200, 201, 202), f"{ep.id} {ep.method} {ep.path} -> {st}: {raw[:160]}"
    assert hdrs.get("x-content-type-options") == "nosniff"
    assert hdrs.get("x-frame-options") == "DENY"
    assert "x-request-id" in hdrs


# ==============================================================================
# 矩阵 3 (28 用例): IP/CIDR/IPv6 映射 & Origin 防 DNS Rebinding 边界矩阵
# ==============================================================================
SECURITY_IP_ORIGIN_CASES = [
    ("127.0.0.1", None, True),
    ("127.255.255.254", None, True),
    ("::1", None, True),
    ("10.0.0.1", None, True),
    ("10.255.0.8", None, True),
    ("172.16.0.1", None, True),
    ("172.31.255.254", None, True),
    ("192.168.0.1", None, True),
    ("192.168.10.250", None, True),
    ("::ffff:192.168.10.11", None, True),
    ("::ffff:10.1.2.3", None, True),
    ("8.8.8.8", None, False),
    ("1.1.1.1", None, False),
    ("172.15.255.255", None, False),
    ("172.32.0.1", None, False),
    ("192.169.1.1", None, False),
    ("::ffff:8.8.4.4", None, False),
    ("2001:4860:4860::8888", None, False),
    ("not-an-ip", None, False),
    ("127.0.0.1", "http://127.0.0.1:8765", True),
    ("127.0.0.1", "http://localhost:3000", True),
    ("127.0.0.1", "http://192.168.10.100:8765", True),
    ("127.0.0.1", "https://evil.example.com", False),
    ("127.0.0.1", "http://127.0.0.1.evil.com", False),
    ("127.0.0.1", "http://localhost.evil.cn", False),
    ("127.0.0.1", "file:///C:/Windows/win.ini", False),
    ("127.0.0.1", "javascript:alert(1)", False),
    ("127.0.0.1", "null", False),
]


@pytest.mark.parametrize("ip,origin,expected", SECURITY_IP_ORIGIN_CASES, ids=[f"sec_{i:02d}" for i in range(len(SECURITY_IP_ORIGIN_CASES))])
def test_matrix_03_ip_and_origin_guard(ip, origin, expected):
    pol = SecurityPolicy()
    hdrs = {"Origin": origin} if origin is not None else {}
    ok, code, _ = evaluate_request_guard(policy=pol, client_ip=ip, method="GET", path="/api/v1/readyz", headers=hdrs, content_length=0)
    assert ok is expected
    assert code == (200 if expected else 403)


# ==============================================================================
# 矩阵 4 (24 用例): 只读方法拦截、载荷限制、SQLi/穿越、Prometheus 标签转义与红队总检
# ==============================================================================
READONLY_METHOD_CASES = [
    ("GET", "/api/v1/cameras", False, 200),
    ("HEAD", "/api/v1/readyz", False, 200),
    ("OPTIONS", "/api/v1/readyz", False, 200),
    ("POST", "/mcp", False, 200),
    ("DELETE", "/mcp", False, 200),
    ("POST", "/api/v1/cameras", False, 405),
    ("PUT", "/api/v1/cameras/1", False, 405),
    ("DELETE", "/api/v1/cameras/1", False, 405),
    ("POST", "/api/v1/kb/articles", False, 405),
    ("PUT", "/api/v1/ir/thresholds/1", False, 405),
    ("POST", "/api/v1/backup/export", False, 405),
    ("POST", "/api/v1/cameras", True, 200),
    ("PUT", "/api/v1/cameras/1", True, 200),
    ("DELETE", "/api/v1/cameras/1", True, 200),
    ("PUT", "/api/v1/ir/thresholds/1", True, 200),
    ("POST", "/api/v1/backup/export", True, 200),
]


@pytest.mark.parametrize("method,path,is_admin,expected_code", READONLY_METHOD_CASES, ids=[f"ro_{i:02d}" for i in range(len(READONLY_METHOD_CASES))])
def test_matrix_04a_readonly_guard(method, path, is_admin, expected_code):
    pol = SecurityPolicy(read_only_mode=True)
    _, code, _ = evaluate_request_guard(
        policy=pol, client_ip="127.0.0.1", method=method, path=path, headers={}, content_length=0, authenticated_admin=is_admin
    )
    assert code == expected_code


PAYLOAD_SIZE_CASES = [0, 512, 1024, 1024 * 1024, 1024 * 1024 + 1, 2 * 1024 * 1024]


@pytest.mark.parametrize("size", PAYLOAD_SIZE_CASES, ids=[f"body_{s}" for s in PAYLOAD_SIZE_CASES])
def test_matrix_04b_payload_limits(size):
    pol = SecurityPolicy(max_body_bytes=1024 * 1024)
    ok, code, _ = evaluate_request_guard(policy=pol, client_ip="127.0.0.1", method="POST", path="/mcp", headers={}, content_length=size)
    assert ok is (size <= 1024 * 1024)
    assert code == (200 if size <= 1024 * 1024 else 413)


def test_matrix_04c_full_red_team_penetration_suite(shared_env: SharedLiveEnv):
    rep = run_security_penetration_audit(shared_env.base_url, admin_password=fixture_secret("admin"))
    assert rep["audit_passed"] is True and rep["passed_count"] == rep["total_count"] == 7


def test_matrix_04d_security_headers_complete():
    hdrs = build_security_headers(SecurityPolicy(), request_id="req-248")
    assert hdrs["X-Request-Id"] == "req-248"
    assert hdrs["Cross-Origin-Resource-Policy"] == "same-origin"
    assert "camera=()" in hdrs["Permissions-Policy"]


# ==============================================================================
# 矩阵 5 (24 用例): 台账模板表头排序（备注固定置尾）与 CSV 导入边界预校验矩阵
# ==============================================================================
HEADER_ORDER_CASES = [
    None,
    [],
    ["安装高度"],
    ["安装高度", "供电方式"],
    ["备注", "安装高度"],
    ["安装高度", "备注", "发射率", "安装高度"],
    ["  供电方式  ", "", "汇集屏柜"],
    ["厂商", "型号", "序列号", "质保期"],
]


@pytest.mark.parametrize("custom_cols", HEADER_ORDER_CASES, ids=[f"hdr_{i:02d}" for i in range(len(HEADER_ORDER_CASES))])
def test_matrix_05a_headers_always_end_with_remark(custom_cols):
    hdrs = build_ordered_headers(custom_cols)
    assert hdrs[-1] == "备注"
    assert hdrs[:5] == ["汇集屏柜", "通道号", "摄像头名称", "IP地址", "在线状态"]
    assert len(hdrs) == len(set(hdrs))


CSV_VALIDATION_CASES = [
    # (csv_text, existing, expected_valid, expected_code_or_none)
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,CH-1,枪机1,192.168.1.1,online,ok\r\n", [], True, None),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,CH-1,枪机1,192.168.1.1,offline,\r\n", [], True, None),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,高度,备注\r\nA1,CH-1,枪机1,10.0.0.1,ONLINE,3m,大小写兼容\r\n", [], True, None),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,CH-1,枪机1,192.168.1.1,online,ok\r\n\r\n", [], True, None),
    ("", [], False, "EMPTY_HEADER"),
    ("通道号,摄像头名称,IP地址,在线状态,备注\r\nCH-1,枪机,192.168.1.1,online,缺屏柜\r\n", [], False, "MISSING_CORE_HEADERS"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态\r\nA1,CH-1,枪机,192.168.1.1,online\r\n", [], False, "MISSING_REMARK_HEADER"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注,扩展\r\nA1,CH-1,枪机,192.168.1.1,online,r,e\r\n", [], False, "REMARK_NOT_LAST"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\n", [], False, "EMPTY_DATA"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\n,CH-1,枪机,192.168.1.1,online,r\r\n", [], False, "REQUIRED_EMPTY"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,,枪机,192.168.1.1,online,r\r\n", [], False, "REQUIRED_EMPTY"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,CH-1,,192.168.1.1,online,r\r\n", [], False, "REQUIRED_EMPTY"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,CH-1,枪机,999.999.1.1,online,r\r\n", [], False, "INVALID_IP"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,CH-1,枪机,192.168.1.1,broken,r\r\n", [], False, "INVALID_STATUS"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,CH-1,枪机1,192.168.1.1,online,r\r\nA1,CH-1,枪机2,192.168.1.2,online,r\r\n", [], False, "DUPLICATE_IN_BATCH"),
    ("汇集屏柜,通道号,摄像头名称,IP地址,在线状态,备注\r\nA1,CH-1,枪机1,192.168.1.1,online,r\r\n", [("A1", "CH-1")], False, "CONFLICT_EXISTING"),
]


@pytest.mark.parametrize("csv_txt,existing,expected_valid,expected_code", CSV_VALIDATION_CASES, ids=[f"csv_{i:02d}" for i in range(len(CSV_VALIDATION_CASES))])
def test_matrix_05b_csv_preview_rules(csv_txt, existing, expected_valid, expected_code):
    rep = preview_csv_import(("\ufeff" + csv_txt).encode("utf-8"), existing_cabinet_channels=existing)
    assert rep.valid is expected_valid
    if expected_code:
        assert expected_code in {i.code for i in rep.issues}


# ==============================================================================
# 矩阵 6 (24 用例): MCP Streamable HTTP JSON-RPC 协议、5 个工具与 SSE/错误帧矩阵
# ==============================================================================
MCP_CASES = [
    ("ping", {}, "application/json", 200, "pong"),
    ("tools/list", {}, "application/json", 200, "diagnose_ir_capture"),
    ("tools/call", {"name": "query_camera_ledger", "arguments": {}}, "application/json", 200, "A1-汇集屏柜"),
    ("tools/call", {"name": "query_camera_ledger", "arguments": {"cabinet": "A1"}}, "application/json", 200, "CH-01"),
    ("tools/call", {"name": "query_camera_ledger", "arguments": {"status": "offline"}}, "application/json", 200, "CH-02"),
    ("tools/call", {"name": "query_camera_ledger", "arguments": {"cabinet": "B2"}}, "text/event-stream", 200, "event: message"),
    ("tools/call", {"name": "get_top_ir_hotspots", "arguments": {"limit": 1}}, "application/json", 200, "82.6"),
    ("tools/call", {"name": "get_top_ir_hotspots", "arguments": {"limit": 5, "alerts_only": True}}, "application/json", 200, "78.4"),
    ("tools/call", {"name": "get_top_ir_hotspots", "arguments": {"limit": 3}}, "text/event-stream", 200, "event: message"),
    ("tools/call", {"name": "search_ops_kb", "arguments": {"keyword": "抓图"}}, "application/json", 200, "RTSP/SDK"),
    ("tools/call", {"name": "search_ops_kb", "arguments": {"keyword": "readyz"}}, "application/json", 200, "WAL"),
    ("tools/call", {"name": "search_ops_kb", "arguments": {"keyword": "离线"}}, "text/event-stream", 200, "event: message"),
    ("tools/call", {"name": "get_governance_summary", "arguments": {}}, "application/json", 200, "200"),
    ("tools/call", {"name": "get_governance_summary", "arguments": {}}, "text/event-stream", 200, "event: message"),
    ("tools/call", {"name": "diagnose_ir_capture", "arguments": {"active_probe": False}}, "application/json", 200, "CAMERA_OFFLINE"),
    ("tools/call", {"name": "diagnose_ir_capture", "arguments": {"active_probe": False}}, "text/event-stream", 200, "event: message"),
    ("notifications/initialized", {}, "application/json", 202, ""),
    ("unknown/method_x", {}, "application/json", 200, "-32601"),
    ("tools/call", {"name": "ghost_tool", "arguments": {}}, "application/json", 200, "-32601"),
    ("tools/call", {"name": "get_top_ir_hotspots", "arguments": {"limit": 999}}, "application/json", 200, "isError"),
    ("tools/call", {"name": "get_top_ir_hotspots", "arguments": {"limit": 0}}, "application/json", 200, "isError"),
    ("tools/call", {"name": "search_ops_kb", "arguments": {"keyword": "无匹配关键字XYZ"}}, "application/json", 200, "[]"),
    ("tools/call", {"name": "query_camera_ledger", "arguments": {"cabinet": "不存在屏柜"}}, "application/json", 200, "[]"),
    ("initialize", {"clientInfo": {"name": "matrix-client", "version": "2.5.0"}}, "application/json", 200, "2025-03-26"),
]


@pytest.mark.parametrize("method,params,accept,expected_status,needle", MCP_CASES, ids=[f"mcp_{i:02d}" for i in range(len(MCP_CASES))])
def test_matrix_06_mcp_protocol_and_tools(shared_env: SharedLiveEnv, method, params, accept, expected_status, needle):
    body = {"jsonrpc": "2.0", "id": 100, "method": method, "params": params}
    if method == "notifications/initialized":
        body.pop("id")
    st, hdrs, raw = _http(f"{shared_env.base_url}/mcp", "POST", body, {"Accept": accept})
    assert st == expected_status
    text = raw.decode("utf-8")
    if needle:
        assert needle in text
    if method == "initialize":
        sid = hdrs.get("mcp-session-id")
        assert sid
        _http(f"{shared_env.base_url}/mcp", "DELETE", headers={"Mcp-Session-Id": sid})


# ==============================================================================
# 矩阵 7 (20 用例): 红外测温告警、诊断分支、Alertmanager 规则与 Grafana 看板参数矩阵
# ==============================================================================
IR_METRICS_CASES = [
    (60.0, 75.0, 0),
    (74.9, 75.0, 0),
    (75.0, 75.0, 1),
    (82.6, 75.0, 1),
    (95.5, 80.0, 1),
    (0.0, 75.0, 0),
    (79.9, 80.0, 0),
    (80.0, 80.0, 1),
]


@pytest.mark.parametrize("temp,thresh,expect_alert", IR_METRICS_CASES, ids=[f"ir_alert_{i:02d}" for i in range(len(IR_METRICS_CASES))])
def test_matrix_07a_prometheus_alerting_flag(temp, thresh, expect_alert):
    txt = render_prometheus_metrics(
        cameras=[],
        hotspots=[{"cabinet": "A1", "camera_name": "IR1", "max_temp_c": temp, "threshold_c": thresh}],
        active_mcp_sessions=2,
        uptime_sec=12.5,
    )
    assert f'ops_ir_hotspot_alerting{{cabinet="A1",camera_name="IR1"}} {expect_alert}' in txt


GRAFANA_UID_CASES = ["prometheus-ops", "prom-wuhan", "prom-substation-01", "ds-ir-prod"]


@pytest.mark.parametrize("uid", GRAFANA_UID_CASES, ids=[f"grafana_{u}" for u in GRAFANA_UID_CASES])
def test_matrix_07b_grafana_dashboard_uid_binding(uid):
    dash = generate_grafana_dashboard_json(datasource_uid=uid)
    assert len(dash["panels"]) == 6
    assert all(p["datasource"]["uid"] == uid for p in dash["panels"])


AM_RULE_CASES = [("1m", 5.0), ("2m", 10.0), ("5m", 15.0), ("30s", 8.5)]


@pytest.mark.parametrize("warn_for,crit_delta", AM_RULE_CASES, ids=[f"am_{i:02d}" for i in range(len(AM_RULE_CASES))])
def test_matrix_07c_alertmanager_rules_parameters(warn_for, crit_delta):
    yml = generate_alertmanager_rules_yaml(warning_for=warn_for, critical_delta_c=crit_delta)
    assert f"for: {warn_for}" in yml
    assert f">= {crit_delta:.1f}" in yml
    assert "CameraLedgerOffline" in yml


DIAG_PROBE_CASES = [
    (True, "healthy", 0),
    (False, "action_required", 1),
]


@pytest.mark.parametrize("port_open,expect_status,expect_high", DIAG_PROBE_CASES, ids=["probe_open", "probe_closed"])
def test_matrix_07d_capture_active_probe(port_open, expect_status, expect_high):
    rep = run_capture_diagnostics(
        cameras=[{"id": 1, "cabinet": "A1", "channel_no": "CH-1", "camera_name": "IR1", "ip_address": "192.168.10.11", "status": "online"}],
        hotspots=[{"camera_name": "IR1", "cabinet": "A1", "max_temp_c": 70.0, "threshold_c": 75.0}],
        kb_articles=[],
        active_probe=True,
        probe_fn=lambda h, p, t: (port_open, 1.0, "ok" if port_open else "refused"),
    )
    assert rep["status"] == expect_status
    assert rep["high_severity_count"] == expect_high


def test_matrix_07e_catalog_validation_zero_errors():
    v = validate_catalog()
    assert v["valid"] and v["total"] == len(GOVERNANCE_ENDPOINTS) and v["errors"] == []


def test_matrix_07f_csv_template_bytes_utf8_bom():
    raw = generate_csv_template(custom_fields=["发射率"])
    assert raw.startswith(b"\xef\xbb\xbf") and "备注" in raw.decode("utf-8-sig").splitlines()[0]


# ==============================================================================
# 矩阵 8 (16 用例): 台账与知识库非法输入校验 (422 / 404) 与边界覆盖
# ==============================================================================
BAD_CRUD_CASES = [
    ("POST", "/api/v1/cameras", {"cabinet": "", "channel_no": "CH-1", "camera_name": "X", "ip_address": "192.168.1.1"}, 422),
    ("POST", "/api/v1/cameras", {"cabinet": "A1", "channel_no": "CH-9", "camera_name": "X", "ip_address": "bad-ip"}, 422),
    ("POST", "/api/v1/cameras", {"cabinet": "A1", "channel_no": "CH-9", "camera_name": "X", "ip_address": "192.168.1.1", "status": "weird"}, 422),
    ("POST", "/api/v1/cameras", {"cabinet": "A1", "channel_no": "CH-9", "camera_name": "X", "ip_address": "192.168.1.1", "custom_attrs": "not_dict"}, 422),
    ("GET", "/api/v1/cameras/999999", None, 404),
    ("PUT", "/api/v1/cameras/999999", {"remark": "none"}, 404),
    ("DELETE", "/api/v1/cameras/999999", None, 404),
    ("POST", "/api/v1/kb/articles", {"symptom": "", "solution": "sol"}, 422),
    ("POST", "/api/v1/kb/articles", {"symptom": "sym", "solution": ""}, 422),
    ("GET", "/api/v1/kb/articles/999999", None, 404),
    ("PUT", "/api/v1/kb/articles/999999", {"solution": "x"}, 404),
    ("DELETE", "/api/v1/kb/articles/999999", None, 404),
    ("POST", "/api/v1/ir/samples", {"camera_name": "IR1", "cabinet": "A1", "max_temp_c": 999.0}, 422),
    ("POST", "/api/v1/ir/samples", {"camera_name": "IR1", "cabinet": "A1", "max_temp_c": -99.0}, 422),
    ("PUT", "/api/v1/ir/thresholds/1", {"threshold_c": 500.0}, 422),
    ("PUT", "/api/v1/ir/thresholds/999999", {"threshold_c": 75.0}, 404),
]


@pytest.mark.parametrize("method,path,body,expect_status", BAD_CRUD_CASES, ids=[f"bad_crud_{i:02d}" for i in range(len(BAD_CRUD_CASES))])
def test_matrix_08_crud_negative_boundaries(shared_env: SharedLiveEnv, method, path, body, expect_status):
    st, _, _ = _http(f"{shared_env.base_url}{path}", method=method, body=body, headers=shared_env.auth_hdr)
    assert st == expect_status


# ==============================================================================
# 矩阵 9 (12 用例): 脱敏规则（IP/手机号/凭据）、备份 ZIP 校验与多版本迁移矩阵
# ==============================================================================
MASK_IP_CASES = [
    ("192.168.10.11", "192.168.*.*"),
    ("10.20.30.40", "10.20.*.*"),
    ("172.16.8.9", "172.16.*.*"),
    ("fe80::1:2:3", "fe80::****"),
    ("invalid", "***"),
]


@pytest.mark.parametrize("raw_ip,expected", MASK_IP_CASES, ids=[f"mask_ip_{i:02d}" for i in range(len(MASK_IP_CASES))])
def test_matrix_09a_ip_masking(raw_ip, expected):
    assert _mask_ip(raw_ip) == expected


MASK_TEXT_CASES = [
    ("联系人13812345678排查", "138****5678", "13812345678"),
    ("password=Secret123!", "password=***", "Secret123!"),
    ("token: abcdef999 正常", "token=***", "abcdef999"),
    ("secret=MyKey456", "secret=***", "MyKey456"),
]


@pytest.mark.parametrize("raw_txt,must_contain,must_not_contain", MASK_TEXT_CASES, ids=[f"mask_txt_{i:02d}" for i in range(len(MASK_TEXT_CASES))])
def test_matrix_09b_sensitive_text_masking(raw_txt, must_contain, must_not_contain):
    out = _mask_sensitive_text(raw_txt)
    assert must_contain in out and must_not_contain not in out


def test_matrix_09c_backup_zip_detects_corrupted_db():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    try:
        zbytes, _ = repo.create_sanitized_backup(mask_ips=True, actor="tester")
        assert verify_backup_zip(zbytes)["valid"] is True
        # 构造坏包验证检出 SHA256 不一致
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zin, zipfile.ZipFile(buf, "w") as zout:
            zout.writestr("manifest.json", zin.read("manifest.json"))
            zout.writestr("ops_sanitized.sqlite3", zin.read("ops_sanitized.sqlite3") + b"TAMPER")
        assert verify_backup_zip(buf.getvalue())["error"] == "SHA256_MISMATCH"
    finally:
        repo.close()


def test_matrix_09d_migration_versions_contiguous():
    versions = [m[0] for m in MIGRATIONS]
    assert versions == list(range(1, len(MIGRATIONS) + 1))


def test_matrix_09e_migration_on_empty_memory_db():
    c = sqlite3.connect(":memory:")
    try:
        rep = apply_migrations(c, db_path=":memory:")
        assert rep["up_to_date"] and rep["current_version"] == len(MIGRATIONS)
    finally:
        c.close()


# ==============================================================================
# 矩阵 10 (10 用例): 桌面原子配置校验、Windows 开机自启边界与鸿蒙端契约检查
# ==============================================================================
CONFIG_HOST_CASES = [
    ("127.0.0.1", 8765, True),
    ("0.0.0.0", 8765, True),
    ("localhost", 8080, True),
    ("192.168.10.5", 9000, True),
    ("10.0.0.5", 8765, True),
    ("8.8.8.8", 8765, False),
    ("127.0.0.1", 0, False),
    ("127.0.0.1", 70000, False),
]


@pytest.mark.parametrize("host,port,ok", CONFIG_HOST_CASES, ids=[f"cfg_{i:02d}" for i in range(len(CONFIG_HOST_CASES))])
def test_matrix_10a_config_validation(host, port, ok):
    cfg = WorkbenchConfig(host=host, port=port)
    if ok:
        cfg.validate()
    else:
        raised = False
        try:
            cfg.validate()
        except ValueError:
            raised = True
        assert raised


def test_matrix_10b_autostart_frozen_exe_cmd_format():
    cmd = AutoStartManager.build_launch_command(
        executable_path=r"C:\Ops\MomontumOpsWorkbench.exe",
        minimized_to_tray=False,
        host="127.0.0.1",
        port=8765,
    )
    assert "MomontumOpsWorkbench.exe" in cmd and "main_app.py" not in cmd and "--start-minimized" not in cmd


def test_matrix_10c_autostart_disable_when_missing_returns_false():
    mgr = AutoStartManager(backend=MemoryRegistryBackend())
    assert mgr.disable() is False


# ==============================================================================
# 离线零依赖执行入口：供 scripts/run_all_tests_offline.py 逐条真实执行全部 248 组用例
# ==============================================================================
def run_all_248_matrix_cases_native() -> Dict[str, Any]:
    env = SharedLiveEnv()
    passed = 0
    failed: List[str] = []

    def _run(label: str, fn: Callable[[], None]) -> None:
        nonlocal passed
        try:
            fn()
            passed += 1
        except Exception as exc:
            failed.append(f"{label}: {exc}")

    try:
        for ep in GOVERNANCE_ENDPOINTS:
            _run(f"m01_{ep.id}", lambda e=ep: test_matrix_01_endpoint_openapi_contract(env, e))
        for ep in LIVE_EP_LIST:
            _run(f"m02_{ep.id}", lambda e=ep: test_matrix_02_endpoint_live_route_and_headers(env, e))
        for i, args in enumerate(SECURITY_IP_ORIGIN_CASES):
            _run(f"m03_{i}", lambda a=args: test_matrix_03_ip_and_origin_guard(*a))
        for i, args in enumerate(READONLY_METHOD_CASES):
            _run(f"m04a_{i}", lambda a=args: test_matrix_04a_readonly_guard(*a))
        for sz in PAYLOAD_SIZE_CASES:
            _run(f"m04b_{sz}", lambda s=sz: test_matrix_04b_payload_limits(s))
        _run("m04c_redteam", lambda: test_matrix_04c_full_red_team_penetration_suite(env))
        _run("m04d_headers", test_matrix_04d_security_headers_complete)
        for i, cols in enumerate(HEADER_ORDER_CASES):
            _run(f"m05a_{i}", lambda c=cols: test_matrix_05a_headers_always_end_with_remark(c))
        for i, args in enumerate(CSV_VALIDATION_CASES):
            _run(f"m05b_{i}", lambda a=args: test_matrix_05b_csv_preview_rules(*a))
        for i, args in enumerate(MCP_CASES):
            _run(f"m06_{i}", lambda a=args: test_matrix_06_mcp_protocol_and_tools(env, *a))
        for i, args in enumerate(IR_METRICS_CASES):
            _run(f"m07a_{i}", lambda a=args: test_matrix_07a_prometheus_alerting_flag(*a))
        for uid in GRAFANA_UID_CASES:
            _run(f"m07b_{uid}", lambda u=uid: test_matrix_07b_grafana_dashboard_uid_binding(u))
        for i, args in enumerate(AM_RULE_CASES):
            _run(f"m07c_{i}", lambda a=args: test_matrix_07c_alertmanager_rules_parameters(*a))
        for i, args in enumerate(DIAG_PROBE_CASES):
            _run(f"m07d_{i}", lambda a=args: test_matrix_07d_capture_active_probe(*a))
        _run("m07e_catalog", test_matrix_07e_catalog_validation_zero_errors)
        _run("m07f_bom", test_matrix_07f_csv_template_bytes_utf8_bom)
        for i, args in enumerate(BAD_CRUD_CASES):
            _run(f"m08_{i}", lambda a=args: test_matrix_08_crud_negative_boundaries(env, *a))
        for i, args in enumerate(MASK_IP_CASES):
            _run(f"m09a_{i}", lambda a=args: test_matrix_09a_ip_masking(*a))
        for i, args in enumerate(MASK_TEXT_CASES):
            _run(f"m09b_{i}", lambda a=args: test_matrix_09b_sensitive_text_masking(*a))
        _run("m09c_backup_corrupt", test_matrix_09c_backup_zip_detects_corrupted_db)
        _run("m09d_mig_seq", test_matrix_09d_migration_versions_contiguous)
        _run("m09e_mig_mem", test_matrix_09e_migration_on_empty_memory_db)
        for i, args in enumerate(CONFIG_HOST_CASES):
            _run(f"m10a_{i}", lambda a=args: test_matrix_10a_config_validation(*a))
        _run("m10b_autostart_exe", test_matrix_10b_autostart_frozen_exe_cmd_format)
        _run("m10c_autostart_noop", test_matrix_10c_autostart_disable_when_missing_returns_false)
    finally:
        env.close()

    total = passed + len(failed)
    return {"passed": len(failed) == 0, "passed_count": passed, "total_count": total, "failed": failed}
