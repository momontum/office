"""P322: 离线同步包冲突解决策略与增量合并回执生成器"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from typing import Any, Dict, List, Tuple

from sync_bundle_service import decrypt_sync_envelope

ALLOWED_STRATEGIES = ("local_wins", "remote_wins", "merge_prefer_online")


def apply_encrypted_sync_with_strategy(
    conn: sqlite3.Connection,
    *,
    envelope_bytes: bytes,
    passphrase: str,
    strategy: str = "merge_prefer_online",
    actor: str = "admin",
) -> Dict[str, Any]:
    """按指定冲突策略合并加密同步包，生成带回执哈希的增量合并报告。"""
    strat = str(strategy or "merge_prefer_online").strip().lower()
    if strat not in ALLOWED_STRATEGIES:
        raise ValueError(f"INVALID_MERGE_STRATEGY:{strat}")

    payload = decrypt_sync_envelope(envelope_bytes, passphrase)
    source_node = str(payload.get("source_node", "unknown"))
    incoming_cams: List[Dict[str, Any]] = list(payload.get("cameras", []))
    incoming_kbs: List[Dict[str, Any]] = list(payload.get("kb_articles", []))

    inserted = 0
    updated = 0
    skipped_conflict = 0
    resolved_conflicts: List[Dict[str, Any]] = []

    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE;")
    try:
        for c in incoming_cams:
            cab = str(c["cabinet"])
            ch = str(c["channel_no"])
            row = cur.execute(
                "SELECT id, cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json "
                "FROM camera_ledger WHERE cabinet=? AND channel_no=? AND deleted_at IS NULL",
                (cab, ch),
            ).fetchone()
            if not row:
                cur.execute(
                    "INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (cab, ch, c["camera_name"], c["ip_address"], c.get("status", "online"), c.get("remark", ""), c.get("custom_attrs_json", "{}")),
                )
                inserted += 1
                continue

            loc = dict(row)
            has_drift = (loc["ip_address"] != c["ip_address"]) or (loc["status"] != c.get("status", "online"))
            if not has_drift:
                cur.execute(
                    "UPDATE camera_ledger SET camera_name=?, remark=?, custom_attrs_json=? WHERE id=?",
                    (c["camera_name"], c.get("remark", loc["remark"]), c.get("custom_attrs_json", loc["custom_attrs_json"]), loc["id"]),
                )
                updated += 1
                continue

            # 存在 IP 或状态冲突
            if strat == "local_wins":
                skipped_conflict += 1
                resolved_conflicts.append({"cabinet": cab, "channel_no": ch, "resolution": "kept_local"})
            elif strat == "remote_wins":
                cur.execute(
                    "UPDATE camera_ledger SET camera_name=?, ip_address=?, status=?, remark=?, custom_attrs_json=? WHERE id=?",
                    (c["camera_name"], c["ip_address"], c.get("status", "online"), c.get("remark", ""), c.get("custom_attrs_json", "{}"), loc["id"]),
                )
                updated += 1
                resolved_conflicts.append({"cabinet": cab, "channel_no": ch, "resolution": "applied_remote"})
            else:  # merge_prefer_online
                chosen_status = "online" if ("online" in (loc["status"], c.get("status"))) else "offline"
                chosen_ip = c["ip_address"] if c.get("status") == "online" and loc["status"] != "online" else loc["ip_address"]
                cur.execute(
                    "UPDATE camera_ledger SET ip_address=?, status=?, remark=? WHERE id=?",
                    (chosen_ip, chosen_status, c.get("remark", loc["remark"]), loc["id"]),
                )
                updated += 1
                resolved_conflicts.append({"cabinet": cab, "channel_no": ch, "resolution": f"prefer_online:{chosen_status}"})

        for k in incoming_kbs:
            ex = cur.execute(
                "SELECT id FROM kb_articles WHERE symptom=? AND archived_at IS NULL",
                (k["symptom"],),
            ).fetchone()
            if not ex:
                cur.execute(
                    "INSERT INTO kb_articles(symptom, solution, category) VALUES (?,?,?)",
                    (k["symptom"], k["solution"], k.get("category", "camera")),
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    receipt_body = {
        "source_node": source_node,
        "strategy": strat,
        "actor": actor,
        "inserted": inserted,
        "updated": updated,
        "skipped_conflict": skipped_conflict,
        "conflicts_count": len(resolved_conflicts),
        "applied_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    receipt_body["receipt_sha256"] = hashlib.sha256(
        json.dumps(receipt_body, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    receipt_body["resolved_conflicts"] = resolved_conflicts
    return receipt_body
