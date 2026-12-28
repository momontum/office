"""P419: session-local installer coordination for frozen Windows executables."""
from __future__ import annotations

import sys

APP_MUTEX = r"Local\MomontumOpsWorkbench-Application-v1"
SETUP_MUTEX = r"Local\MomontumOpsWorkbench-Setup-v1"
_handle = None


def hold_install_guard() -> bool:
    """Keep the app marker open until process exit; do not enforce single instance.

    Setup checks this marker before install/uninstall. New apps also decline to
    start while the setup marker is present. Source/dev launches are unaffected.
    """
    global _handle
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return True
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    if _handle is None:
        _handle = kernel.CreateMutexW(None, False, APP_MUTEX)
        if not _handle:
            raise ctypes.WinError(ctypes.get_last_error())
    setup = kernel.OpenMutexW(0x00100000, False, SETUP_MUTEX)  # SYNCHRONIZE
    if setup:
        kernel.CloseHandle(setup)
        return False
    error = ctypes.get_last_error()
    if error != 2:  # ERROR_FILE_NOT_FOUND
        raise ctypes.WinError(error)
    return True
