"""P241: 自动化安全渗透与防线边界验证引擎"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Tuple

from ir_observability import render_prometheus_metrics
from security_headers import SecurityPolicy, evaluate_request_guard


def _raw_http(
    url: str,
    *,
    method: str = "GET",
    body: Any = None,
    headers: Dict[str, str] | None = None,
) -> Tuple[int, Dict[str, str], bytes]:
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


def run_security_penetration_audit(base_url: str, *, admin_password: str) -> Dict[str, Any]:
    """执行 7 组红队边界验证，返回详细渗透验收报告。"""
    results: List[Dict[str, Any]] = []
    policy = SecurityPolicy(max_body_bytes=4096)

    def _record(name: str, passed: bool, detail: str) -> None:
        results.append({"name": name, "passed": passed, "detail": detail})

    # 1. IPv4-mapped IPv6 绕过拦截（::ffff:8.8.8.8 必须拒，::ffff:192.168.1.9 放行）
    ok_pub, code_pub, _ = evaluate_request_guard(
        policy=policy, client_ip="::ffff:8.8.8.8", method="GET", path="/api/v1/readyz", headers={}, content_length=0
    )
    ok_lan, code_lan, _ = evaluate_request_guard(
        policy=policy, client_ip="::ffff:192.168.1.9", method="GET", path="/api/v1/readyz", headers={}, content_length=0
    )
    _record(
        "ipv4_mapped_ipv6_guard",
        (not ok_pub and code_pub == 403 and ok_lan and code_lan == 200),
        f"pub={code_pub}, lan={code_lan}",
    )

    # 2. DNS Rebinding / 伪造 Origin 欺骗拦截
    evil_origins = (
        "https://127.0.0.1.evil.example",
        "http://localhost.attacker.cn",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "null",
    )
    blocked_all = True
    for orig in evil_origins:
        st, _, _ = _raw_http(f"{base_url}/api/v1/readyz", headers={"Origin": orig})
        if st != 403:
            blocked_all = False
    _record("dns_rebinding_origin_spoofing", blocked_all, f"tested={len(evil_origins)}")

    # 3. SQL 注入抗性（查询参数注入后表记录保持完整）
    sqli_payloads = (
        "' OR '1'='1",
        "A1'; DROP TABLE camera_ledger; --",
        "' UNION SELECT 1,2,3,4,5,6,7,8 --",
    )
    sqli_safe = True
    for p in sqli_payloads:
        st1, _, _ = _raw_http(f"{base_url}/api/v1/cameras?cabinet={urllib.parse.quote(p)}")
        st2, _, _ = _raw_http(f"{base_url}/api/v1/kb/articles?q={urllib.parse.quote(p)}")
        if st1 != 200 or st2 != 200:
            sqli_safe = False
    st_after, _, raw_after = _raw_http(f"{base_url}/api/v1/cameras")
    cams_intact = st_after == 200 and json.loads(raw_after).get("total", 0) >= 3
    _record("sql_injection_parameterized_safety", sqli_safe and cams_intact, f"cams_intact={cams_intact}")

    # 4. 路径穿越与非法路由拦截
    trav_paths = (
        "/api/v1/../../etc/passwd",
        "/api/v1/cameras/%2e%2e/backup/export",
        "/..%2f..%2fwindows/win.ini",
    )
    trav_blocked = all(_raw_http(f"{base_url}{tp}")[0] in (400, 403, 404) for tp in trav_paths)
    _record("path_traversal_blocked", trav_blocked, f"tested={len(trav_paths)}")

    # 5. 注销后 Token 重放拦截
    c_l, _, r_l = _raw_http(f"{base_url}/api/v1/auth/login", method="POST", body={"username": "admin", "password": admin_password})
    tok = json.loads(r_l).get("access_token", "") if c_l == 200 else ""
    c_out, _, _ = _raw_http(f"{base_url}/api/v1/auth/logout", method="POST", headers={"Authorization": f"Bearer {tok}"})
    c_replay, _, _ = _raw_http(
        f"{base_url}/api/v1/cameras",
        method="POST",
        body={"cabinet": "X", "channel_no": "CH-0", "camera_name": "X", "ip_address": "192.168.1.1"},
        headers={"Authorization": f"Bearer {tok}"},
    )
    _record("revoked_token_replay_blocked", c_l == 200 and c_out == 200 and c_replay == 405, f"replay_status={c_replay}")

    # 6. 超大载荷 413 截断防 DoS（通过 Content-Length 声明超限载荷，服务端未读体前即刻拦截）
    parsed = urllib.parse.urlparse(base_url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        conn.putrequest("POST", "/mcp")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(1024 * 1024 + 64))
        conn.endheaders()
        resp = conn.getresponse()
        c_big = resp.status
        r_big = resp.read()
    finally:
        conn.close()
    _record("oversized_payload_413_dos_guard", c_big == 413 and json.loads(r_big).get("code") == "PAYLOAD_TOO_LARGE", f"status={c_big}")

    # 7. Prometheus 指标标签换行注入转义校验
    injected_metrics = render_prometheus_metrics(
        cameras=[{
            "cabinet": 'A1"\nfake_metric{pwn="1"} 999',
            "channel_no": "CH-01",
            "camera_name": 'cam\\"test',
            "ip_address": "192.168.1.2",
            "status": "online",
        }],
        hotspots=[],
        active_mcp_sessions=0,
        uptime_sec=1.0,
    )
    no_fake_line = not any(line.startswith("fake_metric") for line in injected_metrics.splitlines())
    has_escaped = '\\nfake_metric' in injected_metrics
    _record("prometheus_label_injection_escaped", no_fake_line and has_escaped, f"escaped={has_escaped}")

    passed_all = all(r["passed"] for r in results)
    return {
        "audit_passed": passed_all,
        "passed_count": sum(1 for r in results if r["passed"]),
        "total_count": len(results),
        "checks": results,
    }
