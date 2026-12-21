"""P311: 局域网多节点联邦后台周期同步调度器（定时扇出聚合 + 降级事件联动 + 快照留存）"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from multi_node_aggregator import aggregate_federation_summary


def save_federation_snapshot(conn: sqlite3.Connection, summary: Dict[str, Any], *, trigger: str = "scheduled") -> Dict[str, Any]:
    cur = conn.execute(
        "INSERT INTO federation_snapshots(trigger, total_nodes, healthy_nodes, degraded_nodes, "
        "total_cameras, total_offline_cameras, total_ir_alerts, elapsed_ms, summary_json, synced_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            trigger,
            int(summary.get("total_nodes", 0)),
            int(summary.get("healthy_nodes", 0)),
            int(summary.get("degraded_nodes", 0)),
            int(summary.get("total_cameras", 0)),
            int(summary.get("total_offline_cameras", 0)),
            int(summary.get("total_ir_alerts", 0)),
            float(summary.get("sync_elapsed_ms", 0.0)),
            json.dumps(summary, ensure_ascii=False),
            str(summary.get("aggregated_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
        ),
    )
    conn.commit()
    snap_id = int(cur.lastrowid)
    return {
        "id": snap_id,
        "trigger": trigger,
        "total_nodes": summary.get("total_nodes", 0),
        "healthy_nodes": summary.get("healthy_nodes", 0),
        "degraded_nodes": summary.get("degraded_nodes", 0),
        "total_cameras": summary.get("total_cameras", 0),
        "total_offline_cameras": summary.get("total_offline_cameras", 0),
        "total_ir_alerts": summary.get("total_ir_alerts", 0),
        "synced_at": summary.get("aggregated_at"),
    }


def list_federation_snapshots(conn: sqlite3.Connection, *, limit: int = 30) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT id, trigger, total_nodes, healthy_nodes, degraded_nodes, total_cameras, "
        "total_offline_cameras, total_ir_alerts, elapsed_ms, synced_at "
        "FROM federation_snapshots ORDER BY id DESC LIMIT ?",
        (safe_limit,),
    ).fetchall()
    return [dict(r) for r in rows]


class FederationSyncScheduler:
    """后台周期联邦巡检调度器，支持热配置启停、间隔调整与降级告警广播。"""

    def __init__(
        self,
        *,
        repo: Any,
        alert_hub: Any = None,
        interval_sec: float = 300.0,
        keep_snapshots: int = 200,
    ) -> None:
        self.repo = repo
        self.alert_hub = alert_hub
        self.interval_sec = max(1.0, float(interval_sec))
        self.keep_snapshots = max(1, int(keep_snapshots))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.running: bool = False
        self.total_syncs: int = 0
        self.last_sync_at: Optional[str] = None
        self.last_error: str = ""

    def run_once(self, *, trigger: str = "manual", timeout_sec: float = 2.0) -> Dict[str, Any]:
        t0 = time.perf_counter()
        nodes = self.repo.list_federation_nodes()
        summary = aggregate_federation_summary(nodes, timeout_sec=timeout_sec)
        summary["sync_elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        saved = self.repo.save_federation_snapshot(summary, trigger=trigger)

        # 滚动裁剪超出 keep_snapshots 的快照
        with self.repo._lock:
            old_ids = [
                int(r[0])
                for r in self.repo._conn.execute(
                    "SELECT id FROM federation_snapshots ORDER BY id DESC LIMIT -1 OFFSET ?",
                    (self.keep_snapshots,),
                ).fetchall()
            ]
            if old_ids:
                ph = ",".join("?" for _ in old_ids)
                self.repo._conn.execute(f"DELETE FROM federation_snapshots WHERE id IN ({ph})", old_ids)
                self.repo._conn.commit()

        if int(summary.get("degraded_nodes", 0)) > 0 and self.alert_hub:
            self.alert_hub.publish(
                event_type="federation_degraded",
                severity="warning",
                source="federation_sync_scheduler",
                message=f"联邦周期同步发现 {summary['degraded_nodes']}/{summary['total_nodes']} 个节点降级",
                payload={"snapshot_id": saved["id"], "degraded_nodes": summary["degraded_nodes"]},
            )

        with self._lock:
            self.total_syncs += 1
            self.last_sync_at = saved["synced_at"]
            self.last_error = ""
        return {"snapshot": saved, "summary": summary}

    def start(self, interval_sec: Optional[float] = None) -> None:
        with self._lock:
            if interval_sec is not None:
                self.interval_sec = max(1.0, float(interval_sec))
            if self.running:
                return
            self._stop_event.clear()
            self.running = True
            self._thread = threading.Thread(target=self._loop, name="ops-federation-sync", daemon=True)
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
                self.run_once(trigger="scheduled")
            except Exception as exc:
                with self._lock:
                    self.last_error = str(exc)[:180]

    def configure(
        self,
        *,
        enabled: Optional[bool] = None,
        interval_sec: Optional[float] = None,
        keep_snapshots: Optional[int] = None,
    ) -> Dict[str, Any]:
        if interval_sec is not None:
            val = float(interval_sec)
            if not (1.0 <= val <= 86400.0):
                raise ValueError("INVALID_FED_SYNC_INTERVAL_1_TO_86400")
            with self._lock:
                self.interval_sec = val
        if keep_snapshots is not None:
            k = int(keep_snapshots)
            if not (1 <= k <= 2000):
                raise ValueError("INVALID_KEEP_SNAPSHOTS_1_TO_2000")
            with self._lock:
                self.keep_snapshots = k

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
                "keep_snapshots": self.keep_snapshots,
                "total_syncs": self.total_syncs,
                "last_sync_at": self.last_sync_at,
                "last_error": self.last_error,
            }
