"""P351: 台账自定义扩展字段违规一键批量补默认值与修复服务"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Any, Dict, List

from ledger_field_rules import list_field_rules


def apply_field_rule_defaults(
    conn: sqlite3.Connection,
    *,
    dry_run: bool = False,
    actor: str = "admin",
) -> Dict[str, Any]:
    """为缺失或枚举不合规的自定义扩展字段自动回填默认值（支持 dry_run 预检）。"""
    rules = [r for r in list_field_rules(conn) if int(r.get("enabled", 1)) == 1]
    cams = [
        dict(r)
        for r in conn.execute(
            "SELECT id, cabinet, channel_no, camera_name, custom_attrs_json "
            "FROM camera_ledger WHERE deleted_at IS NULL ORDER BY id ASC"
        ).fetchall()
    ]

    patched_cameras: List[Dict[str, Any]] = []
    skipped_regex: List[Dict[str, Any]] = []

    cur = conn.cursor()
    if not dry_run:
        cur.execute("BEGIN IMMEDIATE;")
    try:
        for c in cams:
            cid = int(c["id"])
            try:
                attrs = json.loads(c.get("custom_attrs_json") or "{}")
                if not isinstance(attrs, dict):
                    attrs = {}
            except Exception:
                attrs = {}

            changed_fields: Dict[str, str] = {}
            for r in rules:
                fname = str(r["field_name"])
                rtype = str(r["rule_type"])
                pat = str(r["pattern_or_values"])
                cur_val = str(attrs.get(fname, "") or "").strip()

                if rtype == "required" and not cur_val:
                    attrs[fname] = "待补充"
                    changed_fields[fname] = "待补充"
                elif rtype == "enum":
                    allowed = [v.strip() for v in pat.split(",") if v.strip()]
                    if allowed and cur_val not in allowed:
                        attrs[fname] = allowed[0]
                        changed_fields[fname] = allowed[0]
                elif rtype == "regex":
                    if not cur_val or not re.fullmatch(pat, cur_val):
                        skipped_regex.append({"camera_id": cid, "field_name": fname, "reason": "REGEX_MANUAL_REVIEW"})

            if changed_fields:
                if not dry_run:
                    cur.execute(
                        "UPDATE camera_ledger SET custom_attrs_json = ? WHERE id = ?",
                        (json.dumps(attrs, ensure_ascii=False), cid),
                    )
                patched_cameras.append({
                    "camera_id": cid,
                    "camera_name": c["camera_name"],
                    "patched_fields": changed_fields,
                })

        if not dry_run:
            conn.commit()
    except Exception:
        if not dry_run:
            conn.rollback()
        raise

    return {
        "dry_run": bool(dry_run),
        "rules_evaluated": len(rules),
        "patched_cameras_count": len(patched_cameras),
        "skipped_regex_count": len(skipped_regex),
        "patched_cameras": patched_cameras,
        "skipped_regex": skipped_regex,
        "applied_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
