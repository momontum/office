"""P328: 离线备份分卷增量校验清单与断点续传辅助服务"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from typing import Any, Dict, List, Optional

from chunked_backup_service import reassemble_and_verify_chunked_archive


def inspect_chunk_manifest(archive_bytes: bytes) -> Dict[str, Any]:
    """检查分卷归档完整性，返回缺失分片、损坏分片索引列表与可续传状态。"""
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as zf:
        names = set(zf.namelist())
        if "chunk_manifest.json" not in names:
            return {"valid": False, "error": "MISSING_CHUNK_MANIFEST", "missing_indices": [], "corrupt_indices": []}
        manifest = json.loads(zf.read("chunk_manifest.json").decode("utf-8"))
        parts = sorted(manifest.get("parts", []), key=lambda x: int(x["index"]))

        missing_indices: List[int] = []
        corrupt_indices: List[int] = []
        verified_indices: List[int] = []

        for p in parts:
            idx = int(p["index"])
            pname = str(p["name"])
            if pname not in names:
                missing_indices.append(idx)
                continue
            raw = zf.read(pname)
            if hashlib.sha256(raw).hexdigest() != p["sha256"]:
                corrupt_indices.append(idx)
            else:
                verified_indices.append(idx)

        return {
            "valid": len(missing_indices) == 0 and len(corrupt_indices) == 0,
            "source_name": manifest.get("source_name", ""),
            "source_sha256": manifest.get("source_sha256", ""),
            "part_count": len(parts),
            "verified_count": len(verified_indices),
            "missing_indices": missing_indices,
            "corrupt_indices": corrupt_indices,
            "resume_needed": bool(missing_indices or corrupt_indices),
        }


def repair_and_reassemble_chunks(
    archive_bytes: bytes,
    *,
    patch_parts: Optional[Dict[int, bytes]] = None,
) -> Dict[str, Any]:
    """使用补传分片修复缺失或损坏分片，并执行全量 SHA-256 无损重组。"""
    patches = patch_parts or {}
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as zin:
        names = set(zin.namelist())
        if "chunk_manifest.json" not in names:
            return {"valid": False, "error": "MISSING_CHUNK_MANIFEST"}
        manifest = json.loads(zin.read("chunk_manifest.json").decode("utf-8"))
        parts = sorted(manifest.get("parts", []), key=lambda x: int(x["index"]))

        buf = io.BytesIO()
        patched_indices: List[int] = []
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
            zout.writestr("chunk_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
            for p in parts:
                idx = int(p["index"])
                pname = str(p["name"])
                if idx in patches:
                    zout.writestr(pname, patches[idx])
                    patched_indices.append(idx)
                elif pname in names:
                    zout.writestr(pname, zin.read(pname))

    repaired_bytes = buf.getvalue()
    ver = reassemble_and_verify_chunked_archive(repaired_bytes)
    return {
        "valid": bool(ver.get("valid")),
        "patched_indices": patched_indices,
        "part_count": ver.get("part_count", 0),
        "reassembled_bytes": ver.get("reassembled_bytes", 0),
        "source_sha256": ver.get("source_sha256", ""),
        "error": ver.get("error"),
        "repaired_archive_bytes": repaired_bytes,
    }
