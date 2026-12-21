"""P406: 五大后台守护调度器批量编排与预设运行模式切换引擎"""
from __future__ import annotations

import time
from typing import Any, Dict, List


SCHEDULER_PROFILES: Dict[str, Dict[str, Any]] = {
    "day_ops": {
        "name": "day_ops",
        "label": "白班常态运维模式",
        "description": "启用高频巡检、SLA超时升级与联邦同步，自动热备与报告归档按小时/日运行",
        "targets": {
            "patrol": {"enabled": True, "interval_sec": 300.0},
            "backup": {"enabled": True, "interval_sec": 3600.0},
            "federation_sync": {"enabled": True, "interval_sec": 120.0},
            "alert_escalation": {"enabled": True, "interval_sec": 60.0},
            "report_archive": {"enabled": True, "interval_sec": 3600.0},
        },
    },
    "night_watch": {
        "name": "night_watch",
        "label": "夜间值守节能模式",
        "description": "保持告警SLA升级与低频巡检，放宽联邦同步间隔并按计划执行夜间热备与归档",
        "targets": {
            "patrol": {"enabled": True, "interval_sec": 900.0},
            "backup": {"enabled": True, "interval_sec": 7200.0},
            "federation_sync": {"enabled": True, "interval_sec": 300.0},
            "alert_escalation": {"enabled": True, "interval_sec": 60.0},
            "report_archive": {"enabled": True, "interval_sec": 7200.0},
        },
    },
    "maintenance_quiet": {
        "name": "maintenance_quiet",
        "label": "计划检修静默模式",
        "description": "暂停巡检抓图与告警SLA升级防误报，保留自动热备与联邦状态同步",
        "targets": {
            "patrol": {"enabled": False},
            "backup": {"enabled": True, "interval_sec": 3600.0},
            "federation_sync": {"enabled": True, "interval_sec": 300.0},
            "alert_escalation": {"enabled": False},
            "report_archive": {"enabled": False},
        },
    },
    "all_paused": {
        "name": "all_paused",
        "label": "全量暂停维护模式",
        "description": "暂停全部五大后台守护线程，便于离线冷备、数据库迁移或硬件割接",
        "targets": {
            "patrol": {"enabled": False},
            "backup": {"enabled": False},
            "federation_sync": {"enabled": False},
            "alert_escalation": {"enabled": False},
            "report_archive": {"enabled": False},
        },
    },
}


def _get_scheduler_map(server: Any) -> Dict[str, Any]:
    return {
        "patrol": server.patrol_scheduler,
        "backup": server.backup_scheduler,
        "federation_sync": server.federation_sync,
        "alert_escalation": server.escalation_scheduler,
        "report_archive": server.archive_scheduler,
    }


def scheduler_statuses(server: Any) -> Dict[str, Dict[str, Any]]:
    return {key: scheduler.status_dict() for key, scheduler in _get_scheduler_map(server).items()}


def list_scheduler_profiles() -> List[Dict[str, Any]]:
    return [dict(v) for v in SCHEDULER_PROFILES.values()]


def batch_configure_schedulers(
    server: Any,
    updates: Dict[str, Dict[str, Any]],
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """按调度器名称映射批量启停或调整参数，支持 dry_run 预检。"""
    if not isinstance(updates, dict) or not updates:
        raise ValueError("EMPTY_SCHEDULER_UPDATES")

    smap = _get_scheduler_map(server)
    unknown = [k for k in updates.keys() if k not in smap]
    if unknown:
        raise ValueError(f"UNKNOWN_SCHEDULER:{','.join(sorted(unknown))}")

    applied: Dict[str, Any] = {}
    for name, cfg in updates.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"INVALID_CONFIG_FOR:{name}")
        sched = smap[name]
        if dry_run:
            st = sched.status_dict()
            preview = dict(st)
            if "enabled" in cfg and cfg["enabled"] is not None:
                preview["running"] = bool(cfg["enabled"])
            if "interval_sec" in cfg and cfg["interval_sec"] is not None:
                preview["interval_sec"] = float(cfg["interval_sec"])
            applied[name] = preview
        else:
            kwargs: Dict[str, Any] = {}
            if "enabled" in cfg and cfg["enabled"] is not None:
                kwargs["enabled"] = bool(cfg["enabled"])
            if "interval_sec" in cfg and cfg["interval_sec"] is not None:
                kwargs["interval_sec"] = float(cfg["interval_sec"])
            if name == "report_archive":
                if "report_type" in cfg and cfg["report_type"] is not None:
                    kwargs["report_type"] = str(cfg["report_type"])
                if "keep_archives" in cfg and cfg["keep_archives"] is not None:
                    kwargs["keep_archives"] = int(cfg["keep_archives"])
            applied[name] = sched.configure(**kwargs)

    full_status = {k: v.status_dict() for k, v in smap.items()}
    return {
        "dry_run": bool(dry_run),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "updated_schedulers": sorted(updates.keys()),
        "running_count": sum(1 for v in full_status.values() if v.get("running")),
        "applied": applied,
        "schedulers": full_status,
    }


def apply_scheduler_profile(
    server: Any,
    *,
    profile_name: str,
    dry_run: bool = False,
) -> Dict[str, Any]:
    key = str(profile_name or "").strip().lower()
    prof = SCHEDULER_PROFILES.get(key)
    if not prof:
        raise ValueError(f"UNKNOWN_SCHEDULER_PROFILE:{key}")
    res = batch_configure_schedulers(server, prof["targets"], dry_run=dry_run)
    return {
        "profile": prof["name"],
        "label": prof["label"],
        **res,
    }
