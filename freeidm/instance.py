"""Single-instance guard.

Two copies of FREEIDM would each run their own queue against the same
queue.json, duplicating downloads and clobbering each other's writes. A
named mutex is the cheapest reliable way to stop that, and it also lets a
second launch bring the first window back instead of doing nothing - which
matters once the app lives in the tray and its window may be hidden.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys

MUTEX_NAME = "Local\\FREEIDM_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183
SW_SHOW = 5
SW_RESTORE = 9

_IS_WIN = sys.platform == "win32"
_handle = None          # must outlive the call, or the mutex is released


def acquire() -> bool:
    """True when this process is the only instance."""
    global _handle
    if not _IS_WIN:
        return True
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    k32.CreateMutexW.restype = wt.HANDLE
    _handle = k32.CreateMutexW(None, False, MUTEX_NAME)
    return ctypes.get_last_error() != ERROR_ALREADY_EXISTS


def focus_existing(title: str = "FREEIDM") -> bool:
    """Un-hide and raise the window of the instance already running."""
    if not _IS_WIN:
        return False
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    u32.FindWindowW.restype = wt.HWND
    hwnd = u32.FindWindowW(None, title)
    if not hwnd:
        return False
    u32.ShowWindow(hwnd, SW_SHOW)       # it may be hidden in the tray
    u32.ShowWindow(hwnd, SW_RESTORE)    # or merely minimised
    u32.SetForegroundWindow(hwnd)
    return True
