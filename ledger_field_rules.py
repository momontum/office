"""P346: 台账自定义扩展字段校验规则配置与批量合规校验服务"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional

ALLOWED_RULE_TYPES = ("required", "regex", "enum")


def list_field_rules(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, field_name, rule_type, pattern_or_values, severity, enabled, updated_by, updated_at "
        "FROM ledger_field_rules ORDER BY field_name ASC, id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def upsert_field_rule(
    conn: sqlite3.Connection,
    data: Dict[str, Any],
    *,
    actor: str = "admin",
) -> Dict[str, Any]:
    field_name = str(data.get("field_name", "")).strip()
    rule_type = str(data.get("rule_type", "")).strip().lower()
    pattern = str(data.get("pattern_or_values", "")).strip()
    severity = str(data.get("severity", "warning")).strip().lower()
    enabled = 1 if data.get("enabled", True) else 0

    if not field_name:
        raise ValueError("MISSING_FIELD_NAME")
    if rule_type not in ALLOWED_RULE_TYPES:
        raise ValueError(f"INVALID_RULE_TYPE:{rule_type}")
    if severity not in ("warning", "error"):
        raise ValueError(f"INVALID_SEVERITY:{severity}")
    if rule_type == "regex":
        if not pattern:
            raise ValueError("MISSING_REGEX_PATTERN")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"INVALID_REGEX:{exc}") from exc
    elif rule_type == "enum":
        vals = [v.strip() for v in pattern.split(",") if v.strip()]
        if not vals:
            raise ValueError("MISSING_ENUM_VALUES")

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    existing = conn.execute("SELECT id FROM ledger_field_rules WHERE field_name = ?", (field_name,)).fetchone()
    if existing:
        rid = int(existing["id"])
        conn.execute(
            "UPDATE ledger_field_rules SET rule_type=?, pattern_or_values=?, severity=?, enabled=?, updated_by=?, updated_at=? WHERE id=?",
            (rule_type, pattern, severity, enabled, actor, now_iso, rid),
        )
    else:
        cur = conn.execute(
            "INSERT INTO ledger_field_rules(field_name, rule_type, pattern_or_values, severity, enabled, updated_by, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (field_name, rule_type, pattern, severity, enabled, actor, now_iso),
        )
        rid = int(cur.lastrowid)
    conn.commit()
    row = conn.execute("SELECT * FROM ledger_field_rules WHERE id = ?", (rid,)).fetchone()
    return dict(row)  # type: ignore[arg-type]


def validate_ledger_against_rules(conn: sqlite3.Connection) -> Dict[str, Any]:
    rules = [r for r in list_field_rules(conn) if int(r.get("enabled", 1)) == 1]
    cams = [
        dict(r)
        for r in conn.execute(
            "SELECT id, cabinet, channel_no, camera_name, custom_attrs_json "
            "FROM camera_ledger WHERE deleted_at IS NULL ORDER BY id ASC"
        ).fetchall()
    ]

    violations: List[Dict[str, Any]] = []
    for c in cams:
        try:
            attrs = json.loads(c.get("custom_attrs_json") or "{}")
            if not isinstance(attrs, dict):
                attrs = {}
        except Exception:
            attrs = {}

        for r in rules:
            fname = str(r["field_name"])
            rtype = str(r["rule_type"])
            pat = str(r["pattern_or_values"])
            val = str(attrs.get(fname, "") or "").strip()

            failed = False
            reason = ""
            if rtype == "required":
                if not val:
                    failed = True
                    reason = f"必填扩展字段 '{fname}' 为空"
            elif rtype == "regex":
                if not val or not re.fullmatch(pat, val):
                    failed = True
                    reason = f"字段 '{fname}' 值 '{val}' 不匹配正则 '{pat}'"
            elif rtype == "enum":
                allowed = {v.strip() for v in pat.split(",") if v.strip()}
                if not val or val not in allowed:
                    failed = True
                    reason = f"字段 '{fname}' 值 '{val}' 不在允许枚举 {sorted(allowed)} 内"

            if failed:
                violations.append({
                    "camera_id": int(c["id"]),
                    "cabinet": c["cabinet"],
                    "channel_no": c["channel_no"],
                    "camera_name": c["camera_name"],
                    "field_name": fname,
                    "rule_type": rtype,
                    "severity": r["severity"],
                    "reason": reason,
                })

    return {
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rules_evaluated": len(rules),
        "cameras_checked": len(cams),
        "violations_count": len(violations),
        "compliant": len(violations) == 0,
        "violations": violations,
    }

def delete_field_rule(conn: sqlite3.Connection, rule_id: int) -> bool:
    cur = conn.execute("DELETE FROM ledger_field_rules WHERE id = ?", (int(rule_id),))
    conn.commit()
    return cur.rowcount > 0
