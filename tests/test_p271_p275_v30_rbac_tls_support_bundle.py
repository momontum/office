"""P271–P275: v3.0.0 RBAC 三级角色隔离、局域网 HTTPS/TLS 实测握手、全站体检支持包与 46 项门禁回归"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import ssl
import tempfile
import threading
import urllib.error
import urllib.request

try:
    import pytest
except ImportError:
    from contextlib import contextmanager

    class _DummyPytest:
        @staticmethod
        @contextmanager
        def raises(exc_type):
            try:
                yield
            except exc_type:
                return
            raise AssertionError(f"Expected {exc_type.__name__}")

    pytest = _DummyPytest()  # type: ignore[assignment]

from desktop.ops_dashboard_widgets import OpsWorkbenchController
from mcp_http_server import OpsRepository
from security_headers import SecurityPolicy
from support_bundle import verify_support_bundle_zip
from tls_manager import generate_lan_self_signed_cert


def _http(url, method="GET", body=None, headers=None, context=None):
    data = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
    hdrs = {"Content-Type": "application/json"} if isinstance(body, dict) else {}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5, context=context) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def test_p271_rbac_three_tier_roles_and_user_management():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl_admin = OpsWorkbenchController(base)
        ctrl_op = OpsWorkbenchController(base)
        ctrl_view = OpsWorkbenchController(base)

        assert ctrl_admin.admin_login("admin", fixture_secret("admin")) is True and ctrl_admin.logged_in_role == "admin"
        assert ctrl_op.admin_login("operator", fixture_secret("operator")) is True and ctrl_op.logged_in_role == "operator"
        assert ctrl_view.admin_login("viewer", fixture_secret("viewer")) is True and ctrl_view.logged_in_role == "viewer"

        # viewer 仅能查 /auth/me，不能触发巡检/抓图/写台账
        assert ctrl_view.get_auth_me()["role"] == "viewer"
        assert ctrl_view.trigger_patrol_run()["http_status"] == 403
        assert ctrl_view.create_camera({"cabinet": "X", "channel_no": "CH-1", "camera_name": "X", "ip_address": "192.168.1.2"})["http_status"] == 403

        # operator 可触发巡检、抓图、Runbook、创建/撤销静默，但无权管理用户/备份/改台账
        assert ctrl_op.trigger_patrol_run()["http_status"] == 201
        assert ctrl_op.execute_runbook(camera_id=1)["http_status"] == 201
        sil = ctrl_op.create_alert_silence(alertname="OpSil", duration_minutes=15, reason="值班检修")
        assert sil["http_status"] == 201
        assert ctrl_op.delete_alert_silence(sil["silence"]["id"])["http_status"] == 200
        assert ctrl_op.upsert_rbac_user("new_op", "StrongPass#1", "operator")["http_status"] == 403

        # admin 可创建新 operator 账号并用新账号登录
        assert ctrl_admin.upsert_rbac_user("wuhan_op1", fixture_secret("wuhan_ops"), "operator")["http_status"] == 201
        ctrl_new = OpsWorkbenchController(base)
        assert ctrl_new.admin_login("wuhan_op1", fixture_secret("wuhan_ops")) is True
        assert ctrl_new.get_auth_me()["role"] == "operator"
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p272_lan_tls_self_signed_cert_anti_public_ip_and_live_https():
    with tempfile.TemporaryDirectory(prefix="tls_v30_") as tmp:
        cert_p = os.path.join(tmp, "server.crt")
        key_p = os.path.join(tmp, "server.key")

        # 禁止为公网 IP 签发局域网自签名证书
        with pytest.raises(ValueError):
            generate_lan_self_signed_cert(cert_p, key_p, lan_ips=("8.8.8.8",))

        meta = generate_lan_self_signed_cert(cert_p, key_p, lan_ips=("127.0.0.1", "192.168.10.100"))
        assert meta["fingerprint_sha256"]

        repo = OpsRepository(":memory:")
        repo.seed_demo_data()
        srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy(), tls_cert_path=cert_p, tls_key_path=key_p)
        h, p = srv.server_address
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            ctx = ssl.create_default_context(cafile=cert_p)
            st1, _, raw1 = _http(f"https://127.0.0.1:{p}/api/v1/readyz", context=ctx)
            st2, _, raw2 = _http(f"https://127.0.0.1:{p}/api/v1/security/tls-status", context=ctx)
            st3, hdrs3, _ = _http(
                f"https://127.0.0.1:{p}/mcp",
                method="POST",
                body={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                context=ctx,
            )
            assert st1 == 200 and json.loads(raw1)["ok"] is True
            assert st2 == 200 and json.loads(raw2)["enabled"] is True
            assert st3 == 200 and "mcp-session-id" in hdrs3
        finally:
            srv.shutdown(); srv.server_close(); repo.close()


def test_p273_site_health_check_and_support_bundle_verification():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True

        hc = ctrl.get_site_health_check()
        assert 0 <= hc["score"] <= 100 and len(hc["checks"]) == 8

        with tempfile.TemporaryDirectory(prefix="sb_") as tmp:
            out_zip = os.path.join(tmp, "support.zip")
            res = ctrl.export_support_bundle(out_zip)
            assert res["ok"] is True and os.path.exists(out_zip)
            ver = verify_support_bundle_zip(open(out_zip, "rb").read())
            assert ver["valid"] is True and ver["file_count"] == 13 and ver["backup_verified"] is True
            assert all("*.*" in ip for ip in ver["sample_ips"])
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p275_46_check_v30_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 46
