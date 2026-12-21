"""P377: 摄像头固件版本与配置基线巡检记录、偏差审计与 CSV 导出服务"""
from __future__ import annotations

import csv
import io
import sqlite3
import time
from typing import Any, Dict, List


def _classify_firmware_status(
    firmware_version: str,
    target_version: str,
    config_sha256: str,
    baseline_sha256: str,
) -> str:
    fw_mismatch = bool(target_version and firmware_version != target_version)
    cfg_mismatch = bool(baseline_sha256 and config_sha256 and config_sha256 != baseline_sha256)
    if fw_mismatch and cfg_mismatch:
        return "outdated_and_drift"
    if fw_mismatch:
        return "outdated"
    if cfg_mismatch:
        return "config_drift"
    return "compliant"


def record_camera_firmware_batch(
    conn: sqlite3.Connection,
    items: List[Dict[str, Any]],
    *,
    actor: str = "operator",
) -> Dict[str, Any]:
    """批量登记或更新摄像头固件版本与配置校验和，自动判定合规/过期/配置漂移状态。"""
    if not isinstance(items, list) or not items:
        raise ValueError("EMPTY_FIRMWARE_RECORDS")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    saved: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE;")
    try:
        for raw in items:
            cam_id = int(raw.get("camera_id", 0))
            fw_ver = str(raw.get("firmware_version", "")).strip()
            target_ver = str(raw.get("target_version", fw_ver)).strip()
            cfg_sha = str(raw.get("config_sha256", "")).strip().lower()
            base_sha = str(raw.get("baseline_sha256", cfg_sha)).strip().lower()

            if cam_id <= 0 or not fw_ver:
                skipped.append({"camera_id": cam_id, "reason": "MISSING_CAMERA_ID_OR_FIRMWARE"})
                continue

            cam_exists = cur.execute(
                "SELECT id FROM camera_ledger WHERE id = ? AND deleted_at IS NULL",
                (cam_id,),
            ).fetchone()
            if not cam_exists:
                skipped.append({"camera_id": cam_id, "reason": "CAMERA_NOT_FOUND"})
                continue

            status = _classify_firmware_status(fw_ver, target_ver, cfg_sha, base_sha)
            cur.execute(
                "INSERT INTO camera_firmware_records(camera_id, firmware_version, target_version, config_sha256, baseline_sha256, status, checked_by, checked_at) "
                "VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(camera_id) DO UPDATE SET firmware_version=excluded.firmware_version, "
                "target_version=excluded.target_version, config_sha256=excluded.config_sha256, "
                "baseline_sha256=excluded.baseline_sha256, status=excluded.status, "
                "checked_by=excluded.checked_by, checked_at=excluded.checked_at",
                (cam_id, fw_ver, target_ver, cfg_sha, base_sha, status, actor, now_iso),
            )
            saved.append({"camera_id": cam_id, "firmware_version": fw_ver, "target_version": target_ver, "status": status})
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "recorded_at": now_iso,
        "saved_count": len(saved),
        "skipped_count": len(skipped),
        "saved": saved,
        "skipped": skipped,
    }


def get_firmware_audit_report(conn: sqlite3.Connection) -> Dict[str, Any]:
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT c.id AS camera_id, c.cabinet, c.channel_no, c.camera_name, c.ip_address, "
            "f.firmware_version, f.target_version, f.config_sha256, f.baseline_sha256, "
            "COALESCE(f.status, 'uninspected') AS status, f.checked_by, f.checked_at "
            "FROM camera_ledger c LEFT JOIN camera_firmware_records f ON c.id = f.camera_id "
            "WHERE c.deleted_at IS NULL ORDER BY c.id ASC"
        ).fetchall()
    ]
    total = len(rows)
    compliant = sum(1 for r in rows if r["status"] == "compliant")
    outdated = sum(1 for r in rows if r["status"] in ("outdated", "outdated_and_drift"))
    drifted = sum(1 for r in rows if r["status"] in ("config_drift", "outdated_and_drift"))
    uninspected = sum(1 for r in rows if r["status"] == "uninspected")
    compliance_rate = round((compliant / total) * 100.0, 1) if total > 0 else 100.0

    return {
        "audited_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_cameras": total,
        "compliant_count": compliant,
        "outdated_count": outdated,
        "config_drift_count": drifted,
        "uninspected_count": uninspected,
        "compliance_rate_pct": compliance_rate,
        "items": rows,
    }


def export_firmware_audit_csv(report: Dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["相机ID", "汇集屏柜", "通道号", "摄像头名称", "IP地址", "当前固件", "目标基线固件", "合规状态", "最近巡检时间"])
    for r in report.get("items", []):
        writer.writerow([
            r.get("camera_id", ""),
            r.get("cabinet", ""),
            r.get("channel_no", ""),
            r.get("camera_name", ""),
            r.get("ip_address", ""),
            r.get("firmware_version") or "-",
            r.get("target_version") or "-",
            r.get("status", "uninspected"),
            r.get("checked_at") or "-",
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
