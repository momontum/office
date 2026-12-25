"""P418: local-only, non-destructive Windows recovery archives.

Unlike diagnostic exports these contain confidential, unmasked data.
Never expose these operations through HTTP or a diagnostic support bundle.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile

from app_version import APP_VERSION
from desktop.app_config import CONFIG_NAME, DATABASE_NAME, ConfigStore, WorkbenchConfig

FORMAT = "office-local-recovery-v1"
MANIFEST = "manifest.json"
MAX_BYTES = 20 * 1024**3
MAX_MANIFEST = 16 * 1024**2
MAX_FILES = 100_000
CHUNK = 1024**2
SNAPSHOT = re.compile(r"cam_[A-Za-z0-9_-]{1,180}\.jpg", re.ASCII | re.IGNORECASE)


def _quick_check(conn: sqlite3.Connection, *, require_office: bool = True) -> None:
    conn.execute("PRAGMA trusted_schema=OFF")
    if [r[0] for r in conn.execute("PRAGMA quick_check")] != ["ok"]:
        raise ValueError("SQLITE_INTEGRITY_FAILED")
    if require_office and not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='camera_ledger'").fetchone():
        raise ValueError("NOT_OFFICE_DATABASE")


def snapshot_sqlite(conn: sqlite3.Connection, destination: Path, *, timeout: float = 120, require_office: bool = True) -> None:
    """Copy committed pages, including WAL, to a new standalone database."""
    if conn.in_transaction:
        raise ValueError("BACKUP_SOURCE_TRANSACTION_ACTIVE")
    deadline = time.monotonic() + timeout

    def progress(status: int, remaining: int, total: int) -> None:
        if remaining and time.monotonic() > deadline:
            raise TimeoutError("SQLITE_BACKUP_TIMEOUT")

    with destination.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(str(destination))) as dst:
            conn.backup(dst, pages=256, progress=progress, sleep=0.05)
            dst.execute("PRAGMA journal_mode=DELETE").fetchone()
            _quick_check(dst, require_office=require_office)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def _metadata(stream, target=None) -> dict:
    size = 0
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(CHUNK), b""):
        size += len(block)
        if size > MAX_BYTES:
            raise ValueError("BACKUP_SIZE_LIMIT")
        digest.update(block)
        if target is not None:
            target.write(block)
    return {"size_bytes": size, "sha256": digest.hexdigest()}


def _valid_name(name: str) -> bool:
    return name in (DATABASE_NAME, CONFIG_NAME) or (
        name.startswith("snapshots/") and SNAPSHOT.fullmatch(name[len("snapshots/"):]) is not None
    )


def _read_config(path: Path) -> WorkbenchConfig:
    if not path.is_file():
        raise ValueError("CONFIG_FILE_MISSING")
    return ConfigStore(str(path)).load()


def create_local_backup(db: Path, config: Path | None, output: Path) -> dict:
    """Create an unencrypted, full local archive; close Office first."""
    db = db.resolve(strict=True)
    if not db.is_file():
        raise ValueError("DATABASE_FILE_REQUIRED")
    if output.suffix.lower() != ".zip":
        raise ValueError("ZIP_OUTPUT_REQUIRED")
    output = output.absolute()
    snapshots = db.parent / "snapshots" / db.name
    if snapshots.is_symlink() or (snapshots.exists() and not snapshots.is_dir()):
        raise ValueError("UNSAFE_SNAPSHOT_DIRECTORY")
    with tempfile.TemporaryDirectory(prefix="office_local_backup_") as tmp:
        root = Path(tmp)
        copy = root / DATABASE_NAME
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=5)) as source:
            snapshot_sqlite(source, copy)
        saved_config = root / CONFIG_NAME
        if config is None:
            ConfigStore(str(saved_config)).save(WorkbenchConfig())
        else:
            _read_config(config)
            shutil.copyfile(config, saved_config)
        files = {DATABASE_NAME: copy, CONFIG_NAME: saved_config}
        if snapshots.exists():
            for item in sorted(snapshots.iterdir()):
                if item.suffix.lower() != ".jpg":
                    continue
                if not SNAPSHOT.fullmatch(item.name) or item.is_symlink() or not item.is_file():
                    raise ValueError("UNSAFE_SNAPSHOT_FILE")
                files["snapshots/" + item.name] = item
        if len(files) > MAX_FILES or sum(p.stat().st_size for p in files.values()) > MAX_BYTES:
            raise ValueError("BACKUP_SIZE_LIMIT")
        if len({name.casefold() for name in files}) != len(files):
            raise ValueError("BACKUP_DUPLICATE_PATH")
        entries = {}
        created = False
        try:
            with output.open("xb") as raw:
                created = True
                with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
                    for name, file in files.items():
                        with file.open("rb") as src, archive.open(name, "w", force_zip64=True) as dest:
                            entries[name] = _metadata(src, dest)
                    if sum(x["size_bytes"] for x in entries.values()) > MAX_BYTES:
                        raise ValueError("BACKUP_SIZE_LIMIT")
                    manifest = {"format": FORMAT, "version": APP_VERSION,
                                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                "files": entries}
                    data = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
                    if len(data) > MAX_MANIFEST:
                        raise ValueError("BACKUP_MANIFEST_SIZE_LIMIT")
                    archive.writestr(MANIFEST, data)
            return verify_local_backup(output)
        except BaseException:
            if created:
                output.unlink(missing_ok=True)
            raise


def _extract_verified(bundle: Path, root: Path) -> dict:
    """Use only allowlisted names and stream bounded ZIP entries, never extractall."""
    with zipfile.ZipFile(bundle) as archive:
        infos = archive.infolist()
        names = [x.filename for x in infos]
        if (len(names) > MAX_FILES + 1 or len({n.casefold() for n in names}) != len(names)
                or MANIFEST not in names or not {DATABASE_NAME, CONFIG_NAME} <= set(names)
                or any(n != MANIFEST and not _valid_name(n) for n in names)):
            raise ValueError("BACKUP_INVALID_CONTENTS")
        if archive.getinfo(MANIFEST).file_size > MAX_MANIFEST or sum(
                x.file_size for x in infos if x.filename != MANIFEST) > MAX_BYTES:
            raise ValueError("BACKUP_SIZE_LIMIT")
        manifest = json.loads(archive.read(MANIFEST))
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise ValueError("BACKUP_FORMAT_MISMATCH")
        entries = manifest.get("files")
        if not isinstance(entries, dict) or set(entries) != set(names) - {MANIFEST}:
            raise ValueError("BACKUP_MANIFEST_MISMATCH")
        for name, expected in entries.items():
            item = archive.getinfo(name)
            if not isinstance(expected, dict) or expected.get("size_bytes") != item.file_size:
                raise ValueError("BACKUP_SIZE_MISMATCH")
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as src, target.open("xb") as dest:
                actual = _metadata(src, dest)
            if actual != expected:
                raise ValueError("BACKUP_SHA256_MISMATCH")
    with closing(sqlite3.connect((root / DATABASE_NAME).as_uri() + "?mode=ro", uri=True)) as conn:
        _quick_check(conn)
    _read_config(root / CONFIG_NAME)
    return {"version": manifest.get("version"), "file_count": len(entries),
            "snapshot_count": len(entries) - 2, "sqlite_check": "ok",
            "total_bytes": sum(x["size_bytes"] for x in entries.values())}


def verify_local_backup(bundle: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="office_local_verify_") as tmp:
        return _extract_verified(bundle, Path(tmp).resolve())


def restore_local_backup(bundle: Path, destination: Path) -> dict:
    """Restore only to a newly created directory. Existing data is never replaced."""
    destination = destination.absolute()
    destination.mkdir()  # fails for any existing directory, including an empty one
    try:
        info = _extract_verified(bundle, destination)
        images = destination / "snapshots"
        if images.exists():
            target = images / DATABASE_NAME
            target.mkdir()
            for item in images.iterdir():
                if item != target:
                    item.rename(target / item.name)
        cfg = _read_config(destination / CONFIG_NAME)
        # A recovered copy cannot silently point back to production or auto-start it.
        cfg.db_path = str(destination / DATABASE_NAME)
        cfg.autostart_enabled = False
        cfg.host = "127.0.0.1"
        ConfigStore(str(destination / CONFIG_NAME)).save(cfg)
        return {**info, "destination": str(destination)}
    except BaseException:
        shutil.rmtree(destination)
        raise
