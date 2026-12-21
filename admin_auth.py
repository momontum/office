"""P212 + P271 + P276 + P281: RBAC 三级角色认证、SQLite 用户/审计双持久化、防爆破锁定与 CSV 导出"""
from __future__ import annotations

import csv
import hashlib
import io
import hmac
import secrets
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple


ROLE_LEVELS: Dict[str, int] = {
    "viewer": 10,
    "operator": 20,
    "admin": 30,
}


@dataclass
class AuditEvent:
    ts: float
    actor: str
    action: str
    target: str
    outcome: str
    detail: str = ""


class AccountLockedError(Exception):
    """连续登录失败超过阈值后抛出的防爆破锁定异常。"""

    def __init__(self, username: str, retry_after_sec: float, attempts: int) -> None:
        super().__init__(f"ACCOUNT_LOCKED:{username}")
        self.username = username
        self.retry_after_sec = round(max(0.0, retry_after_sec), 2)
        self.attempts = attempts


class AdminAuthManager:
    """支持 RBAC 三级角色、可选 SQLite 持久化存储与防爆破锁定的认证管理器。"""

    def __init__(
        self,
        *,
        default_username: str = "admin",
        default_password: Optional[str] = None,
        token_ttl_sec: int = 3600,
        static_token: Optional[str] = None,
        db_conn: Optional[sqlite3.Connection] = None,
        db_lock: Optional[threading.Lock] = None,
        max_failed_attempts: int = 5,
        lockout_sec: float = 300.0,
    ) -> None:
        self._lock = threading.Lock()
        self.token_ttl_sec = token_ttl_sec
        self.static_token = static_token
        self._db_conn = db_conn
        self._db_lock = db_lock or threading.Lock()
        self.max_failed_attempts = max(1, int(max_failed_attempts))
        self.lockout_sec = max(1.0, float(lockout_sec))

        # username -> (salt, dk, role, updated_at)
        self._users: Dict[str, Tuple[bytes, bytes, str, str]] = {}
        # token -> (username, role, expires_at)
        self._tokens: Dict[str, Tuple[str, str, float]] = {}
        # username -> (consecutive_failures, locked_until_epoch)
        self._lockouts: Dict[str, Tuple[int, float]] = {}
        self._audit_logs: List[AuditEvent] = []

        self._load_persisted_users()
        if default_password and not self._users:
            self.set_user_password(default_username, default_password, role="admin")

    def initialize_admin(self, password: str) -> None:
        """Only a local first-run setup can create the first administrator."""
        if len(password) < 12 or not password.strip():
            raise ValueError("管理员密码至少需要 12 个字符")
        salt = secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self._lock:
            if self._users:
                raise ValueError("已有账号，无法重复初始化")
            if self._db_conn is not None:
                with self._db_lock, self._db_conn:
                    result = self._db_conn.execute(
                        "INSERT INTO rbac_users(username, salt_hex, dk_hex, role, updated_at) "
                        "SELECT 'admin', ?, ?, 'admin', ? WHERE NOT EXISTS (SELECT 1 FROM rbac_users)",
                        (salt.hex(), dk.hex(), now),
                    )
                    if result.rowcount != 1:
                        raise ValueError("已有账号，无法重复初始化")
            self._users["admin"] = (salt, dk, "admin", now)

    def _load_persisted_users(self) -> None:
        if self._db_conn is None:
            return
        with self._db_lock:
            has_tbl = self._db_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='rbac_users'"
            ).fetchone()
            if not has_tbl:
                return
            rows = self._db_conn.execute(
                "SELECT username, salt_hex, dk_hex, role, updated_at FROM rbac_users"
            ).fetchall()
        with self._lock:
            for r in rows:
                self._users[str(r[0])] = (
                    bytes.fromhex(str(r[1])),
                    bytes.fromhex(str(r[2])),
                    str(r[3]),
                    str(r[4]),
                )

    def _persist_user(self, username: str, salt: bytes, dk: bytes, role: str, updated_at: str) -> None:
        if self._db_conn is None:
            return
        with self._db_lock:
            has_tbl = self._db_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='rbac_users'"
            ).fetchone()
            if not has_tbl:
                return
            self._db_conn.execute(
                "INSERT INTO rbac_users(username, salt_hex, dk_hex, role, updated_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(username) DO UPDATE SET salt_hex=excluded.salt_hex, dk_hex=excluded.dk_hex, "
                "role=excluded.role, updated_at=excluded.updated_at",
                (username, salt.hex(), dk.hex(), role, updated_at),
            )
            self._db_conn.commit()

    @staticmethod
    def has_role(actual_role: Optional[str], required_role: str) -> bool:
        if not actual_role:
            return False
        return ROLE_LEVELS.get(actual_role, 0) >= ROLE_LEVELS.get(required_role, 999)

    def set_user_password(self, username: str, password: str, *, role: str = "admin") -> None:
        clean_user = str(username).strip()
        clean_role = str(role).strip().lower()
        if not clean_user:
            raise ValueError("INVALID_USERNAME")
        if clean_role not in ROLE_LEVELS:
            raise ValueError(f"INVALID_ROLE:{role}")
        if not password or len(password) < 8:
            raise ValueError("PASSWORD_TOO_SHORT_MIN_8")
        salt = secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self._lock:
            self._users[clean_user] = (salt, dk, clean_role, now)
            self._lockouts.pop(clean_user, None)
        self._persist_user(clean_user, salt, dk, clean_role, now)

    def list_users(self) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            items = []
            for u, rec in sorted(self._users.items()):
                fails, locked_until = self._lockouts.get(u, (0, 0.0))
                items.append({
                    "username": u,
                    "role": rec[2],
                    "updated_at": rec[3],
                    "locked": locked_until > now,
                    "failed_attempts": fails,
                })
        return items

    def get_lockout_status(self, username: str) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            fails, locked_until = self._lockouts.get(username, (0, 0.0))
        is_locked = locked_until > now
        return {
            "username": username,
            "locked": is_locked,
            "failed_attempts": fails,
            "retry_after_sec": round(max(0.0, locked_until - now), 2) if is_locked else 0.0,
        }

    def unlock_user(self, username: str, *, actor: str = "admin") -> bool:
        clean_user = str(username).strip()
        with self._lock:
            existed = clean_user in self._lockouts
            self._lockouts.pop(clean_user, None)
        self.record_audit(actor, "auth.unlock", clean_user, "ok", f"was_locked={existed}")
        return existed

    def verify_password(self, username: str, password: str) -> bool:
        with self._lock:
            rec = self._users.get(username)
        if not rec:
            return False
        salt, expected, _, _ = rec
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        return hmac.compare_digest(actual, expected)

    def get_user_role(self, username: str) -> Optional[str]:
        with self._lock:
            rec = self._users.get(username)
        return rec[2] if rec else None

    def login(self, username: str, password: str, client_ip: str = "127.0.0.1") -> Optional[Dict[str, Any]]:
        clean_user = str(username or "").strip()
        now = time.time()

        # 1) 检查是否处于防爆破锁定窗口（释放锁后再写审计日志，避免非重入锁自锁）
        retry_sec: Optional[float] = None
        with self._lock:
            fails, locked_until = self._lockouts.get(clean_user, (0, 0.0))
            if locked_until > now:
                retry_sec = locked_until - now
            elif locked_until > 0.0:
                # 锁定已自然过期，自动重置计数
                self._lockouts.pop(clean_user, None)
                fails = 0
        if retry_sec is not None:
            self.record_audit(clean_user or "anonymous", "auth.login", client_ip, "locked", f"retry_after={retry_sec:.1f}s")
            raise AccountLockedError(clean_user, retry_sec, fails)

        # 2) 密码校验失败累加错误次数并在达到上限时锁定
        if not self.verify_password(clean_user, password):
            next_fails = fails + 1
            locked_now = next_fails >= self.max_failed_attempts
            new_until = (time.time() + self.lockout_sec) if locked_now else 0.0
            with self._lock:
                self._lockouts[clean_user] = (next_fails, new_until)
            if locked_now:
                self.record_audit(clean_user or "anonymous", "auth.lockout", client_ip, "locked", f"attempts={next_fails}")
                raise AccountLockedError(clean_user, self.lockout_sec, next_fails)
            self.record_audit(clean_user or "anonymous", "auth.login", client_ip, "denied", f"invalid_credentials({next_fails}/{self.max_failed_attempts})")
            return None

        # 3) 登录成功清空失败计数并签发短期 Token
        role = self.get_user_role(clean_user) or "viewer"
        token = secrets.token_urlsafe(32)
        expires_at = time.time() + self.token_ttl_sec
        with self._lock:
            self._prune_expired_locked()
            self._lockouts.pop(clean_user, None)
            self._tokens[token] = (clean_user, role, expires_at)
        self.record_audit(clean_user, "auth.login", client_ip, "ok", f"role={role}")
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": self.token_ttl_sec,
            "username": clean_user,
            "role": role,
        }

    def verify_bearer_identity(self, auth_header: Optional[str]) -> Optional[Dict[str, str]]:
        if not auth_header or not auth_header.startswith("Bearer "):
            return None
        supplied = auth_header[7:].strip()
        if self.static_token and hmac.compare_digest(supplied, self.static_token):
            return {"username": "static_admin", "role": "admin"}
        now = time.time()
        with self._lock:
            self._prune_expired_locked()
            rec = self._tokens.get(supplied)
            if rec and rec[2] > now:
                return {"username": rec[0], "role": rec[1]}
        return None

    def verify_bearer_header(self, auth_header: Optional[str]) -> Optional[str]:
        ident = self.verify_bearer_identity(auth_header)
        return ident["username"] if ident else None

    def logout(self, auth_header: Optional[str]) -> bool:
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        supplied = auth_header[7:].strip()
        with self._lock:
            removed = self._tokens.pop(supplied, None)
        if removed:
            self.record_audit(removed[0], "auth.logout", "session", "ok", f"role={removed[1]}")
            return True
        return False

    def record_audit(self, actor: str, action: str, target: str, outcome: str, detail: str = "") -> None:
        now_ts = time.time()
        ev = AuditEvent(now_ts, str(actor), str(action), str(target), str(outcome), str(detail))
        with self._lock:
            self._audit_logs.append(ev)
            if len(self._audit_logs) > 500:
                self._audit_logs = self._audit_logs[-500:]
        if self._db_conn is not None:
            try:
                with self._db_lock:
                    has_tbl = self._db_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='audit_logs'"
                    ).fetchone()
                    if has_tbl:
                        self._db_conn.execute(
                            "INSERT INTO audit_logs(ts, actor, action, target, outcome, detail) VALUES (?,?,?,?,?,?)",
                            (ev.ts, ev.actor, ev.action, ev.target, ev.outcome, ev.detail),
                        )
                        # 自动滚动裁剪，保留最近 5000 条持久化审计记录防止 SQLite 膨胀
                        self._db_conn.execute(
                            "DELETE FROM audit_logs WHERE id NOT IN (SELECT id FROM audit_logs ORDER BY id DESC LIMIT 5000)"
                        )
                        self._db_conn.commit()
            except Exception:
                pass

    def list_audit_logs(
        self,
        limit: int = 50,
        *,
        actor: Optional[str] = None,
        action: Optional[str] = None,
        outcome: Optional[str] = None,
        since_ts: Optional[float] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        safe_offset = max(0, int(offset))
        if self._db_conn is not None:
            try:
                with self._db_lock:
                    has_tbl = self._db_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='audit_logs'"
                    ).fetchone()
                    if has_tbl:
                        sql = "SELECT id, ts, actor, action, target, outcome, detail FROM audit_logs WHERE 1=1"
                        params: List[Any] = []
                        if actor:
                            sql += " AND actor = ?"
                            params.append(actor)
                        if action:
                            sql += " AND action LIKE ?"
                            params.append(f"%{action}%")
                        if outcome:
                            sql += " AND outcome = ?"
                            params.append(outcome)
                        if since_ts is not None:
                            sql += " AND ts >= ?"
                            params.append(float(since_ts))
                        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
                        params.extend([safe_limit, safe_offset])
                        rows = self._db_conn.execute(sql, params).fetchall()
                        return [
                            {
                                "id": int(r[0]),
                                "ts": float(r[1]),
                                "actor": str(r[2]),
                                "action": str(r[3]),
                                "target": str(r[4]),
                                "outcome": str(r[5]),
                                "detail": str(r[6]),
                            }
                            for r in rows
                        ]
            except Exception:
                pass

        with self._lock:
            items = [asdict(e) for e in reversed(self._audit_logs)]
        if actor:
            items = [i for i in items if i["actor"] == actor]
        if action:
            items = [i for i in items if action in i["action"]]
        if outcome:
            items = [i for i in items if i["outcome"] == outcome]
        if since_ts is not None:
            items = [i for i in items if float(i["ts"]) >= float(since_ts)]
        return items[safe_offset : safe_offset + safe_limit]

    def export_audit_logs_csv(
        self,
        *,
        limit: int = 500,
        actor: Optional[str] = None,
        action: Optional[str] = None,
        outcome: Optional[str] = None,
        since_ts: Optional[float] = None,
    ) -> bytes:
        rows = self.list_audit_logs(limit=limit, actor=actor, action=action, outcome=outcome, since_ts=since_ts)
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(["时间(UTC)", "时间戳", "操作者", "动作", "目标", "结果", "详情"])
        for r in rows:
            utc_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(r["ts"])))
            writer.writerow([utc_str, f"{float(r['ts']):.3f}", r["actor"], r["action"], r["target"], r["outcome"], r["detail"]])
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    def _prune_expired_locked(self) -> None:
        now = time.time()
        expired = [t for t, (_, _, exp) in self._tokens.items() if exp <= now]
        for t in expired:
            del self._tokens[t]
