"""P419 static installer contracts; CI separately exercises the compiled setup."""
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from app_version import APP_VERSION
from desktop import install_guard
from desktop.win_autostart import AutoStartManager, MemoryRegistryBackend

ROOT = Path(__file__).resolve().parents[1]


class InstallerContractTest(unittest.TestCase):
    def setUp(self):
        self.script = (ROOT / "packaging/momontum_office_setup.iss").read_text(encoding="utf-8")
        self.workflow = (ROOT / ".github/workflows/build-windows-exe.yml").read_text(encoding="utf-8")

    def test_per_user_version_and_mutex_contract(self):
        self.assertIn(f'#define MyAppVersion "{APP_VERSION}"', self.script)
        self.assertIn("PrivilegesRequired=lowest", self.script)
        self.assertIn("MinVersion=10.0", self.script)
        self.assertIn("UsePreviousAppDir=yes", self.script)
        self.assertIn(f"AppMutex={install_guard.APP_MUTEX}", self.script)
        self.assertIn(f"SetupMutex={install_guard.SETUP_MUTEX}", self.script)
        self.assertIn("CheckForMutexes", self.script)
        self.assertIn("RestartApplications=no", self.script)
        self.assertNotIn("CloseApplications=force", self.script)
        self.assertIn("portable.flag", self.script)
        self.assertIn("InstallLocation", self.script)

    def test_installer_only_packages_explicit_program_files(self):
        files = self.script.split("[Files]", 1)[1].split("[Icons]", 1)[0]
        sources = re.findall(r'(?m)^Source: "([^"]+)"', files)
        self.assertEqual(set(sources), {
            r"..\dist\{#MyAppExeName}",
            r"..\docs\WINDOWS_OPS_MANUAL.md",
            r"..\scripts\manage_windows_service.ps1",
            r"..\docs\CAMERA_INTEGRATION.md",
        })
        self.assertNotIn("[UninstallDelete]", self.script)
        self.assertNotIn("[InstallDelete]", self.script)
        self.assertNotIn("[Registry]", self.script)
        self.assertNotIn("uninsdeletevalue", self.script.lower())
        self.assertIn("OwnsRunValue", self.script)
        self.assertIn('Parameters: "--recovery"', self.script)

    def test_source_execution_never_needs_win32_mutex(self):
        with patch.object(install_guard.sys, "platform", "win32"), patch.object(
            install_guard.sys, "frozen", False, create=True
        ):
            self.assertTrue(install_guard.hold_install_guard())

    def test_autostart_owns_only_current_quoted_executable(self):
        manager = AutoStartManager(backend=MemoryRegistryBackend())
        installed = r"C:\Program Folder\MomontumOpsWorkbench.exe"
        portable = r"D:\Portable\MomontumOpsWorkbench.exe"
        manager.enable(executable_path=portable)
        self.assertFalse(manager.owns_executable(installed))
        self.assertFalse(manager.disable_owned(installed))
        self.assertTrue(manager.owns_executable(portable.lower()))
        self.assertTrue(manager.disable_owned(portable))
        self.assertFalse(manager.is_enabled())

    def test_installer_release_gate_precedes_upload(self):
        stages = ["Compile Inno Setup Windows x64 installer",
                  "Verify Windows installer, upgrade and uninstall",
                  "Upload verified Windows installer"]
        self.assertEqual(sorted(stages, key=self.workflow.index), stages)
        self.assertIn("verify_windows_installer.ps1", self.workflow)
        self.assertIn("dist/installer/MomontumOpsWorkbench-Setup-v", self.workflow)
        self.assertTrue((ROOT / "packaging/INSTALL_NOTICE.txt").is_file())


if __name__ == "__main__":
    unittest.main()
