"""P296: 红外测温温升趋势异常检测引擎与双次巡检差异对比分析"""
from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from itertools import groupby, islice
from operator import itemgetter
from typing import Any, Dict, List, Optional


def analyze_ir_temperature_trends(
    conn: sqlite3.Connection,
    *,
    rapid_rise_delta_c: float = 5.0,
    limit_cameras: int = 50,
) -> Dict[str, Any]:
    """按摄像头聚合历史红外测温采样，计算起止温升幅度、最大单步跳变、距阈值余量与趋势风险评级。"""
    trends: List[Dict[str, Any]] = []
    anomalies: List[Dict[str, Any]] = []

    with closing(conn.execute(
        "SELECT camera_name, cabinet, max_temp_c, threshold_c, sampled_at "
        "FROM ir_hotspots ORDER BY camera_name ASC, id ASC"
    )) as rows:
        cameras = groupby(rows, key=itemgetter("camera_name"))
        for cam_name, samples in islice(cameras, max(1, int(limit_cameras))):
            last = next(samples)
            first_t = latest_t = float(last["max_temp_c"])
            max_step = 0.0
            sample_count = 1
            for last in samples:
                temperature = float(last["max_temp_c"])
                max_step = max(max_step, temperature - latest_t)
                latest_t = temperature
                sample_count += 1
            threshold = float(last["threshold_c"])
            total_delta = round(latest_t - first_t, 2)
            max_step = round(max_step, 2)
            headroom = round(threshold - latest_t, 2)

            if latest_t >= threshold:
                risk = "critical"
                direction = "over_threshold"
            elif total_delta >= rapid_rise_delta_c or max_step >= rapid_rise_delta_c:
                risk = "warning"
                direction = "rapid_rise"
            elif total_delta > 0.5:
                risk = "watch"
                direction = "rising"
            elif total_delta < -0.5:
                risk = "normal"
                direction = "cooling"
            else:
                risk = "normal"
                direction = "stable"

            rec = {
                "camera_name": cam_name,
                "cabinet": last["cabinet"],
                "sample_count": sample_count,
                "first_temp_c": round(first_t, 2),
                "latest_temp_c": round(latest_t, 2),
                "threshold_c": round(threshold, 2),
                "total_delta_c": total_delta,
                "max_step_jump_c": max_step,
                "headroom_to_threshold_c": headroom,
                "direction": direction,
                "risk_level": risk,
                "latest_sampled_at": last["sampled_at"],
            }
            trends.append(rec)
            if risk in ("critical", "warning"):
                anomalies.append(rec)

    trends.sort(key=lambda x: ({"critical": 0, "warning": 1, "watch": 2, "normal": 3}[x["risk_level"]], -x["latest_temp_c"]))
    return {
        "analyzed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rapid_rise_delta_c": rapid_rise_delta_c,
        "total_cameras_analyzed": len(trends),
        "anomaly_count": len(anomalies),
        "anomalies": anomalies,
        "trends": trends,
    }


def compare_patrol_runs(
    conn: sqlite3.Connection,
    *,
    base_run_id: Optional[int] = None,
    target_run_id: Optional[int] = None,
) -> Dict[str, Any]:
    """对比两次巡检记录的在线率、抓图失败数、红外越限点位与工单变化；未指定 ID 时默认对比最近两次。"""
    if base_run_id is None or target_run_id is None:
        rows = conn.execute(
            "SELECT id, status, total_cameras, online_cameras, capture_ok, capture_failed, "
            "ir_alert_count, open_tickets, elapsed_ms, finished_at "
            "FROM patrol_runs ORDER BY id DESC LIMIT 2"
        ).fetchall()
        if len(rows) == 0:
            return {"comparable": False, "reason": "NO_PATROL_RUNS", "delta": {}}
        if len(rows) == 1:
            single = dict(rows[0])
            return {
                "comparable": True,
                "single_run_fallback": True,
                "base_run": single,
                "target_run": single,
                "delta": {
                    "online_cameras_delta": 0,
                    "capture_failed_delta": 0,
                    "ir_alert_delta": 0,
                    "open_tickets_delta": 0,
                },
                "verdict": "baseline_only",
            }
        target_row = dict(rows[0])
        base_row = dict(rows[1])
    else:
        r_base = conn.execute(
            "SELECT id, status, total_cameras, online_cameras, capture_ok, capture_failed, "
            "ir_alert_count, open_tickets, elapsed_ms, finished_at FROM patrol_runs WHERE id = ?",
            (int(base_run_id),),
        ).fetchone()
        r_target = conn.execute(
            "SELECT id, status, total_cameras, online_cameras, capture_ok, capture_failed, "
            "ir_alert_count, open_tickets, elapsed_ms, finished_at FROM patrol_runs WHERE id = ?",
            (int(target_run_id),),
        ).fetchone()
        if not r_base or not r_target:
            raise LookupError("PATROL_RUN_NOT_FOUND")
        base_row = dict(r_base)
        target_row = dict(r_target)

    delta = {
        "online_cameras_delta": int(target_row["online_cameras"]) - int(base_row["online_cameras"]),
        "capture_failed_delta": int(target_row["capture_failed"]) - int(base_row["capture_failed"]),
        "ir_alert_delta": int(target_row["ir_alert_count"]) - int(base_row["ir_alert_count"]),
        "open_tickets_delta": int(target_row["open_tickets"]) - int(base_row["open_tickets"]),
    }

    if delta["ir_alert_delta"] > 0 or delta["capture_failed_delta"] > 0 or delta["online_cameras_delta"] < 0:
        verdict = "degraded"
    elif delta["ir_alert_delta"] < 0 or delta["capture_failed_delta"] < 0 or delta["online_cameras_delta"] > 0:
        verdict = "improved"
    else:
        verdict = "unchanged"

    return {
        "comparable": True,
        "single_run_fallback": False,
        "base_run": base_row,
        "target_run": target_row,
        "delta": delta,
        "verdict": verdict,
    }
