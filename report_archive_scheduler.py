"""P396: 运维报告周期自动归档与滚动清理调度器"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional

from ops_digest_bundle import generate_ops_digest_markdown

ALLOWED_SCHED_TYPES = ("ops_digest", "firmware_plan", "patrol")


class ReportArchiveScheduler:
    """后台周期自动归档运维报告并按保留上限滚动清理旧归档记录。"""

    def __init__(
        self,
        *,
        server_ref: Any,
        repo: Any,
        interval_sec: float = 3600.0,
        report_type: str = "ops_digest",
        keep_archives: int = 60,
    ) -> None:
        self.server_ref = server_ref
        self.repo = repo
        self.interval_sec = max(1.0, float(interval_sec))
        self.report_type = report_type if report_type in ALLOWED_SCHED_TYPES else "ops_digest"
        self.keep_archives = max(1, int(keep_archives))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.running: bool = False
        self.total_runs: int = 0
        self.total_pruned: int = 0
        self.last_archive_id: Optional[int] = None
        self.last_run_at: Optional[str] = None
        self.last_error: str = ""

    def run_once(self, *, trigger: str = "manual", actor: str = "archive_scheduler") -> Dict[str, Any]:
        with self._lock:
            rtype = self.report_type
            keep = self.keep_archives

        period = time.strftime("%Y-%m-%d_%H%M", time.gmtime())
        if rtype == "ops_digest":
            dig = generate_ops_digest_markdown(self.server_ref)
            title = f"自动归档·全量运维合集 ({dig['health_grade']} / {trigger})"
            content_md = dig["markdown"]
        elif rtype == "firmware_plan":
            fp = self.repo.generate_firmware_upgrade_plan()
            title = f"自动归档·固件整改计划 (合规率 {fp['compliance_rate_pct']}%)"
            content_md = fp["markdown"]
        else:
            lp = self.repo.get_patrol_run(None)
            title = f"自动归档·巡检日报 ({trigger})"
            content_md = (lp.get("report_md") if lp else "") or "# 巡检日报自动归档\n\n- 暂无巡检执行记录。\n"

        rec = self.repo.create_report_archive(
            report_type=rtype,
            title=title,
            content_md=content_md,
            period_label=period,
            actor=actor,
        )
        pruned = self.repo.prune_report_archives(keep_count=keep)

        with self._lock:
            self.total_runs += 1
            self.total_pruned += int(pruned)
            self.last_archive_id = int(rec["id"])
            self.last_run_at = rec["archived_at"]
            self.last_error = ""

        return {"archive": rec, "pruned_count": pruned}

    def start(self, interval_sec: Optional[float] = None) -> None:
        with self._lock:
            if interval_sec is not None:
                self.interval_sec = max(1.0, float(interval_sec))
            if self.running:
                return
            self._stop_event.clear()
            self.running = True
            self._thread = threading.Thread(target=self._loop, name="ops-report-archive-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self.running = False
            self._stop_event.set()
            t = self._thread
            self._thread = None
        if t and t.is_alive():
            t.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.wait(self.interval_sec):
            try:
                self.run_once(trigger="scheduled", actor="archive_scheduler")
            except Exception as exc:
                with self._lock:
                    self.last_error = str(exc)[:180]

    def configure(
        self,
        *,
        enabled: Optional[bool] = None,
        interval_sec: Optional[float] = None,
        report_type: Optional[str] = None,
        keep_archives: Optional[int] = None,
    ) -> Dict[str, Any]:
        if interval_sec is not None:
            val = float(interval_sec)
            if not (1.0 <= val <= 604800.0):
                raise ValueError("INVALID_ARCHIVE_INTERVAL_1_TO_604800")
            with self._lock:
                self.interval_sec = val
        if report_type is not None:
            rt = str(report_type).strip().lower()
            if rt not in ALLOWED_SCHED_TYPES:
                raise ValueError(f"INVALID_ARCHIVE_REPORT_TYPE:{rt}")
            with self._lock:
                self.report_type = rt
        if keep_archives is not None:
            k = int(keep_archives)
            if not (1 <= k <= 1000):
                raise ValueError("INVALID_KEEP_ARCHIVES_1_TO_1000")
            with self._lock:
                self.keep_archives = k

        if enabled is True:
            if self.running:
                self.stop()
            self.start(interval_sec=self.interval_sec)
        elif enabled is False:
            self.stop()

        return self.status_dict()

    def status_dict(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "interval_sec": self.interval_sec,
                "report_type": self.report_type,
                "keep_archives": self.keep_archives,
                "total_runs": self.total_runs,
                "total_pruned": self.total_pruned,
                "last_archive_id": self.last_archive_id,
                "last_run_at": self.last_run_at,
                "last_error": self.last_error,
            }
