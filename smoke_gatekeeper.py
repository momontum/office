"""P204–P410: Windows 运维工作台 / CI 打包前自动化冒烟测试门禁（154 项 v5.7.0 200端点整百里程碑全量校验）"""
from __future__ import annotations

from app_version import APP_VERSION

import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

import os
import ssl
from backup_service import verify_backup_zip
from support_bundle import verify_support_bundle_zip
from tls_manager import generate_lan_self_signed_cert
import tempfile
from concurrency_stress import run_mixed_concurrency_benchmark
from desktop.app_config import ConfigStore, WorkbenchConfig
from desktop.win_autostart import AutoStartManager, MemoryRegistryBackend
import sqlite3
from scripts.generate_release_manifest import generate_release_manifest, verify_release_manifest
from scripts.verify_headless_launch import verify_subprocess_launch
from mcp_http_server import OpsRepository
from tests.accounts import create_test_server, fixture_secret
from security_audit_suite import run_security_penetration_audit
from security_headers import SecurityPolicy


REQUIRED_SEC_HEADERS = (
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Content-Security-Policy",
    "Referrer-Policy",
    "X-Request-Id",
)


@dataclass
class GateCheckResult:
    name: str
    passed: bool
    elapsed_ms: float
    detail: str


def _http_call(
    url: str,
    method: str = "GET",
    body: Optional[Any] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    if isinstance(body, dict):
        data = json.dumps(body).encode("utf-8")
        req_headers = {"Content-Type": "application/json"}
    elif isinstance(body, (bytes, bytearray)):
        data = bytes(body)
        req_headers = {}
    else:
        data = None
        req_headers = {}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


def run_smoke_gate(base_url: str) -> Dict[str, Any]:
    checks: List[GateCheckResult] = []
    session_id: Optional[str] = None
    admin_token: Optional[str] = None

    def record(name: str, fn) -> None:
        t0 = time.perf_counter()
        try:
            ok, msg = fn()
        except Exception as exc:
            ok, msg = False, f"EXCEPTION: {exc}"
        checks.append(GateCheckResult(name=name, passed=ok, elapsed_ms=round((time.perf_counter() - t0) * 1000, 2), detail=msg))

    def check_readyz():
        code, hdrs, raw = _http_call(f"{base_url}/api/v1/readyz")
        payload = json.loads(raw.decode("utf-8"))
        lower_hdrs = {k.lower(): v for k, v in hdrs.items()}
        missing = [h for h in REQUIRED_SEC_HEADERS if h.lower() not in lower_hdrs]
        return (code == 200 and payload.get("ok") is True and not missing), f"status={code}, missing={missing}"

    def check_origin_block():
        code, _, _ = _http_call(f"{base_url}/api/v1/readyz", headers={"Origin": "https://evil.example.com"})
        return code == 403, f"status={code}"

    def check_governance_45_endpoints():
        code, _, raw = _http_call(f"{base_url}/api/v1/governance/routes")
        body = json.loads(raw.decode("utf-8"))
        return (code == 200 and body.get("count") == 200), f"status={code}, count={body.get('count')}"

    def check_prometheus_metrics():
        code, hdrs, raw = _http_call(f"{base_url}/metrics")
        text = raw.decode("utf-8")
        ctype = {k.lower(): v for k, v in hdrs.items()}.get("content-type", "")
        ok = code == 200 and "text/plain" in ctype and "ops_ir_max_temperature_celsius" in text and "ops_camera_online" in text
        return ok, f"status={code}, bytes={len(raw)}"

    def check_template_remark_tail():
        code, _, raw = _http_call(f"{base_url}/api/v1/cameras/export/template?custom_fields=" + urllib.parse.quote("安装高度,发射率"))
        first_line = raw.decode("utf-8-sig").splitlines()[0]
        cols = first_line.split(",")
        ok = code == 200 and cols[-1] == "备注" and "安装高度" in cols and "发射率" in cols
        return ok, f"status={code}, cols={cols}"

    def check_admin_login_and_auth_import():
        nonlocal admin_token
        # 1) 未带 Token 应被只读模式拦截 (405)
        unauth_code, _, _ = _http_call(f"{base_url}/api/v1/cameras/import/commit", method="POST", body=b"")
        # 2) 管理员登录签发 Token
        login_code, _, raw = _http_call(
            f"{base_url}/api/v1/auth/login",
            method="POST",
            body={"username": "admin", "password": fixture_secret("admin")},
        )
        admin_token = json.loads(raw.decode("utf-8")).get("access_token") if login_code == 200 else None
        # 3) 带 Token 提交合法台账 CSV
        sample_csv = (
            "\ufeff汇集屏柜,通道号,摄像头名称,IP地址,在线状态,安装高度,备注\r\n"
            "C3-汇集屏柜,CH-08,门禁红外08,192.168.10.88,online,3.2m,冒烟门禁新增\r\n"
        ).encode("utf-8")
        imp_code, _, imp_raw = _http_call(
            f"{base_url}/api/v1/cameras/import/commit",
            method="POST",
            body=sample_csv,
            headers={"Authorization": f"Bearer {admin_token}", "Content-Type": "text/csv; charset=utf-8"},
        )
        imp_data = json.loads(imp_raw.decode("utf-8"))
        ok = unauth_code == 405 and login_code == 200 and imp_code == 200 and imp_data.get("inserted") == 1
        return ok, f"unauth={unauth_code}, login={login_code}, import={imp_code}, inserted={imp_data.get('inserted')}"

    def check_audit_log_recorded():
        code, _, raw = _http_call(f"{base_url}/api/v1/governance/audit-logs?limit=10")
        items = json.loads(raw.decode("utf-8")).get("items", [])
        actions = {i["action"] for i in items}
        ok = code == 200 and {"auth.login", "cameras.import.commit"} <= actions
        return ok, f"status={code}, actions={sorted(actions)}"

    def check_mcp_init():
        nonlocal session_id
        code, hdrs, raw = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "smoke-gate", "version": "2.2"}}},
            headers={"Accept": "application/json, text/event-stream"},
        )
        session_id = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id")
        body = json.loads(raw.decode("utf-8"))
        return (code == 200 and bool(session_id) and "protocolVersion" in body.get("result", {})), f"status={code}, sid={session_id}"

    def check_mcp_sse_tool():
        code, hdrs, raw = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_top_ir_hotspots", "arguments": {"limit": 2}}},
            headers={"Accept": "text/event-stream", "Mcp-Session-Id": session_id or ""},
        )
        text = raw.decode("utf-8")
        ctype = {k.lower(): v for k, v in hdrs.items()}.get("content-type", "")
        return (code == 200 and "text/event-stream" in ctype and "82.6" in text), f"status={code}, ctype={ctype}"

    def check_mcp_teardown():
        code, _, _ = _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": session_id or ""})
        return code == 200, f"status={code}"

    def check_ir_capture_diagnostics():
        code, _, raw = _http_call(f"{base_url}/api/v1/ir/capture-diagnostics")
        body = json.loads(raw.decode("utf-8"))
        codes = {f["code"] for f in body.get("findings", [])}
        ok = code == 200 and "CAMERA_OFFLINE" in codes and len(body.get("recommended_kb", [])) >= 1
        return ok, f"status={code}, diag_status={body.get('status')}, findings={len(body.get('findings', []))}"

    def check_sqlite_meta():
        code, _, raw = _http_call(f"{base_url}/api/v1/backup/sqlite-meta")
        body = json.loads(raw.decode("utf-8"))
        ok = code == 200 and body.get("quick_check") == "ok" and len(body.get("logical_sha256", "")) == 64
        return ok, f"status={code}, tables={body.get('table_counts')}"

    def check_sanitized_backup_export():
        code, hdrs, raw = _http_call(
            f"{base_url}/api/v1/backup/export?mask_ips=1",
            method="POST",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        ver = verify_backup_zip(raw) if code == 200 else {"valid": False}
        masked_ok = all("*.*" in ip for ip in ver.get("sample_ips", []))
        ok = code == 200 and ver.get("valid") is True and masked_ok and "x-backup-sha256" in {k.lower() for k in hdrs}
        return ok, f"status={code}, verified={ver.get('valid')}, masked_ips={ver.get('sample_ips')}"

    def check_camera_and_kb_crud():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        # Create -> Get -> Update -> Soft Delete camera
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/cameras",
            method="POST",
            body={"cabinet": "D9-汇集屏柜", "channel_no": "CH-99", "camera_name": "门禁临时相机", "ip_address": "192.168.99.9", "status": "online", "remark": "smoke"},
            headers=hdr,
        )
        cid = json.loads(r1).get("item", {}).get("id") if c1 == 201 else None
        c2, _, _ = _http_call(f"{base_url}/api/v1/cameras/{cid}", method="PUT", body={"status": "offline", "remark": "updated"}, headers=hdr)
        c3, _, _ = _http_call(f"{base_url}/api/v1/cameras/{cid}", method="DELETE", headers=hdr)
        c4, _, _ = _http_call(f"{base_url}/api/v1/cameras/{cid}")
        # Create -> Archive KB
        k1, _, kr1 = _http_call(
            f"{base_url}/api/v1/kb/articles",
            method="POST",
            body={"symptom": "光模块告警", "solution": "更换单模光模块", "category": "network"},
            headers=hdr,
        )
        kid = json.loads(kr1).get("item", {}).get("id") if k1 == 201 else None
        k2, _, _ = _http_call(f"{base_url}/api/v1/kb/articles/{kid}", method="DELETE", headers=hdr)
        ok = (c1 == 201 and c2 == 200 and c3 == 200 and c4 == 404 and k1 == 201 and k2 == 200)
        return ok, f"cam=({c1},{c2},{c3},{c4}), kb=({k1},{k2})"

    def check_ir_samples_and_thresholds():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/ir/samples",
            method="POST",
            body={"camera_name": "主变1号红外枪机", "cabinet": "A1-汇集屏柜", "max_temp_c": 86.5},
            headers=hdr,
        )
        c2, _, r2 = _http_call(f"{base_url}/api/v1/ir/thresholds")
        tid = json.loads(r2)["items"][0]["id"] if c2 == 200 else 1
        c3, _, _ = _http_call(f"{base_url}/api/v1/ir/thresholds/{tid}", method="PUT", body={"threshold_c": 80.0}, headers=hdr)
        c4, _, r4 = _http_call(f"{base_url}/api/v1/ir/cameras/1/history")
        pts = json.loads(r4).get("points", []) if c4 == 200 else []
        ok = (c1 == 201 and c2 == 200 and c3 == 200 and c4 == 200 and len(pts) >= 2)
        return ok, f"sample={c1}, list={c2}, put={c3}, history_pts={len(pts)}"

    def check_internal_governance_smoke_and_policy():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(f"{base_url}/api/v1/governance/policy")
        c2, _, r2 = _http_call(f"{base_url}/api/v1/governance/smoke-run", method="POST", headers=hdr)
        c3, _, r3 = _http_call(f"{base_url}/api/v1/governance/smoke-status")
        c4, _, _ = _http_call(f"{base_url}/api/v1/mcp/sessions")
        ok = (
            c1 == 200 and json.loads(r1).get("read_only_mode") is True
            and c2 == 200 and json.loads(r2).get("gate_passed") is True
            and c3 == 200 and json.loads(r3).get("status") == "passed"
            and c4 == 200
        )
        return ok, f"policy={c1}, run={c2}, status={c3}, sessions={c4}"

    def check_wal_mixed_concurrency():
        bench = run_mixed_concurrency_benchmark(base_url, admin_token=admin_token or "", workers=8, total_requests=48)
        ok = bench["passed"] and bench["error_count"] == 0 and bench["p95_ms"] < 500.0
        return ok, f"reqs={bench['total_requests']}, errs={bench['error_count']}, rps={bench['rps']}, p95={bench['p95_ms']}ms"

    def check_rc_packaging_and_docs():
        root = os.path.dirname(os.path.abspath(__file__))
        required = (
            "pyproject.toml",
            "README.md",
            os.path.join("docs", "WINDOWS_OPS_MANUAL.md"),
            os.path.join("packaging", "momontum_office.spec"),
            os.path.join(".github", "workflows", "build-windows-exe.yml"),
        )
        missing = [p for p in required if not os.path.exists(os.path.join(root, p))]
        return len(missing) == 0, f"missing={missing}"

    def check_autostart_and_config_atomic_store():
        mgr = AutoStartManager(backend=MemoryRegistryBackend())
        cmd = mgr.enable(executable_path=r"C:\Ops\MomontumOpsWorkbench.exe", host="0.0.0.0", port=8765)
        enabled_ok = mgr.is_enabled() and "--start-minimized" in cmd and "0.0.0.0" in cmd
        mgr.disable()
        disabled_ok = not mgr.is_enabled()
        with tempfile.TemporaryDirectory() as tmp:
            st = ConfigStore(os.path.join(tmp, "cfg.json"))
            st.save(WorkbenchConfig(host="0.0.0.0", port=9000, custom_ledger_fields=["安装高度", "备注", "安装高度"]))
            loaded = st.load()
            cfg_ok = loaded.port == 9000 and loaded.custom_ledger_fields == ["安装高度"]
        return (enabled_ok and disabled_ok and cfg_ok), f"enabled={enabled_ok}, disabled={disabled_ok}, cfg={cfg_ok}"

    def check_real_subprocess_headless_launch():
        root = os.path.dirname(os.path.abspath(__file__))
        res = verify_subprocess_launch(root, timeout_sec=10.0)
        ok = bool(res.get("passed")) and res.get("sqlite_check") == "ok" and bool(res.get("db_created"))
        return ok, f"ver={res.get('version')}, db_created={res.get('db_created')}, err={res.get('error')}"

    def check_legacy_v42_sqlite_migration():
        with tempfile.TemporaryDirectory(prefix="v42_mig_") as tmp:
            legacy_db = os.path.join(tmp, "legacy_v42.sqlite3")
            c = sqlite3.connect(legacy_db)
            c.execute("CREATE TABLE camera_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, cabinet TEXT, channel_no TEXT, camera_name TEXT, ip_address TEXT, status TEXT, remark TEXT)")
            c.execute("INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status, remark) VALUES ('OLD-柜1','CH-01','旧版红外01','192.168.5.10','online','历史数据')")
            c.execute("CREATE TABLE kb_articles (id INTEGER PRIMARY KEY AUTOINCREMENT, symptom TEXT, solution TEXT, category TEXT)")
            c.execute("INSERT INTO kb_articles(symptom, solution, category) VALUES ('旧故障','旧方案','legacy')")
            c.commit()
            c.close()

            migrated_repo = OpsRepository(legacy_db)
            try:
                cams = migrated_repo.query_cameras()
                kbs = migrated_repo.search_kb("旧故障")
                rep = migrated_repo.migration_report
                ok = (
                    rep["up_to_date"]
                    and rep["current_version"] == 24
                    and bool(rep["backup_file"]) and os.path.exists(rep["backup_file"])
                    and len(cams) == 1 and cams[0]["camera_name"] == "旧版红外01"
                    and len(kbs) == 1
                )
                return ok, f"ver={rep['current_version']}, backup={bool(rep['backup_file'])}, preserved_cams={len(cams)}"
            finally:
                migrated_repo.close()

    def check_mcp_error_frames_and_ttl_gc():
        # 1) 非法 JSON -> 400 -32700
        c_bad, _, r_bad = _http_call(f"{base_url}/mcp", method="POST", body=b"{broken-json", headers={"Content-Type": "application/json"})
        # 2) 未知工具 -> 200 JSON-RPC -32601
        c_unk, _, r_unk = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 77, "method": "tools/call", "params": {"name": "non_existent_tool"}},
        )
        # 3) 短 TTL 独立实例验证会话自动过期回收 -> 404
        r_ttl = OpsRepository(":memory:")
        s_ttl = create_test_server(("127.0.0.1", 0), repo=r_ttl, policy=SecurityPolicy(), mcp_session_ttl_sec=0.05)
        h, p = s_ttl.server_address
        threading.Thread(target=s_ttl.serve_forever, daemon=True).start()
        try:
            _, hdrs, _ = _http_call(f"http://{h}:{p}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            sid_short = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
            time.sleep(0.08)
            c_exp, _, _ = _http_call(f"http://{h}:{p}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 2, "method": "ping"}, headers={"Mcp-Session-Id": sid_short})
            active_after = s_ttl.mcp.active_session_count()
        finally:
            s_ttl.shutdown()
            s_ttl.server_close()
            r_ttl.close()

        ok = (
            c_bad == 400 and json.loads(r_bad).get("error", {}).get("code") == -32700
            and c_unk == 200 and json.loads(r_unk).get("error", {}).get("code") == -32601
            and c_exp == 404 and active_after == 0
        )
        return ok, f"bad_json={c_bad}, unk_tool={c_unk}, ttl_exp={c_exp}, leaked={active_after}"

    def check_harmonyos_netops_offline_contract():
        root = os.path.dirname(os.path.abspath(__file__))
        store_p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "storage", "OpsHostStore.ets")
        page_p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "NetOpsDeskDiagnosticsPage.ets")
        with open(store_p, "r", encoding="utf-8") as f:
            s_txt = f.read()
        with open(page_p, "r", encoding="utf-8") as f:
            p_txt = f.read()
        ok = (
            "saveDiagnosticsSnapshot" in s_txt and "loadDiagnosticsSnapshot" in s_txt
            and "offlineDiagBanner" in p_txt and "switchNextHost" in p_txt
        )
        return ok, f"store_diag_cache={'saveDiagnosticsSnapshot' in s_txt}, page_fallback={'offlineDiagBanner' in p_txt}"

    def check_ga_release_manifest_integrity():
        root = os.path.dirname(os.path.abspath(__file__))
        m = generate_release_manifest(root, version="2.5.0", write_files=False)
        v = verify_release_manifest(root, m)
        has_changelog = os.path.exists(os.path.join(root, "CHANGELOG.md"))
        ok = v["valid"] and m["file_count"] >= 30 and has_changelog
        return ok, f"release={m['release']}, files={m['file_count']}, verified={v['valid']}, changelog={has_changelog}"

    def check_red_team_security_penetration_audit():
        rep = run_security_penetration_audit(base_url, admin_password=fixture_secret("admin"))
        return rep["audit_passed"], f"passed={rep['passed_count']}/{rep['total_count']}"

    def check_final_p248_signoff_artifacts():
        root = os.path.dirname(os.path.abspath(__file__))
        required = (
            os.path.join("scripts", "generate_perf_baseline.py"),
            os.path.join("scripts", "run_all_tests_offline.py"),
            os.path.join("docs", "PERFORMANCE_BASELINE.md"),
            os.path.join("docs", "FINAL_SIGNOFF_P201_P248.md"),
            os.path.join("tests", "test_p241_p248_244_milestone_matrix.py"),
        )
        missing = [p for p in required if not os.path.exists(os.path.join(root, p))]
        return len(missing) == 0, f"missing={missing}"

    def check_ir_capture_adapter_and_breaker():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        # 1) 触发模拟超温抓图 -> 成功并落库
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/ir/capture/run",
            method="POST",
            body={"camera_id": 1, "driver": "simulated", "simulate_mode": "overtemp", "simulate_temp_c": 91.5},
            headers=hdr,
        )
        d1 = json.loads(r1)
        # 2) 连续 3 次超时触发熔断，第 4 次返回 CAPTURE_CIRCUIT_OPEN
        codes = []
        for _ in range(4):
            _, _, rf = _http_call(
                f"{base_url}/api/v1/ir/capture/run",
                method="POST",
                body={"camera_id": 3, "driver": "simulated", "simulate_mode": "timeout"},
                headers=hdr,
            )
            codes.append(json.loads(rf).get("capture", {}).get("error_code"))
        ok = c1 == 200 and d1.get("ok") is True and d1.get("capture", {}).get("max_temp_c") == 91.5 and codes[-1] == "CAPTURE_CIRCUIT_OPEN"
        return ok, f"overtemp_ok={d1.get('ok')}, breaker_seq={codes}"

    def check_sse_realtime_alert_hub_and_replay():
        # 前一步超温与抓图失败已发布实时告警，验证 /recent 与 /stream?once=1&last_event_id=0
        c1, _, r1 = _http_call(f"{base_url}/api/v1/events/recent?limit=10")
        items = json.loads(r1).get("items", []) if c1 == 200 else []
        c2, hdrs2, r2 = _http_call(f"{base_url}/api/v1/events/stream?once=1&last_event_id=0&max_events=2")
        txt = r2.decode("utf-8")
        ctype = {k.lower(): v for k, v in hdrs2.items()}.get("content-type", "")
        ok = c1 == 200 and len(items) >= 2 and c2 == 200 and "text/event-stream" in ctype and "event: " in txt and "data: " in txt
        return ok, f"recent={len(items)}, sse_status={c2}"

    def check_multi_node_federation_and_ssrf_guard():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        # 1) 拦截公网/云元数据 SSRF 地址 (422)
        c_ssrf, _, _ = _http_call(
            f"{base_url}/api/v1/federation/nodes",
            method="POST",
            body={"node_name": "evil-metadata", "base_url": "http://169.254.169.254/latest"},
            headers=hdr,
        )
        # 2) 注册合法局域网节点（自指当前实例）并聚合巡检汇总
        c_add, _, r_add = _http_call(
            f"{base_url}/api/v1/federation/nodes",
            method="POST",
            body={"node_name": "wuhan-substation-a", "base_url": base_url, "region": "武汉"},
            headers=hdr,
        )
        nid = json.loads(r_add).get("item", {}).get("id") if c_add == 201 else None
        c_sum, _, r_sum = _http_call(f"{base_url}/api/v1/federation/summary")
        s_data = json.loads(r_sum) if c_sum == 200 else {}
        c_del, _, _ = _http_call(f"{base_url}/api/v1/federation/nodes/{nid}", method="DELETE", headers=hdr)
        ok = c_ssrf == 422 and c_add == 201 and c_sum == 200 and s_data.get("healthy_nodes") == 1 and c_del == 200
        return ok, f"ssrf={c_ssrf}, add={c_add}, healthy={s_data.get('healthy_nodes')}, del={c_del}"

    def check_harmonyos_sse_alert_stream_contract():
        root = os.path.dirname(os.path.abspath(__file__))
        sse_p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "network", "OpsAlertStreamClient.ets")
        cam_p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "CamLedgerDashboardPage.ets")
        sse_txt = open(sse_p, encoding="utf-8").read()
        cam_txt = open(cam_p, encoding="utf-8").read()
        ok = (
            "requestInStream" in sse_txt
            and "/api/v1/events/stream" in sse_txt
            and "Last-Event-ID" in sse_txt
            and "OpsAlertStreamClient" in cam_txt
            and "liveAlertBanner" in cam_txt
        )
        return ok, f"sse_client_ok={ok}"

    def check_patrol_run_and_daily_reports():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(f"{base_url}/api/v1/patrol/run", method="POST", body={"driver": "simulated", "simulate_mode": "normal"}, headers=hdr)
        run_id = json.loads(r1).get("run", {}).get("id") if c1 == 201 else None
        c_md, _, r_md = _http_call(f"{base_url}/api/v1/patrol/runs/{run_id}/report?format=markdown")
        c_html, _, r_html = _http_call(f"{base_url}/api/v1/patrol/runs/{run_id}/report?format=html")
        ok = (
            c1 == 201 and c_md == 200 and "运维定时巡检日报" in r_md.decode("utf-8")
            and c_html == 200 and "<!DOCTYPE html>" in r_html.decode("utf-8")
        )
        return ok, f"run={c1}(id={run_id}), md={c_md}, html={c_html}"

    def check_alertmanager_webhook_and_ticket_ack():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        wh_payload = {
            "status": "firing",
            "alerts": [{
                "fingerprint": "smoke-fp-001",
                "status": "firing",
                "labels": {"alertname": "InfraredHotspotCritical", "severity": "critical", "cabinet": "A1-汇集屏柜", "camera_name": "主变1号红外枪机"},
                "annotations": {"summary": "冒烟测试严重超温 92°C"},
            }],
        }
        c1, _, r1 = _http_call(f"{base_url}/api/v1/webhooks/alertmanager", method="POST", body=wh_payload)
        tid = json.loads(r1).get("tickets", [{}])[0].get("id") if c1 == 200 else None
        c2, _, r2 = _http_call(f"{base_url}/api/v1/alerts/tickets/{tid}/ack", method="POST", body={"action": "ack", "note": "值班员已响应"}, headers=hdr)
        c3, _, r3 = _http_call(f"{base_url}/api/v1/alerts/tickets/{tid}/ack", method="POST", body={"action": "resolve", "note": "已复位"}, headers=hdr)
        ok = (
            c1 == 200 and tid is not None
            and c2 == 200 and json.loads(r2).get("ticket", {}).get("status") == "acked"
            and c3 == 200 and json.loads(r3).get("ticket", {}).get("status") == "resolved"
        )
        return ok, f"wh={c1}, ack={c2}, resolve={c3}"

    def check_alert_silence_window_suppression():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_s, _, _ = _http_call(
            f"{base_url}/api/v1/alerts/silences",
            method="POST",
            body={"alertname": "CameraLedgerOffline", "cabinet": "B2", "duration_minutes": 30, "reason": "计划检修"},
            headers=hdr,
        )
        wh_sil = {
            "status": "firing",
            "alerts": [{
                "fingerprint": "smoke-fp-sil-002",
                "status": "firing",
                "labels": {"alertname": "CameraLedgerOffline", "severity": "warning", "cabinet": "B2-汇集屏柜"},
                "annotations": {"summary": "检修期离线"},
            }],
        }
        c_w, _, r_w = _http_call(f"{base_url}/api/v1/webhooks/alertmanager", method="POST", body=wh_sil)
        d_w = json.loads(r_w) if c_w == 200 else {}
        ok = c_s == 201 and c_w == 200 and d_w.get("silenced") == 1 and d_w.get("tickets", [{}])[0].get("status") == "silenced"
        return ok, f"silence_create={c_s}, webhook_silenced={d_w.get('silenced')}"

    def check_windows_service_installer_script():
        root = os.path.dirname(os.path.abspath(__file__))
        ps_p = os.path.join(root, "scripts", "manage_windows_service.ps1")
        if not os.path.exists(ps_p):
            return False, "missing manage_windows_service.ps1"
        txt = open(ps_p, encoding="utf-8").read()
        ok = "Register-ScheduledTask" in txt and "Test-SafeLanBind" in txt and "NSSM" in txt
        return ok, f"script_ok={ok}"

    def check_storage_retention_status_and_cleanup():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(f"{base_url}/api/v1/storage/retention/status")
        c2, _, r2 = _http_call(
            f"{base_url}/api/v1/storage/retention/cleanup",
            method="POST",
            body={"dry_run": True, "max_snapshot_age_days": 7, "max_patrol_runs": 10},
            headers=hdr,
        )
        ok = c1 == 200 and json.loads(r1).get("ok") is True and c2 == 200 and json.loads(r2).get("dry_run") is True
        return ok, f"status={c1}, cleanup_dryrun={c2}"

    def check_patrol_latest_report_and_silence_delete():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_rep, _, r_rep = _http_call(f"{base_url}/api/v1/patrol/latest/report?format=markdown")
        c_s, _, r_s = _http_call(
            f"{base_url}/api/v1/alerts/silences",
            method="POST",
            body={"alertname": "TempRevokeTest", "duration_minutes": 15, "reason": "smoke"},
            headers=hdr,
        )
        sid_num = json.loads(r_s).get("silence", {}).get("id") if c_s == 201 else None
        c_del, _, _ = _http_call(f"{base_url}/api/v1/alerts/silences/{sid_num}", method="DELETE", headers=hdr)
        ok = c_rep == 200 and "运维定时巡检日报" in r_rep.decode("utf-8") and c_s == 201 and c_del == 200
        return ok, f"latest_rep={c_rep}, sil_create={c_s}, sil_del={c_del}"

    def check_prometheus_v28_metrics_and_grafana_v3():
        c_m, _, r_m = _http_call(f"{base_url}/metrics")
        m_txt = r_m.decode("utf-8")
        c_g, _, r_g = _http_call(f"{base_url}/api/v1/ir/grafana-dashboard")
        dash = json.loads(r_g) if c_g == 200 else {}
        c_a, _, r_a = _http_call(f"{base_url}/api/v1/ir/alertmanager-rules")
        am_txt = r_a.decode("utf-8")
        ok = (
            c_m == 200
            and "ops_alert_tickets_total" in m_txt
            and "ops_patrol_last_healthy" in m_txt
            and "ops_snapshot_storage_bytes" in m_txt
            and c_g == 200 and dash.get("version") == 3 and len(dash.get("panels", [])) == 6
            and c_a == 200 and "AlertTicketBacklogHigh" in am_txt and "PatrolCaptureFailureDetected" in am_txt
        )
        return ok, f"metrics={c_m}, grafana_v={dash.get('version')}(panels={len(dash.get('panels', []))}), am={c_a}"

    def check_harmonyos_patrol_ticket_page_contract():
        root = os.path.dirname(os.path.abspath(__file__))
        page_p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "PatrolReportTicketPage.ets")
        cli_p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "network", "OpsGovernanceClient.ets")
        p_txt = open(page_p, encoding="utf-8").read()
        c_txt = open(cli_p, encoding="utf-8").read()
        ok = (
            "ackAlertTicket" in p_txt and "getLatestPatrolReportJson" in p_txt and "getRetentionStatus" in p_txt
            and "/api/v1/storage/retention/status" in c_txt and "/api/v1/patrol/latest/report" in c_txt
        )
        return ok, f"harmony_v28_ok={ok}"

    def check_runbook_automation_workflow():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/runbooks/execute",
            method="POST",
            body={"camera_id": 1, "run_capture_verify": True, "simulate_mode": "overtemp"},
            headers=hdr,
        )
        ex = json.loads(r1).get("execution", {}) if c1 == 201 else {}
        eid = ex.get("id")
        c2, _, r2 = _http_call(f"{base_url}/api/v1/runbooks/executions/{eid}")
        ok = (
            c1 == 201 and ex.get("verdict") == "escalate_field_check"
            and c2 == 200 and "运维自动化排障处置单" in json.loads(r2).get("execution", {}).get("draft_md", "")
        )
        return ok, f"exec={c1}(id={eid}, verdict={ex.get('verdict')}), detail={c2}"

    def check_encrypted_offline_sync_and_tamper_guard():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_exp, h_exp, b_exp = _http_call(
            f"{base_url}/api/v1/sync/export",
            method="POST",
            body={"passphrase": fixture_secret("smoke_sync_key"), "source_node": "smoke-site-a"},
            headers=hdr,
        )
        # 错误口令应 403 拒绝
        c_bad, _, _ = _http_call(
            f"{base_url}/api/v1/sync/import?dry_run=1",
            method="POST",
            body=b_exp,
            headers={**hdr, "Content-Type": "application/octet-stream", "X-Sync-Passphrase": "WrongPassword99"},
        )
        # 正确口令预检成功
        c_ok, _, r_ok = _http_call(
            f"{base_url}/api/v1/sync/import?dry_run=1",
            method="POST",
            body=b_exp,
            headers={**hdr, "Content-Type": "application/octet-stream", "X-Sync-Passphrase": fixture_secret("smoke_sync_key")},
        )
        ok = c_exp == 200 and "x-sync-sha256" in {k.lower(): v for k, v in h_exp.items()} and c_bad == 403 and c_ok == 200 and json.loads(r_ok).get("verified") is True
        return ok, f"exp={c_exp}, bad_pass={c_bad}, dry_ok={c_ok}"

    def check_local_web_readonly_dashboard():
        c, hdrs, raw = _http_call(f"{base_url}/dashboard")
        txt = raw.decode("utf-8")
        lh = {k.lower(): v for k, v in hdrs.items()}
        ok = (
            c == 200
            and "text/html" in lh.get("content-type", "")
            and lh.get("x-frame-options") == "DENY"
            and "EventSource('/api/v1/events/stream')" in txt
            and "momontum/office 局域网只读运维大盘" in txt
        )
        return ok, f"status={c}, bytes={len(raw)}"

    def check_mcp_11_tools_registered():
        c, _, raw = _http_call(f"{base_url}/api/v1/mcp/tools")
        tools = {t["name"] for t in json.loads(raw).get("tools", [])} if c == 200 else set()
        ok = c == 200 and len(tools) == 38 and "get_periodic_ops_report_summary" in tools
        return ok, f"status={c}, tools_count={len(tools)}"

    def check_rbac_viewer_operator_admin_isolation():
        # 1) viewer 登录 -> /auth/me OK，但调用 operator 抓图端点返回 403 INSUFFICIENT_ROLE
        cv, _, rv = _http_call(f"{base_url}/api/v1/auth/login", method="POST", body={"username": "viewer", "password": fixture_secret("viewer")})
        v_tok = json.loads(rv).get("access_token", "") if cv == 200 else ""
        c_v_me, _, r_v_me = _http_call(f"{base_url}/api/v1/auth/me", headers={"Authorization": f"Bearer {v_tok}"})
        c_v_cap, _, r_v_cap = _http_call(
            f"{base_url}/api/v1/ir/capture/run", method="POST", body={"camera_id": 1}, headers={"Authorization": f"Bearer {v_tok}"}
        )
        # 2) operator 登录 -> 可执行巡检/抓图，但导出脱敏备份返回 403 INSUFFICIENT_ROLE
        co, _, ro = _http_call(f"{base_url}/api/v1/auth/login", method="POST", body={"username": "operator", "password": fixture_secret("operator")})
        o_tok = json.loads(ro).get("access_token", "") if co == 200 else ""
        c_o_cap, _, _ = _http_call(
            f"{base_url}/api/v1/ir/capture/run", method="POST", body={"camera_id": 1, "simulate_mode": "normal"}, headers={"Authorization": f"Bearer {o_tok}"}
        )
        c_o_bak, _, r_o_bak = _http_call(
            f"{base_url}/api/v1/backup/export", method="POST", headers={"Authorization": f"Bearer {o_tok}"}
        )
        ok = (
            cv == 200 and c_v_me == 200 and json.loads(r_v_me).get("role") == "viewer"
            and c_v_cap == 403 and json.loads(r_v_cap).get("code") == "INSUFFICIENT_ROLE"
            and co == 200 and c_o_cap == 200
            and c_o_bak == 403 and json.loads(r_o_bak).get("code") == "INSUFFICIENT_ROLE"
        )
        return ok, f"viewer_cap={c_v_cap}, op_cap={c_o_cap}, op_bak={c_o_bak}"

    def check_lan_tls_https_live_handshake():
        with tempfile.TemporaryDirectory(prefix="tls_smoke_") as tmp:
            cert_p = os.path.join(tmp, "lan.crt")
            key_p = os.path.join(tmp, "lan.key")
            meta = generate_lan_self_signed_cert(cert_p, key_p, lan_ips=("127.0.0.1",), dns_names=("localhost",))
            r_tls = OpsRepository(":memory:")
            r_tls.seed_demo_data()
            s_tls = create_test_server(("127.0.0.1", 0), repo=r_tls, policy=SecurityPolicy(), tls_cert_path=cert_p, tls_key_path=key_p)
            h, p = s_tls.server_address
            threading.Thread(target=s_tls.serve_forever, daemon=True).start()
            try:
                client_ctx = ssl.create_default_context(cafile=cert_p)
                with urllib.request.urlopen(f"https://127.0.0.1:{p}/api/v1/security/tls-status", context=client_ctx, timeout=5) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                    ok = resp.status == 200 and body.get("enabled") is True and body.get("protocol") == "https" and bool(meta.get("fingerprint_sha256"))
                    return ok, f"https_status={resp.status}, min_tls={body.get('min_tls')}"
            finally:
                s_tls.shutdown(); s_tls.server_close(); r_tls.close()

    def check_site_health_check_and_support_bundle():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_hc, _, r_hc = _http_call(f"{base_url}/api/v1/diagnostics/health-check")
        hc = json.loads(r_hc) if c_hc == 200 else {}
        c_sb, h_sb, b_sb = _http_call(f"{base_url}/api/v1/diagnostics/support-bundle", method="POST", headers=hdr)
        ver = verify_support_bundle_zip(b_sb) if c_sb == 200 else {"valid": False}
        ok = (
            c_hc == 200 and 0 <= int(hc.get("score", -1)) <= 100 and hc.get("grade") in ("A", "B", "C", "D")
            and c_sb == 200 and "x-support-bundle-sha256" in {k.lower(): v for k, v in h_sb.items()}
            and ver.get("valid") is True and ver.get("backup_verified") is True
            and ver.get("format") == "ops-support-bundle-v2" and ver.get("file_count") == 13
        )
        return ok, f"score={hc.get('score')}({hc.get('grade')}), bundle_files={ver.get('file_count')}, verified={ver.get('valid')}"

    def check_v30_mcp_site_health_tool():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_site_health_check", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        parsed_inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and parsed_inner.get("grade") in ("A", "B", "C", "D") and 0 <= int(parsed_inner.get("score", -1)) <= 100
        return ok, f"status={c_call}, score={parsed_inner.get('score')}({parsed_inner.get('grade')})"

    def check_rbac_bruteforce_lockout_and_unlock():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        # 创建临时测试账号并连续 5 次输错密码触发 429 锁定
        c_u, _, _ = _http_call(
            f"{base_url}/api/v1/auth/users",
            method="POST",
            body={"username": "lock_smoke_u", "password": fixture_secret("good_pass"), "role": "viewer"},
            headers=hdr,
        )
        codes = []
        for _ in range(5):
            st, _, _ = _http_call(f"{base_url}/api/v1/auth/login", method="POST", body={"username": "lock_smoke_u", "password": "BadPassword!"})
            codes.append(st)
        # 锁定后即使正确密码也返回 429
        c_locked, _, _ = _http_call(f"{base_url}/api/v1/auth/login", method="POST", body={"username": "lock_smoke_u", "password": fixture_secret("good_pass")})
        # 管理员解锁后恢复 200 登录
        c_unlk, _, _ = _http_call(f"{base_url}/api/v1/auth/unlock", method="POST", body={"username": "lock_smoke_u"}, headers=hdr)
        c_ok, _, _ = _http_call(f"{base_url}/api/v1/auth/login", method="POST", body={"username": "lock_smoke_u", "password": fixture_secret("good_pass")})
        ok = c_u == 201 and codes == [401, 401, 401, 401, 429] and c_locked == 429 and c_unlk == 200 and c_ok == 200
        return ok, f"seq={codes}, locked={c_locked}, unlock={c_unlk}, relogin={c_ok}"

    def check_mcp_resources_list_and_read():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_ls, _, r_ls = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 2, "method": "resources/list"}, headers={"Mcp-Session-Id": sid})
        c_rd, _, r_rd = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "ops://metrics/prometheus"}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        res_cnt = len(json.loads(r_ls).get("result", {}).get("resources", [])) if c_ls == 200 else 0
        ok = c_ls == 200 and res_cnt == 5 and c_rd == 200 and "ops_ir_max_temperature_celsius" in r_rd.decode("utf-8")
        return ok, f"resources={res_cnt}, read={c_rd}"

    def check_mcp_prompts_list_and_get():
        c_cap, _, r_cap = _http_call(f"{base_url}/api/v1/mcp/capabilities")
        cap = json.loads(r_cap) if c_cap == 200 else {}
        c_p, _, r_p = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 9, "method": "prompts/get", "params": {"name": "ir_hotspot_triage", "arguments": {"cabinet": "A1"}}},
        )
        msgs = json.loads(r_p).get("result", {}).get("messages", []) if c_p == 200 else []
        ok = c_cap == 200 and len(cap.get("prompts", [])) == 3 and len(cap.get("resources", [])) == 5 and c_p == 200 and len(msgs) == 1
        return ok, f"cap={c_cap}, prompts={len(cap.get('prompts', []))}, get={c_p}"

    def check_web_dashboard_v31_health_and_search():
        c, _, raw = _http_call(f"{base_url}/dashboard")
        txt = raw.decode("utf-8")
        ok = (
            c == 200
            and "cam-search-input" in txt
            and "tls-badge" in txt
            and "health-badge" in txt
            and "/api/v1/mcp/capabilities" in txt
        )
        return ok, f"status={c}, bytes={len(raw)}"

    def check_persistent_audit_filter_and_csv_export():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_f, _, r_f = _http_call(f"{base_url}/api/v1/governance/audit-logs?actor=admin&action=auth.login&limit=10")
        items = json.loads(r_f).get("items", []) if c_f == 200 else []
        # 未鉴权导出 CSV 应 401
        c_no, _, _ = _http_call(f"{base_url}/api/v1/governance/audit-logs/export")
        # 管理员导出 UTF-8 BOM CSV
        c_csv, _, r_csv = _http_call(f"{base_url}/api/v1/governance/audit-logs/export?actor=admin", headers=hdr)
        ok = (
            c_f == 200 and len(items) >= 1 and all(i["actor"] == "admin" for i in items)
            and c_no == 401
            and c_csv == 200 and r_csv.startswith(b"\xef\xbb\xbf") and "操作者" in r_csv.decode("utf-8-sig").splitlines()[0]
        )
        return ok, f"filtered={len(items)}, noauth={c_no}, csv={c_csv}"

    def check_patrol_scheduler_live_hot_configure():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_on, _, r_on = _http_call(
            f"{base_url}/api/v1/patrol/scheduler",
            method="POST",
            body={"enabled": True, "interval_sec": 60.0, "default_driver": "simulated"},
            headers=hdr,
        )
        c_get, _, r_get = _http_call(f"{base_url}/api/v1/patrol/scheduler")
        c_off, _, r_off = _http_call(
            f"{base_url}/api/v1/patrol/scheduler",
            method="POST",
            body={"enabled": False},
            headers=hdr,
        )
        ok = (
            c_on == 200 and json.loads(r_on).get("scheduler", {}).get("running") is True
            and c_get == 200 and json.loads(r_get).get("scheduler", {}).get("interval_sec") == 60.0
            and c_off == 200 and json.loads(r_off).get("scheduler", {}).get("running") is False
        )
        return ok, f"on={c_on}, get={c_get}, off={c_off}"

    def check_mcp_13th_tool_patrol_scheduler():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_patrol_scheduler_status", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and "interval_sec" in inner and "running" in inner
        return ok, f"status={c_call}, running={inner.get('running')}"

    def check_harmonyos_mcp_assistant_page_contract():
        root = os.path.dirname(os.path.abspath(__file__))
        p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "McpAssistantPage.ets")
        if not os.path.exists(p):
            return False, "missing McpAssistantPage.ets"
        txt = open(p, encoding="utf-8").read()
        ok = (
            "getMcpCapabilities" in txt
            and "mcpReadResource" in txt
            and "mcpGetPrompt" in txt
            and "ir_hotspot_triage" in txt
            and "ops://patrol/latest-report" in txt
        )
        return ok, f"mcp_assistant_ok={ok}"

    def check_outbound_notifier_ssrf_ratelimit_and_outbox():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        # 1) 拦截 SSRF 云元数据地址 (422)
        c_ssrf, _, _ = _http_call(
            f"{base_url}/api/v1/notifications/channels",
            method="POST",
            body={"name": "evil-meta", "channel_type": "generic", "webhook_url": "http://169.254.169.254/latest"},
            headers=hdr,
        )
        # 2) 注册限流为 1/min 的通道（指向关闭端口触发 retry_pending，第二次触发 throttled）
        c_add, _, r_add = _http_call(
            f"{base_url}/api/v1/notifications/channels",
            method="POST",
            body={"name": "smoke-im", "channel_type": "wecom", "webhook_url": "http://127.0.0.1:1/hook", "rate_limit_per_min": 1},
            headers=hdr,
        )
        cid = json.loads(r_add).get("item", {}).get("id") if c_add == 201 else None
        c_t1, _, r_t1 = _http_call(f"{base_url}/api/v1/notifications/test", method="POST", body={"channel_id": cid, "message": "t1"}, headers=hdr)
        c_t2, _, r_t2 = _http_call(f"{base_url}/api/v1/notifications/test", method="POST", body={"channel_id": cid, "message": "t2"}, headers=hdr)
        c_ob, _, r_ob = _http_call(f"{base_url}/api/v1/notifications/outbox?limit=10")
        c_del, _, _ = _http_call(f"{base_url}/api/v1/notifications/channels/{cid}", method="DELETE", headers=hdr)
        ok = (
            c_ssrf == 422 and c_add == 201
            and c_t1 == 200 and json.loads(r_t1).get("queued_retry") == 1
            and c_t2 == 200 and json.loads(r_t2).get("throttled") == 1
            and c_ob == 200 and json.loads(r_ob).get("total", 0) >= 2
            and c_del == 200
        )
        return ok, f"ssrf={c_ssrf}, t1_retry={json.loads(r_t1).get('queued_retry')}, t2_throttled={json.loads(r_t2).get('throttled')}"

    def check_auto_backup_scheduler_rolling_retention():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        # 连续立即执行 3 次热备，keep_last=2，验证自动裁剪只保留最近 2 份
        for _ in range(3):
            c_b, _, r_b = _http_call(
                f"{base_url}/api/v1/backup/scheduler",
                method="POST",
                body={"enabled": False, "keep_last": 2, "run_now": True},
                headers=hdr,
            )
            if c_b != 200:
                return False, f"backup run failed: {c_b}"
        c_st, _, r_st = _http_call(f"{base_url}/api/v1/backup/scheduler")
        st_data = json.loads(r_st) if c_st == 200 else {}
        ok = c_st == 200 and st_data.get("scheduler", {}).get("retained_count") == 2 and len(st_data.get("backups", [])) == 2
        return ok, f"status={c_st}, retained={st_data.get('scheduler', {}).get('retained_count')}"

    def check_web_dashboard_v33_patrol_and_audit_drawers():
        c, _, raw = _http_call(f"{base_url}/dashboard")
        txt = raw.decode("utf-8")
        ok = (
            c == 200
            and "patrol-report-drawer" in txt
            and "audit-logs-drawer" in txt
            and "/api/v1/patrol/latest/report?format=markdown" in txt
            and "/api/v1/backup/scheduler" in txt
        )
        return ok, f"status={c}, bytes={len(raw)}"

    def check_mcp_14th_tool_backup_scheduler():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_backup_scheduler_status", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and "backup_scheduler" in inner and "notification_channels" in inner
        return ok, f"status={c_call}, retained={inner.get('backup_scheduler', {}).get('retained_count')}"

    def check_alert_hub_to_outbound_bridge_control():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(f"{base_url}/api/v1/notifications/bridge")
        c2, _, r2 = _http_call(
            f"{base_url}/api/v1/notifications/bridge",
            method="POST",
            body={"enabled": False, "min_severity": "critical"},
            headers=hdr,
        )
        c3, _, r3 = _http_call(
            f"{base_url}/api/v1/notifications/bridge",
            method="POST",
            body={"enabled": True, "min_severity": "warning"},
            headers=hdr,
        )
        ok = (
            c1 == 200 and json.loads(r1).get("bridge", {}).get("enabled") is True
            and c2 == 200 and json.loads(r2).get("bridge", {}).get("enabled") is False
            and c3 == 200 and json.loads(r3).get("bridge", {}).get("enabled") is True
        )
        return ok, f"get={c1}, off={c2}, on={c3}"

    def check_cameras_and_hotspots_csv_batch_export():
        c1, _, r1 = _http_call(f"{base_url}/api/v1/cameras/export/csv")
        first_cam_line = r1.decode("utf-8-sig").splitlines()[0] if c1 == 200 else ""
        cols = first_cam_line.split(",")
        c2, _, r2 = _http_call(f"{base_url}/api/v1/ir/hotspots/export/csv")
        first_ir_line = r2.decode("utf-8-sig").splitlines()[0] if c2 == 200 else ""
        ok = (
            c1 == 200 and r1.startswith(b"\xef\xbb\xbf") and cols[-1] == "备注"
            and c2 == 200 and r2.startswith(b"\xef\xbb\xbf") and "最高温" in first_ir_line
        )
        return ok, f"cam_csv={c1}(tail={cols[-1] if cols else ''}), ir_csv={c2}"

    def check_cabinet_summary_multi_format_report():
        c_j, _, r_j = _http_call(f"{base_url}/api/v1/reports/cabinet-summary?format=json")
        c_c, _, r_c = _http_call(f"{base_url}/api/v1/reports/cabinet-summary?format=csv")
        c_m, _, r_m = _http_call(f"{base_url}/api/v1/reports/cabinet-summary?format=markdown")
        j_data = json.loads(r_j) if c_j == 200 else {}
        ok = (
            c_j == 200 and j_data.get("cabinet_count", 0) >= 2
            and c_c == 200 and r_c.startswith(b"\xef\xbb\xbf") and "在线率" in r_c.decode("utf-8-sig")
            and c_m == 200 and "# 按汇集屏柜台账与红外测温联合统计报表" in r_m.decode("utf-8")
        )
        return ok, f"json={c_j}(cabs={j_data.get('cabinet_count')}), csv={c_c}, md={c_m}"

    def check_mcp_15th_tool_cabinet_summary():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_cabinet_summary_report", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and inner.get("cabinet_count", 0) >= 2 and "totals" in inner
        return ok, f"status={c_call}, cabinets={inner.get('cabinet_count')}"

    def check_ir_temperature_trends_and_patrol_compare():
        c1, _, r1 = _http_call(f"{base_url}/api/v1/ir/trends")
        d1 = json.loads(r1) if c1 == 200 else {}
        c2, _, r2 = _http_call(f"{base_url}/api/v1/ir/trends/anomalies")
        c3, _, r3 = _http_call(f"{base_url}/api/v1/patrol/compare")
        d3 = json.loads(r3) if c3 == 200 else {}
        ok = c1 == 200 and d1.get("total_cameras_analyzed", 0) >= 2 and c2 == 200 and c3 == 200 and d3.get("comparable") is True
        return ok, f"trends={d1.get('total_cameras_analyzed')}, anomalies={c2}, compare={d3.get('verdict')}"

    def check_system_config_preflight_and_overview():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_no, _, _ = _http_call(f"{base_url}/api/v1/system/config")
        c_cfg, _, r_cfg = _http_call(f"{base_url}/api/v1/system/config", headers=hdr)
        c_pf, _, r_pf = _http_call(f"{base_url}/api/v1/system/upgrade-preflight")
        c_ov, _, r_ov = _http_call(f"{base_url}/api/v1/system/overview")
        pf = json.loads(r_pf) if c_pf == 200 else {}
        ov = json.loads(r_ov) if c_ov == 200 else {}
        ok = (
            c_no == 401 and c_cfg == 200 and json.loads(r_cfg).get("config", {}).get("server_version") == APP_VERSION
            and c_pf == 200 and pf.get("upgrade_ready") is True
            and c_ov == 200 and ov.get("endpoints_total") == 200 and ov.get("mcp_tools_count") == 38
        )
        return ok, f"cfg={c_cfg}, preflight={pf.get('upgrade_ready')}, overview_eps={ov.get('endpoints_total')}"

    def check_mcp_session_prune_and_16th_tool():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "analyze_ir_temperature_trends", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        c_pr, _, r_pr = _http_call(f"{base_url}/api/v1/mcp/sessions/prune", method="POST", body={"force_all": True}, headers=hdr)
        pr = json.loads(r_pr) if c_pr == 200 else {}
        ok = c_call == 200 and "anomaly_count" in r_call.decode("utf-8") and c_pr == 200 and pr.get("remaining") == 0
        return ok, f"tool16={c_call}, pruned={pr.get('pruned')}, rem={pr.get('remaining')}"

    def check_p300_century_installer_and_harmony_tabs():
        root = os.path.dirname(os.path.abspath(__file__))
        iss_p = os.path.join(root, "packaging", "momontum_office_setup.iss")
        tabs_p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "MainTabsPage.ets")
        iss_ok = os.path.exists(iss_p) and "MomontumOpsWorkbench.exe" in open(iss_p, encoding="utf-8").read()
        tabs_ok = os.path.exists(tabs_p) and "getSystemOverview" in open(tabs_p, encoding="utf-8").read()
        return iss_ok and tabs_ok, f"inno_iss={iss_ok}, harmony_main_tabs={tabs_ok}"

    def check_kb_ranked_multi_keyword_search():
        c, _, raw = _http_call(f"{base_url}/api/v1/kb/search/ranked?q=" + urllib.parse.quote("抓图 RTSP"))
        data = json.loads(raw) if c == 200 else {}
        items = data.get("items", [])
        ok = c == 200 and len(items) >= 1 and items[0]["score"] >= 4.5 and "【" in items[0]["snippet"]
        return ok, f"status={c}, hits={len(items)}, top_score={items[0]['score'] if items else 0}"

    def check_maintenance_window_auto_silence_lifecycle():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/maintenance/windows",
            method="POST",
            body={"title": "A1主变年度检修", "cabinet": "A1", "duration_minutes": 45, "auto_silence": True},
            headers=hdr,
        )
        win = json.loads(r1).get("window", {}) if c1 == 201 else {}
        wid = win.get("id")
        sil_id = win.get("silence_id")
        c2, _, r2 = _http_call(
            f"{base_url}/api/v1/maintenance/windows/{wid}/complete",
            method="POST",
            body={"note": "检修完毕", "revoke_silence": True},
            headers=hdr,
        )
        done = json.loads(r2).get("window", {}) if c2 == 200 else {}
        ok = c1 == 201 and bool(sil_id) and c2 == 200 and done.get("status") == "completed" and done.get("silence_revoked") is True
        return ok, f"create={c1}(sil={sil_id}), complete={c2}(revoked={done.get('silence_revoked')})"

    def check_mcp_17th_tool_maintenance_windows():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_maintenance_windows", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "A1主变年度检修" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_harmonyos_maintenance_calendar_page():
        root = os.path.dirname(os.path.abspath(__file__))
        p = os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "MaintenanceCalendarPage.ets")
        ok = os.path.exists(p) and "searchKbRanked" in open(p, encoding="utf-8").read() and "listMaintenanceWindows" in open(p, encoding="utf-8").read()
        return ok, f"page_ok={ok}"

    def check_shift_handover_inherit_and_ack():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        _http_call(
            f"{base_url}/api/v1/webhooks/alertmanager",
            method="POST",
            body={"status": "firing", "alerts": [{"fingerprint": "fp-shf-1", "status": "firing", "labels": {"alertname": "InfraredHotspotWarning", "cabinet": "A1-汇集屏柜"}}]},
        )
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/handovers",
            method="POST",
            body={"shift_name": "白班交晚班", "incoming_actor": "operator", "summary_note": "重点盯防A1"},
            headers=hdr,
        )
        h_obj = json.loads(r1).get("handover", {}) if c1 == 201 else {}
        hid = h_obj.get("id")
        c2, _, r2 = _http_call(f"{base_url}/api/v1/handovers/{hid}/ack", method="POST", body={"note": "已接班"}, headers=hdr)
        ack_obj = json.loads(r2).get("handover", {}) if c2 == 200 else {}
        ok = c1 == 201 and h_obj.get("carried_tickets_count", 0) >= 1 and c2 == 200 and ack_obj.get("status") == "acknowledged"
        return ok, f"create={c1}(tickets={h_obj.get('carried_tickets_count')}), ack={c2}"

    def check_batch_camera_probe_and_status_sync():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_p, _, r_p = _http_call(
            f"{base_url}/api/v1/cameras/probe-batch",
            method="POST",
            body={"apply_status": False, "ports": [554], "timeout_sec": 0.05},
            headers=hdr,
        )
        d = json.loads(r_p) if c_p == 200 else {}
        ok = c_p == 200 and d.get("total_probed", 0) >= 3 and "items" in d
        return ok, f"status={c_p}, probed={d.get('total_probed')}, offline_det={d.get('offline_detected')}"

    def check_ui_preferences_atomic_persistence():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        with tempfile.TemporaryDirectory(prefix="ui_pref_smoke_") as tmp:
            cfg_p = os.path.join(tmp, "cfg.json")
            c1, _, r1 = _http_call(
                f"{base_url}/api/v1/system/ui-preferences",
                method="POST",
                body={"locale": "en-US", "theme": "dark", "config_path": cfg_p},
                headers=hdr,
            )
            c_bad, _, _ = _http_call(
                f"{base_url}/api/v1/system/ui-preferences",
                method="POST",
                body={"theme": "neon", "config_path": cfg_p},
                headers=hdr,
            )
            ok = c1 == 200 and json.loads(r1).get("theme") == "dark" and c_bad == 422
            return ok, f"save={c1}, invalid_theme={c_bad}"

    def check_mcp_18th_tool_shift_handover():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_latest_shift_handover", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "白班交晚班" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_federation_sync_scheduler_and_snapshots():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_run, _, r_run = _http_call(
            f"{base_url}/api/v1/federation/sync",
            method="POST",
            body={"enabled": False, "keep_snapshots": 5, "run_now": True},
            headers=hdr,
        )
        c_get, _, r_get = _http_call(f"{base_url}/api/v1/federation/sync?limit=5")
        snaps = json.loads(r_get).get("snapshots", []) if c_get == 200 else []
        ok = c_run == 200 and json.loads(r_run).get("run_now_result", {}).get("snapshot", {}).get("id") and c_get == 200 and len(snaps) >= 1
        return ok, f"run={c_run}, snaps={len(snaps)}"

    def check_chunked_backup_export_and_reassemble():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_exp, h_exp, b_exp = _http_call(
            f"{base_url}/api/v1/backup/export-chunked",
            method="POST",
            body={"chunk_size_kb": 1, "mask_ips": True},
            headers=hdr,
        )
        c_ver, _, r_ver = _http_call(
            f"{base_url}/api/v1/backup/verify-chunked",
            method="POST",
            body=b_exp,
            headers={**hdr, "Content-Type": "application/zip"},
        )
        v_data = json.loads(r_ver) if c_ver == 200 else {}
        ok = c_exp == 200 and int({k.lower(): v for k, v in h_exp.items()}.get("x-part-count", "0")) >= 1 and c_ver == 200 and v_data.get("valid") is True
        return ok, f"exp={c_exp}, parts={v_data.get('part_count')}, valid={v_data.get('valid')}"

    def check_mcp_19th_tool_federation_sync():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_federation_sync_status", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and "scheduler" in inner and "recent_snapshots" in inner
        return ok, f"status={c_call}, snaps={len(inner.get('recent_snapshots', []))}"

    def check_desktop_tab8_handover_widget_present():
        root = os.path.dirname(os.path.abspath(__file__))
        txt = open(os.path.join(root, "desktop", "ops_dashboard_widgets.py"), encoding="utf-8").read()
        ok = "class ShiftHandoverWidget" in txt and "export_chunked_backup" in txt
        return ok, f"tab8_ok={ok}"

    def check_sync_diff_preview_without_mutation():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_exp, _, b_exp = _http_call(
            f"{base_url}/api/v1/sync/export",
            method="POST",
            body={"passphrase": fixture_secret("diff_check_key"), "source_node": "peer-x"},
            headers=hdr,
        )
        c_diff, _, r_diff = _http_call(
            f"{base_url}/api/v1/sync/diff-preview",
            method="POST",
            body=b_exp,
            headers={**hdr, "Content-Type": "application/octet-stream", "X-Sync-Passphrase": fixture_secret("diff_check_key")},
        )
        d = json.loads(r_diff) if c_diff == 200 else {}
        ok = c_exp == 200 and c_diff == 200 and d.get("verified") is True and "cameras" in d
        return ok, f"exp={c_exp}, diff={c_diff}, inserts={d.get('cameras', {}).get('inserts')}"

    def check_thermal_profiles_list_and_apply():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_ls, _, r_ls = _http_call(f"{base_url}/api/v1/ir/profiles")
        profs = json.loads(r_ls).get("items", []) if c_ls == 200 else []
        c_ap, _, r_ap = _http_call(
            f"{base_url}/api/v1/ir/profiles/apply",
            method="POST",
            body={"profile_key": "summer_peak"},
            headers=hdr,
        )
        ap = json.loads(r_ap) if c_ap == 200 else {}
        ok = c_ls == 200 and len(profs) >= 3 and c_ap == 200 and ap.get("applied_threshold_c") == 82.0
        return ok, f"profiles={len(profs)}, applied={ap.get('applied_threshold_c')}"

    def check_ops_digest_report_and_export():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_get, _, r_get = _http_call(f"{base_url}/api/v1/reports/ops-digest?format=markdown")
        c_exp, _, r_exp = _http_call(f"{base_url}/api/v1/reports/ops-digest/export", method="POST", headers=hdr)
        ok = (
            c_get == 200 and "# momontum/office 全量运维合集报告" in r_get.decode("utf-8")
            and c_exp == 200 and len(r_exp) > 100
        )
        return ok, f"get={c_get}, export={c_exp}"

    def check_mcp_20th_tool_thermal_profiles():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_thermal_profiles_status", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and len(inner.get("items", [])) >= 3
        return ok, f"status={c_call}, items={len(inner.get('items', []))}"

    def check_ledger_revision_and_rollback():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_u, _, _ = _http_call(f"{base_url}/api/v1/cameras/1", method="PUT", body={"remark": "before_rollback"}, headers=hdr)
        c_r, _, r_r = _http_call(f"{base_url}/api/v1/cameras/revisions?camera_id=1&limit=5")
        revs = json.loads(r_r).get("items", []) if c_r == 200 else []
        rev_id = revs[0]["id"] if revs else None
        c_rb, _, r_rb = _http_call(f"{base_url}/api/v1/cameras/revisions/{rev_id}/rollback", method="POST", headers=hdr)
        ok = c_u == 200 and rev_id is not None and c_rb == 200 and json.loads(r_rb).get("restored_from_revision") == rev_id
        return ok, f"upd={c_u}, revs={len(revs)}, rollback={c_rb}"

    def check_federation_sync_merge_and_receipt():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_exp, _, b_exp = _http_call(
            f"{base_url}/api/v1/sync/export",
            method="POST",
            body={"passphrase": fixture_secret("merge_key"), "source_node": "peer-m"},
            headers=hdr,
        )
        c_m, _, r_m = _http_call(
            f"{base_url}/api/v1/sync/merge?strategy=local_wins",
            method="POST",
            body=b_exp,
            headers={**hdr, "Content-Type": "application/octet-stream", "X-Sync-Passphrase": fixture_secret("merge_key")},
        )
        m_data = json.loads(r_m) if c_m == 200 else {}
        ok = c_exp == 200 and c_m == 200 and len(str(m_data.get("receipt_sha256", ""))) == 64
        return ok, f"exp={c_exp}, merge={c_m}, receipt={bool(m_data.get('receipt_sha256'))}"

    def check_ops_digest_summary_endpoint():
        c, _, raw = _http_call(f"{base_url}/api/v1/reports/ops-digest/summary")
        d = json.loads(raw) if c == 200 else {}
        ok = c == 200 and "health_score" in d and "markdown" not in d
        return ok, f"status={c}, score={d.get('health_score')}"

    def check_mcp_21st_tool_ledger_revisions():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_ledger_revision_history", "arguments": {"limit": 5}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and isinstance(inner, list) and len(inner) >= 1
        return ok, f"status={c_call}, count={len(inner) if isinstance(inner, list) else 0}"

    def check_sync_preview_session_and_apply():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_exp, _, b_exp = _http_call(f"{base_url}/api/v1/sync/export", method="POST", body={"passphrase": fixture_secret("sess_key"), "source_node": "s1"}, headers=hdr)
        c_p, _, r_p = _http_call(f"{base_url}/api/v1/sync/preview-sessions", method="POST", body=b_exp, headers={**hdr, "Content-Type": "application/octet-stream", "X-Sync-Passphrase": fixture_secret("sess_key")})
        pid = json.loads(r_p).get("preview_id") if c_p == 201 else None
        c_a, _, r_a = _http_call(f"{base_url}/api/v1/sync/preview-sessions/{pid}/apply?strategy=merge_prefer_online", method="POST", body=b_exp, headers={**hdr, "Content-Type": "application/octet-stream", "X-Sync-Passphrase": fixture_secret("sess_key")})
        ok = c_exp == 200 and pid is not None and c_a == 200 and json.loads(r_a).get("status") == "applied"
        return ok, f"preview={c_p}(id={pid}), apply={c_a}"

    def check_cabinet_threshold_override_and_remove():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(f"{base_url}/api/v1/ir/profiles/cabinet-overrides", method="POST", body={"cabinet": "B2", "threshold_c": 85.0, "reason": "smoke"}, headers=hdr)
        c2, _, r2 = _http_call(f"{base_url}/api/v1/ir/profiles/cabinet-overrides")
        c3, _, _ = _http_call(f"{base_url}/api/v1/ir/profiles/cabinet-overrides", method="POST", body={"cabinet": "B2", "remove": True}, headers=hdr)
        ok = c1 == 201 and c2 == 200 and len(json.loads(r2).get("items", [])) >= 1 and c3 == 200
        return ok, f"set={c1}, list={c2}, remove={c3}"

    def check_chunked_resume_inspect_and_patch():
        import base64
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_exp, _, b_exp = _http_call(f"{base_url}/api/v1/backup/export-chunked", method="POST", body={"chunk_size_kb": 1}, headers=hdr)
        c_ins, _, r_ins = _http_call(
            f"{base_url}/api/v1/backup/resume-chunked",
            method="POST",
            body={"archive_b64": base64.b64encode(b_exp).decode("ascii"), "inspect_only": True},
            headers=hdr,
        )
        ok = c_exp == 200 and c_ins == 200 and json.loads(r_ins).get("valid") is True
        return ok, f"exp={c_exp}, inspect={c_ins}"

    def check_mcp_22nd_tool_cabinet_overrides():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_cabinet_threshold_overrides", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and isinstance(json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]), list)
        return ok, f"status={c_call}"

    def check_federation_failover_plan_scoring():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_reg, _, r_reg = _http_call(f"{base_url}/api/v1/federation/nodes", method="POST", body={"node_name": "local-primary", "base_url": base_url, "region": "武汉"}, headers=hdr)
        nid = json.loads(r_reg).get("item", {}).get("id") if c_reg == 201 else None
        c_p, _, r_p = _http_call(f"{base_url}/api/v1/federation/failover-plan")
        plan = json.loads(r_p) if c_p == 200 else {}
        if nid:
            _http_call(f"{base_url}/api/v1/federation/nodes/{nid}", method="DELETE", headers=hdr)
        ok = c_p == 200 and plan.get("primary_node", {}).get("failover_role") == "primary" and plan.get("healthy_candidates", 0) >= 1
        return ok, f"plan={c_p}, candidates={plan.get('healthy_candidates')}"

    def check_ledger_quality_audit_and_tray_actions():
        c_q, _, r_q = _http_call(f"{base_url}/api/v1/cameras/quality-audit")
        q = json.loads(r_q) if c_q == 200 else {}
        c_t, _, r_t = _http_call(f"{base_url}/api/v1/system/tray-actions")
        t = json.loads(r_t) if c_t == 200 else {}
        ok = c_q == 200 and 0 <= int(q.get("quality_score", -1)) <= 100 and c_t == 200 and t.get("total", 0) >= 5
        return ok, f"qa_score={q.get('quality_score')}, tray_actions={t.get('total')}"

    def check_mcp_23rd_tool_quality_audit():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "run_ledger_quality_audit", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and "quality_score" in inner
        return ok, f"status={c_call}, score={inner.get('quality_score')}"

    def check_v42_docs_and_spec_sync():
        root = os.path.dirname(os.path.abspath(__file__))
        spec_txt = open(os.path.join(root, "packaging", "momontum_office.spec"), encoding="utf-8").read()
        ok = "federation_failover_service" in spec_txt and "ledger_quality_audit" in spec_txt
        return ok, f"spec_ok={ok}"

    def check_quality_remediation_json_and_csv():
        c_j, _, r_j = _http_call(f"{base_url}/api/v1/cameras/quality-remediation?format=json")
        c_c, _, r_c = _http_call(f"{base_url}/api/v1/cameras/quality-remediation?format=csv")
        ok = c_j == 200 and "actions" in json.loads(r_j) and c_c == 200 and r_c.startswith(b"\xef\xbb\xbf")
        return ok, f"json={c_j}, csv={c_c}"

    def check_failover_evaluate_and_events_history():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_reg, _, r_reg = _http_call(f"{base_url}/api/v1/federation/nodes", method="POST", body={"node_name": "fo-node-1", "base_url": base_url}, headers=hdr)
        nid = json.loads(r_reg).get("item", {}).get("id") if c_reg == 201 else None
        c_ev, _, r_ev = _http_call(f"{base_url}/api/v1/federation/failover-evaluate", method="POST", body={"force": False}, headers=hdr)
        c_ls, _, r_ls = _http_call(f"{base_url}/api/v1/federation/failover-events")
        if nid:
            _http_call(f"{base_url}/api/v1/federation/nodes/{nid}", method="DELETE", headers=hdr)
        ok = c_ev == 200 and json.loads(r_ev).get("switched") is True and c_ls == 200 and json.loads(r_ls).get("total", 0) >= 1
        return ok, f"eval={c_ev}, events={json.loads(r_ls).get('total') if c_ls == 200 else 0}"

    def check_system_migrations_endpoint():
        c, _, raw = _http_call(f"{base_url}/api/v1/system/migrations")
        d = json.loads(raw) if c == 200 else {}
        ok = c == 200 and d.get("current_version") == 24 and d.get("up_to_date") is True
        return ok, f"status={c}, ver={d.get('current_version')}"

    def check_mcp_24th_tool_failover_history():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_failover_history", "arguments": {"limit": 5}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and isinstance(json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]), list)
        return ok, f"status={c_call}"

    def check_qa_remediation_dry_run_and_apply():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_dry, _, r_dry = _http_call(f"{base_url}/api/v1/cameras/quality-remediation/apply", method="POST", body={"dry_run": True}, headers=hdr)
        ok = c_dry == 200 and json.loads(r_dry).get("dry_run") is True
        return ok, f"dry_run={c_dry}"

    def check_federation_sync_trends_and_cap_matrix():
        c_tr, _, r_tr = _http_call(f"{base_url}/api/v1/federation/sync/trends")
        c_cm, _, r_cm = _http_call(f"{base_url}/api/v1/system/capabilities-matrix")
        cm = json.loads(r_cm) if c_cm == 200 else {}
        ok = c_tr == 200 and c_cm == 200 and cm.get("endpoints", {}).get("total") == 200 and cm.get("mcp", {}).get("tools") == 38
        return ok, f"trends={c_tr}, cap_eps={cm.get('endpoints', {}).get('total')}"

    def check_chunked_resume_states_persistence():
        c, _, raw = _http_call(f"{base_url}/api/v1/backup/resume-states")
        ok = c == 200 and "items" in json.loads(raw)
        return ok, f"status={c}"

    def check_mcp_25th_tool_federation_trends():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_federation_sync_trends", "arguments": {"limit": 10}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "stability" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_ledger_field_rules_and_validation():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, _ = _http_call(
            f"{base_url}/api/v1/cameras/field-rules",
            method="POST",
            body={"field_name": "发射率", "rule_type": "regex", "pattern_or_values": r"0\.[0-9]{1,2}", "severity": "warning"},
            headers=hdr,
        )
        c2, _, r2 = _http_call(f"{base_url}/api/v1/cameras/field-rules/validate")
        ok = c1 == 201 and c2 == 200 and json.loads(r2).get("rules_evaluated", 0) >= 1
        return ok, f"upsert={c1}, validate={c2}"

    def check_federation_sync_diff_insufficient_or_ok():
        c, _, raw = _http_call(f"{base_url}/api/v1/federation/sync/diff")
        ok = c == 200 and "comparable" in json.loads(raw)
        return ok, f"status={c}"

    def check_mcp_26th_tool_validate_field_rules():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "validate_ledger_field_rules", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "violations_count" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_harmonyos_main_tabs_qa_fed_contract():
        root = os.path.dirname(os.path.abspath(__file__))
        txt = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "MainTabsPage.ets"), encoding="utf-8").read()
        ok = "getLedgerQualityAudit" in txt and "getFederationSyncTrends" in txt
        return ok, f"tabs_ok={ok}"

    def check_field_rules_remediate_dry_run_and_apply():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        _http_call(
            f"{base_url}/api/v1/cameras/field-rules",
            method="POST",
            body={"field_name": "安装高度", "rule_type": "enum", "pattern_or_values": "3.5m,4.0m"},
            headers=hdr,
        )
        c_dry, _, r_dry = _http_call(f"{base_url}/api/v1/cameras/field-rules/remediate", method="POST", body={"dry_run": True}, headers=hdr)
        ok = c_dry == 200 and json.loads(r_dry).get("dry_run") is True
        return ok, f"dry_run={c_dry}"

    def check_federation_diff_report_and_compliance_summary():
        c_rep, _, r_rep = _http_call(f"{base_url}/api/v1/federation/sync/diff/report?format=markdown")
        c_cs, _, r_cs = _http_call(f"{base_url}/api/v1/system/compliance-summary")
        cs = json.loads(r_cs) if c_cs == 200 else {}
        ok = c_rep == 200 and "# 联邦同步快照差异对比简报" in r_rep.decode("utf-8") and c_cs == 200 and cs.get("schema_version") == 24
        return ok, f"rep={c_rep}, cs={c_cs}, ver={cs.get('schema_version')}"

    def check_tray_actions_includes_compliance():
        c, _, raw = _http_call(f"{base_url}/api/v1/system/tray-actions")
        acts = json.loads(raw).get("actions", []) if c == 200 else []
        ok = c == 200 and any(a.get("id") == "field_compliance" for a in acts)
        return ok, f"actions={len(acts)}"

    def check_mcp_27th_tool_compliance_summary():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_compliance_summary", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "quality" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_field_rule_delete_endpoint():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/cameras/field-rules",
            method="POST",
            body={"field_name": "临时删除测试字段", "rule_type": "required", "pattern_or_values": ""},
            headers=hdr,
        )
        rid = json.loads(r1).get("rule", {}).get("id") if c1 == 201 else None
        c2, _, _ = _http_call(f"{base_url}/api/v1/cameras/field-rules/{rid}", method="DELETE", headers=hdr)
        c3, _, _ = _http_call(f"{base_url}/api/v1/cameras/field-rules/{rid}", method="DELETE", headers=hdr)
        ok = c1 == 201 and c2 == 200 and c3 == 404
        return ok, f"create={c1}, del={c2}, del_again={c3}"

    def check_governance_snapshot_milestones_and_mcp_health():
        c1, _, r1 = _http_call(f"{base_url}/api/v1/system/governance-snapshot")
        c2, _, r2 = _http_call(f"{base_url}/api/v1/system/milestones")
        c3, _, r3 = _http_call(f"{base_url}/api/v1/mcp/health")
        d1 = json.loads(r1) if c1 == 200 else {}
        d2 = json.loads(r2) if c2 == 200 else {}
        d3 = json.loads(r3) if c3 == 200 else {}
        ok = (
            c1 == 200 and "compliance" in d1 and "federation" in d1
            and c2 == 200 and d2.get("endpoints_total") == 200 and d2.get("desktop_tabs") == 10
            and c3 == 200 and d3.get("tools_count") == 38 and d3.get("resources_count") == 5 and d3.get("prompts_count") == 3
        )
        return ok, f"snap={c1}, ms_eps={d2.get('endpoints_total')}, mcp_tools={d3.get('tools_count')}"

    def check_web_dashboard_v47_compliance_and_failover_cards():
        c, _, raw = _http_call(f"{base_url}/dashboard")
        txt = raw.decode("utf-8")
        ok = c == 200 and "kpi-compliance" in txt and "kpi-failover" in txt and "/api/v1/system/compliance-summary" in txt
        return ok, f"status={c}"

    def check_desktop_tab9_and_mcp_28th_tool():
        root = os.path.dirname(os.path.abspath(__file__))
        dw_txt = open(os.path.join(root, "desktop", "ops_dashboard_widgets.py"), encoding="utf-8").read()
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_milestone_release_summary", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = "class ComplianceAndRulesWidget" in dw_txt and c_call == 200 and "200" in r_call.decode("utf-8")
        return ok, f"tab9={'class ComplianceAndRulesWidget' in dw_txt}, tool28={c_call}"

    def check_grafana_v4_dashboard_and_new_prom_metrics():
        c1, _, r1 = _http_call(f"{base_url}/api/v1/observability/grafana/dashboard-v4?datasource_uid=prom-prod")
        dash = json.loads(r1).get("dashboard", {}) if c1 == 200 else {}
        c2, _, r2 = _http_call(f"{base_url}/metrics")
        mtxt = r2.decode("utf-8") if c2 == 200 else ""
        ok = (
            c1 == 200 and dash.get("version") == 4 and len(dash.get("panels", [])) == 9
            and c2 == 200 and "ops_ledger_quality_score" in mtxt and "ops_alert_escalations_total" in mtxt
        )
        return ok, f"dash={c1}(panels={len(dash.get('panels', []))}), metrics={c2}"

    def check_alert_escalation_rules_and_sla_trigger():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_ls, _, r_ls = _http_call(f"{base_url}/api/v1/alerts/escalation/rules")
        c_up, _, _ = _http_call(
            f"{base_url}/api/v1/alerts/escalation/rules",
            method="POST",
            body={"severity": "critical", "timeout_minutes": 10.0, "target_channel": "wuhan-ops-lead"},
            headers=hdr,
        )
        # 注入一条 critical firing 工单并用未来时间模拟超时 20 分钟触发升级
        _http_call(
            f"{base_url}/api/v1/webhooks/alertmanager",
            method="POST",
            body={"status": "firing", "alerts": [{"fingerprint": "fp-esc-smoke-1", "status": "firing", "labels": {"alertname": "InfraredHotspotCritical", "severity": "critical", "cabinet": "A1"}}]},
        )
        future_ts = time.time() + 1200.0
        c_ev, _, r_ev = _http_call(
            f"{base_url}/api/v1/alerts/escalation/evaluate",
            method="POST",
            body={"dry_run": False, "now_epoch": future_ts},
            headers=hdr,
        )
        c_log, _, r_log = _http_call(f"{base_url}/api/v1/alerts/escalation/logs?limit=10")
        ev = json.loads(r_ev) if c_ev == 200 else {}
        ok = c_ls == 200 and len(json.loads(r_ls).get("items", [])) >= 2 and c_up == 201 and c_ev == 200 and ev.get("escalated_count", 0) >= 1 and c_log == 200 and json.loads(r_log).get("total", 0) >= 1
        return ok, f"rules={c_ls}, up={c_up}, escalated={ev.get('escalated_count')}"

    def check_mcp_29th_tool_alert_escalation_status():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_alert_escalation_status", "arguments": {"limit": 5}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "wuhan-ops-lead" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_harmonyos_v48_client_methods_contract():
        root = os.path.dirname(os.path.abspath(__file__))
        txt = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "network", "OpsGovernanceClient.ets"), encoding="utf-8").read()
        ok = "getGovernanceSnapshot" in txt and "getMcpHealth" in txt and "listAlertEscalationLogs" in txt
        return ok, f"harmony_v48_ok={ok}"

    def check_escalation_scheduler_hot_config():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_on, _, r_on = _http_call(
            f"{base_url}/api/v1/alerts/escalation/scheduler",
            method="POST",
            body={"enabled": True, "interval_sec": 30.0, "run_now": True, "dry_run": True},
            headers=hdr,
        )
        c_get, _, r_get = _http_call(f"{base_url}/api/v1/alerts/escalation/scheduler")
        c_off, _, r_off = _http_call(
            f"{base_url}/api/v1/alerts/escalation/scheduler",
            method="POST",
            body={"enabled": False},
            headers=hdr,
        )
        ok = (
            c_on == 200 and json.loads(r_on).get("scheduler", {}).get("running") is True
            and c_get == 200 and json.loads(r_get).get("scheduler", {}).get("total_scans", 0) >= 1
            and c_off == 200 and json.loads(r_off).get("scheduler", {}).get("running") is False
        )
        return ok, f"on={c_on}, get={c_get}, off={c_off}"

    def check_alertmanager_rules_v4_yaml_and_json():
        c_y, _, r_y = _http_call(f"{base_url}/api/v1/observability/alertmanager/rules-v4?format=yaml")
        c_j, _, r_j = _http_call(f"{base_url}/api/v1/observability/alertmanager/rules-v4?format=json")
        ytxt = r_y.decode("utf-8") if c_y == 200 else ""
        jdata = json.loads(r_j) if c_j == 200 else {}
        ok = (
            c_y == 200 and "LedgerQualityScoreDegraded" in ytxt and "AlertTicketSlaEscalated" in ytxt
            and c_j == 200 and jdata.get("rules_count") == 7
        )
        return ok, f"yaml={c_y}, rules={jdata.get('rules_count')}"

    def check_web_dashboard_v49_grafana_and_escalation_drawer():
        c, _, raw = _http_call(f"{base_url}/dashboard")
        txt = raw.decode("utf-8")
        ok = c == 200 and "escalation-logs-drawer" in txt and "downloadGrafanaV4()" in txt and "/api/v1/alerts/escalation/logs" in txt
        return ok, f"status={c}"

    def check_mcp_30th_tool_escalation_scheduler():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_escalation_scheduler_status", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and "total_scans" in inner and "interval_sec" in inner
        return ok, f"status={c_call}, scans={inner.get('total_scans')}"

    def check_observability_stack_bundle_zip_export():
        c, hdrs, raw = _http_call(f"{base_url}/api/v1/observability/stack-bundle?ops_target=192.168.10.100:8765")
        import io as _io, zipfile as _zf
        if c != 200:
            return False, f"status={c}"
        names = set(_zf.ZipFile(_io.BytesIO(raw), "r").namelist())
        req_files = {"prometheus.yml", "alertmanager.yml", "alertmanager_rules_v4.yml", "grafana_dashboard_v4.json", "docker-compose.observability.yml", "SHA256SUMS.txt"}
        ok = req_files.issubset(names) and len({k.lower(): v for k, v in hdrs.items()}.get("x-bundle-sha256", "")) == 64
        return ok, f"files={len(names)}"

    def check_camera_lifecycle_timeline_aggregation():
        c, _, raw = _http_call(f"{base_url}/api/v1/cameras/1/timeline?limit=30")
        c404, _, _ = _http_call(f"{base_url}/api/v1/cameras/99999/timeline")
        d = json.loads(raw) if c == 200 else {}
        ok = c == 200 and d.get("counts", {}).get("timeline_events", 0) >= 1 and c404 == 404
        return ok, f"status={c}, events={d.get('counts', {}).get('timeline_events')}, not_found={c404}"

    def check_mcp_31st_tool_camera_timeline():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_camera_lifecycle_timeline", "arguments": {"camera_id": 1, "limit": 10}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "timeline" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_v50_release_overview_doc_and_harmony():
        root = os.path.dirname(os.path.abspath(__file__))
        doc_ok = os.path.exists(os.path.join(root, "docs", "V5_0_0_RELEASE_OVERVIEW.md"))
        ets_txt = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "network", "OpsGovernanceClient.ets"), encoding="utf-8").read()
        ok = doc_ok and "getCameraLifecycleTimeline" in ets_txt
        return ok, f"doc={doc_ok}, harmony={'getCameraLifecycleTimeline' in ets_txt}"

    def check_oncall_roster_day_night_and_crud():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_d, _, r_d = _http_call(f"{base_url}/api/v1/oncall/shifts?hour=10")
        c_n, _, r_n = _http_call(f"{base_url}/api/v1/oncall/shifts?hour=2")
        c_add, _, r_add = _http_call(
            f"{base_url}/api/v1/oncall/shifts",
            method="POST",
            body={"shift_name": "临时演练班", "oncall_actor": "operator", "channel_name": "drill-im", "start_hour": 14, "end_hour": 18},
            headers=hdr,
        )
        sid = json.loads(r_add).get("shift", {}).get("id") if c_add == 201 else None
        c_del, _, _ = _http_call(f"{base_url}/api/v1/oncall/shifts/{sid}", method="DELETE", headers=hdr)
        ok = (
            c_d == 200 and json.loads(r_d).get("active_shift", {}).get("shift_name") == "白班值守"
            and c_n == 200 and json.loads(r_n).get("active_shift", {}).get("shift_name") == "夜班值守"
            and c_add == 201 and c_del == 200
        )
        return ok, f"day={c_d}, night={c_n}, add={c_add}, del={c_del}"

    def check_firmware_audit_record_drift_and_csv():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_rec, _, r_rec = _http_call(
            f"{base_url}/api/v1/cameras/firmware-audit",
            method="POST",
            body={"items": [
                {"camera_id": 1, "firmware_version": "V5.7.12", "target_version": "V5.7.12", "config_sha256": "aaa", "baseline_sha256": "aaa"},
                {"camera_id": 2, "firmware_version": "V5.6.0", "target_version": "V5.7.12", "config_sha256": "bbb", "baseline_sha256": "ccc"},
            ]},
            headers=hdr,
        )
        c_rep, _, r_rep = _http_call(f"{base_url}/api/v1/cameras/firmware-audit")
        c_csv, _, r_csv = _http_call(f"{base_url}/api/v1/cameras/firmware-audit/export/csv")
        rep_d = json.loads(r_rep) if c_rep == 200 else {}
        ok = (
            c_rec == 200 and json.loads(r_rec).get("saved_count") == 2
            and c_rep == 200 and rep_d.get("compliant_count") == 1 and rep_d.get("outdated_count") == 1 and rep_d.get("config_drift_count") == 1
            and c_csv == 200 and r_csv.startswith(b"\xef\xbb\xbf") and "V5.7.12" in r_csv.decode("utf-8-sig")
        )
        return ok, f"rec={c_rec}, compliant={rep_d.get('compliant_count')}, outdated={rep_d.get('outdated_count')}"

    def check_web_dashboard_v51_oncall_fw_card():
        c, _, raw = _http_call(f"{base_url}/dashboard")
        txt = raw.decode("utf-8")
        ok = c == 200 and "kpi-oncall-fw" in txt and "/api/v1/oncall/shifts" in txt and "/api/v1/cameras/firmware-audit" in txt
        return ok, f"status={c}"

    def check_mcp_32nd_tool_oncall_firmware_overview():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_oncall_and_firmware_overview", "arguments": {"hour": 22}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and inner.get("oncall", {}).get("active_shift", {}).get("shift_name") == "夜班值守" and "compliance_rate_pct" in inner.get("firmware", {})
        return ok, f"status={c_call}, shift={inner.get('oncall', {}).get('active_shift', {}).get('shift_name')}"

    def check_oncall_route_preview_and_dry_dispatch():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_p, _, r_p = _http_call(f"{base_url}/api/v1/oncall/route-preview?hour=10&severity=critical")
        c_d, _, r_d = _http_call(
            f"{base_url}/api/v1/oncall/dispatch",
            method="POST",
            body={"hour": 22, "severity": "warning", "message": "夜班测试告警", "dry_run": True},
            headers=hdr,
        )
        dp = json.loads(r_p) if c_p == 200 else {}
        dd = json.loads(r_d) if c_d == 200 else {}
        ok = (
            c_p == 200 and dp.get("oncall_actor") == "operator" and "@operator" in dp.get("mention_prefix", "")
            and c_d == 200 and dd.get("dry_run") is True and "@admin" in dd.get("enriched_message", "")
        )
        return ok, f"preview={c_p}(actor={dp.get('oncall_actor')}), dispatch={c_d}"

    def check_firmware_drift_tickets_and_upgrade_plan():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_tk, _, r_tk = _http_call(f"{base_url}/api/v1/cameras/firmware-audit/tickets", method="POST", body={"dry_run": False}, headers=hdr)
        c_pj, _, r_pj = _http_call(f"{base_url}/api/v1/cameras/firmware-audit/upgrade-plan?format=json")
        c_pm, _, r_pm = _http_call(f"{base_url}/api/v1/cameras/firmware-audit/upgrade-plan?format=markdown")
        dtk = json.loads(r_tk) if c_tk == 200 else {}
        dpj = json.loads(r_pj) if c_pj == 200 else {}
        ok = (
            c_tk == 200 and dtk.get("created_or_updated", 0) >= 1
            and c_pj == 200 and dpj.get("batches_count", 0) >= 1
            and c_pm == 200 and "# 摄像头固件与配置基线升级整改计划草稿" in r_pm.decode("utf-8")
        )
        return ok, f"tickets={dtk.get('created_or_updated')}, batches={dpj.get('batches_count')}"

    def check_mcp_33rd_tool_firmware_upgrade_plan():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_firmware_upgrade_plan", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "batches_count" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_harmonyos_v52_oncall_fw_tabs_contract():
        root = os.path.dirname(os.path.abspath(__file__))
        tabs_txt = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "MainTabsPage.ets"), encoding="utf-8").read()
        cli_txt = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "network", "OpsGovernanceClient.ets"), encoding="utf-8").read()
        ok = "oncallAndFwSummary" in tabs_txt and "getOncallRoutePreview" in cli_txt and "getFirmwareUpgradePlan" in cli_txt
        return ok, f"harmony_v52_ok={ok}"

    def check_firmware_plan_schedule_maintenance_and_idempotency():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/cameras/firmware-audit/schedule-maintenance",
            method="POST",
            body={"auto_silence": True, "dry_run": False},
            headers=hdr,
        )
        c2, _, r2 = _http_call(
            f"{base_url}/api/v1/cameras/firmware-audit/schedule-maintenance",
            method="POST",
            body={"auto_silence": True, "dry_run": False},
            headers=hdr,
        )
        d1 = json.loads(r1) if c1 == 200 else {}
        d2 = json.loads(r2) if c2 == 200 else {}
        ok = c1 == 200 and d1.get("created_count", 0) >= 1 and c2 == 200 and d2.get("created_count") == 0 and d2.get("skipped_count", 0) >= 1
        return ok, f"first_created={d1.get('created_count')}, second_skipped={d2.get('skipped_count')}"

    def check_oncall_summary_and_desktop_10_tabs():
        c1, _, r1 = _http_call(f"{base_url}/api/v1/oncall/summary?hour=10")
        c2, _, r2 = _http_call(f"{base_url}/api/v1/system/desktop-tabs")
        d1 = json.loads(r1) if c1 == 200 else {}
        d2 = json.loads(r2) if c2 == 200 else {}
        root = os.path.dirname(os.path.abspath(__file__))
        dw_txt = open(os.path.join(root, "desktop", "ops_dashboard_widgets.py"), encoding="utf-8").read()
        ok = (
            c1 == 200 and d1.get("oncall_actor") == "operator"
            and c2 == 200 and d2.get("total") == 10
            and "class OncallAndFirmwareWidget" in dw_txt
        )
        return ok, f"actor={d1.get('oncall_actor')}, tabs={d2.get('total')}"

    def check_web_dashboard_v53_firmware_plan_drawer():
        c, _, raw = _http_call(f"{base_url}/dashboard")
        txt = raw.decode("utf-8")
        ok = c == 200 and "firmware-plan-drawer" in txt and "openFirmwarePlanDrawer()" in txt and "/api/v1/cameras/firmware-audit/upgrade-plan" in txt
        return ok, f"status={c}"

    def check_mcp_34th_tool_oncall_routing_summary():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_oncall_routing_summary", "arguments": {"hour": 10}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "upgrade_plan_batches" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_ops_report_archives_create_search_get():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c1, _, r1 = _http_call(
            f"{base_url}/api/v1/reports/archives",
            method="POST",
            body={"report_type": "ops_digest", "period_label": "2026-W51"},
            headers=hdr,
        )
        aid = json.loads(r1).get("archive", {}).get("id") if c1 == 201 else None
        c2, _, r2 = _http_call(f"{base_url}/api/v1/reports/archives?report_type=ops_digest&q=2026-W51")
        c3, _, r3 = _http_call(f"{base_url}/api/v1/reports/archives/{aid}")
        ok = (
            c1 == 201 and aid is not None
            and c2 == 200 and json.loads(r2).get("total", 0) >= 1
            and c3 == 200 and len(json.loads(r3).get("archive", {}).get("sha256", "")) == 64
        )
        return ok, f"create={c1}(id={aid}), search={c2}, get={c3}"

    def check_camera_tags_batch_probe_and_csv():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_b, _, r_b = _http_call(
            f"{base_url}/api/v1/cameras/tags/batch",
            method="POST",
            body={"camera_ids": [1, 3], "tags": ["重点测温", "主变区"], "mode": "add"},
            headers=hdr,
        )
        c_ls, _, r_ls = _http_call(f"{base_url}/api/v1/cameras/tags?tag={urllib.parse.quote('重点测温')}")
        c_pr, _, r_pr = _http_call(
            f"{base_url}/api/v1/cameras/tags/{urllib.parse.quote('重点测温')}/probe",
            method="POST",
            body={"ports": [554], "timeout_sec": 0.05, "apply_status": False},
            headers=hdr,
        )
        c_csv, _, r_csv = _http_call(f"{base_url}/api/v1/cameras/tags/{urllib.parse.quote('重点测温')}/export/csv")
        ok = (
            c_b == 200 and json.loads(r_b).get("affected_cameras") == 2
            and c_ls == 200 and len(json.loads(r_ls).get("matched_cameras", [])) == 2
            and c_pr == 200 and json.loads(r_pr).get("total_probed") == 2
            and c_csv == 200 and r_csv.startswith(b"\xef\xbb\xbf") and "重点测温" in r_csv.decode("utf-8-sig")
        )
        return ok, f"batch={c_b}, ls={c_ls}, probe={c_pr}, csv={c_csv}"

    def check_mcp_35th_tool_tags_and_archives():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_tags_and_archives_summary", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        inner = json.loads(json.loads(r_call.decode("utf-8"))["result"]["content"][0]["text"]) if c_call == 200 else {}
        ok = c_call == 200 and inner.get("total_tags", 0) >= 2 and inner.get("recent_archives_count", 0) >= 1
        return ok, f"status={c_call}, tags={inner.get('total_tags')}, archives={inner.get('recent_archives_count')}"

    def check_harmonyos_v54_maintenance_fw_button_contract():
        root = os.path.dirname(os.path.abspath(__file__))
        mc_txt = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "pages", "MaintenanceCalendarPage.ets"), encoding="utf-8").read()
        cli_txt = open(os.path.join(root, "harmonyos", "entry", "src", "main", "ets", "network", "OpsGovernanceClient.ets"), encoding="utf-8").read()
        ok = "scheduleFromFirmwarePlan" in mc_txt and "scheduleFirmwareMaintenance" in cli_txt and "listReportArchives" in cli_txt and "listCameraTags" in cli_txt
        return ok, f"harmony_v54_ok={ok}"

    def check_report_archive_scheduler_and_delete():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_run, _, r_run = _http_call(
            f"{base_url}/api/v1/reports/archives/scheduler",
            method="POST",
            body={"enabled": False, "report_type": "ops_digest", "keep_archives": 20, "run_now": True},
            headers=hdr,
        )
        c_st, _, r_st = _http_call(f"{base_url}/api/v1/reports/archives/scheduler")
        aid = json.loads(r_run).get("run_now_result", {}).get("archive", {}).get("id") if c_run == 200 else None
        c_del, _, _ = _http_call(f"{base_url}/api/v1/reports/archives/{aid}", method="DELETE", headers=hdr)
        ok = (
            c_run == 200 and aid is not None
            and c_st == 200 and json.loads(r_st).get("scheduler", {}).get("total_runs", 0) >= 1
            and c_del == 200
        )
        return ok, f"run={c_run}(id={aid}), st={c_st}, del={c_del}"

    def check_web_dashboard_v55_archives_drawer_and_tag_filter():
        c, _, raw = _http_call(f"{base_url}/dashboard")
        txt = raw.decode("utf-8")
        ok = (
            c == 200
            and "report-archives-drawer" in txt
            and "cam-tag-filter" in txt
            and "openReportArchivesDrawer()" in txt
            and "/api/v1/cameras/tags" in txt
        )
        return ok, f"status={c}"

    def check_p400_grand_signoff_endpoint_and_doc():
        c, _, raw = _http_call(f"{base_url}/api/v1/system/p400-signoff")
        d = json.loads(raw) if c == 200 else {}
        root = os.path.dirname(os.path.abspath(__file__))
        doc_ok = os.path.exists(os.path.join(root, "docs", "P400_GRAND_MILESTONE_SIGNOFF.md"))
        ok = (
            c == 200 and d.get("phases_completed") == 400 and d.get("endpoints_total") == 200
            and d.get("mcp_tools") == 38 and len(d.get("schedulers", {})) == 5 and doc_ok
        )
        return ok, f"status={c}, phases={d.get('phases_completed')}, doc={doc_ok}"

    def check_mcp_36th_tool_p400_signoff():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_p400_milestone_signoff", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "P1-P400-V5.5.0-GRAND-SIGNOFF" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_runbook_auto_triggers_crud_and_evaluate():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_ls, _, r_ls = _http_call(f"{base_url}/api/v1/runbooks/auto-triggers")
        c_add, _, r_add = _http_call(
            f"{base_url}/api/v1/runbooks/auto-triggers",
            method="POST",
            body={"rule_name": "烟测自动排障规则", "alertname_pattern": "InfraredHotspot", "severity": "critical"},
            headers=hdr,
        )
        rid_num = json.loads(r_add).get("rule", {}).get("id") if c_add == 201 else None
        c_ev, _, r_ev = _http_call(
            f"{base_url}/api/v1/runbooks/auto-triggers/evaluate",
            method="POST",
            body={"dry_run": False},
            headers=hdr,
        )
        c_del, _, _ = _http_call(f"{base_url}/api/v1/runbooks/auto-triggers/{rid_num}", method="DELETE", headers=hdr)
        ev_d = json.loads(r_ev) if c_ev == 200 else {}
        ok = c_ls == 200 and len(json.loads(r_ls).get("items", [])) >= 2 and c_add == 201 and c_ev == 200 and ev_d.get("triggered_count", 0) >= 1 and c_del == 200
        return ok, f"ls={c_ls}, add={c_add}, triggered={ev_d.get('triggered_count')}, del={c_del}"

    def check_cabinet_sla_mttr_all_formats():
        c_j, _, r_j = _http_call(f"{base_url}/api/v1/reports/cabinet-sla?format=json")
        c_m, _, r_m = _http_call(f"{base_url}/api/v1/reports/cabinet-sla?format=markdown")
        c_c, _, r_c = _http_call(f"{base_url}/api/v1/reports/cabinet-sla?format=csv")
        dj = json.loads(r_j) if c_j == 200 else {}
        ok = (
            c_j == 200 and dj.get("cabinet_count", 0) >= 2
            and c_m == 200 and "# 汇集屏柜 SLA 可用率与工单 MTTR 统计报表" in r_m.decode("utf-8")
            and c_c == 200 and r_c.startswith(b"\xef\xbb\xbf")
        )
        return ok, f"json={c_j}(cabs={dj.get('cabinet_count')}), md={c_m}, csv={c_c}"

    def check_system_schedulers_and_web_sla_drawer():
        c_s, _, r_s = _http_call(f"{base_url}/api/v1/system/schedulers")
        c_w, _, r_w = _http_call(f"{base_url}/dashboard")
        ds = json.loads(r_s) if c_s == 200 else {}
        wtxt = r_w.decode("utf-8") if c_w == 200 else ""
        ok = c_s == 200 and ds.get("total_schedulers") == 5 and c_w == 200 and "cabinet-sla-drawer" in wtxt and "openCabinetSlaDrawer()" in wtxt
        return ok, f"scheds={ds.get('total_schedulers')}, web={c_w}"

    def check_mcp_37th_tool_cabinet_sla_mttr():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_cabinet_sla_mttr_report", "arguments": {}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        ok = c_call == 200 and "overall_availability_pct" in r_call.decode("utf-8")
        return ok, f"status={c_call}"

    def check_scheduler_profiles_and_batch_orchestration():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_p, _, r_p = _http_call(f"{base_url}/api/v1/system/schedulers/profiles")
        c_on, _, r_on = _http_call(
            f"{base_url}/api/v1/system/schedulers/apply-profile",
            method="POST",
            body={"profile": "maintenance_quiet", "dry_run": False},
            headers=hdr,
        )
        c_off, _, r_off = _http_call(
            f"{base_url}/api/v1/system/schedulers/apply-profile",
            method="POST",
            body={"profile": "all_paused", "dry_run": False},
            headers=hdr,
        )
        ok = (
            c_p == 200 and json.loads(r_p).get("total") == 4
            and c_on == 200 and json.loads(r_on).get("running_count") == 2
            and c_off == 200 and json.loads(r_off).get("running_count") == 0
        )
        return ok, f"profiles={c_p}, quiet={c_on}, paused={c_off}"

    def check_periodic_ops_report_and_archive():
        hdr = {"Authorization": f"Bearer {admin_token}"}
        c_w, _, r_w = _http_call(f"{base_url}/api/v1/reports/periodic?period=weekly&format=markdown")
        c_s, _, r_s = _http_call(f"{base_url}/api/v1/reports/periodic/summary?period=monthly")
        c_a, _, r_a = _http_call(
            f"{base_url}/api/v1/reports/periodic/archive",
            method="POST",
            body={"period": "weekly"},
            headers=hdr,
        )
        ok = (
            c_w == 200 and "全站运维周报" in r_w.decode("utf-8")
            and c_s == 200 and json.loads(r_s).get("period") == "monthly"
            and c_a == 201 and json.loads(r_a).get("archive", {}).get("id", 0) >= 1
        )
        return ok, f"weekly_md={c_w}, summary={c_s}, archive={c_a}"

    def check_cabinet_prom_metrics_and_200_endpoints_signoff():
        c_m, _, r_m = _http_call(f"{base_url}/metrics")
        mtxt = r_m.decode("utf-8") if c_m == 200 else ""
        c_cs, _, r_cs = _http_call(f"{base_url}/api/v1/observability/metrics/cabinet-summary")
        c_so, _, r_so = _http_call(f"{base_url}/api/v1/system/200-endpoints-signoff")
        c_st, _, r_st = _http_call(f"{base_url}/api/v1/system/endpoints/stats")
        c_mc, _, r_mc = _http_call(f"{base_url}/api/v1/mcp/tools/catalog")
        so = json.loads(r_so) if c_so == 200 else {}
        st = json.loads(r_st) if c_st == 200 else {}
        mc = json.loads(r_mc) if c_mc == 200 else {}
        ok = (
            c_m == 200 and "ops_cabinet_availability_percent" in mtxt and "ops_cabinet_mttr_minutes" in mtxt and "ops_schedulers_running_total" in mtxt
            and c_cs == 200 and "overall_availability_pct" in json.loads(r_cs)
            and c_so == 200 and so.get("signoff_code") == "V5.7.0-200-ENDPOINTS-MILESTONE"
            and c_st == 200 and st.get("total") == 200
            and c_mc == 200 and mc.get("total") == 38
        )
        return ok, f"metrics={c_m}, signoff={c_so}, eps={st.get('total')}, mcp={mc.get('total')}"

    def check_mcp_38th_tool_periodic_ops_summary():
        _, hdrs, _ = _http_call(f"{base_url}/mcp", method="POST", body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        sid = {k.lower(): v for k, v in hdrs.items()}.get("mcp-session-id", "")
        c_call, _, r_call = _http_call(
            f"{base_url}/mcp",
            method="POST",
            body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_periodic_ops_report_summary", "arguments": {"period": "weekly"}}},
            headers={"Mcp-Session-Id": sid},
        )
        _http_call(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
        root = os.path.dirname(os.path.abspath(__file__))
        doc_ok = os.path.exists(os.path.join(root, "docs", "V5_7_0_200_ENDPOINTS_SIGNOFF.md"))
        ok = c_call == 200 and "sla_and_mttr" in r_call.decode("utf-8") and doc_ok
        return ok, f"status={c_call}, doc={doc_ok}"

    for name, fn in (
        ("readyz_and_security_headers", check_readyz),
        ("origin_dns_rebinding_guard", check_origin_block),
        ("governance_45_endpoints_contract", check_governance_45_endpoints),
        ("prometheus_ir_metrics_exposition", check_prometheus_metrics),
        ("camera_template_remark_tail_rule", check_template_remark_tail),
        ("admin_auth_and_ledger_import_tx", check_admin_login_and_auth_import),
        ("security_audit_logs_recorded", check_audit_log_recorded),
        ("mcp_initialize_session", check_mcp_init),
        ("mcp_sse_ir_hotspot_tool", check_mcp_sse_tool),
        ("mcp_session_teardown", check_mcp_teardown),
        ("ir_capture_failure_diagnostics", check_ir_capture_diagnostics),
        ("sqlite_wal_meta_checksum", check_sqlite_meta),
        ("sanitized_backup_export_verify", check_sanitized_backup_export),
        ("camera_and_kb_crud_lifecycle", check_camera_and_kb_crud),
        ("ir_samples_thresholds_history", check_ir_samples_and_thresholds),
        ("governance_policy_and_internal_smoke", check_internal_governance_smoke_and_policy),
        ("sqlite_wal_mixed_concurrency_stress", check_wal_mixed_concurrency),
        ("rc_docs_and_packaging_manifest", check_rc_packaging_and_docs),
        ("win_autostart_and_atomic_config", check_autostart_and_config_atomic_store),
        ("subprocess_headless_live_launch", check_real_subprocess_headless_launch),
        ("legacy_v42_sqlite_lossless_migration", check_legacy_v42_sqlite_migration),
        ("mcp_malformed_and_ttl_expiry_resilience", check_mcp_error_frames_and_ttl_gc),
        ("harmonyos_netops_offline_store_contract", check_harmonyos_netops_offline_contract),
        ("ga_release_manifest_sha256_verify", check_ga_release_manifest_integrity),
        ("red_team_security_penetration_audit", check_red_team_security_penetration_audit),
        ("final_p248_signoff_artifacts_present", check_final_p248_signoff_artifacts),
        ("ir_capture_adapter_and_circuit_breaker", check_ir_capture_adapter_and_breaker),
        ("sse_realtime_alert_hub_and_replay", check_sse_realtime_alert_hub_and_replay),
        ("multi_node_federation_and_ssrf_guard", check_multi_node_federation_and_ssrf_guard),
        ("harmonyos_sse_alert_stream_contract", check_harmonyos_sse_alert_stream_contract),
        ("patrol_scheduler_and_daily_reports", check_patrol_run_and_daily_reports),
        ("alertmanager_webhook_and_ticket_ack", check_alertmanager_webhook_and_ticket_ack),
        ("alert_silence_window_suppression", check_alert_silence_window_suppression),
        ("windows_service_installer_script", check_windows_service_installer_script),
        ("storage_retention_status_and_cleanup", check_storage_retention_status_and_cleanup),
        ("patrol_latest_report_and_silence_delete", check_patrol_latest_report_and_silence_delete),
        ("prometheus_v28_metrics_and_grafana_v3", check_prometheus_v28_metrics_and_grafana_v3),
        ("harmonyos_patrol_ticket_page_contract", check_harmonyos_patrol_ticket_page_contract),
        ("runbook_automation_workflow", check_runbook_automation_workflow),
        ("encrypted_offline_sync_and_tamper_guard", check_encrypted_offline_sync_and_tamper_guard),
        ("local_web_readonly_dashboard", check_local_web_readonly_dashboard),
        ("mcp_11_tools_registered", check_mcp_11_tools_registered),
        ("rbac_viewer_operator_admin_isolation", check_rbac_viewer_operator_admin_isolation),
        ("lan_tls_https_live_handshake", check_lan_tls_https_live_handshake),
        ("site_health_check_and_support_bundle", check_site_health_check_and_support_bundle),
        ("v30_mcp_site_health_tool", check_v30_mcp_site_health_tool),
        ("rbac_bruteforce_lockout_and_unlock", check_rbac_bruteforce_lockout_and_unlock),
        ("mcp_resources_list_and_read", check_mcp_resources_list_and_read),
        ("mcp_prompts_list_and_get", check_mcp_prompts_list_and_get),
        ("web_dashboard_v31_health_and_search", check_web_dashboard_v31_health_and_search),
        ("persistent_audit_filter_and_csv_export", check_persistent_audit_filter_and_csv_export),
        ("patrol_scheduler_live_hot_configure", check_patrol_scheduler_live_hot_configure),
        ("mcp_13th_tool_patrol_scheduler", check_mcp_13th_tool_patrol_scheduler),
        ("harmonyos_mcp_assistant_page_contract", check_harmonyos_mcp_assistant_page_contract),
        ("outbound_notifier_ssrf_ratelimit_and_outbox", check_outbound_notifier_ssrf_ratelimit_and_outbox),
        ("auto_backup_scheduler_rolling_retention", check_auto_backup_scheduler_rolling_retention),
        ("web_dashboard_v33_patrol_and_audit_drawers", check_web_dashboard_v33_patrol_and_audit_drawers),
        ("mcp_14th_tool_backup_scheduler", check_mcp_14th_tool_backup_scheduler),
        ("alert_hub_to_outbound_bridge_control", check_alert_hub_to_outbound_bridge_control),
        ("cameras_and_hotspots_csv_batch_export", check_cameras_and_hotspots_csv_batch_export),
        ("cabinet_summary_multi_format_report", check_cabinet_summary_multi_format_report),
        ("mcp_15th_tool_cabinet_summary", check_mcp_15th_tool_cabinet_summary),
        ("ir_temperature_trends_and_patrol_compare", check_ir_temperature_trends_and_patrol_compare),
        ("system_config_preflight_and_overview", check_system_config_preflight_and_overview),
        ("mcp_session_prune_and_16th_tool", check_mcp_session_prune_and_16th_tool),
        ("p300_century_installer_and_harmony_tabs", check_p300_century_installer_and_harmony_tabs),
        ("kb_ranked_multi_keyword_search", check_kb_ranked_multi_keyword_search),
        ("maintenance_window_auto_silence_lifecycle", check_maintenance_window_auto_silence_lifecycle),
        ("mcp_17th_tool_maintenance_windows", check_mcp_17th_tool_maintenance_windows),
        ("harmonyos_maintenance_calendar_page", check_harmonyos_maintenance_calendar_page),
        ("shift_handover_inherit_and_ack", check_shift_handover_inherit_and_ack),
        ("batch_camera_probe_and_status_sync", check_batch_camera_probe_and_status_sync),
        ("ui_preferences_atomic_persistence", check_ui_preferences_atomic_persistence),
        ("mcp_18th_tool_shift_handover", check_mcp_18th_tool_shift_handover),
        ("federation_sync_scheduler_and_snapshots", check_federation_sync_scheduler_and_snapshots),
        ("chunked_backup_export_and_reassemble", check_chunked_backup_export_and_reassemble),
        ("mcp_19th_tool_federation_sync", check_mcp_19th_tool_federation_sync),
        ("desktop_tab8_handover_widget_present", check_desktop_tab8_handover_widget_present),
        ("sync_diff_preview_without_mutation", check_sync_diff_preview_without_mutation),
        ("thermal_profiles_list_and_apply", check_thermal_profiles_list_and_apply),
        ("ops_digest_report_and_export", check_ops_digest_report_and_export),
        ("mcp_20th_tool_thermal_profiles", check_mcp_20th_tool_thermal_profiles),
        ("ledger_revision_and_rollback", check_ledger_revision_and_rollback),
        ("federation_sync_merge_and_receipt", check_federation_sync_merge_and_receipt),
        ("ops_digest_summary_endpoint", check_ops_digest_summary_endpoint),
        ("mcp_21st_tool_ledger_revisions", check_mcp_21st_tool_ledger_revisions),
        ("sync_preview_session_and_apply", check_sync_preview_session_and_apply),
        ("cabinet_threshold_override_and_remove", check_cabinet_threshold_override_and_remove),
        ("chunked_resume_inspect_and_patch", check_chunked_resume_inspect_and_patch),
        ("mcp_22nd_tool_cabinet_overrides", check_mcp_22nd_tool_cabinet_overrides),
        ("federation_failover_plan_scoring", check_federation_failover_plan_scoring),
        ("ledger_quality_audit_and_tray_actions", check_ledger_quality_audit_and_tray_actions),
        ("mcp_23rd_tool_quality_audit", check_mcp_23rd_tool_quality_audit),
        ("v42_docs_and_spec_sync", check_v42_docs_and_spec_sync),
        ("quality_remediation_json_and_csv", check_quality_remediation_json_and_csv),
        ("failover_evaluate_and_events_history", check_failover_evaluate_and_events_history),
        ("system_migrations_endpoint", check_system_migrations_endpoint),
        ("mcp_24th_tool_failover_history", check_mcp_24th_tool_failover_history),
        ("qa_remediation_dry_run_and_apply", check_qa_remediation_dry_run_and_apply),
        ("federation_sync_trends_and_cap_matrix", check_federation_sync_trends_and_cap_matrix),
        ("chunked_resume_states_persistence", check_chunked_resume_states_persistence),
        ("mcp_25th_tool_federation_trends", check_mcp_25th_tool_federation_trends),
        ("ledger_field_rules_and_validation", check_ledger_field_rules_and_validation),
        ("federation_sync_diff_insufficient_or_ok", check_federation_sync_diff_insufficient_or_ok),
        ("mcp_26th_tool_validate_field_rules", check_mcp_26th_tool_validate_field_rules),
        ("harmonyos_main_tabs_qa_fed_contract", check_harmonyos_main_tabs_qa_fed_contract),
        ("field_rules_remediate_dry_run_and_apply", check_field_rules_remediate_dry_run_and_apply),
        ("federation_diff_report_and_compliance_summary", check_federation_diff_report_and_compliance_summary),
        ("tray_actions_includes_compliance", check_tray_actions_includes_compliance),
        ("mcp_27th_tool_compliance_summary", check_mcp_27th_tool_compliance_summary),
        ("field_rule_delete_endpoint", check_field_rule_delete_endpoint),
        ("governance_snapshot_milestones_and_mcp_health", check_governance_snapshot_milestones_and_mcp_health),
        ("web_dashboard_v47_compliance_and_failover_cards", check_web_dashboard_v47_compliance_and_failover_cards),
        ("desktop_tab9_and_mcp_28th_tool", check_desktop_tab9_and_mcp_28th_tool),
        ("grafana_v4_dashboard_and_new_prom_metrics", check_grafana_v4_dashboard_and_new_prom_metrics),
        ("alert_escalation_rules_and_sla_trigger", check_alert_escalation_rules_and_sla_trigger),
        ("mcp_29th_tool_alert_escalation_status", check_mcp_29th_tool_alert_escalation_status),
        ("harmonyos_v48_client_methods_contract", check_harmonyos_v48_client_methods_contract),
        ("escalation_scheduler_hot_config", check_escalation_scheduler_hot_config),
        ("alertmanager_rules_v4_yaml_and_json", check_alertmanager_rules_v4_yaml_and_json),
        ("web_dashboard_v49_grafana_and_escalation_drawer", check_web_dashboard_v49_grafana_and_escalation_drawer),
        ("mcp_30th_tool_escalation_scheduler", check_mcp_30th_tool_escalation_scheduler),
        ("observability_stack_bundle_zip_export", check_observability_stack_bundle_zip_export),
        ("camera_lifecycle_timeline_aggregation", check_camera_lifecycle_timeline_aggregation),
        ("mcp_31st_tool_camera_timeline", check_mcp_31st_tool_camera_timeline),
        ("v50_release_overview_doc_and_harmony", check_v50_release_overview_doc_and_harmony),
        ("oncall_roster_day_night_and_crud", check_oncall_roster_day_night_and_crud),
        ("firmware_audit_record_drift_and_csv", check_firmware_audit_record_drift_and_csv),
        ("web_dashboard_v51_oncall_fw_card", check_web_dashboard_v51_oncall_fw_card),
        ("mcp_32nd_tool_oncall_firmware_overview", check_mcp_32nd_tool_oncall_firmware_overview),
        ("oncall_route_preview_and_dry_dispatch", check_oncall_route_preview_and_dry_dispatch),
        ("firmware_drift_tickets_and_upgrade_plan", check_firmware_drift_tickets_and_upgrade_plan),
        ("mcp_33rd_tool_firmware_upgrade_plan", check_mcp_33rd_tool_firmware_upgrade_plan),
        ("harmonyos_v52_oncall_fw_tabs_contract", check_harmonyos_v52_oncall_fw_tabs_contract),
        ("firmware_plan_schedule_maintenance_and_idempotency", check_firmware_plan_schedule_maintenance_and_idempotency),
        ("oncall_summary_and_desktop_10_tabs", check_oncall_summary_and_desktop_10_tabs),
        ("web_dashboard_v53_firmware_plan_drawer", check_web_dashboard_v53_firmware_plan_drawer),
        ("mcp_34th_tool_oncall_routing_summary", check_mcp_34th_tool_oncall_routing_summary),
        ("ops_report_archives_create_search_get", check_ops_report_archives_create_search_get),
        ("camera_tags_batch_probe_and_csv", check_camera_tags_batch_probe_and_csv),
        ("mcp_35th_tool_tags_and_archives", check_mcp_35th_tool_tags_and_archives),
        ("harmonyos_v54_maintenance_fw_button_contract", check_harmonyos_v54_maintenance_fw_button_contract),
        ("report_archive_scheduler_and_delete", check_report_archive_scheduler_and_delete),
        ("web_dashboard_v55_archives_drawer_and_tag_filter", check_web_dashboard_v55_archives_drawer_and_tag_filter),
        ("p400_grand_signoff_endpoint_and_doc", check_p400_grand_signoff_endpoint_and_doc),
        ("mcp_36th_tool_p400_signoff", check_mcp_36th_tool_p400_signoff),
        ("runbook_auto_triggers_crud_and_evaluate", check_runbook_auto_triggers_crud_and_evaluate),
        ("cabinet_sla_mttr_all_formats", check_cabinet_sla_mttr_all_formats),
        ("system_schedulers_and_web_sla_drawer", check_system_schedulers_and_web_sla_drawer),
        ("mcp_37th_tool_cabinet_sla_mttr", check_mcp_37th_tool_cabinet_sla_mttr),
        ("scheduler_profiles_and_batch_orchestration", check_scheduler_profiles_and_batch_orchestration),
        ("periodic_ops_report_and_archive", check_periodic_ops_report_and_archive),
        ("cabinet_prom_metrics_and_200_endpoints_signoff", check_cabinet_prom_metrics_and_200_endpoints_signoff),
        ("mcp_38th_tool_periodic_ops_summary", check_mcp_38th_tool_periodic_ops_summary),
    ):
        record(name, fn)

    return {
        "gate_passed": all(c.passed for c in checks),
        "passed_count": sum(1 for c in checks if c.passed),
        "total_count": len(checks),
        "checks": [asdict(c) for c in checks],
    }


def run_self_hosted_smoke_gate() -> Dict[str, Any]:
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    tmp_bak_dir = tempfile.mkdtemp(prefix="smoke_autobak_")
    server = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy(), backup_dir=tmp_bak_dir)
    host, port = server.server_address
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        return run_smoke_gate(f"http://{host}:{port}")
    finally:
        server.shutdown()
        server.server_close()
        repo.close()
        import shutil
        shutil.rmtree(tmp_bak_dir, ignore_errors=True)


if __name__ == "__main__":
    report = run_self_hosted_smoke_gate()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["gate_passed"] else 1)
