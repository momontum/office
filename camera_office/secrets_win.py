"""DPAPI protection for the current Windows user. No plaintext fallback."""
import ctypes as ct
from ctypes import wintypes
import os


class _Blob(ct.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ct.c_void_p)]


def _transform(data, encrypt):
    if os.name != "nt":
        raise ValueError("请在 Windows 维修电脑上保存或使用密码")
    crypt = ct.WinDLL("crypt32", use_last_error=True)
    free = ct.WinDLL("kernel32", use_last_error=True).LocalFree
    free.argtypes = [ct.c_void_p]
    free.restype = ct.c_void_p
    routine = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    routine.argtypes = [ct.POINTER(_Blob), ct.c_void_p, ct.c_void_p, ct.c_void_p,
                       ct.c_void_p, wintypes.DWORD, ct.POINTER(_Blob)]
    routine.restype = wintypes.BOOL
    buf = ct.create_string_buffer(data)
    raw = _Blob(len(data), ct.addressof(buf))
    out = _Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. Never enable machine-wide decryption.
        if not routine(ct.byref(raw), None, None, None, None, 1, ct.byref(out)):
            raise ValueError("Windows 无法保护密码，请检查当前用户配置" if encrypt else
                             "无法使用原 Windows 账号保存的凭据，请重新录入或配对")
        return ct.string_at(out.data, out.size)
    finally:
        ct.memset(ct.addressof(buf), 0, len(data))
        if out.data:
            ct.memset(out.data, 0, out.size)
            free(out.data)


def seal(value: str) -> bytes:
    return _transform(value.encode("utf-8"), True) if value else b""


def reveal(blob: bytes) -> str:
    return _transform(blob, False).decode("utf-8") if blob else ""
