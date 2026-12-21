"""P317: 红外测温多阈值模板库（按季节/负荷切换）与基线一键应用服务"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional


BUILTIN_PROFILES: Dict[str, Dict[str, Any]] = {
    "winter_normal": {
        "profile_key": "winter_normal",
        "name": "冬季常规负荷阈值组",
        "default_threshold_c": 70.0,
        "critical_delta_c": 10.0,
        "description": "适用于冬季低温环境，提前预警变压器与汇集屏柜接头异常温升",
    },
    "summer_peak": {
        "profile_key": "summer_peak",
        "name": "夏季高温大负荷阈值组",
        "default_threshold_c": 82.0,
        "critical_delta_c": 12.0,
        "description": "适用于夏季高环温与迎峰度夏时段，降低误报率并保留严重超温熔断",
    },
    "heavy_load": {
        "profile_key": "heavy_load",
        "name": "重载检修观察阈值组",
        "default_threshold_c": 78.0,
        "critical_delta_c": 10.0,
        "description": "适用于倒闸操作或短时重载观察窗口",
    },
}


def list_thermal_profiles(conn: sqlite3.Connection) -> Dict[str, Any]:
    rows = conn.execute(
        "SELECT profile_key, name, default_threshold_c, critical_delta_c, description, updated_at "
        "FROM thermal_profiles ORDER BY profile_key ASC"
    ).fetchall()
    items = [dict(r) for r in rows]
    if not items:
        items = [dict(v, updated_at="") for v in BUILTIN_PROFILES.values()]
    active_row = conn.execute(
        "SELECT profile_key, applied_at, updated_cameras FROM thermal_profile_state WHERE id = 1"
    ).fetchone()
    active = dict(active_row) if active_row else None
    return {"items": items, "active": active}


def apply_thermal_profile(
    conn: sqlite3.Connection,
    *,
    profile_key: str,
    actor: str = "admin",
    override_threshold_c: Optional[float] = None,
) -> Dict[str, Any]:
    key = str(profile_key or "").strip().lower()
    prof_row = conn.execute(
        "SELECT profile_key, name, default_threshold_c, critical_delta_c FROM thermal_profiles WHERE profile_key = ?",
        (key,),
    ).fetchone()
    if not prof_row:
        raise KeyError(f"THERMAL_PROFILE_NOT_FOUND:{key}")

    base_threshold = float(override_threshold_c) if override_threshold_c is not None else float(prof_row["default_threshold_c"])
    if not (0.0 <= base_threshold <= 300.0):
        raise ValueError("THRESHOLD_OUT_OF_RANGE")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE;")
    try:
        cur.execute(
            "UPDATE ir_thresholds SET threshold_c = ?, updated_at = ?",
            (base_threshold, now_iso),
        )
        updated_cams = int(cur.rowcount)
        cur.execute(
            "UPDATE ir_hotspots SET threshold_c = ?",
            (base_threshold,),
        )
        cur.execute(
            "INSERT INTO thermal_profile_state(id, profile_key, applied_threshold_c, applied_by, applied_at, updated_cameras) "
            "VALUES (1,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET profile_key=excluded.profile_key, applied_threshold_c=excluded.applied_threshold_c, "
            "applied_by=excluded.applied_by, applied_at=excluded.applied_at, updated_cameras=excluded.updated_cameras",
            (key, base_threshold, actor, now_iso, updated_cams),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "profile_key": key,
        "profile_name": str(prof_row["name"]),
        "applied_threshold_c": base_threshold,
        "critical_delta_c": float(prof_row["critical_delta_c"]),
        "updated_cameras": updated_cams,
        "applied_by": actor,
        "applied_at": now_iso,
    }
