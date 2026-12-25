"""Windows release acceptance: version, data path, upgrade and package integrity."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from app_version import APP_VERSION, WINDOWS_VERSION
from desktop.app_config import (CONFIG_NAME, DATABASE_NAME, WorkbenchConfig,
                                resolve_config_location, resolve_database_location)
from desktop.main_app import main, start_embedded_server
from desktop.win_autostart import AutoStartManager
from governance_catalog import export_openapi_spec
from mcp_http_server import OpsRepository, SERVER_VERSION
from scripts.build_portable_windows import build_portable, verify_portable, EXE_NAME, PACKAGE_NAME
from scripts.verify_headless_launch import verify_subprocess_launch
from upgrade_preflight import inspect_runtime_config
from web_dashboard import render_readonly_dashboard_html
from tests.accounts import fixture_secret

ROOT = Path(__file__).resolve().parents[1]


class WindowsReleaseTest(unittest.TestCase):
    def test_version_surfaces_and_historical_signoff(self):
        self.assertEqual(APP_VERSION, SERVER_VERSION)
        self.assertEqual(export_openapi_spec()["info"]["version"], APP_VERSION)
        self.assertIn(f"v{APP_VERSION}", render_readonly_dashboard_html())
        self.assertIn(f'version = "{APP_VERSION}"', (ROOT / "pyproject.toml").read_text())
        self.assertIn(f'#define MyAppVersion "{APP_VERSION}"', (ROOT / "packaging/momontum_office_setup.iss").read_text())
        resource = (ROOT / "packaging/windows_version_info.txt").read_text()
        self.assertIn(f"filevers={WINDOWS_VERSION}", resource)
        self.assertIn(f"prodvers={WINDOWS_VERSION}", resource)
        self.assertIn(f"'ProductVersion', '{APP_VERSION}'", resource)
        report = verify_subprocess_launch(str(ROOT))
        self.assertTrue(report["passed"])
        self.assertEqual(report["version"], APP_VERSION)

    def test_portable_independent_of_launch_directory_and_legacy_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            exe = base / "portable" / EXE_NAME
            exe.parent.mkdir()
            other = base / "unrelated"
            other.mkdir()
            (other / DATABASE_NAME).touch()
            local = base / "local"
            local.mkdir()
            (exe.parent / "portable.flag").touch()
            cfg, root = resolve_config_location(frozen=True, executable=str(exe), cwd=str(other), local_appdata=str(local))
            self.assertEqual(root, exe.parent / "data")
            self.assertEqual(cfg, root / CONFIG_NAME)
            self.assertEqual(resolve_database_location(WorkbenchConfig(), root, str(other)), str(root / DATABASE_NAME))
            old = exe.parent / DATABASE_NAME
            old.write_bytes(b"legacy")
            cfg, root = resolve_config_location(frozen=True, executable=str(exe), cwd=str(other), local_appdata=str(local))
            self.assertEqual(root, exe.parent)
            self.assertEqual(old.read_bytes(), b"legacy")
            (exe.parent / "data").mkdir()
            (exe.parent / "data" / DATABASE_NAME).touch()
            with self.assertRaises(ValueError):
                resolve_config_location(frozen=True, executable=str(exe), cwd=str(other), local_appdata=str(local))
            explicit, root = resolve_config_location(frozen=True, executable=str(exe), cwd=str(other),
                                                    explicit_config=str(exe.parent / CONFIG_NAME))
            self.assertEqual(explicit, exe.parent / CONFIG_NAME)
            self.assertEqual(resolve_database_location(WorkbenchConfig(), root, str(other), str(old)), str(old))
            cmd = AutoStartManager.build_launch_command(executable_path=str(exe), config_path=str(explicit), db_path=str(old))
            self.assertIn("--config", cmd)
            self.assertIn("--db", cmd)

    def test_standalone_default_uses_local_appdata(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            exe = base / "installed" / EXE_NAME
            exe.parent.mkdir()
            cwd = base / "cwd"
            cwd.mkdir()
            local = base / "local"
            local.mkdir()
            _, root = resolve_config_location(frozen=True, executable=str(exe), cwd=str(cwd), local_appdata=str(local))
            self.assertEqual(root, local / "MomontumOpsWorkbench")

    def test_upgrade_keeps_existing_real_ledger_and_prevents_demo_pollution(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / DATABASE_NAME
            repo = OpsRepository(str(db))
            try:
                camera = repo.create_camera({"cabinet": "SITE-A", "channel_no": "CH-01",
                                             "camera_name": "actual-site", "ip_address": "192.168.10.50"})
            finally:
                repo.close()
            with self.assertRaises(SystemExit):
                main(["--demo", "--db", str(db), "--headless"])
            server, repo, worker = start_embedded_server(port=0, db_path=str(db), seed_demo=False)
            try:
                self.assertEqual(repo.get_camera(camera["id"])["camera_name"], "actual-site")
                self.assertEqual(len(repo.query_cameras()), 1)
                self.assertEqual(inspect_runtime_config(server)["server_version"], APP_VERSION)
            finally:
                server.shutdown()
                worker.join(5)
                server.server_close()
                repo.close()

    def test_portable_archive_allowlist_and_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / EXE_NAME
            exe.write_bytes(b"MZmock-package-fixture")
            # Runtime state next to the executable must never enter the portable archive.
            (root / DATABASE_NAME).write_bytes(b"private ledger")
            zip_path = root / PACKAGE_NAME
            manifest = build_portable(exe, zip_path)
            self.assertEqual(manifest["version"], APP_VERSION)
            self.assertEqual(verify_portable(zip_path), manifest)
            with zipfile.ZipFile(zip_path) as archive:
                self.assertNotIn(DATABASE_NAME, archive.namelist())
                self.assertIn("portable.flag", archive.namelist())
                self.assertIn(b"--recovery", archive.read("Open-Office-Recovery.cmd"))
                self.assertEqual(archive.read(EXE_NAME), exe.read_bytes())
            with zipfile.ZipFile(zip_path, "a") as archive:
                archive.writestr("unexpected.db", b"leak")
            with self.assertRaises(ValueError):
                verify_portable(zip_path)


if __name__ == "__main__":
    unittest.main()
