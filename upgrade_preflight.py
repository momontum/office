"""P297: 系统运行态配置查验与离线版本升级预检引擎"""
from __future__ import annotations

import os
import platform
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, List

from app_version import APP_VERSION
from governance_catalog import validate_catalog
from schema_migrator import MIGRATIONS


def inspect_runtime_config(server: Any) -> Dict[str, Any]:
    """SYS-01: 返回脱敏后的当前运行时配置快照（绝不暴露密码哈希或管理员 Token）。"""
    host, port = server.server_address
    return {
        "server_version": APP_VERSION,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "bind_host": host,
        "bind_port": port,
        "db_path": server.repo.db_path,
        "snapshot_dir": server.snapshot_dir or "",
        "backup_dir": server.backup_scheduler.status_dict().get("backup_dir", ""),
        "read_only_mode": server.policy.read_only_mode,
        "max_body_bytes": server.policy.max_body_bytes,
        "allowed_cidrs": list(server.policy.allowed_cidrs),
        "tls_enabled": bool(getattr(server, "tls_enabled", False)),
        "webhook_secret_configured": bool(getattr(server, "webhook_secret", None)),
        "patrol_scheduler": server.patrol_scheduler.status_dict(),
        "backup_scheduler": server.backup_scheduler.status_dict(),
        "alert_bridge": server.alert_bridge.status_dict(),
        "federation_sync": server.federation_sync.status_dict(),
        "escalation_scheduler": server.escalation_scheduler.status_dict(),
        "archive_scheduler": server.archive_scheduler.status_dict(),
    }


def run_upgrade_preflight(server: Any, *, min_free_mb: float = 100.0) -> Dict[str, Any]:
    """SYS-02: 执行 6 项离线升级前预检。"""
    checks: List[Dict[str, Any]] = []
    py_ok = sys.version_info >= (3, 10)
    checks.append({"name": "python_runtime_version", "passed": py_ok, "detail": f"Python {platform.python_version()}"})

    ready_ok, ready_detail = server.repo.check_ready()
    checks.append({"name": "sqlite_integrity_ready", "passed": ready_ok, "detail": f"quick_check={ready_detail.get('sqlite_check')}"})

    mig_rep = getattr(server.repo, "migration_report", {"current_version": 0, "up_to_date": False})
    mig_ok = bool(mig_rep.get("up_to_date")) and int(mig_rep.get("current_version", 0)) == MIGRATIONS[-1][0]
    checks.append({"name": "schema_migrations_up_to_date", "passed": mig_ok, "detail": f"v{mig_rep.get('current_version')}/v{MIGRATIONS[-1][0]}"})

    check_dir = os.path.dirname(os.path.abspath(server.repo.db_path)) if server.repo.db_path != ":memory:" else tempfile.gettempdir()
    try:
        usage = shutil.disk_usage(check_dir)
        if usage.total == 0:
            disk_ok, disk_detail = True, "virtual_fs_unreported_quota"
        else:
            free_mb = round(usage.free / (1024.0 * 1024.0), 1)
            disk_ok, disk_detail = free_mb >= float(min_free_mb), f"free={free_mb}MB"
    except Exception as exc:
        disk_ok, disk_detail = False, f"error={exc}"
    checks.append({"name": "disk_free_space", "passed": disk_ok, "detail": disk_detail})

    cat = validate_catalog()
    checks.append({"name": "governance_catalog_integrity", "passed": bool(cat["valid"]), "detail": f"endpoints={cat['total']}"})

    sec_ok = bool(server.policy.read_only_mode)
    checks.append({"name": "security_baseline_readonly", "passed": sec_ok, "detail": f"read_only_mode={sec_ok}"})

    return {
        "upgrade_ready": all(c["passed"] for c in checks),
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "checks": checks,
    }


def build_system_overview(server: Any) -> Dict[str, Any]:
    """SYS-03: 汇总系统运行态全景指标。"""
    cams = server.repo.query_cameras()
    online = sum(1 for c in cams if c.get("status") == "online")
    ir_alerts = server.repo.query_top_hotspots(limit=50, alerts_only=True)
    firing = server.repo.list_alert_tickets(status="firing", limit=200)
    return {
        "version": APP_VERSION,
        "uptime_sec": round(time.time() - server.started_at, 2),
        "tls_enabled": bool(getattr(server, "tls_enabled", False)),
        "endpoints_total": validate_catalog()["total"],
        "mcp_tools_count": len(server.mcp.list_tools_metadata()),
        "mcp_resources_count": len(server.mcp.rp.list_resources()),
        "mcp_prompts_count": len(server.mcp.rp.list_prompts()),
        "mcp_active_sessions": server.mcp.active_session_count(),
        "cameras_online": online,
        "cameras_total": len(cams),
        "ir_alert_count": len(ir_alerts),
        "firing_tickets_count": len(firing),
        "notification_channels_count": len(server.notifier.list_channels()),
        "patrol_scheduler_running": server.patrol_scheduler.status_dict()["running"],
        "backup_scheduler_running": server.backup_scheduler.status_dict()["running"],
        "federation_sync_running": server.federation_sync.status_dict()["running"],
        "alert_bridge_enabled": server.alert_bridge.status_dict()["enabled"],
    }
