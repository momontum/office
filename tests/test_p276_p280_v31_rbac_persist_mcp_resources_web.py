"""P276–P280: v3.1.0 RBAC SQLite 持久化重启保留与防爆破锁定、MCP Resources/Prompts、Web v3.1 与 50 项门禁"""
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


def test_p276_rbac_sqlite_persistence_across_restart_and_bruteforce_lockout():
    with tempfile.TemporaryDirectory(prefix="rbac_persist_") as tmp:
        db_file = os.path.join(tmp, "rbac_ops.sqlite3")

        # 第一次启动：创建持久化新用户 + 修改内置 operator 密码
        repo1 = OpsRepository(db_file)
        srv1 = create_test_server(("127.0.0.1", 0), repo=repo1, policy=SecurityPolicy())
        h1, p1 = srv1.server_address
        base1 = f"http://{h1}:{p1}"
        threading.Thread(target=srv1.serve_forever, daemon=True).start()
        try:
            ctrl1 = OpsWorkbenchController(base1)
            assert ctrl1.admin_login("admin", fixture_secret("admin")) is True
            assert ctrl1.upsert_rbac_user("persist_op", fixture_secret("persist_pass"), "operator")["http_status"] == 201
            assert ctrl1.upsert_rbac_user("operator", fixture_secret("new_operator"), "operator")["http_status"] == 201
        finally:
            srv1.shutdown(); srv1.server_close(); repo1.close()

        # 第二次重启加载同一 SQLite 文件：验证用户与新密码完整保留且防爆破锁定生效
        repo2 = OpsRepository(db_file)
        srv2 = create_test_server(("127.0.0.1", 0), repo=repo2, policy=SecurityPolicy())
        h2, p2 = srv2.server_address
        base2 = f"http://{h2}:{p2}"
        threading.Thread(target=srv2.serve_forever, daemon=True).start()
        try:
            ctrl_new = OpsWorkbenchController(base2)
            assert ctrl_new.admin_login("persist_op", fixture_secret("persist_pass")) is True
            assert ctrl_new.logged_in_role == "operator"

            # 旧默认 operator 密码应失效，新密码应生效
            assert _http(f"{base2}/api/v1/auth/login", "POST", {"username": "operator", "password": fixture_secret("operator")})[0] == 401
            assert _http(f"{base2}/api/v1/auth/login", "POST", {"username": "operator", "password": fixture_secret("new_operator")})[0] == 200

            # 对 persist_op 连续输错 5 次触发 429 + Retry-After
            for i in range(4):
                assert _http(f"{base2}/api/v1/auth/login", "POST", {"username": "persist_op", "password": f"WrongPass{i}!"})[0] == 401
            st5, hdrs5, raw5 = _http(f"{base2}/api/v1/auth/login", "POST", {"username": "persist_op", "password": "WrongPass5!"})
            assert st5 == 429 and "retry-after" in hdrs5 and json.loads(raw5)["code"] == "ACCOUNT_LOCKED"

            # 管理员解锁后恢复正常登录
            ctrl_admin = OpsWorkbenchController(base2)
            assert ctrl_admin.admin_login("admin", fixture_secret("admin")) is True
            unlk = ctrl_admin.unlock_rbac_user("persist_op")
            assert unlk["http_status"] == 200 and unlk["was_locked"] is True
            assert _http(f"{base2}/api/v1/auth/login", "POST", {"username": "persist_op", "password": fixture_secret("persist_pass")})[0] == 200
        finally:
            srv2.shutdown(); srv2.server_close(); repo2.close()


def test_p277_mcp_resources_and_prompts_full_protocol():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        caps = ctrl.get_mcp_capabilities()
        assert len(caps["tools"]) >= 12
        assert len(caps["resources"]) == 5
        assert len(caps["prompts"]) == 3

        # initialize 检查 capabilities 同时声明 tools / resources / prompts
        st_i, hdrs_i, raw_i = _http(f"{base}/mcp", "POST", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert st_i == 200
        cap_obj = json.loads(raw_i)["result"]["capabilities"]
        assert {"tools", "resources", "prompts"} <= set(cap_obj.keys())
        sid = hdrs_i["mcp-session-id"]

        # 逐一读取全部 5 个只读资源 URI
        for res in caps["resources"]:
            st_r, _, raw_r = _http(
                f"{base}/mcp",
                "POST",
                {"jsonrpc": "2.0", "id": 10, "method": "resources/read", "params": {"uri": res["uri"]}},
                {"Mcp-Session-Id": sid},
            )
            assert st_r == 200
            contents = json.loads(raw_r)["result"]["contents"]
            assert len(contents) == 1 and contents[0]["mimeType"] == res["mimeType"] and len(contents[0]["text"]) > 10

        # 不存在的资源返回 JSON-RPC -32002
        st_nf, _, raw_nf = _http(
            f"{base}/mcp",
            "POST",
            {"jsonrpc": "2.0", "id": 11, "method": "resources/read", "params": {"uri": "ops://unknown/resource"}},
            {"Mcp-Session-Id": sid},
        )
        assert st_nf == 200 and json.loads(raw_nf)["error"]["code"] == -32002

        # 逐一渲染全部 3 个运维 Prompt 模板
        for pm in caps["prompts"]:
            st_p, _, raw_p = _http(
                f"{base}/mcp",
                "POST",
                {"jsonrpc": "2.0", "id": 20, "method": "prompts/get", "params": {"name": pm["name"], "arguments": {"cabinet": "A1"}}},
                {"Mcp-Session-Id": sid},
            )
            assert st_p == 200
            msgs = json.loads(raw_p)["result"]["messages"]
            assert len(msgs) == 1 and msgs[0]["role"] == "user" and len(msgs[0]["content"]["text"]) > 30
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p280_50_check_v31_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 50
