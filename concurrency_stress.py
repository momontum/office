"""P228: SQLite WAL 混合读写并发压测与 MCP 并发稳定性基准工具"""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Tuple


def _http(url: str, method: str = "GET", body: Any = None, headers: Dict[str, str] | None = None) -> Tuple[int, float]:
    data = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
    hdrs = {"Content-Type": "application/json"} if isinstance(body, dict) else {}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            r.read()
            return r.status, (time.perf_counter() - t0) * 1000.0
    except urllib.error.HTTPError as e:
        e.read()
        return e.code, (time.perf_counter() - t0) * 1000.0


def run_mixed_concurrency_benchmark(
    base_url: str,
    *,
    admin_token: str,
    workers: int = 12,
    total_requests: int = 96,
) -> Dict[str, Any]:
    """混合执行：只读探针/台账查询、Prometheus /metrics、红外采样写入、MCP JSON-RPC 并发调用。"""
    auth_hdr = {"Authorization": f"Bearer {admin_token}"}
    latencies: List[float] = []
    errors: List[str] = []

    def worker_task(i: int) -> Tuple[bool, float, str]:
        mod = i % 6
        try:
            if mod == 0:
                code, ms = _http(f"{base_url}/api/v1/readyz")
                return code == 200, ms, f"readyz:{code}"
            if mod == 1:
                code, ms = _http(f"{base_url}/api/v1/cameras")
                return code == 200, ms, f"cameras:{code}"
            if mod == 2:
                code, ms = _http(f"{base_url}/metrics")
                return code == 200, ms, f"metrics:{code}"
            if mod == 3:
                code, ms = _http(
                    f"{base_url}/api/v1/ir/samples",
                    method="POST",
                    body={"camera_name": "主变1号红外枪机", "cabinet": "A1-汇集屏柜", "max_temp_c": round(72.0 + (i % 15), 1)},
                    headers=auth_hdr,
                )
                return code == 201, ms, f"ir_sample:{code}"
            if mod == 4:
                code, ms = _http(f"{base_url}/api/v1/ir/capture-diagnostics")
                return code == 200, ms, f"diag:{code}"
            # mod == 5: MCP initialize -> tools/call -> DELETE
            t0 = time.perf_counter()
            req = urllib.request.Request(
                f"{base_url}/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": i, "method": "initialize"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as r:
                sid = {k.lower(): v for k, v in r.headers.items()}.get("mcp-session-id", "")
                r.read()
            c_call, _ = _http(
                f"{base_url}/mcp",
                method="POST",
                body={"jsonrpc": "2.0", "id": i + 1000, "method": "tools/call", "params": {"name": "get_top_ir_hotspots", "arguments": {"limit": 3}}},
                headers={"Mcp-Session-Id": sid},
            )
            c_del, _ = _http(f"{base_url}/mcp", method="DELETE", headers={"Mcp-Session-Id": sid})
            total_ms = (time.perf_counter() - t0) * 1000.0
            return (bool(sid) and c_call == 200 and c_del == 200), total_ms, f"mcp:{c_call}/{c_del}"
        except Exception as exc:
            return False, 0.0, f"EXC:{exc}"

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(worker_task, i) for i in range(total_requests)]
        for f in as_completed(futs):
            ok, ms, tag = f.result()
            latencies.append(ms)
            if not ok:
                errors.append(tag)

    wall_ms = round((time.perf_counter() - started) * 1000.0, 2)
    latencies.sort()
    p50 = round(latencies[len(latencies) // 2], 2) if latencies else 0.0
    p95_idx = min(len(latencies) - 1, int(math.ceil(len(latencies) * 0.95)) - 1) if latencies else 0
    p95 = round(latencies[p95_idx], 2) if latencies else 0.0
    max_ms = round(latencies[-1], 2) if latencies else 0.0

    return {
        "passed": len(errors) == 0,
        "workers": workers,
        "total_requests": total_requests,
        "error_count": len(errors),
        "errors_sample": errors[:5],
        "wall_ms": wall_ms,
        "rps": round(total_requests / max(wall_ms / 1000.0, 0.001), 1),
        "p50_ms": p50,
        "p95_ms": p95,
        "max_ms": max_ms,
    }
