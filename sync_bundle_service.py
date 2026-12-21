"""P267: 离线跨机房台账与运维数据双向认证加密摆渡同步服务（纯标准库，零第三方加密库依赖）"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import struct
import time
import zlib
from typing import Any, Dict, List, Tuple


SYNC_FORMAT_VERSION = "ops-enc-sync-v1"
PBKDF2_ITERATIONS = 120_000


def _derive_keys(passphrase: str, salt: bytes) -> Tuple[bytes, bytes]:
    if not passphrase or len(passphrase) < 8:
        raise ValueError("PASSPHRASE_TOO_SHORT_MIN_8")
    material = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, PBKDF2_ITERATIONS, dklen=64)
    return material[:32], material[32:]


def _sha256_ctr_xor(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """基于 SHA-256 构造的确定性 CTR 密钥流异或（结合 Encrypt-then-MAC HMAC-SHA256 提供完整认证加密）。"""
    out = bytearray(len(data))
    block_count = (len(data) + 31) // 32
    offset = 0
    for counter in range(block_count):
        keystream = hashlib.sha256(enc_key + nonce + struct.pack(">Q", counter)).digest()
        chunk = data[offset : offset + 32]
        for i, b in enumerate(chunk):
            out[offset + i] = b ^ keystream[i]
        offset += len(chunk)
    return bytes(out)


def encrypt_sync_envelope(payload: Dict[str, Any], passphrase: str) -> bytes:
    raw_json = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    compressed = zlib.compress(raw_json, level=6)

    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(passphrase, salt)
    ciphertext = _sha256_ctr_xor(enc_key, nonce, compressed)

    header = {
        "format": SYNC_FORMAT_VERSION,
        "kdf": f"pbkdf2_hmac_sha256:{PBKDF2_ITERATIONS}",
        "cipher": "sha256-ctr+hmac-sha256",
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "salt_b64": base64.b64encode(salt).decode("ascii"),
        "nonce_b64": base64.b64encode(nonce).decode("ascii"),
    }
    aad = json.dumps(header, sort_keys=True).encode("utf-8")
    tag = hmac.new(mac_key, aad + ciphertext, hashlib.sha256).digest()

    envelope = {
        "header": header,
        "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
        "mac_b64": base64.b64encode(tag).decode("ascii"),
    }
    return json.dumps(envelope, ensure_ascii=False).encode("utf-8")


def decrypt_sync_envelope(envelope_bytes: bytes, passphrase: str) -> Dict[str, Any]:
    try:
        envelope = json.loads(envelope_bytes.decode("utf-8"))
        header = envelope["header"]
        if header.get("format") != SYNC_FORMAT_VERSION:
            raise ValueError("UNSUPPORTED_SYNC_FORMAT")
        salt = base64.b64decode(header["salt_b64"])
        nonce = base64.b64decode(header["nonce_b64"])
        ciphertext = base64.b64decode(envelope["ciphertext_b64"])
        supplied_tag = base64.b64decode(envelope["mac_b64"])
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"MALFORMED_SYNC_ENVELOPE:{exc}") from exc

    enc_key, mac_key = _derive_keys(passphrase, salt)
    aad = json.dumps(header, sort_keys=True).encode("utf-8")
    expected_tag = hmac.new(mac_key, aad + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(supplied_tag, expected_tag):
        raise PermissionError("SYNC_MAC_VERIFICATION_FAILED")

    compressed = _sha256_ctr_xor(enc_key, nonce, ciphertext)
    raw_json = zlib.decompress(compressed)
    return json.loads(raw_json.decode("utf-8"))


def export_encrypted_sync_bundle(
    conn: sqlite3.Connection,
    *,
    passphrase: str,
    source_node: str = "momontum-office",
) -> Tuple[bytes, Dict[str, Any]]:
    """导出摄像头台账、运维知识库与红外阈值配置的认证加密同步包。"""
    cameras = [
        dict(r)
        for r in conn.execute(
            "SELECT cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json "
            "FROM camera_ledger WHERE deleted_at IS NULL ORDER BY id ASC"
        ).fetchall()
    ]
    kb = [
        dict(r)
        for r in conn.execute(
            "SELECT symptom, solution, category FROM kb_articles WHERE archived_at IS NULL ORDER BY id ASC"
        ).fetchall()
    ]
    thresholds = [
        dict(r)
        for r in conn.execute(
            "SELECT cabinet, camera_name, threshold_c, updated_at FROM ir_thresholds ORDER BY id ASC"
        ).fetchall()
    ]

    payload = {
        "schema_version": 8,
        "source_node": source_node,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cameras": cameras,
        "kb_articles": kb,
        "ir_thresholds": thresholds,
    }
    raw_bundle = encrypt_sync_envelope(payload, passphrase)
    meta = {
        "format": SYNC_FORMAT_VERSION,
        "source_node": source_node,
        "bundle_bytes": len(raw_bundle),
        "bundle_sha256": hashlib.sha256(raw_bundle).hexdigest(),
        "counts": {
            "cameras": len(cameras),
            "kb_articles": len(kb),
            "ir_thresholds": len(thresholds),
        },
    }
    return raw_bundle, meta


def import_encrypted_sync_bundle(
    conn: sqlite3.Connection,
    *,
    envelope_bytes: bytes,
    passphrase: str,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """解密验签后执行幂等 Upsert 合并（按 汇集屏柜+通道号 / 症状 / 相机名去重，原子事务提交）。"""
    payload = decrypt_sync_envelope(envelope_bytes, passphrase)
    cameras: List[Dict[str, Any]] = list(payload.get("cameras", []))
    kbs: List[Dict[str, Any]] = list(payload.get("kb_articles", []))
    thresholds: List[Dict[str, Any]] = list(payload.get("ir_thresholds", []))

    stats = {
        "cameras_inserted": 0,
        "cameras_updated": 0,
        "kb_inserted": 0,
        "kb_updated": 0,
        "thresholds_upserted": 0,
    }

    if dry_run:
        for c in cameras:
            ex = conn.execute(
                "SELECT id FROM camera_ledger WHERE cabinet=? AND channel_no=? AND deleted_at IS NULL",
                (c["cabinet"], c["channel_no"]),
            ).fetchone()
            stats["cameras_updated" if ex else "cameras_inserted"] += 1
        for k in kbs:
            ex = conn.execute(
                "SELECT id FROM kb_articles WHERE symptom=? AND archived_at IS NULL",
                (k["symptom"],),
            ).fetchone()
            stats["kb_updated" if ex else "kb_inserted"] += 1
        stats["thresholds_upserted"] = len(thresholds)
        return {"dry_run": True, "source_node": payload.get("source_node", ""), "verified": True, **stats}

    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE;")
    try:
        for c in cameras:
            ex = cur.execute(
                "SELECT id FROM camera_ledger WHERE cabinet=? AND channel_no=? AND deleted_at IS NULL",
                (c["cabinet"], c["channel_no"]),
            ).fetchone()
            if ex:
                cur.execute(
                    "UPDATE camera_ledger SET camera_name=?, ip_address=?, status=?, remark=?, custom_attrs_json=? WHERE id=?",
                    (c["camera_name"], c["ip_address"], c["status"], c.get("remark", ""), c.get("custom_attrs_json", "{}"), ex[0]),
                )
                stats["cameras_updated"] += 1
            else:
                cur.execute(
                    "INSERT INTO camera_ledger(cabinet, channel_no, camera_name, ip_address, status, remark, custom_attrs_json) VALUES (?,?,?,?,?,?,?)",
                    (c["cabinet"], c["channel_no"], c["camera_name"], c["ip_address"], c["status"], c.get("remark", ""), c.get("custom_attrs_json", "{}")),
                )
                stats["cameras_inserted"] += 1

        for k in kbs:
            ex = cur.execute(
                "SELECT id FROM kb_articles WHERE symptom=? AND archived_at IS NULL",
                (k["symptom"],),
            ).fetchone()
            if ex:
                cur.execute(
                    "UPDATE kb_articles SET solution=?, category=? WHERE id=?",
                    (k["solution"], k.get("category", "camera"), ex[0]),
                )
                stats["kb_updated"] += 1
            else:
                cur.execute(
                    "INSERT INTO kb_articles(symptom, solution, category) VALUES (?,?,?)",
                    (k["symptom"], k["solution"], k.get("category", "camera")),
                )
                stats["kb_inserted"] += 1

        for th in thresholds:
            now = th.get("updated_at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            cur.execute(
                "INSERT INTO ir_thresholds(cabinet, camera_name, threshold_c, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(camera_name) DO UPDATE SET cabinet=excluded.cabinet, threshold_c=excluded.threshold_c, updated_at=excluded.updated_at",
                (th["cabinet"], th["camera_name"], float(th["threshold_c"]), now),
            )
            stats["thresholds_upserted"] += 1

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {"dry_run": False, "source_node": payload.get("source_node", ""), "verified": True, **stats}
