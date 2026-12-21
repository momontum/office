"""P366: 告警工单 SLA 超时升级后台周期扫描调度器"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional


class AlertEscalationScheduler:
    """后台按周期扫描未确认 firing 工单并执行 SLA 超时自动升级。"""

    def __init__(
        self,
        *,
        repo: Any,
        alert_hub: Any = None,
        interval_sec: float = 60.0,
    ) -> None:
        self.repo = repo
        self.alert_hub = alert_hub
        self.interval_sec = max(1.0, float(interval_sec))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.running: bool = False
        self.total_scans: int = 0
        self.total_escalated: int = 0
        self.last_scan_at: Optional[str] = None
        self.last_error: str = ""

    def run_once(self, *, actor: str = "escalation_scheduler", dry_run: bool = False, now_epoch: Optional[float] = None) -> Dict[str, Any]:
        res = self.repo.evaluate_alert_escalations(
            dry_run=dry_run,
            actor=actor,
            alert_hub=self.alert_hub,
            now_epoch=now_epoch,
        )
        now_iso = res.get("evaluated_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self._lock:
            self.total_scans += 1
            if not dry_run:
                self.total_escalated += int(res.get("escalated_count", 0))
            self.last_scan_at = now_iso
            self.last_error = ""
        return res

    def start(self, interval_sec: Optional[float] = None) -> None:
        with self._lock:
            if interval_sec is not None:
                self.interval_sec = max(1.0, float(interval_sec))
            if self.running:
                return
            self._stop_event.clear()
            self.running = True
            self._thread = threading.Thread(target=self._loop, name="ops-alert-escalation-scheduler", daemon=True)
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
                self.run_once(actor="escalation_scheduler", dry_run=False)
            except Exception as exc:
                with self._lock:
                    self.last_error = str(exc)[:180]

    def configure(
        self,
        *,
        enabled: Optional[bool] = None,
        interval_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        if interval_sec is not None:
            val = float(interval_sec)
            if not (1.0 <= val <= 86400.0):
                raise ValueError("INVALID_ESCALATION_INTERVAL_1_TO_86400")
            with self._lock:
                self.interval_sec = val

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
                "total_scans": self.total_scans,
                "total_escalated": self.total_escalated,
                "last_scan_at": self.last_scan_at,
                "last_error": self.last_error,
            }
