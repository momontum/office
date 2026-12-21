"""P286: 企业微信 / 钉钉 / 飞书 / 通用局域网告警外发 Webhook 通道（模板渲染 + 限流防风暴 + 重试队列）"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from security_headers import SecurityPolicy


ALLOWED_CHANNEL_TYPES = ("wecom", "dingtalk", "feishu", "generic")
# 允许的常见公网企业 IM Webhook 域名（除局域网/回环外，显式白名单防 SSRF）
ALLOWED_PUBLIC_WEBHOOK_HOSTS = (
    "qyapi.weixin.qq.com",
    "oapi.dingtalk.com",
    "open.feishu.cn",
    "open.larksuite.com",
)


def validate_webhook_url(
    url: str,
    *,
    allow_public_im_hosts: bool = True,
    policy: Optional[SecurityPolicy] = None,
) -> str:
    """校验外发 Webhook 目标：允许局域网内网网关 IP/localhost 及受信任企业 IM 官方域名，阻断云元数据/未知外网 SSRF。"""
    cleaned = str(url).strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"INVALID_WEBHOOK_URL:{cleaned}")
    host = parsed.hostname.lower()
    pol = policy or SecurityPolicy()
    if host == "localhost" or pol.is_ip_allowed(host):
        return cleaned
    if allow_public_im_hosts and parsed.scheme == "https" and host in ALLOWED_PUBLIC_WEBHOOK_HOSTS:
        return cleaned
    raise ValueError(f"FORBIDDEN_WEBHOOK_TARGET:{host}")


def render_channel_payload(channel_type: str, event: Dict[str, Any]) -> Dict[str, Any]:
    """按通道类型生成企业微信 / 钉钉 / 飞书 / 通用 JSON 告警消息体。"""
    sev = str(event.get("severity", "warning")).upper()
    etype = str(event.get("event_type", "alert"))
    source = str(event.get("source", "momontum-office"))
    msg = str(event.get("message", ""))
    ts = str(event.get("ts") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    title = f"[{sev}] 运维告警 · {etype}"
    md_text = (
        f"### {title}\n"
        f"- **来源**: {source}\n"
        f"- **详情**: {msg}\n"
        f"- **时间(UTC)**: {ts}"
    )

    ctype = channel_type.lower()
    if ctype == "wecom":
        return {"msgtype": "markdown", "markdown": {"content": md_text}}
    if ctype == "dingtalk":
        return {"msgtype": "markdown", "markdown": {"title": title, "text": md_text}}
    if ctype == "feishu":
        return {
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": title}},
                "elements": [{"tag": "markdown", "content": f"**来源**: {source}\n**详情**: {msg}\n**时间**: {ts}"}],
            },
        }
    return {"title": title, "severity": sev, "event_type": etype, "source": source, "message": msg, "ts": ts, "payload": event.get("payload", {})}


def _default_http_post(url: str, payload: Dict[str, Any], timeout_sec: float = 3.0) -> Tuple[bool, int, str]:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "momontum-ops-notifier/3.3"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = resp.read().decode("utf-8", errors="ignore")[:200]
            return (200 <= resp.status < 300), int(resp.status), body or "ok"
    except urllib.error.HTTPError as err:
        return False, int(err.code), err.read().decode("utf-8", errors="ignore")[:200]
    except Exception as exc:
        return False, 0, str(exc)[:200]


SenderFunc = Callable[[str, Dict[str, Any], float], Tuple[bool, int, str]]


class OutboundNotifierManager:
    """告警外发通道管理 + 滑动窗口限流防风暴 + SQLite 失败重试队列。"""

    def __init__(
        self,
        *,
        db_conn: sqlite3.Connection,
        db_lock: threading.Lock,
        policy: Optional[SecurityPolicy] = None,
        sender: SenderFunc = _default_http_post,
    ) -> None:
        self._conn = db_conn
        self._db_lock = db_lock
        self._policy = policy or SecurityPolicy()
        self._sender = sender
        self._rate_lock = threading.Lock()
        # channel_id -> list of send timestamps within window
        self._window_hits: Dict[int, List[float]] = {}

    def list_channels(self) -> List[Dict[str, Any]]:
        with self._db_lock:
            rows = self._conn.execute(
                "SELECT id, name, channel_type, webhook_url, enabled, rate_limit_per_min, min_severity, created_at "
                "FROM notification_channels ORDER BY id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_channel(self, data: Dict[str, Any]) -> Dict[str, Any]:
        name = str(data.get("name", "")).strip()
        ctype = str(data.get("channel_type", "generic")).strip().lower()
        url = str(data.get("webhook_url", "")).strip()
        enabled = 1 if data.get("enabled", True) else 0
        rate_limit = int(data.get("rate_limit_per_min", 10))
        min_sev = str(data.get("min_severity", "warning")).strip().lower()

        if not name:
            raise ValueError("MISSING_CHANNEL_NAME")
        if ctype not in ALLOWED_CHANNEL_TYPES:
            raise ValueError(f"INVALID_CHANNEL_TYPE:{ctype}")
        if min_sev not in ("info", "warning", "critical"):
            raise ValueError(f"INVALID_MIN_SEVERITY:{min_sev}")
        if not (1 <= rate_limit <= 600):
            raise ValueError("INVALID_RATE_LIMIT_1_TO_600")
        safe_url = validate_webhook_url(url, policy=self._policy)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        with self._db_lock:
            existing = self._conn.execute("SELECT id FROM notification_channels WHERE name = ?", (name,)).fetchone()
            if existing:
                cid = int(existing["id"])
                self._conn.execute(
                    "UPDATE notification_channels SET channel_type=?, webhook_url=?, enabled=?, rate_limit_per_min=?, min_severity=? WHERE id=?",
                    (ctype, safe_url, enabled, rate_limit, min_sev, cid),
                )
            else:
                cur = self._conn.execute(
                    "INSERT INTO notification_channels(name, channel_type, webhook_url, enabled, rate_limit_per_min, min_severity, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (name, ctype, safe_url, enabled, rate_limit, min_sev, now),
                )
                cid = int(cur.lastrowid)
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM notification_channels WHERE id = ?", (cid,)).fetchone()
        return dict(row)  # type: ignore[arg-type]

    def delete_channel(self, channel_id: int) -> bool:
        with self._db_lock:
            cur = self._conn.execute("DELETE FROM notification_channels WHERE id = ?", (channel_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def _allow_rate_limit(self, channel_id: int, max_per_min: int) -> bool:
        now = time.time()
        cutoff = now - 60.0
        with self._rate_lock:
            hits = [t for t in self._window_hits.get(channel_id, []) if t > cutoff]
            if len(hits) >= max_per_min:
                self._window_hits[channel_id] = hits
                return False
            hits.append(now)
            self._window_hits[channel_id] = hits
            return True

    @staticmethod
    def _sev_rank(sev: str) -> int:
        return {"info": 1, "warning": 2, "critical": 3}.get(sev.lower(), 2)

    def dispatch_event(
        self,
        event: Dict[str, Any],
        *,
        channel_id: Optional[int] = None,
        timeout_sec: float = 2.5,
    ) -> Dict[str, Any]:
        channels = self.list_channels()
        targets = [c for c in channels if c["enabled"] and (channel_id is None or int(c["id"]) == int(channel_id))]
        ev_rank = self._sev_rank(str(event.get("severity", "warning")))

        sent = 0
        throttled = 0
        queued_retry = 0
        skipped_severity = 0
        details: List[Dict[str, Any]] = []
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        for ch in targets:
            cid = int(ch["id"])
            if ev_rank < self._sev_rank(str(ch["min_severity"])):
                skipped_severity += 1
                continue

            payload = render_channel_payload(ch["channel_type"], event)
            if not self._allow_rate_limit(cid, int(ch["rate_limit_per_min"])):
                throttled += 1
                with self._db_lock:
                    self._conn.execute(
                        "INSERT INTO notification_outbox(channel_id, channel_name, status, attempts, payload_json, last_error, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (cid, ch["name"], "throttled", 0, json.dumps(payload, ensure_ascii=False), "RATE_LIMIT_EXCEEDED", now, now),
                    )
                    self._conn.commit()
                details.append({"channel_id": cid, "name": ch["name"], "status": "throttled"})
                continue

            ok, code, err_msg = self._sender(ch["webhook_url"], payload, timeout_sec)
            if ok:
                sent += 1
                status = "sent"
                last_err = f"http={code}"
            else:
                queued_retry += 1
                status = "retry_pending"
                last_err = f"http={code}:{err_msg}"

            with self._db_lock:
                self._conn.execute(
                    "INSERT INTO notification_outbox(channel_id, channel_name, status, attempts, payload_json, last_error, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (cid, ch["name"], status, 1, json.dumps(payload, ensure_ascii=False), last_err, now, now),
                )
                self._conn.commit()
            details.append({"channel_id": cid, "name": ch["name"], "status": status, "http_code": code})

        return {
            "targeted": len(targets),
            "sent": sent,
            "throttled": throttled,
            "queued_retry": queued_retry,
            "skipped_severity": skipped_severity,
            "details": details,
        }

    def list_outbox(self, *, status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with self._db_lock:
            if status:
                rows = self._conn.execute(
                    "SELECT id, channel_id, channel_name, status, attempts, last_error, created_at, updated_at "
                    "FROM notification_outbox WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, safe_limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, channel_id, channel_name, status, attempts, last_error, created_at, updated_at "
                    "FROM notification_outbox ORDER BY id DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def retry_pending(self, *, max_attempts: int = 3, timeout_sec: float = 2.5) -> Dict[str, Any]:
        """重放失败待重试队列，达到 max_attempts 转入 dead_letter。"""
        with self._db_lock:
            pending = self._conn.execute(
                "SELECT o.id, o.channel_id, o.attempts, o.payload_json, c.webhook_url "
                "FROM notification_outbox o JOIN notification_channels c ON o.channel_id = c.id "
                "WHERE o.status = 'retry_pending' ORDER BY o.id ASC LIMIT 50"
            ).fetchall()

        recovered = 0
        still_pending = 0
        dead_lettered = 0
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        for row in pending:
            oid = int(row["id"])
            attempts = int(row["attempts"]) + 1
            payload = json.loads(row["payload_json"])
            ok, code, err_msg = self._sender(row["webhook_url"], payload, timeout_sec)
            if ok:
                new_status = "sent"
                last_err = f"recovered_http={code}"
                recovered += 1
            elif attempts >= max_attempts:
                new_status = "dead_letter"
                last_err = f"http={code}:{err_msg}"
                dead_lettered += 1
            else:
                new_status = "retry_pending"
                last_err = f"http={code}:{err_msg}"
                still_pending += 1

            with self._db_lock:
                self._conn.execute(
                    "UPDATE notification_outbox SET status=?, attempts=?, last_error=?, updated_at=? WHERE id=?",
                    (new_status, attempts, last_err, now, oid),
                )
                self._conn.commit()

        return {
            "processed": len(pending),
            "recovered": recovered,
            "still_pending": still_pending,
            "dead_lettered": dead_lettered,
        }
