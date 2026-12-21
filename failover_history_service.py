"""P337: 联邦主备故障转移历史记录与冷却防抖状态机"""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, List, Optional

from federation_failover_service import score_federation_nodes


class FailoverStateController:
    """结合冷却防抖窗口记录主备节点切换历史，防止瞬时抖动频繁切主。"""

    def __init__(self, *, db_conn: sqlite3.Connection, db_lock: Any, cooldown_sec: float = 30.0) -> None:
        self._conn = db_conn
        self._db_lock = db_lock
        self.cooldown_sec = max(0.0, float(cooldown_sec))
        self._last_switch_epoch: float = 0.0
        self._current_primary_name: Optional[str] = None

    def evaluate_and_record(
        self,
        summary: Dict[str, Any],
        *,
        force: bool = False,
        actor: str = "system",
    ) -> Dict[str, Any]:
        plan = score_federation_nodes(summary)
        cand = plan.get("primary_node")
        cand_name = cand.get("node_name") if cand else None
        now_epoch = time.time()
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_epoch))

        switched = False
        suppressed_by_cooldown = False
        reason = "no_change"

        if cand_name and cand_name != self._current_primary_name:
            if self._current_primary_name is None:
                switched = True
                reason = "initial_primary_selected"
            elif force or (now_epoch - self._last_switch_epoch) >= self.cooldown_sec:
                switched = True
                reason = "failover_switched"
            else:
                suppressed_by_cooldown = True
                reason = "cooldown_debounced"

            if switched:
                prev = self._current_primary_name or ""
                self._current_primary_name = cand_name
                self._last_switch_epoch = now_epoch
                with self._db_lock:
                    self._conn.execute(
                        "INSERT INTO failover_events(from_node, to_node, reason, actor, primary_weight, plan_json, created_at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (
                            prev,
                            cand_name,
                            reason,
                            actor,
                            float(cand.get("health_weight", 0.0)),
                            json.dumps(plan, ensure_ascii=False),
                            now_iso,
                        ),
                    )
                    self._conn.commit()

        rem_cooldown = round(max(0.0, self.cooldown_sec - (now_epoch - self._last_switch_epoch)), 2) if self._last_switch_epoch else 0.0
        return {
            **plan,
            "active_primary": self._current_primary_name,
            "switched": switched,
            "switch_reason": reason,
            "suppressed_by_cooldown": suppressed_by_cooldown,
            "cooldown_sec": self.cooldown_sec,
            "remaining_cooldown_sec": rem_cooldown,
        }

    def list_events(self, *, limit: int = 30) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with self._db_lock:
            rows = self._conn.execute(
                "SELECT id, from_node, to_node, reason, actor, primary_weight, created_at "
                "FROM failover_events ORDER BY id DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
        return [dict(r) for r in rows]
