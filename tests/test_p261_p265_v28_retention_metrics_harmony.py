"""P261–P265: v2.8.0 快照/巡检滚动清理防爆盘、Prometheus/Grafana v3 联动、64 端点与 38 项门禁回归"""
from __future__ import annotations

from tests.accounts import create_test_server, fixture_secret

import json
import os
import tempfile
import threading
import time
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


def test_p261_snapshot_age_and_quota_rolling_cleanup_with_dry_run():
    with tempfile.TemporaryDirectory(prefix="ret_snap_") as snap_dir:
        repo = OpsRepository(":memory:")
        repo.seed_demo_data()
        srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy(), snapshot_dir=snap_dir)
        h, p = srv.server_address
        base = f"http://{h}:{p}"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            ctrl = OpsWorkbenchController(base)
            assert ctrl.admin_login("admin", fixture_secret("admin")) is True

            # 1) 构造 1 个 30 天前过期快照 + 3 个新快照（每个 200KB）
            old_file = os.path.join(snap_dir, "cam_1_old.jpg")
            with open(old_file, "wb") as f:
                f.write(b"\xff\xd8" + b"0" * 10240)
            old_ts = time.time() - 30 * 86400
            os.utime(old_file, (old_ts, old_ts))

            for i in range(3):
                fp = os.path.join(snap_dir, f"cam_1_new_{i}.jpg")
                with open(fp, "wb") as f:
                    f.write(b"\xff\xd8" + b"1" * (200 * 1024))
                t = time.time() - (3 - i) * 10
                os.utime(fp, (t, t))

            # 触发 4 次巡检记录，测试 max_patrol_runs=2 裁减
            for _ in range(4):
                assert ctrl.trigger_patrol_run()["ok"] is True

            # 2) dry_run=True 仅预览不真正删文件
            dry = ctrl.run_retention_cleanup(dry_run=True, max_snapshot_age_days=14, max_snapshot_mb=0.3, max_patrol_runs=2)
            assert dry["ok"] is True and dry["dry_run"] is True
            assert dry["deleted_snapshots_count"] >= 2
            assert dry["pruned_patrol_runs_count"] == 2
            assert os.path.exists(old_file)  # 干跑不删除

            # 3) 正式清理：过期旧文件 + 超配额快照被淘汰，仅保留最新 2 条巡检
            real = ctrl.run_retention_cleanup(dry_run=False, max_snapshot_age_days=14, max_snapshot_mb=0.3, max_patrol_runs=2)
            assert real["ok"] is True and real["dry_run"] is False
            assert not os.path.exists(old_file)
            assert real["status_after"]["patrol_runs_count"] == 2
            assert real["status_after"]["snapshot_total_mb"] <= 0.3

            # 4) 验证第 10 个只读 MCP 工具 get_storage_retention_status
            _, hdrs, _ = _http(f"{base}/mcp", "POST", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            sid = hdrs["mcp-session-id"]
            st_list, _, raw_list = _http(f"{base}/mcp", "POST", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, {"Mcp-Session-Id": sid})
            assert st_list == 200 and len(json.loads(raw_list)["result"]["tools"]) >= 10
            st_call, _, raw_call = _http(
                f"{base}/mcp",
                "POST",
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_storage_retention_status", "arguments": {}}},
                {"Mcp-Session-Id": sid},
            )
            assert st_call == 200 and "snapshot_total_bytes" in raw_call.decode("utf-8")
        finally:
            srv.shutdown(); srv.server_close(); repo.close()


def test_p262_p263_prometheus_v28_tickets_patrol_and_silence_delete():
    repo = OpsRepository(":memory:")
    repo.seed_demo_data()
    srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
    h, p = srv.server_address
    base = f"http://{h}:{p}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ctrl = OpsWorkbenchController(base)
        assert ctrl.admin_login("admin", fixture_secret("admin")) is True
        assert ctrl.trigger_patrol_run()["ok"] is True

        # 写入 1 条静默并提前撤销 (ALT-06)
        sil = ctrl.create_alert_silence(alertname="CameraLedgerOffline", cabinet="A1", duration_minutes=30, reason="v28 test")
        sid = sil["silence"]["id"]
        assert ctrl.delete_alert_silence(sid)["http_status"] == 200
        assert ctrl.delete_alert_silence(sid)["http_status"] == 404

        # 校验 /metrics 含工单、静默、巡检、存储四大新指标族
        st, _, raw = _http(f"{base}/metrics")
        txt = raw.decode("utf-8")
        assert st == 200
        for metric in (
            'ops_alert_tickets_total{status="firing"}',
            "ops_alert_silences_active 0",
            "ops_patrol_last_healthy",
            "ops_patrol_last_capture_ok",
            "ops_snapshot_storage_bytes",
        ):
            assert metric in txt, f"Missing {metric}"
    finally:
        srv.shutdown(); srv.server_close(); repo.close()


def test_p265_38_check_v28_smoke_gate(smoke_report):
    report = smoke_report
    assert report["gate_passed"] is True
    assert report["passed_count"] == report["total_count"] and report["total_count"] >= 38
