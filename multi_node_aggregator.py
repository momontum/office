"""P251: 局域网多节点运维工作台联邦巡检聚合器（强局域网防 SSRF + 并发扇出汇总）"""
from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from security_headers import SecurityPolicy


def validate_lan_peer_url(base_url: str, policy: Optional[SecurityPolicy] = None) -> str:
    """强制校验对端节点地址仅允许局域网 IP 或 localhost，彻底阻断 SSRF（如 169.254.169.254 / 公网域名）。"""
    cleaned = str(base_url).strip().rstrip("/")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"INVALID_PEER_URL:{cleaned}")
    host = parsed.hostname.lower()
    pol = policy or SecurityPolicy()
    if host == "localhost":
        return cleaned
    if not pol.is_ip_allowed(host):
        raise ValueError(f"FORBIDDEN_NON_LAN_PEER:{host}")
    return cleaned


def list_federation_nodes(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, node_name, base_url, region, enabled, created_at FROM federation_nodes ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def upsert_federation_node(
    conn: sqlite3.Connection,
    data: Dict[str, Any],
    *,
    policy: Optional[SecurityPolicy] = None,
) -> Dict[str, Any]:
    node_name = str(data.get("node_name", "")).strip()
    raw_url = str(data.get("base_url", "")).strip()
    region = str(data.get("region", "default")).strip() or "default"
    enabled = 1 if data.get("enabled", True) else 0
    if not node_name or not raw_url:
        raise ValueError("MISSING_NODE_NAME_OR_URL")
    safe_url = validate_lan_peer_url(raw_url, policy=policy)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    existing = conn.execute("SELECT id FROM federation_nodes WHERE node_name = ?", (node_name,)).fetchone()
    if existing:
        conn.execute(
            "UPDATE federation_nodes SET base_url=?, region=?, enabled=? WHERE id=?",
            (safe_url, region, enabled, existing["id"]),
        )
        node_id = int(existing["id"])
    else:
        cur = conn.execute(
            "INSERT INTO federation_nodes(node_name, base_url, region, enabled, created_at) VALUES (?,?,?,?,?)",
            (node_name, safe_url, region, enabled, now),
        )
        node_id = int(cur.lastrowid)
    conn.commit()
    row = conn.execute(
        "SELECT id, node_name, base_url, region, enabled, created_at FROM federation_nodes WHERE id = ?",
        (node_id,),
    ).fetchone()
    return dict(row)  # type: ignore[arg-type]


def delete_federation_node(conn: sqlite3.Connection, node_id: int) -> bool:
    cur = conn.execute("DELETE FROM federation_nodes WHERE id = ?", (node_id,))
    conn.commit()
    return cur.rowcount > 0


def _poll_single_node(node: Dict[str, Any], timeout_sec: float = 2.5) -> Dict[str, Any]:
    base = node["base_url"].rstrip("/")
    t0 = time.perf_counter()

    def _get_json(path: str) -> Dict[str, Any]:
        req = urllib.request.Request(f"{base}{path}", method="GET")
        with urllib.request.urlopen(req, timeout=timeout_sec) as r:
            return json.loads(r.read().decode("utf-8"))

    try:
        ready = _get_json("/api/v1/readyz")
        alerts = _get_json("/api/v1/ir/hotspots/alerts")
        offline = _get_json("/api/v1/cameras/offline")
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "id": node["id"],
            "node_name": node["node_name"],
            "base_url": base,
            "region": node["region"],
            "reachable": True,
            "ready": bool(ready.get("ok")),
            "camera_records": int(ready.get("checks", {}).get("camera_records", 0)),
            "offline_cameras": int(offline.get("total", 0)),
            "ir_alert_count": int(alerts.get("total", 0)),
            "top_alerts": alerts.get("items", [])[:3],
            "latency_ms": latency_ms,
            "error": None,
        }
    except Exception as exc:
        return {
            "id": node["id"],
            "node_name": node["node_name"],
            "base_url": base,
            "region": node["region"],
            "reachable": False,
            "ready": False,
            "camera_records": 0,
            "offline_cameras": 0,
            "ir_alert_count": 0,
            "top_alerts": [],
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "error": str(exc)[:180],
        }


def aggregate_federation_summary(
    nodes: List[Dict[str, Any]],
    *,
    timeout_sec: float = 2.5,
    max_workers: int = 6,
) -> Dict[str, Any]:
    enabled_nodes = [n for n in nodes if n.get("enabled", 1)]
    results: List[Dict[str, Any]] = []
    if enabled_nodes:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(enabled_nodes))) as pool:
            futs = [pool.submit(_poll_single_node, n, timeout_sec) for n in enabled_nodes]
            for f in as_completed(futs):
                results.append(f.result())
        results.sort(key=lambda x: x["id"])

    healthy = sum(1 for r in results if r["reachable"] and r["ready"])
    degraded = len(results) - healthy
    total_cams = sum(r["camera_records"] for r in results)
    total_offline = sum(r["offline_cameras"] for r in results)
    total_ir_alerts = sum(r["ir_alert_count"] for r in results)

    cross_site_alerts: List[Dict[str, Any]] = []
    for r in results:
        for a in r["top_alerts"]:
            item = dict(a)
            item["node_name"] = r["node_name"]
            item["region"] = r["region"]
            cross_site_alerts.append(item)
    cross_site_alerts.sort(key=lambda x: float(x.get("max_temp_c", 0.0)), reverse=True)

    return {
        "total_nodes": len(results),
        "healthy_nodes": healthy,
        "degraded_nodes": degraded,
        "total_cameras": total_cams,
        "total_offline_cameras": total_offline,
        "total_ir_alerts": total_ir_alerts,
        "top_cross_site_alerts": cross_site_alerts[:5],
        "nodes": results,
        "aggregated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
