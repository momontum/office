"""P242: 性能基线采集与 SLA 达标报告生成器"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import threading
import time
import urllib.request
from typing import Any, Dict, List

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app_version import APP_VERSION
from concurrency_stress import run_mixed_concurrency_benchmark
from mcp_http_server import OpsRepository
from tests.accounts import create_test_server, fixture_secret
from security_headers import SecurityPolicy


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(math.ceil(len(s) * pct)) - 1))
    return round(s[idx], 2)


def _bench_endpoint(url: str, *, iterations: int = 30, method: str = "GET", body: Any = None, headers: Dict[str, str] | None = None) -> Dict[str, Any]:
    latencies: List[float] = []
    data = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
    hdrs = {"Content-Type": "application/json"} if isinstance(body, dict) else {}
    if headers:
        hdrs.update(headers)
    for _ in range(iterations):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status in (200, 201, 202)
            r.read()
        latencies.append((time.perf_counter() - t0) * 1000.0)
    return {
        "iterations": iterations,
        "p50_ms": _percentile(latencies, 0.50),
        "p95_ms": _percentile(latencies, 0.95),
        "max_ms": round(max(latencies), 2),
    }


def run_perf_baseline(write_artifacts: bool = True, out_root: str = ROOT_DIR) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="perf_base_") as tmp:
        db_file = os.path.join(tmp, "perf_wal.sqlite3")
        repo = OpsRepository(db_file)
        repo.seed_demo_data()
        srv = create_test_server(("127.0.0.1", 0), repo=repo, policy=SecurityPolicy())
        host, port = srv.server_address
        base = f"http://{host}:{port}"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            # 登录获取管理员令牌
            req = urllib.request.Request(
                f"{base}/api/v1/auth/login",
                data=json.dumps({"username": "admin", "password": fixture_secret("admin")}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                token = json.loads(r.read().decode("utf-8"))["access_token"]

            # MCP 会话
            mreq = urllib.request.Request(
                f"{base}/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(mreq, timeout=5) as r:
                sid = {k.lower(): v for k, v in r.headers.items()}["mcp-session-id"]
                r.read()

            endpoints = {
                "GET /api/v1/readyz": _bench_endpoint(f"{base}/api/v1/readyz"),
                "GET /api/v1/cameras": _bench_endpoint(f"{base}/api/v1/cameras"),
                "GET /metrics": _bench_endpoint(f"{base}/metrics"),
                "GET /api/v1/ir/hotspots": _bench_endpoint(f"{base}/api/v1/ir/hotspots?limit=5"),
                "GET /api/v1/ir/capture-diagnostics": _bench_endpoint(f"{base}/api/v1/ir/capture-diagnostics"),
                "POST /mcp (tools/call JSON)": _bench_endpoint(
                    f"{base}/mcp",
                    method="POST",
                    body={"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "get_top_ir_hotspots", "arguments": {"limit": 5}}},
                    headers={"Mcp-Session-Id": sid},
                ),
                "POST /mcp (tools/call SSE)": _bench_endpoint(
                    f"{base}/mcp",
                    method="POST",
                    body={"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "query_camera_ledger", "arguments": {"cabinet": "A1"}}},
                    headers={"Mcp-Session-Id": sid, "Accept": "text/event-stream"},
                ),
            }

            concurrency = run_mixed_concurrency_benchmark(base, admin_token=token, workers=12, total_requests=96)
        finally:
            srv.shutdown()
            srv.server_close()
            repo.close()

    sla_single_ok = all(v["p95_ms"] < 100.0 for v in endpoints.values())
    sla_conc_ok = concurrency["passed"] and concurrency["error_count"] == 0 and concurrency["p95_ms"] < 250.0
    report = {
        "version": APP_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sla_passed": sla_single_ok and sla_conc_ok,
        "sla_targets": {"single_endpoint_p95_ms": 100.0, "wal_concurrent_p95_ms": 250.0, "error_count": 0},
        "endpoints": endpoints,
        "wal_concurrency_12w_96r": concurrency,
    }

    if write_artifacts:
        with open(os.path.join(out_root, "perf_baseline_report.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        md_lines = [
            f"# 性能基线与 SLA 验收报告 (v{APP_VERSION})",
            "",
            f"- 采样时间（UTC）：`{report['generated_at']}`",
            f"- SLA 结论：**{'通过 (PASS)' if report['sla_passed'] else '未达标 (FAIL)'}**",
            "",
            "## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）",
            "",
            "| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |",
            "| :--- | ---: | ---: | ---: | :---: |",
        ]
        for ep, stat in endpoints.items():
            md_lines.append(f"| `{ep}` | {stat['p50_ms']} | {stat['p95_ms']} | {stat['max_ms']} | {'PASS' if stat['p95_ms'] < 100 else 'FAIL'} |")
        md_lines.extend([
            "",
            "## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）",
            "",
            f"- 错误数：`{concurrency['error_count']}`",
            f"- 吞吐量：`{concurrency['rps']} req/s`",
            f"- P50 / P95 / Max：`{concurrency['p50_ms']}ms` / `{concurrency['p95_ms']}ms` / `{concurrency['max_ms']}ms`",
        ])
        os.makedirs(os.path.join(out_root, "docs"), exist_ok=True)
        with open(os.path.join(out_root, "docs", "PERFORMANCE_BASELINE.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(md_lines) + "\n")

    return report


if __name__ == "__main__":
    rep = run_perf_baseline(write_artifacts=True)
    print(json.dumps({"sla_passed": rep["sla_passed"], "rps": rep["wal_concurrency_12w_96r"]["rps"], "p95_ms": rep["wal_concurrency_12w_96r"]["p95_ms"]}, ensure_ascii=False))
    sys.exit(0 if rep["sla_passed"] else 1)
