"""P232: Windows 10 x64 开机自启注册表管理 (HKCU\\...\\Run) 与跨平台内存后端抽象"""
from __future__ import annotations

import os
import ntpath
import subprocess
import sys
from typing import Dict, Optional, Protocol


RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
DEFAULT_APP_NAME = "MomontumOpsWorkbench"


class RegistryBackend(Protocol):
    def get_value(self, name: str) -> Optional[str]: ...
    def set_value(self, name: str, value: str) -> None: ...
    def delete_value(self, name: str) -> bool: ...


class MemoryRegistryBackend:
    """用于非 Windows 环境与单元测试的纯内存注册表后端。"""

    def __init__(self) -> None:
        self._store: Dict[str, str] = {}

    def get_value(self, name: str) -> Optional[str]:
        return self._store.get(name)

    def set_value(self, name: str, value: str) -> None:
        self._store[name] = value

    def delete_value(self, name: str) -> bool:
        return self._store.pop(name, None) is not None


class WindowsHKCURegistryBackend:
    """真实 Windows winreg 后端，仅操作当前用户 HKCU，无需管理员 UAC 提权。"""

    def __init__(self, subkey: str = RUN_REG_PATH) -> None:
        self.subkey = subkey

    def _winreg(self):
        import winreg  # type: ignore[import-not-found]
        return winreg

    def get_value(self, name: str) -> Optional[str]:
        wr = self._winreg()
        try:
            with wr.OpenKey(wr.HKEY_CURRENT_USER, self.subkey, 0, wr.KEY_READ) as key:
                val, _ = wr.QueryValueEx(key, name)
                return str(val)
        except FileNotFoundError:
            return None

    def set_value(self, name: str, value: str) -> None:
        wr = self._winreg()
        with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, self.subkey, 0, wr.KEY_SET_VALUE) as key:
            wr.SetValueEx(key, name, 0, wr.REG_SZ, value)

    def delete_value(self, name: str) -> bool:
        wr = self._winreg()
        try:
            with wr.OpenKey(wr.HKEY_CURRENT_USER, self.subkey, 0, wr.KEY_SET_VALUE) as key:
                wr.DeleteValue(key, name)
                return True
        except FileNotFoundError:
            return False


class AutoStartManager:
    """统一封装开机自启命令生成、开启/关闭与状态查询。"""

    def __init__(
        self,
        *,
        app_name: str = DEFAULT_APP_NAME,
        backend: Optional[RegistryBackend] = None,
    ) -> None:
        self.app_name = app_name
        if backend is not None:
            self.backend = backend
        elif sys.platform == "win32":
            self.backend = WindowsHKCURegistryBackend()
        else:
            self.backend = MemoryRegistryBackend()

    @staticmethod
    def build_launch_command(
        executable_path: Optional[str] = None,
        *,
        minimized_to_tray: bool = True,
        host: str = "127.0.0.1",
        port: int = 8765,
        config_path: Optional[str] = None,
        db_path: Optional[str] = None,
    ) -> str:
        exe = executable_path or sys.executable
        is_frozen = getattr(sys, "frozen", False) or exe.lower().endswith(".exe") and "python" not in os.path.basename(exe).lower()
        parts = [f'"{exe}"']
        if not is_frozen:
            main_script = os.path.abspath(os.path.join(os.path.dirname(__file__), "main_app.py"))
            parts.append(f'"{main_script}"')
        parts.extend(["--host", host, "--port", str(port)])
        if config_path is not None:
            parts.extend(["--config", subprocess.list2cmdline([config_path])])
        if db_path is not None:
            parts.extend(["--db", subprocess.list2cmdline([db_path])])
        if minimized_to_tray:
            parts.append("--start-minimized")
        return " ".join(parts)

    def is_enabled(self) -> bool:
        return bool(self.backend.get_value(self.app_name))

    def get_command(self) -> Optional[str]:
        return self.backend.get_value(self.app_name)

    def owns_executable(self, executable_path: Optional[str] = None) -> bool:
        """Recognize only a quoted executable recorded by this installation."""
        command = (self.get_command() or "").strip()
        if not command.startswith('"'):
            return False
        closing_quote = command.find('"', 1)
        if closing_quote <= 1 or (len(command) > closing_quote + 1 and not command[closing_quote + 1].isspace()):
            return False
        return ntpath.normcase(ntpath.normpath(command[1:closing_quote])) == ntpath.normcase(
            ntpath.normpath(executable_path or sys.executable))

    def disable_owned(self, executable_path: Optional[str] = None) -> bool:
        return self.disable() if self.owns_executable(executable_path) else False

    def enable(
        self,
        *,
        executable_path: Optional[str] = None,
        minimized_to_tray: bool = True,
        host: str = "127.0.0.1",
        port: int = 8765,
        config_path: Optional[str] = None,
        db_path: Optional[str] = None,
    ) -> str:
        cmd = self.build_launch_command(
            executable_path=executable_path,
            minimized_to_tray=minimized_to_tray,
            host=host,
            port=port,
            config_path=config_path,
            db_path=db_path,
        )
        self.backend.set_value(self.app_name, cmd)
        return cmd

    def disable(self) -> bool:
        return self.backend.delete_value(self.app_name)
