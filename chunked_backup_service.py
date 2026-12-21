"""P312: 离线备份包分卷导出与无损重组 SHA-256 校验服务"""
from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from typing import Any, Dict, List


def split_bytes_into_chunks(data: bytes, *, chunk_size_bytes: int) -> List[bytes]:
    safe_size = max(1024, int(chunk_size_bytes))
    return [data[i : i + safe_size] for i in range(0, len(data), safe_size)] or [b""]


def build_chunked_backup_archive(
    source_zip_bytes: bytes,
    *,
    chunk_size_kb: int = 64,
    source_name: str = "ops_sanitized_backup.zip",
) -> Dict[str, Any]:
    """将完整备份 ZIP 拆分为带序号与分片 SHA-256 的分卷归档 ZIP。"""
    chunk_bytes = max(1, int(chunk_size_kb)) * 1024
    parts = split_bytes_into_chunks(source_zip_bytes, chunk_size_bytes=chunk_bytes)
    source_sha256 = hashlib.sha256(source_zip_bytes).hexdigest()

    part_entries: List[Dict[str, Any]] = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, chunk in enumerate(parts):
            part_name = f"parts/part_{idx:04d}.bin"
            p_sha = hashlib.sha256(chunk).hexdigest()
            zf.writestr(part_name, chunk)
            part_entries.append({
                "index": idx,
                "name": part_name,
                "size_bytes": len(chunk),
                "sha256": p_sha,
            })

        manifest = {
            "format": "ops-chunked-backup-v1",
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source_name": source_name,
            "source_size_bytes": len(source_zip_bytes),
            "source_sha256": source_sha256,
            "chunk_size_kb": max(1, int(chunk_size_kb)),
            "part_count": len(part_entries),
            "parts": part_entries,
        }
        zf.writestr("chunk_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))

    archive_bytes = buf.getvalue()
    return {
        "archive_bytes": archive_bytes,
        "archive_sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "source_sha256": source_sha256,
        "part_count": len(part_entries),
        "chunk_size_kb": max(1, int(chunk_size_kb)),
    }


def reassemble_and_verify_chunked_archive(archive_bytes: bytes) -> Dict[str, Any]:
    """校验全部分片 SHA-256，无损重组原始备份 ZIP 并核对总 SHA-256。"""
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as zf:
        names = set(zf.namelist())
        if "chunk_manifest.json" not in names:
            return {"valid": False, "error": "MISSING_CHUNK_MANIFEST"}
        manifest = json.loads(zf.read("chunk_manifest.json").decode("utf-8"))
        parts = sorted(manifest.get("parts", []), key=lambda x: int(x["index"]))

        chunks: List[bytes] = []
        for p in parts:
            pname = p["name"]
            if pname not in names:
                return {"valid": False, "error": f"MISSING_PART:{pname}"}
            chunk = zf.read(pname)
            actual_sha = hashlib.sha256(chunk).hexdigest()
            if actual_sha != p["sha256"]:
                return {"valid": False, "error": f"PART_SHA256_MISMATCH:{pname}"}
            chunks.append(chunk)

        reassembled = b"".join(chunks)
        actual_source_sha = hashlib.sha256(reassembled).hexdigest()
        if actual_source_sha != manifest.get("source_sha256"):
            return {"valid": False, "error": "SOURCE_SHA256_MISMATCH"}

        return {
            "valid": True,
            "part_count": len(parts),
            "reassembled_bytes": len(reassembled),
            "source_sha256": actual_source_sha,
            "reassembled_zip_bytes": reassembled,
        }
