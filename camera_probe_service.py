"""P307: 摄像头台账批量并发测活与在线状态自动回写服务"""
from __future__ import annotations

import ipaddress
import socket
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple


ProbeFunc = Callable[[str, int, float], Tuple[bool, float, str]]


def default_tcp_check(host: str, port: int, timeout_sec: float = 0.5) -> Tuple[bool, float, str]:
    t0 = time.perf_counter()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_sec)
    try:
        rc = sock.connect_ex((host, int(port)))
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return (rc == 0), ms, ("open" if rc == 0 else f"rc={rc}")
    except OSError as exc:
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return False, ms, str(exc)[:120]
    finally:
        sock.close()


def batch_probe_cameras(
    conn: sqlite3.Connection,
    *,
    cabinet: Optional[str] = None,
    ports: Sequence[int] = (554, 8000, 80),
    timeout_sec: float = 0.4,
    max_workers: int = 8,
    apply_status: bool = False,
    probe_fn: ProbeFunc = default_tcp_check,
) -> Dict[str, Any]:
    """并发探测摄像头台账连通性；apply_status=True 时将探测结果原子回写 camera_ledger.status。"""
    sql = (
        "SELECT id, cabinet, channel_no, camera_name, ip_address, status "
        "FROM camera_ledger WHERE deleted_at IS NULL"
    )
    params: List[Any] = []
    if cabinet:
        sql += " AND cabinet LIKE ?"
        params.append(f"%{cabinet}%")
    sql += " ORDER BY id ASC"
    cams = [dict(r) for r in conn.execute(sql, params).fetchall()]
    safe_ports = [int(p) for p in ports if 1 <= int(p) <= 65535] or [554]

    def _probe_one(cam: Dict[str, Any]) -> Dict[str, Any]:
        ip = str(cam.get("ip_address", "")).strip()
        try:
            ipaddress.ip_address(ip)
            ip_ok = True
        except ValueError:
            ip_ok = False

        reachable = False
        open_ports: List[int] = []
        best_ms: Optional[float] = None
        if ip_ok:
            for pt in safe_ports:
                ok, ms, _ = probe_fn(ip, pt, timeout_sec)
                if best_ms is None or ms < best_ms:
                    best_ms = ms
                if ok:
                    reachable = True
                    open_ports.append(pt)

        detected_status = "online" if reachable else "offline"
        return {
            "id": int(cam["id"]),
            "cabinet": cam["cabinet"],
            "channel_no": cam["channel_no"],
            "camera_name": cam["camera_name"],
            "ip_address": ip,
            "previous_status": cam["status"],
            "detected_status": detected_status,
            "reachable": reachable,
            "open_ports": open_ports,
            "latency_ms": best_ms if best_ms is not None else -1.0,
            "changed": detected_status != cam["status"],
        }

    results: List[Dict[str, Any]] = []
    if cams:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(cams))) as pool:
            futs = [pool.submit(_probe_one, c) for c in cams]
            for f in as_completed(futs):
                results.append(f.result())
        results.sort(key=lambda x: x["id"])

    updated_count = 0
    if apply_status and results:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE;")
        try:
            for r in results:
                if r["changed"]:
                    cur.execute(
                        "UPDATE camera_ledger SET status = ? WHERE id = ? AND deleted_at IS NULL",
                        (r["detected_status"], r["id"]),
                    )
                    updated_count += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    return {
        "probed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_probed": len(results),
        "online_detected": sum(1 for r in results if r["reachable"]),
        "offline_detected": sum(1 for r in results if not r["reachable"]),
        "changed_count": sum(1 for r in results if r["changed"]),
        "apply_status": bool(apply_status),
        "updated_count": updated_count,
        "ports": safe_ports,
        "items": results,
    }
