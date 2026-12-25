"""P418 local recovery: WAL, lossless payload, safe isolated restore and migration backup."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from desktop.app_config import CONFIG_NAME, DATABASE_NAME, ConfigStore, WorkbenchConfig
from desktop.main_app import main
from local_recovery import create_local_backup, verify_local_backup, restore_local_backup, FORMAT
from mcp_http_server import OpsRepository
from schema_migrator import apply_migrations


class LocalRecoveryTest(unittest.TestCase):
    def test_wal_full_backup_restore_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "source"
            source.mkdir()
            db = source / "现场数据库.sqlite3"
            repo = OpsRepository(str(db))
            try:
                repo.create_camera({"cabinet": "真实屏柜", "channel_no": "CH-01",
                                    "camera_name": "现场摄像机", "ip_address": "192.168.20.7"})
                repo._conn.execute("PRAGMA wal_autocheckpoint=0")
                repo._conn.execute("CREATE TABLE recovery_fixture (secret TEXT)")
                repo._conn.execute("INSERT INTO recovery_fixture VALUES ('unchanged-value')")
                repo._conn.commit()
                self.assertTrue(Path(str(db) + "-wal").is_file())
                config = source / CONFIG_NAME
                ConfigStore(str(config)).save(WorkbenchConfig(db_path=str(db), host="0.0.0.0",
                                                              autostart_enabled=True, theme="dark"))
                images = source / "snapshots" / db.name
                images.mkdir(parents=True)
                jpeg = b"\xff\xd8test-capture\xff\xd9"
                (images / "cam_1_CH01_123_abc.jpg").write_bytes(jpeg)
                archive = root / "backup.zip"
                result = create_local_backup(db, config, archive)
                self.assertEqual(result["snapshot_count"], 1)
                self.assertEqual(verify_local_backup(archive), result)
                original = archive.read_bytes()
                with self.assertRaises(FileExistsError):
                    create_local_backup(db, config, archive)
                self.assertEqual(archive.read_bytes(), original)
                dest = root / "recovered"
                restore_local_backup(archive, dest)
                restored_cfg = ConfigStore(str(dest / CONFIG_NAME)).load()
                self.assertEqual(restored_cfg.db_path, str(dest / DATABASE_NAME))
                self.assertEqual(restored_cfg.host, "127.0.0.1")
                self.assertFalse(restored_cfg.autostart_enabled)
                self.assertEqual(restored_cfg.theme, "dark")
                self.assertEqual((dest / "snapshots" / DATABASE_NAME / "cam_1_CH01_123_abc.jpg").read_bytes(), jpeg)
                restored = OpsRepository(str(dest / DATABASE_NAME))
                try:
                    self.assertEqual(restored.query_cameras()[0]["ip_address"], "192.168.20.7")
                    self.assertEqual(restored._conn.execute("SELECT secret FROM recovery_fixture").fetchone()[0], "unchanged-value")
                finally:
                    restored.close()
                with self.assertRaises(FileExistsError):
                    restore_local_backup(archive, dest)
                self.assertEqual(repo.query_cameras()[0]["ip_address"], "192.168.20.7")
            finally:
                repo.close()

    def test_invalid_archives_fail_closed_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db = root / DATABASE_NAME
            repo = OpsRepository(str(db))
            repo.close()
            valid = root / "valid.zip"
            create_local_backup(db, None, valid)
            with zipfile.ZipFile(valid) as z:
                original = {name: z.read(name) for name in z.namelist()}
            variants = [
                {**original, "../escape.txt": b"bad"},
                {**original, "SNAPSHOTS/cam_1.jpg": b"bad"},
                {**original, DATABASE_NAME: b"corrupt"},
                {**original, "manifest.json": json.dumps({"format": "ops-sanitized-backup-v1", "files": {}}).encode()},
                {**original, "manifest.json": json.dumps({"format": FORMAT, "files": {}}).encode()},
            ]
            for index, payload in enumerate(variants):
                bad = root / f"bad{index}.zip"
                with zipfile.ZipFile(bad, "w") as z:
                    for name, data in payload.items():
                        z.writestr(name, data)
                dest = root / f"dest{index}"
                with self.assertRaises(ValueError):
                    restore_local_backup(bad, dest)
                self.assertFalse(dest.exists())
            self.assertFalse((root / "escape.txt").exists())
            with self.assertRaises(FileNotFoundError):
                create_local_backup(root / "missing.sqlite3", None, root / "no.zip")
            self.assertFalse((root / "no.zip").exists())

    def test_wal_migration_backup_preserves_committed_legacy_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "old.sqlite3"
            conn = sqlite3.connect(str(path))
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA wal_autocheckpoint=0")
                conn.execute("CREATE TABLE camera_ledger (id INTEGER PRIMARY KEY, cabinet TEXT, channel_no TEXT, camera_name TEXT, ip_address TEXT, status TEXT, remark TEXT)")
                conn.execute("INSERT INTO camera_ledger VALUES (1,'old','C1','camera','10.0.0.1','online','legacy')")
                conn.commit()
                report = apply_migrations(conn, db_path=str(path))
                self.assertTrue(report["up_to_date"])
                backup = sqlite3.connect(report["backup_file"])
                try:
                    self.assertEqual(backup.execute("PRAGMA quick_check").fetchone()[0], "ok")
                    self.assertEqual(backup.execute("SELECT remark FROM camera_ledger").fetchone()[0], "legacy")
                    self.assertNotIn("custom_attrs_json", [r[1] for r in backup.execute("PRAGMA table_info(camera_ledger)")])
                finally:
                    backup.close()
            finally:
                conn.close()

    def test_cli_recovery_does_not_start_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db = root / DATABASE_NAME
            repo = OpsRepository(str(db))
            repo.close()
            archive = root / "backup.zip"
            dest = root / "restored"
            with patch("desktop.main_app.start_embedded_server", side_effect=AssertionError("server must not start")):
                self.assertEqual(main(["--backup-local", str(archive), "--db", str(db)]), 0)
                self.assertEqual(main(["--verify-local-backup", str(archive)]), 0)
                self.assertEqual(main(["--restore-local", str(archive), "--restore-dir", str(dest)]), 0)
                with self.assertRaises(SystemExit):
                    main(["--restore-local", str(archive), "--restore-dir", str(dest)])
                with self.assertRaises(SystemExit):
                    main(["--backup-local", str(archive), "--demo", "--db", str(db)])


if __name__ == "__main__":
    unittest.main()
