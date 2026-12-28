"""P239: GA 发行版 SHA-256 完整性清单生成与防篡改离线校验工具"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from typing import Any, Dict, List


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
from app_version import APP_VERSION


EXCLUDE_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "build",
                "dist", "backups", "snapshots"}
EXCLUDE_FILES = {"SHA256SUMS.txt", "release_manifest.json", "smoke_gate_report.json",
                 "ops_workbench_config.json", ".env"}


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def generate_release_manifest(
    root_dir: str,
    *,
    version: str = APP_VERSION,
    write_files: bool = True,
) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    for cur_root, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for fn in sorted(filenames):
            if (fn in EXCLUDE_FILES or fn.startswith(".env.") or ".sqlite" in fn
                    or fn.endswith((".pyc", ".pyo", ".bak", ".db", ".db-wal", ".db-shm",
                                    ".key", ".pem", ".pfx", ".log", ".zip"))):
                continue
            full = os.path.join(cur_root, fn)
            rel = os.path.relpath(full, root_dir).replace("\\", "/")
            entries.append({
                "path": rel,
                "size_bytes": os.path.getsize(full),
                "sha256": _sha256_file(full),
            })

    manifest = {
        "release": f"v{version}",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "file_count": len(entries),
        "total_bytes": sum(e["size_bytes"] for e in entries),
        "files": entries,
    }

    if write_files:
        json_path = os.path.join(root_dir, "release_manifest.json")
        sums_path = os.path.join(root_dir, "SHA256SUMS.txt")
        with open(json_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        with open(sums_path, "w", encoding="utf-8", newline="\n") as f:
            for e in entries:
                f.write(f"{e['sha256']}  {e['path']}\n")
    return manifest


def verify_release_manifest(root_dir: str, manifest: Dict[str, Any]) -> Dict[str, Any]:
    mismatched: List[str] = []
    missing: List[str] = []
    for entry in manifest.get("files", []):
        full = os.path.join(root_dir, entry["path"])
        if not os.path.exists(full):
            missing.append(entry["path"])
            continue
        if _sha256_file(full) != entry["sha256"]:
            mismatched.append(entry["path"])
    return {
        "valid": len(missing) == 0 and len(mismatched) == 0,
        "checked_files": len(manifest.get("files", [])),
        "missing": missing,
        "mismatched": mismatched,
    }


if __name__ == "__main__":
    target = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    m = generate_release_manifest(target, version=APP_VERSION, write_files=True)
    v = verify_release_manifest(target, m)
    print(json.dumps({"release": m["release"], "file_count": m["file_count"], "verified": v["valid"]}, ensure_ascii=False))
    sys.exit(0 if v["valid"] else 1)
