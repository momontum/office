"""P221 + P222: 台账 CRUD、知识库 CRUD 与红外采样/动态阈值领域服务"""
from __future__ import annotations

import ipaddress
import json
import sqlite3
import time
from typing import Any, Dict, List, Optional


def ensure_extended_schema(conn: sqlite3.Connection) -> None:
    """兼容旧库：补齐软删除/归档列与红外测温阈值配置表。"""
    cur = conn.cursor()

    cam_cols = {r[1] for r in cur.execute("PRAGMA table_info(camera_ledger)").fetchall()}
    if "deleted_at" not in cam_cols:
        cur.execute("ALTER TABLE camera_ledger ADD COLUMN deleted_at TEXT DEFAULT NULL;")

    kb_cols = {r[1] for r in cur.execute("PRAGMA table_info(kb_articles)").fetchall()}
    if "archived_at" not in kb_cols:
        cur.execute("ALTER TABLE kb_articles ADD COLUMN archived_at TEXT DEFAULT NULL;")

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS ir_thresholds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cabinet TEXT NOT NULL,
            camera_name TEXT NOT NULL UNIQUE,
            threshold_c REAL NOT NULL DEFAULT 75.0,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


def sync_thresholds_from_hotspots(conn: sqlite3.Connection) -> None:
    """确保 ir_hotspots 中已有相机在 ir_thresholds 中有初始阈值记录。"""
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT DISTINCT cabinet, camera_name, threshold_c FROM ir_hotspots"
    ).fetchall()
    for r in rows:
        cur.execute(
            "INSERT OR IGNORE INTO ir_thresholds(cabinet, camera_name, threshold_c, updated_at) VALUES (?,?,?,?)",
            (r["cabinet"], r["camera_name"], float(r["threshold_c"]), now),
        )
    conn.commit()


def _format_camera_row(row: sqlite3.Row) -> Dict[str, Any]:
    item = dict(row)
    raw_json = item.pop("custom_attrs_json", "{}") or "{}"
    try:
        item["custom_attrs"] = json.loads(raw_json)
    except Exception:
        item["custom_attrs"] = {}
    return item


# ---------- Camera Ledger CRUD (CAM-02 / 03 / 04 / 05) ----------

def get_camera_by_id(conn: sqlite3.Connection, camera_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json "
        "FROM camera_ledger WHERE id = ? AND deleted_at IS NULL",
        (camera_id,),
    ).fetchone()
    return _format_camera_row(row) if row else None


def create_camera(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    cabinet = str(data.get("cabinet", "")).strip()
    channel_no = str(data.get("channel_no", "")).strip()
    camera_name = str(data.get("camera_name", "")).strip()
    ip_address = str(data.get("ip_address", "")).strip()
    status = str(data.get("status", "online")).strip().lower()
    remark = str(data.get("remark", "")).strip()
    custom_attrs = data.get("custom_attrs") or {}

    if not all((cabinet, channel_no, camera_name, ip_address)):
        raise ValueError("MISSING_REQUIRED_FIELDS")
    ipaddress.ip_address(ip_address)
    if status not in ("online", "offline"):
        raise ValueError("INVALID_STATUS")
    if not isinstance(custom_attrs, dict):
        raise ValueError("INVALID_CUSTOM_ATTRS")

    dup = conn.execute(
        "SELECT id FROM camera_ledger WHERE cabinet = ? AND channel_no = ? AND deleted_at IS NULL",
        (cabinet, channel_no),
    ).fetchone()
    if dup:
        raise ValueError(f"DUPLICATE_CABINET_CHANNEL:{cabinet}/{channel_no}")

    cur = conn.execute(
        "INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json) "
        "VALUES (?,?,?,?,?,?,?)",
        (cabinet, channel_no, camera_name, ip_address, status, remark, json.dumps(custom_attrs, ensure_ascii=False)),
    )
    conn.commit()
    return get_camera_by_id(conn, int(cur.lastrowid))  # type: ignore[return-value]


def update_camera(conn: sqlite3.Connection, camera_id: int, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    existing = get_camera_by_id(conn, camera_id)
    if not existing:
        return None

    cabinet = str(data.get("cabinet", existing["cabinet"])).strip()
    channel_no = str(data.get("channel_no", existing["channel_no"])).strip()
    camera_name = str(data.get("camera_name", existing["camera_name"])).strip()
    ip_address = str(data.get("ip_address", existing["ip_address"])).strip()
    status = str(data.get("status", existing["status"])).strip().lower()
    remark = str(data.get("remark", existing["remark"])).strip()
    custom_attrs = data.get("custom_attrs", existing["custom_attrs"])

    if not all((cabinet, channel_no, camera_name, ip_address)):
        raise ValueError("MISSING_REQUIRED_FIELDS")
    ipaddress.ip_address(ip_address)
    if status not in ("online", "offline"):
        raise ValueError("INVALID_STATUS")
    if not isinstance(custom_attrs, dict):
        raise ValueError("INVALID_CUSTOM_ATTRS")

    conn.execute(
        "UPDATE camera_ledger SET cabinet=?, channel_no=?, camera_name=?, ip_address=?, status=?, remark=?, custom_attrs_json=? "
        "WHERE id=? AND deleted_at IS NULL",
        (cabinet, channel_no, camera_name, ip_address, status, remark, json.dumps(custom_attrs, ensure_ascii=False), camera_id),
    )
    conn.commit()
    return get_camera_by_id(conn, camera_id)


def soft_delete_camera(conn: sqlite3.Connection, camera_id: int) -> bool:
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cur = conn.execute(
        "UPDATE camera_ledger SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
        (now, camera_id),
    )
    conn.commit()
    return cur.rowcount > 0


# ---------- Knowledge Base CRUD & Categories (KB-02 / 03 / 04 / 05 / 06) ----------

def get_kb_by_id(conn: sqlite3.Connection, article_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT id, symptom, solution, category FROM kb_articles WHERE id = ? AND archived_at IS NULL",
        (article_id,),
    ).fetchone()
    return dict(row) if row else None


def create_kb_article(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    symptom = str(data.get("symptom", "")).strip()
    solution = str(data.get("solution", "")).strip()
    category = str(data.get("category", "camera")).strip() or "camera"
    if not symptom or not solution:
        raise ValueError("MISSING_SYMPTOM_OR_SOLUTION")
    cur = conn.execute(
        "INSERT INTO kb_articles(symptom, solution, category) VALUES (?,?,?)",
        (symptom, solution, category),
    )
    conn.commit()
    return get_kb_by_id(conn, int(cur.lastrowid))  # type: ignore[return-value]


def update_kb_article(conn: sqlite3.Connection, article_id: int, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    existing = get_kb_by_id(conn, article_id)
    if not existing:
        return None
    symptom = str(data.get("symptom", existing["symptom"])).strip()
    solution = str(data.get("solution", existing["solution"])).strip()
    category = str(data.get("category", existing["category"])).strip() or "camera"
    if not symptom or not solution:
        raise ValueError("MISSING_SYMPTOM_OR_SOLUTION")
    conn.execute(
        "UPDATE kb_articles SET symptom=?, solution=?, category=? WHERE id=? AND archived_at IS NULL",
        (symptom, solution, category, article_id),
    )
    conn.commit()
    return get_kb_by_id(conn, article_id)


def archive_kb_article(conn: sqlite3.Connection, article_id: int) -> bool:
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cur = conn.execute(
        "UPDATE kb_articles SET archived_at = ? WHERE id = ? AND archived_at IS NULL",
        (now, article_id),
    )
    conn.commit()
    return cur.rowcount > 0


def list_kb_categories(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT category, COUNT(*) AS count FROM kb_articles WHERE archived_at IS NULL "
        "GROUP BY category ORDER BY count DESC, category ASC"
    ).fetchall()
    return [dict(r) for r in rows]


# ---------- IR Samples, History & Dynamic Thresholds (IR-03 / 04 / 05 / 06) ----------

def record_ir_sample(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    camera_name = str(data.get("camera_name", "")).strip()
    cabinet = str(data.get("cabinet", "")).strip()
    if not camera_name or not cabinet:
        raise ValueError("MISSING_CAMERA_OR_CABINET")
    try:
        max_temp_c = float(data["max_temp_c"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("INVALID_MAX_TEMP")
    if not (-50.0 <= max_temp_c <= 500.0):
        raise ValueError("TEMP_OUT_OF_RANGE")

    # 若未显式传入阈值，优先沿用 ir_thresholds 已配置阈值，否则默认 75.0
    th_row = conn.execute(
        "SELECT threshold_c FROM ir_thresholds WHERE camera_name = ?",
        (camera_name,),
    ).fetchone()
    threshold_c = float(data.get("threshold_c", th_row["threshold_c"] if th_row else 75.0))
    sampled_at = str(data.get("sampled_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    cur = conn.execute(
        "INSERT INTO ir_hotspots(camera_name, cabinet, max_temp_c, threshold_c, sampled_at) VALUES (?,?,?,?,?)",
        (camera_name, cabinet, max_temp_c, threshold_c, sampled_at),
    )
    conn.execute(
        "INSERT OR IGNORE INTO ir_thresholds(cabinet, camera_name, threshold_c, updated_at) VALUES (?,?,?,?)",
        (cabinet, camera_name, threshold_c, sampled_at),
    )
    conn.commit()
    return {
        "id": int(cur.lastrowid),
        "camera_name": camera_name,
        "cabinet": cabinet,
        "max_temp_c": max_temp_c,
        "threshold_c": threshold_c,
        "sampled_at": sampled_at,
        "is_alert": 1 if max_temp_c >= threshold_c else 0,
    }


def get_camera_ir_history(conn: sqlite3.Connection, camera_id: int, limit: int = 30) -> Optional[Dict[str, Any]]:
    cam = get_camera_by_id(conn, camera_id)
    if not cam:
        return None
    safe_limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT id, camera_name, cabinet, max_temp_c, threshold_c, sampled_at, "
        "CASE WHEN max_temp_c >= threshold_c THEN 1 ELSE 0 END AS is_alert "
        "FROM ir_hotspots WHERE camera_name = ? AND cabinet = ? ORDER BY sampled_at DESC, id DESC LIMIT ?",
        (cam["camera_name"], cam["cabinet"], safe_limit),
    ).fetchall()
    return {
        "camera_id": camera_id,
        "camera_name": cam["camera_name"],
        "cabinet": cam["cabinet"],
        "channel_no": cam["channel_no"],
        "points": [dict(r) for r in rows],
    }


def list_ir_thresholds(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, cabinet, camera_name, threshold_c, updated_at FROM ir_thresholds ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def update_ir_threshold(conn: sqlite3.Connection, threshold_id: int, threshold_c: float) -> Optional[Dict[str, Any]]:
    if not (0.0 <= threshold_c <= 300.0):
        raise ValueError("THRESHOLD_OUT_OF_RANGE")
    row = conn.execute("SELECT id, cabinet, camera_name FROM ir_thresholds WHERE id = ?", (threshold_id,)).fetchone()
    if not row:
        return None
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    conn.execute(
        "UPDATE ir_thresholds SET threshold_c = ?, updated_at = ? WHERE id = ?",
        (float(threshold_c), now, threshold_id),
    )
    # 同步刷新该相机在热点表中的阈值，使 /api/v1/ir/hotspots/alerts 与 /metrics 立即生效
    conn.execute(
        "UPDATE ir_hotspots SET threshold_c = ? WHERE camera_name = ?",
        (float(threshold_c), row["camera_name"]),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT id, cabinet, camera_name, threshold_c, updated_at FROM ir_thresholds WHERE id = ?",
        (threshold_id,),
    ).fetchone()
    return dict(updated) if updated else None
