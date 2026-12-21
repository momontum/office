"""P273: 离线运维全站健康体检评分与一键诊断支持包 (Support Bundle ZIP) 生成与验签"""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import zlib
import time
import zipfile
from typing import Any, Dict, List, Tuple

from backup_service import verify_backup_zip
from governance_catalog import validate_catalog
from support_snapshot import SNAPSHOT_FILES, build_snapshot


_BASE_FILES = {
    "health_check.json", "governance_policy.json", "tls_status.json", "sqlite_meta.json",
    "capture_diagnostics.json", "retention_status.json", "audit_logs.json", "sanitized_backup.zip",
}
_FORMAT_FILES = {"ops-support-bundle-v1": _BASE_FILES, "ops-support-bundle-v2": _BASE_FILES | SNAPSHOT_FILES}


def evaluate_site_health_check(server: Any) -> Dict[str, Any]:
    """对治理服务执行 8 维度全站健康体检，输出 0–100 综合健康分与等级 (A/B/C/D)。"""
    checks: List[Dict[str, Any]] = []
    score = 100

    # 1. SQLite 完整性
    ready_ok, ready_detail = server.repo.check_ready()
    if not ready_ok:
        score -= 30
    checks.append({"name": "sqlite_integrity", "status": "pass" if ready_ok else "fail", "detail": ready_detail})

    # 2. 治理契约一致性
    cat = validate_catalog()
    if not cat["valid"]:
        score -= 15
    checks.append({"name": "governance_catalog", "status": "pass" if cat["valid"] else "fail", "detail": f"total={cat['total']}"})

    # 3. 摄像头在线率
    cams = server.repo.query_cameras()
    total_cams = len(cams)
    online_cams = sum(1 for c in cams if c.get("status") == "online")
    online_ratio = round((online_cams / total_cams) * 100.0, 1) if total_cams else 100.0
    if total_cams > 0 and online_ratio < 80.0:
        score -= 15
    elif total_cams > 0 and online_ratio < 100.0:
        score -= 5
    checks.append({
        "name": "camera_online_ratio",
        "status": "pass" if online_ratio >= 80.0 else "warn",
        "detail": f"{online_cams}/{total_cams} ({online_ratio}%)",
    })

    # 4. 红外越限告警点位
    ir_alerts = server.repo.query_top_hotspots(limit=20, alerts_only=True)
    if len(ir_alerts) >= 3:
        score -= 15
    elif len(ir_alerts) > 0:
        score -= 5
    checks.append({
        "name": "ir_overtemp_alerts",
        "status": "pass" if len(ir_alerts) == 0 else "warn",
        "detail": f"alerting_points={len(ir_alerts)}",
    })

    # 5. 未确认告警工单积压
    firing_tickets = server.repo.list_alert_tickets(status="firing", limit=200)
    if len(firing_tickets) >= 3:
        score -= 10
    elif len(firing_tickets) > 0:
        score -= 5
    checks.append({
        "name": "alert_ticket_backlog",
        "status": "pass" if len(firing_tickets) == 0 else "warn",
        "detail": f"firing={len(firing_tickets)}",
    })

    # 6. 快照存储配额
    ret = server.repo.get_retention_status(snapshot_dir=server.snapshot_dir)
    if ret.get("needs_cleanup"):
        score -= 10
    checks.append({
        "name": "storage_retention_quota",
        "status": "warn" if ret.get("needs_cleanup") else "pass",
        "detail": f"{ret['snapshot_total_mb']}/{ret['snapshot_quota_mb']} MB (patrols={ret['patrol_runs_count']})",
    })

    # 7. 默认只读防线与 RBAC 启用状态
    ro = bool(server.policy.read_only_mode)
    if not ro:
        score -= 15
    checks.append({"name": "security_read_only_guard", "status": "pass" if ro else "warn", "detail": f"read_only={ro}"})

    # 8. TLS 加密状态（局域网明文仅提示 info，不扣分至不合格）
    tls_enabled = bool(getattr(server, "tls_enabled", False))
    checks.append({"name": "transport_tls", "status": "pass" if tls_enabled else "info", "detail": f"https={tls_enabled}"})

    final_score = max(0, min(100, score))
    grade = "A" if final_score >= 90 else ("B" if final_score >= 75 else ("C" if final_score >= 60 else "D"))
    return {
        "score": final_score,
        "grade": grade,
        "status": "healthy" if final_score >= 75 else "attention_needed",
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "uptime_sec": round(time.time() - server.started_at, 2),
        "mcp_active_sessions": server.mcp.active_session_count(),
        "checks": checks,
    }


def build_support_bundle_zip(server: Any, *, actor: str = "admin") -> Tuple[bytes, Dict[str, Any]]:
    """打包一站式排障支持包 ZIP（含全站体检、安全策略、脱敏热备、抓图诊断、审计日志与每文件 SHA-256 清单）。"""
    health = evaluate_site_health_check(server)
    sqlite_meta = server.repo.get_backup_meta()
    sqlite_meta.pop("db_path", None)
    diag = server.repo.diagnose_ir_capture(active_probe=False)
    diag["findings"] = [
        {k: f[k] for k in ("code", "severity", "camera_id", "action") if k in f}
        for f in diag["findings"]
    ]
    diag["recommended_kb"] = [{"id": k["id"]} for k in diag["recommended_kb"]]
    retention = server.repo.get_retention_status(snapshot_dir=server.snapshot_dir)
    retention.pop("snapshot_dir", None)
    audits = [
        {k: row[k] for k in ("ts", "actor", "action", "outcome") if k in row}
        for row in server.auth.list_audit_logs(limit=200)
    ]
    sanitized_zip, _ = server.repo.create_sanitized_backup(mask_ips=True, actor=actor, diagnostic_only=True)
    tls_info = {k: v for k, v in (getattr(server, "tls_info", None) or {}).items()
                if k in {"fingerprint_sha256", "not_before", "not_after"}}
    tls_info["enabled"] = bool(getattr(server, "tls_enabled", False))
    policy_dict = {
        "read_only_mode": server.policy.read_only_mode,
        "allowed_cidrs": list(server.policy.allowed_cidrs),
        "max_body_bytes": server.policy.max_body_bytes,
    }

    entries: Dict[str, bytes] = {
        "health_check.json": json.dumps(health, ensure_ascii=False, indent=2).encode("utf-8"),
        "governance_policy.json": json.dumps(policy_dict, ensure_ascii=False, indent=2).encode("utf-8"),
        "tls_status.json": json.dumps(tls_info, ensure_ascii=False, indent=2).encode("utf-8"),
        "sqlite_meta.json": json.dumps(sqlite_meta, ensure_ascii=False, indent=2).encode("utf-8"),
        "capture_diagnostics.json": json.dumps(diag, ensure_ascii=False, indent=2).encode("utf-8"),
        "retention_status.json": json.dumps(retention, ensure_ascii=False, indent=2).encode("utf-8"),
        "audit_logs.json": json.dumps(audits, ensure_ascii=False, indent=2).encode("utf-8"),
        "sanitized_backup.zip": sanitized_zip,
    }

    entries.update(build_snapshot(server, health))
    files_meta = {
        name: {"size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        for name, raw in entries.items()
    }
    manifest = {
        "format": "ops-support-bundle-v2",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "generated_by": actor,
        "health_score": health["score"],
        "health_grade": health["grade"],
        "files": files_meta,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, raw in entries.items():
            zf.writestr(name, raw)
        zf.writestr("manifest.json", manifest_bytes)
    bundle_bytes = buf.getvalue()
    manifest["bundle_sha256"] = hashlib.sha256(bundle_bytes).hexdigest()
    manifest["bundle_size_bytes"] = len(bundle_bytes)
    return bundle_bytes, manifest


def verify_support_bundle_zip(bundle_bytes: bytes) -> Dict[str, Any]:
    """离线校验 Support Bundle ZIP 的全部条目 SHA-256 与内嵌脱敏数据库完整性。"""
    try:
        with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
            return _verify_members(zf)
    except (ValueError, TypeError, KeyError, AttributeError, RuntimeError, OSError, EOFError,
            zipfile.BadZipFile, sqlite3.Error, zlib.error):
        return {"valid": False, "error": "INVALID_BUNDLE"}


def _verify_members(zf: zipfile.ZipFile) -> Dict[str, Any]:
    names = set(zf.namelist())
    if len(names) != len(zf.infolist()):
        return {"valid": False, "error": "DUPLICATE_ENTRY"}
    if "manifest.json" not in names:
        return {"valid": False, "error": "MISSING_MANIFEST"}
    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    required = _FORMAT_FILES.get(manifest.get("format"))
    if not required or set(manifest.get("files", {})) != required:
        return {"valid": False, "error": "INVALID_MANIFEST"}
    if names - {"manifest.json"} - required:
        return {"valid": False, "error": "UNLISTED_ENTRY"}
    mismatched: List[str] = []
    missing: List[str] = []
    for fname, fmeta in manifest.get("files", {}).items():
        if fname not in names:
            missing.append(fname)
            continue
        actual = hashlib.sha256(zf.read(fname)).hexdigest()
        if actual != fmeta["sha256"] or zf.getinfo(fname).file_size != fmeta["size_bytes"]:
            mismatched.append(fname)
    if missing or mismatched:
        return {"valid": False, "missing": missing, "mismatched": mismatched}

    backup_check = verify_backup_zip(zf.read("sanitized_backup.zip"))
    return {
        "valid": bool(backup_check.get("valid")),
        "format": manifest["format"],
        "file_count": len(required),
        "health_score": manifest.get("health_score"),
        "health_grade": manifest.get("health_grade"),
        "backup_verified": bool(backup_check.get("valid")),
        "sample_ips": backup_check.get("sample_ips", []),
    }
