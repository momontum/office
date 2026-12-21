"""P240: 旧版 v4.2 SQLite 无损升迁、MCP 异常帧/TTL 回收、NetOps 离线缓存、GA 发行校验与 24 项门禁回归"""
from __future__ import annotations

from tests.accounts import create_test_server

import json
import os
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.request

import pytest

from mcp_http_server import OpsRepository
from schema_migrator import MIGRATIONS, apply_migrations
from scripts.generate_release_manifest import generate_release_manifest, verify_release_manifest
from security_headers import SecurityPolicy


def _req(url, method="GET", body=None, headers=None):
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


def test_p236_legacy_v42_database_in_place_lossless_upgrade_and_idempotency():
    with tempfile.TemporaryDirectory(prefix="v42_test_") as tmp:
        db_file = os.path.join(tmp, "v42_office.sqlite3")
        conn = sqlite3.connect(db_file)
        conn.execute(
            "CREATE TABLE camera_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, cabinet TEXT, channel_no TEXT, camera_name TEXT, ip_address TEXT, status TEXT, remark TEXT)"
        )
        conn.executemany(
            "INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status, remark) VALUES (?,?,?,?,?,?)",
            [
                ("旧屏柜A", "CH-01", "主变旧枪机1", "192.168.1.11", "online", "v4.2历史备注"),
                ("旧屏柜B", "CH-02", "配电旧球机2", "192.168.1.12", "offline", "待维护"),
            ],
        )
        conn.execute("CREATE TABLE kb_articles (id INTEGER PRIMARY KEY AUTOINCREMENT, symptom TEXT, solution TEXT, category TEXT)")
        conn.execute("INSERT INTO kb_articles(symptom, solution, category) VALUES ('老抓图异常','重启SDK','ir')")
        conn.commit()
        conn.close()

        # 第一次启动：执行全部 5 步迁移并自动生成 .bak 备份
        repo1 = OpsRepository(db_file)
        try:
            rep1 = repo1.migration_report
            assert rep1["up_to_date"] is True
            assert rep1["current_version"] == MIGRATIONS[-1][0]
            assert rep1["backup_file"] and os.path.exists(rep1["backup_file"])
            cams = repo1.query_cameras()
            assert len(cams) == 2 and cams[0]["remark"] == "v4.2历史备注"
            assert cams[0]["custom_attrs"] == {}
            assert len(repo1.search_kb("老抓图")) == 1
        finally:
            repo1.close()

        # 第二次启动：幂等零变更，不重复产生新备份
        repo2 = OpsRepository(db_file)
        try:
            rep2 = repo2.migration_report
            assert rep2["newly_applied"] == []
            assert rep2["backup_file"] is None
            assert len(repo2.query_cameras()) == 2
        finally:
            repo2.close()


@pytest.mark.parametrize(
    "raw_payload,expected_http,expected_rpc_err",
    [
        (b"{not-valid-json", 400, -32700),
        (json.dumps({"jsonrpc": "1.0", "id": 1, "method": "ping"}).encode("utf-8"), 400, -32600),
        (json.dumps({"jsonrpc": "2.0", "id": 2, "method": "unknown/method"}).encode("utf-8"), 200, -32601),
        (json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "no_such_tool"}}).encode("utf-8"), 200, -32601),
    ],
)
def test_p237_mcp_malformed_and_unknown_rpc_frames(raw_payload, expected_http, expected_rpc_err):
    repo = OpsRepository(":memory:")
    srv = create_test_server(("127.0.0.1", 0), repo=repo)
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        code, _, raw = _req(f"http://{h}:{p}/mcp", method="POST", body=raw_payload, headers={"Content-Type": "application/json"})
        assert code == expected_http
        assert json.loads(raw)["error"]["code"] == expected_rpc_err
    finally:
        srv.shutdown()
        srv.server_close()
        repo.close()


def test_p237_mcp_session_ttl_expiry_and_gc():
    repo = OpsRepository(":memory:")
    srv = create_test_server(("127.0.0.1", 0), repo=repo, mcp_session_ttl_sec=0.06)
    h, p = srv.server_address
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        code, hdrs, _ = _req(f"http://{h}:{p}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert code == 200
        sid = hdrs["mcp-session-id"]
        assert srv.mcp.active_session_count() == 1

        time.sleep(0.09)
        code_after, _, raw_after = _req(
            f"http://{h}:{p}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "ping"},
            headers={"Mcp-Session-Id": sid},
        )
        assert code_after == 404
        assert json.loads(raw_after)["error"]["code"] == -32001
        assert srv.mcp.active_session_count() == 0
    finally:
        srv.shutdown()
        srv.server_close()
        repo.close()


def test_p238_harmonyos_netops_offline_cache_contract():
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    store_src = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "storage", "OpsHostStore.ets"), encoding="utf-8").read()
    page_src = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "NetOpsDeskDiagnosticsPage.ets"), encoding="utf-8").read()
    assert "OfflineDiagnosticsSnapshot" in store_src and "saveDiagnosticsSnapshot" in store_src
    assert "offlineDiagBanner" in page_src and "switchNextHost" in page_src and "loadDiagnosticsSnapshot" in page_src


def test_p239_release_manifest_detects_tampering():
    with tempfile.TemporaryDirectory(prefix="manifest_test_") as tmp:
        f1 = os.path.join(tmp, "sample.py")
        with open(f1, "w", encoding="utf-8") as f:
            f.write("print('ok')\n")
        manifest = generate_release_manifest(tmp, version="2.5.0", write_files=True)
        assert os.path.exists(os.path.join(tmp, "SHA256SUMS.txt"))
        assert verify_release_manifest(tmp, manifest)["valid"] is True

        # 篡改文件后必须检出不匹配
        with open(f1, "w", encoding="utf-8") as f:
            f.write("print('tampered')\n")
        ver = verify_release_manifest(tmp, manifest)
        assert ver["valid"] is False and "sample.py" in ver["mismatched"]


def test_p240_24_check_ga_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 24
