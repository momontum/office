"""P257: Alertmanager Webhook 双向闭环接收、告警静默窗口与工单确认/解决状态机"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from typing import Any, Dict, List, Optional


def _now_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _compute_fingerprint(alert: Dict[str, Any]) -> str:
    if alert.get("fingerprint"):
        return str(alert["fingerprint"]).strip()
    labels = alert.get("labels") or {}
    canonical = json.dumps(labels, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


def create_silence(
    conn: sqlite3.Connection,
    *,
    alertname: str = "",
    cabinet: str = "",
    duration_minutes: int = 60,
    reason: str = "",
    created_by: str = "admin",
) -> Dict[str, Any]:
    if not alertname.strip() and not cabinet.strip():
        raise ValueError("SILENCE_MATCHER_REQUIRED")
    mins = max(1, min(int(duration_minutes), 10080))  # 1 分钟 ~ 7 天
    now_ts = time.time()
    expires_ts = now_ts + mins * 60.0
    now_iso = _now_utc()
    expires_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(expires_ts))

    cur = conn.execute(
        "INSERT INTO alert_silences(alertname, cabinet, reason, created_by, created_at, expires_at, expires_epoch) "
        "VALUES (?,?,?,?,?,?,?)",
        (alertname.strip(), cabinet.strip(), reason.strip(), created_by, now_iso, expires_iso, expires_ts),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM alert_silences WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)  # type: ignore[arg-type]


def list_active_silences(conn: sqlite3.Connection, *, include_expired: bool = False) -> List[Dict[str, Any]]:
    if include_expired:
        rows = conn.execute("SELECT * FROM alert_silences ORDER BY id DESC").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM alert_silences WHERE expires_epoch > ? ORDER BY id DESC",
            (time.time(),),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_silence(conn: sqlite3.Connection, silence_id: int) -> bool:
    cur = conn.execute("DELETE FROM alert_silences WHERE id = ?", (silence_id,))
    conn.commit()
    return cur.rowcount > 0


def find_matching_silence(conn: sqlite3.Connection, alertname: str, cabinet: str) -> Optional[Dict[str, Any]]:
    now_ts = time.time()
    rows = conn.execute(
        "SELECT * FROM alert_silences WHERE expires_epoch > ? ORDER BY id DESC",
        (now_ts,),
    ).fetchall()
    for r in rows:
        m_alert = (r["alertname"] or "").strip()
        m_cab = (r["cabinet"] or "").strip()
        alert_ok = (not m_alert) or (m_alert == alertname)
        cab_ok = (not m_cab) or (m_cab in cabinet)
        if alert_ok and cab_ok:
            return dict(r)
    return None


def ingest_alertmanager_webhook(
    conn: sqlite3.Connection,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """解析标准 Alertmanager v4 Webhook 载荷，幂等创建/更新/关闭告警工单并应用静默规则。"""
    alerts = payload.get("alerts")
    if not isinstance(alerts, list):
        raise ValueError("INVALID_ALERTMANAGER_PAYLOAD")

    now = _now_utc()
    created = 0
    updated = 0
    silenced = 0
    resolved = 0
    processed_tickets: List[Dict[str, Any]] = []

    for alert in alerts:
        if not isinstance(alert, dict):
            continue
        labels = alert.get("labels") or {}
        annotations = alert.get("annotations") or {}
        fp = _compute_fingerprint(alert)
        am_status = str(alert.get("status") or payload.get("status") or "firing").lower()
        alertname = str(labels.get("alertname") or "UnknownAlert")
        severity = str(labels.get("severity") or "warning")
        cabinet = str(labels.get("cabinet") or "")
        camera_name = str(labels.get("camera_name") or "")
        summary = str(annotations.get("summary") or annotations.get("description") or alertname)

        existing = conn.execute("SELECT * FROM alert_tickets WHERE fingerprint = ?", (fp,)).fetchone()
        matched_silence = find_matching_silence(conn, alertname, cabinet) if am_status != "resolved" else None

        if am_status == "resolved":
            if existing:
                conn.execute(
                    "UPDATE alert_tickets SET status='resolved', resolved_at=?, updated_at=? WHERE id=?",
                    (now, now, existing["id"]),
                )
                resolved += 1
                tid = int(existing["id"])
            else:
                cur = conn.execute(
                    "INSERT INTO alert_tickets(fingerprint, alertname, severity, cabinet, camera_name, summary, status, "
                    "labels_json, silence_id, created_at, updated_at, resolved_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (fp, alertname, severity, cabinet, camera_name, summary, "resolved", json.dumps(labels, ensure_ascii=False), None, now, now, now),
                )
                resolved += 1
                tid = int(cur.lastrowid)
        else:
            target_status = "silenced" if matched_silence else "firing"
            silence_id = int(matched_silence["id"]) if matched_silence else None
            if matched_silence:
                silenced += 1

            if existing:
                # 若已被人工 ack 且非静默，保持 acked 状态避免覆盖值班员确认记录
                next_status = existing["status"]
                if target_status == "silenced":
                    next_status = "silenced"
                elif existing["status"] in ("resolved", "silenced"):
                    next_status = "firing"
                conn.execute(
                    "UPDATE alert_tickets SET severity=?, summary=?, status=?, silence_id=?, updated_at=?, labels_json=? WHERE id=?",
                    (severity, summary, next_status, silence_id, now, json.dumps(labels, ensure_ascii=False), existing["id"]),
                )
                updated += 1
                tid = int(existing["id"])
            else:
                cur = conn.execute(
                    "INSERT INTO alert_tickets(fingerprint, alertname, severity, cabinet, camera_name, summary, status, "
                    "labels_json, silence_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (fp, alertname, severity, cabinet, camera_name, summary, target_status, json.dumps(labels, ensure_ascii=False), silence_id, now, now),
                )
                created += 1
                tid = int(cur.lastrowid)

        row = conn.execute("SELECT * FROM alert_tickets WHERE id = ?", (tid,)).fetchone()
        if row:
            processed_tickets.append(dict(row))

    conn.commit()
    return {
        "received": len(alerts),
        "created": created,
        "updated": updated,
        "silenced": silenced,
        "resolved": resolved,
        "tickets": processed_tickets,
    }


def list_tickets(conn: sqlite3.Connection, *, status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 200))
    if status:
        rows = conn.execute(
            "SELECT * FROM alert_tickets WHERE status = ? ORDER BY id DESC LIMIT ?",
            (status, safe_limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM alert_tickets ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    return [dict(r) for r in rows]


TICKET_STATES = ("firing", "acked", "silenced", "resolved")


class TicketConflict(ValueError):
    """A ticket changed since the operator reviewed it."""


def ticket_version(row) -> str:
    return hashlib.sha256(json.dumps(dict(row), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def query_ticket_workbench(conn, *, status=None, camera_id=None, limit=50, q=None):
    if (status is not None and status not in TICKET_STATES
            or type(limit) is not int or not 1 <= limit <= 200
            or q is not None and (not isinstance(q, str) or len(q) > 128)
            or camera_id is not None and (type(camera_id) is not int or not 1 <= camera_id <= 2**63-1)):
        raise ValueError("INVALID_TICKET_QUERY")
    filters, params = [], []
    scope = None
    if camera_id is not None:
        row = conn.execute("SELECT id,cabinet,camera_name,channel_no FROM camera_ledger WHERE id=? AND deleted_at IS NULL", (camera_id,)).fetchone()
        if row is None:
            return None
        scope = dict(row)
        filters.append("cabinet=? AND (camera_name=? OR camera_name='')")
        params.extend((scope["cabinet"], scope["camera_name"]))
    if q:
        filters.append("(" + " OR ".join(f"instr(lower({field}),lower(?))>0" for field in ("alertname","cabinet","camera_name","summary")) + ")")
        params.extend([q]*4)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    counts = {state: 0 for state in TICKET_STATES}
    for row in conn.execute("SELECT status,COUNT(*) AS n FROM alert_tickets"+where+" GROUP BY status", params):
        counts[row["status"]] = int(row["n"])
    if status:
        filters.append("status=?")
        params.append(status)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    total = counts[status] if status else sum(counts.values())
    rows = conn.execute("SELECT * FROM alert_tickets"+where+" ORDER BY id DESC LIMIT ?", (*params,limit)).fetchall()
    return {"scope":scope,"counts":counts,"total":total,"items":[{**dict(row),"version_token":ticket_version(row)} for row in rows]}


def transition_ticket(
    conn: sqlite3.Connection,
    ticket_id: int,
    *,
    action: str,  # ack | resolve
    actor: str,
    note: str = "",
    expected_token: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM alert_tickets WHERE id = ?", (ticket_id,)).fetchone()
    if not row:
        return None
    act = action.strip().lower()
    if expected_token is not None:
        if not isinstance(expected_token,str) or len(expected_token)!=64 or any(c not in "0123456789abcdef" for c in expected_token):
            raise ValueError("INVALID_TICKET_VERSION")
        if expected_token != ticket_version(row):
            raise TicketConflict("TICKET_CHANGED")
        if (act == "ack" and row["status"] != "firing") or (act == "resolve" and row["status"] not in ("firing","acked","silenced")):
            raise TicketConflict("TICKET_STATE_CONFLICT")
    now = _now_utc()
    if act == "ack":
        conn.execute(
            "UPDATE alert_tickets SET status='acked', acked_by=?, ack_note=?, acked_at=?, updated_at=? WHERE id=?",
            (actor, note.strip(), now, now, ticket_id),
        )
    elif act == "resolve":
        conn.execute(
            "UPDATE alert_tickets SET status='resolved', ack_note=COALESCE(NULLIF(?, ''), ack_note), resolved_at=?, updated_at=? WHERE id=?",
            (note.strip(), now, now, ticket_id),
        )
    else:
        raise ValueError(f"INVALID_TICKET_ACTION:{action}")
    conn.commit()
    updated = conn.execute("SELECT * FROM alert_tickets WHERE id = ?", (ticket_id,)).fetchone()
    return dict(updated) if updated else None
