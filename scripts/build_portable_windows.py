"""Build and independently verify an allowlisted Windows portable distribution."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app_version import APP_VERSION

EXE_NAME = "MomontumOpsWorkbench.exe"
RECOVERY_NAME = "Open-Office-Recovery.cmd"
PACKAGE_NAME = f"Office-v{APP_VERSION}-Windows-x64.zip"
DOCUMENTS = ("docs/WINDOWS_OPS_MANUAL.md", "docs/CAMERA_INTEGRATION.md")
PAYLOADS = frozenset((EXE_NAME, "portable.flag", "README.txt", RECOVERY_NAME, *DOCUMENTS))
CONTENTS = PAYLOADS | {"RELEASE.json", "SHA256SUMS.txt"}
READ_ME = f"""Momontum Office v{APP_VERSION} - Windows 10/11 x64
Extract the entire ZIP to a writable folder. Run {EXE_NAME}.
Double-click Open-Office-Recovery.cmd after closing Office to create or verify a full local backup, or restore to a new folder.
No Python installation required. FFmpeg is optional for RTSP capture.
First launch has an empty ledger. Set your local administrator password and import your actual devices.
Data is stored in data/ next to the executable (legacy state next to the executable is preserved).
Before upgrading, completely exit the application, back up the configuration and SQLite database with WAL/SHM if present,
and back up snapshots. Replace program files only; preserve data/ and portable.flag.
If multiple existing data folders are detected, use --config and --db explicitly.
See docs/ for operating instructions. CI package, not an independently signed official release.
"""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_portable(path: Path, expected_exe_sha: str | None = None) -> dict:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(CONTENTS) or set(names) != CONTENTS or archive.testzip() is not None:
            raise ValueError("PORTABLE_INVALID_CONTENTS")
        metadata = json.loads(archive.read("RELEASE.json"))
        if metadata.get("version") != APP_VERSION or metadata.get("platform") != "windows-x64":
            raise ValueError("PORTABLE_VERSION_MISMATCH")
        actual = {name: {"sha256": sha256(archive.read(name)), "size": archive.getinfo(name).file_size}
                  for name in sorted(PAYLOADS)}
        if metadata.get("files") != actual:
            raise ValueError("PORTABLE_HASH_MISMATCH")
        sums = "".join(f"{actual[name]['sha256']}  {name}\n" for name in sorted(actual))
        if archive.read("SHA256SUMS.txt") != sums.encode("utf-8"):
            raise ValueError("PORTABLE_CHECKSUM_LIST_MISMATCH")
        if expected_exe_sha is not None and actual[EXE_NAME]["sha256"] != expected_exe_sha:
            raise ValueError("PORTABLE_EXE_MISMATCH")
        return metadata


def build_portable(exe: Path, output: Path, root: Path = ROOT) -> dict:
    exe = exe.resolve()
    if not exe.is_file() or exe.suffix.lower() != ".exe":
        raise ValueError("WINDOWS_EXE_REQUIRED")
    payloads = {EXE_NAME: exe.read_bytes(), "portable.flag": b"office-portable-v1\n",
                "README.txt": READ_ME.encode("utf-8"),
                RECOVERY_NAME: b'@echo off\r\nstart "" "%~dp0MomontumOpsWorkbench.exe" --recovery\r\n'}
    if not payloads[EXE_NAME].startswith(b"MZ"):
        raise ValueError("INVALID_WINDOWS_EXECUTABLE")
    for doc in DOCUMENTS:
        payloads[doc] = (root / doc).read_bytes()
    metadata = {"version": APP_VERSION, "platform": "windows-x64", "format": "office-portable-v1",
                "files": {name: {"sha256": sha256(data), "size": len(data)} for name, data in sorted(payloads.items())}}
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, data in sorted(payloads.items()):
            archive.writestr(name, data)
        archive.writestr("RELEASE.json", json.dumps(metadata, ensure_ascii=False, indent=2))
        archive.writestr("SHA256SUMS.txt", "".join(f"{entry['sha256']}  {name}\n" for name, entry in metadata["files"].items()))
    return verify_portable(output, metadata["files"][EXE_NAME]["sha256"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, default=ROOT / "dist" / EXE_NAME)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / PACKAGE_NAME)
    args = parser.parse_args()
    result = build_portable(args.exe, args.output)
    print(json.dumps({"package": str(args.output), "version": result["version"], "verified": True},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
