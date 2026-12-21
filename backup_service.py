"""P216: SQLite 元信息探针与脱敏只读备份包导出服务 (ADM-03 / ADM-04)"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import time
import zipfile
from typing import Any, Dict, Tuple


def _mask_ip(ip_str: str) -> str:
    """保留前两段网段用于排障定位，对后两段做脱敏处理。"""
    parts = ip_str.strip().split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return f"{parts[0]}.{parts[1]}.*.*"
    if ":" in ip_str:
        chunks = ip_str.split(":")
        return ":".join(chunks[:2]) + ":****"
    return "***"


def _mask_sensitive_text(text: str) -> str:
    """脱敏备注或扩展字段中可能出现的手机号、密码/Token字样。"""
    if not text:
        return ""
    masked = re.sub(r"(?i)(password|passwd|pwd|token|secret)\s*[:=]\s*[^\s,;\"'}]+", r"\1=***", text)
    masked = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", lambda m: m.group(0)[:3] + "****" + m.group(0)[-4:], masked)
    return masked


def inspect_sqlite_meta(conn: sqlite3.Connection, db_path: str) -> Dict[str, Any]:
    """ADM-03: 读取 SQLite WAL 状态、表记录统计、页大小与逻辑数据 SHA-256 摘要。"""
    cur = conn.cursor()
    journal_mode = cur.execute("PRAGMA journal_mode;").fetchone()[0]
    page_count = cur.execute("PRAGMA page_count;").fetchone()[0]
    page_size = cur.execute("PRAGMA page_size;").fetchone()[0]
    integrity = cur.execute("PRAGMA quick_check;").fetchone()[0]

    tables = {}
    digest = hashlib.sha256()
    for tbl in ("camera_ledger", "ir_hotspots", "kb_articles"):
        rows = cur.execute(f"SELECT * FROM {tbl} ORDER BY id ASC").fetchall()
        tables[tbl] = len(rows)
        for r in rows:
            digest.update(json.dumps(dict(r), ensure_ascii=False, sort_keys=True).encode("utf-8"))

    file_size = os.path.getsize(db_path) if (db_path != ":memory:" and os.path.exists(db_path)) else page_count * page_size
    return {
        "db_path": db_path,
        "journal_mode": journal_mode,
        "quick_check": integrity,
        "estimated_bytes": file_size,
        "table_counts": tables,
        "logical_sha256": digest.hexdigest(),
        "inspected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def export_sanitized_backup_zip(
    conn: sqlite3.Connection,
    *,
    mask_ips: bool = True,
    actor: str = "admin",
    diagnostic_only: bool = False,
) -> Tuple[bytes, Dict[str, Any]]:
    """ADM-04: 使用 SQLite Online Backup API 克隆到临时文件 -> 脱敏 -> 打包 ZIP + manifest.json (含 SHA-256)。"""
    with tempfile.TemporaryDirectory(prefix="ops_backup_") as tmpdir:
        snap_path = os.path.join(tmpdir, "ops_sanitized.sqlite3")
        # In-memory diagnostics avoid temporary database locks on Windows. Python
        # 3.10 and SQLite builds without serialize() retain the file-backed path.
        in_memory = diagnostic_only and hasattr(sqlite3.Connection, "serialize")
        dst = sqlite3.connect(":memory:" if in_memory else snap_path)
        try:
            if diagnostic_only:
                # A support ZIP can leave the site. Do not clone user hashes, webhooks,
                # audit payloads, archived reports, revision histories or free-form notes.
                dst.execute("CREATE TABLE camera_ledger (id INTEGER PRIMARY KEY, cabinet TEXT, "
                            "channel_no TEXT, status TEXT, ip_address TEXT, remark TEXT DEFAULT '', "
                            "custom_attrs_json TEXT DEFAULT '{}')")
                rows = conn.execute("SELECT id, cabinet, channel_no, status, ip_address "
                                    "FROM camera_ledger WHERE deleted_at IS NULL")
                writer = dst.cursor()
                try:
                    writer.executemany(
                        "INSERT INTO camera_ledger(id, cabinet, channel_no, status, ip_address) VALUES (?,?,?,?,?)",
                        ((cid, cab, channel, status, _mask_ip(ip)) for cid, cab, channel, status, ip in rows),
                    )
                    masked_count = writer.rowcount
                finally:
                    writer.close()
                    rows.close()
            else:
                conn.backup(dst)
                dst.row_factory = sqlite3.Row
                cur = dst.cursor()

                # 对 camera_ledger 中的 IP、备注与扩展 JSON 脱敏
                rows = cur.execute("SELECT id, ip_address, remark, custom_attrs_json FROM camera_ledger").fetchall()
                masked_count = 0
                for r in rows:
                    new_ip = _mask_ip(r["ip_address"]) if mask_ips else r["ip_address"]
                    new_remark = _mask_sensitive_text(r["remark"] or "")
                    new_custom = _mask_sensitive_text(r["custom_attrs_json"] or "{}")
                    cur.execute(
                        "UPDATE camera_ledger SET ip_address=?, remark=?, custom_attrs_json=? WHERE id=?",
                        (new_ip, new_remark, new_custom, r["id"]),
                    )
                    masked_count += 1

                # 对知识库中的潜在敏感凭据脱敏
                kb_rows = cur.execute("SELECT id, solution FROM kb_articles").fetchall()
                for kr in kb_rows:
                    cur.execute(
                        "UPDATE kb_articles SET solution=? WHERE id=?",
                        (_mask_sensitive_text(kr["solution"] or ""), kr["id"]),
                    )

                cur.close()
            dst.commit()
            if in_memory:
                db_bytes = dst.serialize()
            else:
                dst.execute("VACUUM;").close()
                dst.commit()
        finally:
            dst.close()

        if not in_memory:
            with open(snap_path, "rb") as f:
                db_bytes = f.read()

        db_sha256 = hashlib.sha256(db_bytes).hexdigest()
        manifest = {
            "format": "ops-diagnostic-sample-v1" if diagnostic_only else "ops-sanitized-backup-v1",
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "exported_by": actor,
            "mask_ips": mask_ips,
            "sanitized_camera_rows": masked_count,
            "files": {
                "ops_sanitized.sqlite3": {
                    "size_bytes": len(db_bytes),
                    "sha256": db_sha256,
                }
            },
        }
        manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("ops_sanitized.sqlite3", db_bytes)
            zf.writestr("manifest.json", manifest_bytes)
        zip_bytes = buf.getvalue()
        manifest["bundle_sha256"] = hashlib.sha256(zip_bytes).hexdigest()
        manifest["bundle_size_bytes"] = len(zip_bytes)
        return zip_bytes, manifest


def verify_backup_zip(zip_bytes: bytes) -> Dict[str, Any]:
    """离线校验导出的脱敏备份 ZIP 完整性与 SHA-256 一致性。"""
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        if not {"ops_sanitized.sqlite3", "manifest.json"} <= names:
            return {"valid": False, "error": "MISSING_REQUIRED_ENTRIES"}
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        db_bytes = zf.read("ops_sanitized.sqlite3")
        expected_sha = manifest["files"]["ops_sanitized.sqlite3"]["sha256"]
        actual_sha = hashlib.sha256(db_bytes).hexdigest()
        if actual_sha != expected_sha:
            return {"valid": False, "error": "SHA256_MISMATCH", "expected": expected_sha, "actual": actual_sha}

        with tempfile.TemporaryDirectory(prefix="ops_verify_") as tmpdir:
            p = os.path.join(tmpdir, "check.sqlite3")
            with open(p, "wb") as f:
                f.write(db_bytes)
            c = sqlite3.connect(p)
            try:
                qc = c.execute("PRAGMA quick_check;").fetchone()[0]
                ips = [r[0] for r in c.execute("SELECT ip_address FROM camera_ledger").fetchall()]
            finally:
                c.close()

        return {
            "valid": qc == "ok",
            "sqlite_quick_check": qc,
            "sha256": actual_sha,
            "camera_count": len(ips),
            "sample_ips": ips[:5],
            "manifest": manifest,
        }
