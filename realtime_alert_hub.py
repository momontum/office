"""P250 + P291: 实时告警 SSE 广播中心 + 非阻塞异步企业 IM 外发桥接器"""
from __future__ import annotations

import json
import queue
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class AlertEvent:
    event_id: int
    event_type: str   # ir_overtemp_alert | camera_offline | capture_failed | federation_degraded | system_info
    severity: str     # info | warning | critical
    source: str
    message: str
    payload: Dict[str, Any]
    ts: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_sse_frame(self) -> bytes:
        data_json = json.dumps(self.to_dict(), ensure_ascii=False)
        return f"id: {self.event_id}\nevent: {self.event_type}\ndata: {data_json}\n\n".encode("utf-8")


ListenerFunc = Callable[[AlertEvent], None]


class RealtimeAlertHub:
    """线程安全发布/订阅告警总线，支持 SSE 实时流与可插拔事件监听器。"""

    def __init__(self, max_history: int = 200) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self._history: Deque[AlertEvent] = deque(maxlen=max_history)
        self._subscribers: Dict[int, "queue.Queue[AlertEvent]"] = {}
        self._sub_seq = 0
        self._listeners: List[ListenerFunc] = []

    def add_listener(self, fn: ListenerFunc) -> None:
        with self._lock:
            if fn not in self._listeners:
                self._listeners.append(fn)

    def remove_listener(self, fn: ListenerFunc) -> None:
        with self._lock:
            if fn in self._listeners:
                self._listeners.remove(fn)

    def publish(
        self,
        *,
        event_type: str,
        severity: str,
        source: str,
        message: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> AlertEvent:
        with self._lock:
            self._seq += 1
            ev = AlertEvent(
                event_id=self._seq,
                event_type=event_type,
                severity=severity,
                source=source,
                message=message,
                payload=payload or {},
                ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
            self._history.append(ev)
            subs = list(self._subscribers.values())
            listeners = list(self._listeners)

        for q in subs:
            try:
                q.put_nowait(ev)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(ev)
                except Exception:
                    pass

        for fn in listeners:
            try:
                fn(ev)
            except Exception:
                pass
        return ev

    def recent(self, limit: int = 20, after_id: int = 0) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with self._lock:
            items = [e.to_dict() for e in self._history if e.event_id > after_id]
        return items[-safe_limit:]

    def subscribe(self, last_event_id: int = 0) -> Tuple[int, "queue.Queue[AlertEvent]", List[AlertEvent]]:
        q: "queue.Queue[AlertEvent]" = queue.Queue(maxsize=128)
        with self._lock:
            self._sub_seq += 1
            sub_id = self._sub_seq
            self._subscribers[sub_id] = q
            replay = [e for e in self._history if e.event_id > last_event_id]
        return sub_id, q, replay

    def unsubscribe(self, sub_id: int) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


class AlertOutboundBridge:
    """将 RealtimeAlertHub 事件异步桥接至 OutboundNotifierManager（有界队列 + 单工作线程防阻塞）。"""

    def __init__(
        self,
        *,
        hub: RealtimeAlertHub,
        notifier: Any,
        enabled: bool = True,
        min_severity: str = "warning",
        max_queue_size: int = 256,
    ) -> None:
        self.hub = hub
        self.notifier = notifier
        self._lock = threading.Lock()
        self.enabled = bool(enabled)
        self.min_severity = min_severity
        self._queue: "queue.Queue[Optional[AlertEvent]]" = queue.Queue(maxsize=max_queue_size)
        self._stop_event = threading.Event()
        self.dispatched_events = 0
        self.dropped_events = 0
        self.last_dispatch_at: Optional[str] = None
        self.last_error: str = ""

        self._worker = threading.Thread(target=self._run, name="ops-alert-outbound-bridge", daemon=True)
        self._worker.start()
        self.hub.add_listener(self._on_event)

    @staticmethod
    def _sev_rank(sev: str) -> int:
        return {"info": 1, "warning": 2, "critical": 3}.get(str(sev).lower(), 2)

    def _on_event(self, ev: AlertEvent) -> None:
        with self._lock:
            if not self.enabled:
                return
            if self._sev_rank(ev.severity) < self._sev_rank(self.min_severity):
                return
        try:
            self._queue.put_nowait(ev)
        except queue.Full:
            with self._lock:
                self.dropped_events += 1

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                ev = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            if ev is None:
                break
            try:
                res = self.notifier.dispatch_event(ev.to_dict())
                with self._lock:
                    if res.get("targeted", 0) > 0:
                        self.dispatched_events += 1
                        self.last_dispatch_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            except Exception as exc:
                with self._lock:
                    self.last_error = str(exc)[:180]
            finally:
                self._queue.task_done()

    def configure(self, *, enabled: Optional[bool] = None, min_severity: Optional[str] = None) -> Dict[str, Any]:
        if min_severity is not None:
            ms = str(min_severity).strip().lower()
            if ms not in ("info", "warning", "critical"):
                raise ValueError(f"INVALID_MIN_SEVERITY:{min_severity}")
            with self._lock:
                self.min_severity = ms
        if enabled is not None:
            with self._lock:
                self.enabled = bool(enabled)
        return self.status_dict()

    def flush(self, timeout_sec: float = 2.0) -> None:
        deadline = time.time() + timeout_sec
        while self._queue.unfinished_tasks > 0 and time.time() < deadline:
            time.sleep(0.02)

    def stop(self) -> None:
        self.hub.remove_listener(self._on_event)
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._worker.is_alive():
            self._worker.join(timeout=2.0)

    def status_dict(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "min_severity": self.min_severity,
                "queue_depth": self._queue.qsize(),
                "dispatched_events": self.dispatched_events,
                "dropped_events": self.dropped_events,
                "last_dispatch_at": self.last_dispatch_at,
                "last_error": self.last_error,
            }
