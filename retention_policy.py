"""P261: 红外抓图快照与巡检日报双维度滚动清理引擎（按留存天数 + 容量配额 + 干跑预检）"""
from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional


MANAGED_SNAPSHOT_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".tmp")


@dataclass
class RetentionConfig:
    max_snapshot_age_days: int = 14
    max_snapshot_mb: float = 512.0
    max_patrol_runs: int = 200
    max_patrol_age_days: int = 90


def _scan_snapshot_files(snapshot_dir: Optional[str]) -> List[Dict[str, Any]]:
    if not snapshot_dir or not os.path.isdir(snapshot_dir):
        return []
    root_real = os.path.realpath(snapshot_dir)
    files: List[Dict[str, Any]] = []
    for fn in sorted(os.listdir(root_real)):
        if not fn.lower().endswith(MANAGED_SNAPSHOT_EXTS):
            continue
        full = os.path.realpath(os.path.join(root_real, fn))
        # 安全边界：严禁越权扫描或删除快照目录之外的文件（如符号链接逃逸）
        if not full.startswith(root_real + os.sep) or not os.path.isfile(full):
            continue
        st = os.stat(full)
        files.append({
            "name": fn,
            "path": full,
            "size_bytes": int(st.st_size),
            "mtime": float(st.st_mtime),
        })
    # 按修改时间升序（最旧优先清理）
    files.sort(key=lambda x: (x["mtime"], x["name"]))
    return files


def inspect_retention_status(
    conn: sqlite3.Connection,
    *,
    snapshot_dir: Optional[str] = None,
    config: Optional[RetentionConfig] = None,
) -> Dict[str, Any]:
    cfg = config or RetentionConfig()
    snap_files = _scan_snapshot_files(snapshot_dir)
    total_bytes = sum(f["size_bytes"] for f in snap_files)
    max_bytes = int(cfg.max_snapshot_mb * 1024 * 1024)
    patrol_count = int(conn.execute("SELECT COUNT(*) FROM patrol_runs").fetchone()[0])

    oldest_snap_age_days = 0.0
    if snap_files:
        oldest_snap_age_days = round(max(0.0, (time.time() - snap_files[0]["mtime"]) / 86400.0), 2)

    return {
        "snapshot_dir": snapshot_dir or "",
        "snapshot_file_count": len(snap_files),
        "snapshot_total_bytes": total_bytes,
        "snapshot_total_mb": round(total_bytes / (1024.0 * 1024.0), 3),
        "snapshot_quota_mb": cfg.max_snapshot_mb,
        "quota_utilization_pct": round((total_bytes / max(max_bytes, 1)) * 100.0, 2),
        "oldest_snapshot_age_days": oldest_snap_age_days,
        "patrol_runs_count": patrol_count,
        "policy": asdict(cfg),
        "needs_cleanup": (
            total_bytes > max_bytes
            or oldest_snap_age_days > cfg.max_snapshot_age_days
            or patrol_count > cfg.max_patrol_runs
        ),
    }


def run_retention_cleanup(
    conn: sqlite3.Connection,
    *,
    snapshot_dir: Optional[str] = None,
    config: Optional[RetentionConfig] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """执行快照文件（超期 + 超容量配额）与巡检历史表的滚动清理；dry_run=True 时仅预览不删除。"""
    cfg = config or RetentionConfig()
    now = time.time()
    age_cutoff = now - max(0, int(cfg.max_snapshot_age_days)) * 86400.0
    max_bytes = max(0, int(float(cfg.max_snapshot_mb) * 1024 * 1024))

    snap_files = _scan_snapshot_files(snapshot_dir)
    to_delete: List[Dict[str, Any]] = []
    remaining: List[Dict[str, Any]] = []

    # 阶段 1：筛选超出留存天数的旧快照
    for f in snap_files:
        if f["mtime"] < age_cutoff:
            to_delete.append({**f, "reason": "age_expired"})
        else:
            remaining.append(f)

    # 阶段 2：若剩余容量仍超出配额，按最旧优先继续淘汰
    rem_bytes = sum(f["size_bytes"] for f in remaining)
    idx = 0
    while rem_bytes > max_bytes and idx < len(remaining):
        victim = remaining[idx]
        to_delete.append({**victim, "reason": "quota_exceeded"})
        rem_bytes -= victim["size_bytes"]
        idx += 1

    deleted_snap_names: List[str] = []
    freed_bytes = 0
    for item in to_delete:
        if not dry_run:
            try:
                os.remove(item["path"])
            except FileNotFoundError:
                continue
        deleted_snap_names.append(item["name"])
        freed_bytes += item["size_bytes"]

    # 阶段 3：清理超出保留条数上限的巡检历史（始终至少保留最新 1 条）
    keep_runs = max(1, int(cfg.max_patrol_runs))
    old_run_rows = conn.execute(
        "SELECT id FROM patrol_runs ORDER BY id DESC LIMIT -1 OFFSET ?",
        (keep_runs,),
    ).fetchall()
    pruned_run_ids = [int(r[0]) for r in old_run_rows]

    if pruned_run_ids and not dry_run:
        placeholders = ",".join("?" for _ in pruned_run_ids)
        conn.execute(f"DELETE FROM patrol_runs WHERE id IN ({placeholders})", pruned_run_ids)
        conn.commit()

    after = inspect_retention_status(conn, snapshot_dir=snapshot_dir, config=cfg)
    return {
        "dry_run": dry_run,
        "deleted_snapshots_count": len(deleted_snap_names),
        "deleted_snapshots_sample": deleted_snap_names[:20],
        "freed_bytes": freed_bytes,
        "freed_mb": round(freed_bytes / (1024.0 * 1024.0), 3),
        "pruned_patrol_runs_count": len(pruned_run_ids),
        "status_after": after,
    }
