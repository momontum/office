"""P217: 红外相机抓图失败自动诊断引擎 (IR-09)"""
from __future__ import annotations

import ipaddress
import socket
import time
from typing import Any, Callable, Dict, List, Optional, Tuple


ProbeFunc = Callable[[str, int, float], Tuple[bool, float, str]]


def default_tcp_probe(host: str, port: int, timeout_sec: float = 0.6) -> Tuple[bool, float, str]:
    """轻量 TCP 握手探测（常用于检测 RTSP 554 / SDK 8000 / HTTP 80 端口连通性）。"""
    t0 = time.perf_counter()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_sec)
    try:
        err = sock.connect_ex((host, port))
        ms = round((time.perf_counter() - t0) * 1000, 2)
        if err == 0:
            return True, ms, "open"
        return False, ms, f"connect_ex={err}"
    except OSError as exc:
        ms = round((time.perf_counter() - t0) * 1000, 2)
        return False, ms, str(exc)
    finally:
        sock.close()


def run_capture_diagnostics(
    *,
    cameras: List[Dict[str, Any]],
    hotspots: List[Dict[str, Any]],
    kb_articles: List[Dict[str, Any]],
    active_probe: bool = False,
    probe_ports: Tuple[int, ...] = (554, 8000),
    probe_timeout: float = 0.5,
    probe_fn: ProbeFunc = default_tcp_probe,
) -> Dict[str, Any]:
    """输出结构化红外抓图健康诊断报告，自动定位离线、重复通道、IP异常、端口不通与失联热点。"""
    findings: List[Dict[str, Any]] = []
    seen_ch: Dict[Tuple[str, str], str] = {}
    camera_names = {c["camera_name"] for c in cameras}

    for cam in cameras:
        cid = cam.get("id")
        cabinet = str(cam.get("cabinet", ""))
        ch = str(cam.get("channel_no", ""))
        name = str(cam.get("camera_name", ""))
        ip = str(cam.get("ip_address", ""))
        status = str(cam.get("status", "offline"))

        # 1. 台账离线检测
        if status != "online":
            findings.append({
                "severity": "high",
                "code": "CAMERA_OFFLINE",
                "camera_id": cid,
                "cabinet": cabinet,
                "channel_no": ch,
                "camera_name": name,
                "detail": f"台账标记为离线 ({ip})，抓图请求将必然超时。",
                "action": "核对汇集屏柜交换机光模块、PoE 供电与网线状态。",
            })

        # 2. IP 格式合法性检测
        ip_valid = True
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            ip_valid = False
            findings.append({
                "severity": "high",
                "code": "INVALID_CAMERA_IP",
                "camera_id": cid,
                "cabinet": cabinet,
                "channel_no": ch,
                "camera_name": name,
                "detail": f"台账 IP 地址非法: {ip}",
                "action": "在台账中修正有效局域网 IP 后重试抓图。",
            })

        # 3. 屏柜通道冲突检测
        key = (cabinet, ch)
        if key in seen_ch:
            findings.append({
                "severity": "medium",
                "code": "DUPLICATE_CABINET_CHANNEL",
                "camera_id": cid,
                "cabinet": cabinet,
                "channel_no": ch,
                "camera_name": name,
                "detail": f"与「{seen_ch[key]}」共用同一汇集屏柜通道 ({cabinet}/{ch})，易导致抓图串流或 SDK 通道句柄占用。",
                "action": "核对 NVR/红外服务器通道号映射并消除重复记录。",
            })
        else:
            seen_ch[key] = name

        # 4. 可选主动 TCP/RTSP 端口探测
        if active_probe and ip_valid:
            port_results = {}
            any_open = False
            for port in probe_ports:
                ok, ms, msg = probe_fn(ip, port, probe_timeout)
                port_results[str(port)] = {"open": ok, "latency_ms": ms, "detail": msg}
                if ok:
                    any_open = True
            if not any_open:
                findings.append({
                    "severity": "high",
                    "code": "CAPTURE_PORTS_UNREACHABLE",
                    "camera_id": cid,
                    "cabinet": cabinet,
                    "channel_no": ch,
                    "camera_name": name,
                    "detail": f"探测端口 {list(probe_ports)} 均不可达 ({ip})。",
                    "ports": port_results,
                    "action": "检查相机 RTSP/SDK 端口是否开启、Windows 防火墙策略及 VLAN 路由。",
                })

    # 5. 热点表存在孤立相机（测温数据有记录但台账缺失）
    for hs in hotspots:
        if hs["camera_name"] not in camera_names:
            findings.append({
                "severity": "low",
                "code": "ORPHAN_HOTSPOT_SOURCE",
                "cabinet": hs.get("cabinet", ""),
                "camera_name": hs["camera_name"],
                "detail": "红外测温记录存在该相机，但摄像头台账中未登记其通道号与 IP。",
                "action": "补充录入摄像头台账，避免告警无法反查汇集屏柜与通道号。",
            })

    # 6. 联动运维知识库抓图排障条目
    matched_kb = [
        {"id": k["id"], "symptom": k["symptom"], "solution": k["solution"]}
        for k in kb_articles
        if any(kw in (k.get("symptom", "") + k.get("solution", "")) for kw in ("抓图", "红外", "离线", "RTSP", "通道"))
    ]

    high_cnt = sum(1 for f in findings if f["severity"] == "high")
    health_status = "healthy" if not findings else ("degraded" if high_cnt == 0 else "action_required")

    return {
        "status": health_status,
        "checked_cameras": len(cameras),
        "active_probe_enabled": active_probe,
        "findings_count": len(findings),
        "high_severity_count": high_cnt,
        "findings": findings,
        "recommended_kb": matched_kb,
        "diagnosed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
