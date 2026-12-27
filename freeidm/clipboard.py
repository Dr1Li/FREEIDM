"""Clipboard watcher: notice a copied link and offer to grab it.

Uses the Win32 clipboard API through ctypes so the app needs no extra
dependency for its most-used convenience feature.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import re
import sys
import threading
from typing import Callable

CF_UNICODETEXT = 13
URL_RE = re.compile(r"^https?://[^\s<>\"']{6,2000}$", re.I)

_IS_WIN = sys.platform == "win32"

if _IS_WIN:
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _u32.OpenClipboard.argtypes = [wt.HWND]
    _u32.OpenClipboard.restype = wt.BOOL
    _u32.CloseClipboard.restype = wt.BOOL
    _u32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
    _u32.IsClipboardFormatAvailable.restype = wt.BOOL
    _u32.GetClipboardData.argtypes = [wt.UINT]
    _u32.GetClipboardData.restype = wt.HANDLE
    _k32.GlobalLock.argtypes = [wt.HANDLE]
    _k32.GlobalLock.restype = ctypes.c_void_p
    _k32.GlobalUnlock.argtypes = [wt.HANDLE]
    _k32.GlobalUnlock.restype = wt.BOOL


def read_clipboard() -> str | None:
    if not _IS_WIN:
        return None
    if not _u32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _u32.OpenClipboard(None):
        return None                     # another app holds it; try again later
    try:
        handle = _u32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _k32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.c_wchar_p(ptr).value
        finally:
            _k32.GlobalUnlock(handle)
    except OSError:
        return None
    finally:
        _u32.CloseClipboard()


def write_clipboard(text: str) -> bool:
    """Put text on the clipboard (used by 'copy link')."""
    if not _IS_WIN:
        return False
    GMEM_MOVEABLE = 0x0002
    _k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    _k32.GlobalAlloc.restype = wt.HANDLE
    _u32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    _u32.SetClipboardData.restype = wt.HANDLE
    if not _u32.OpenClipboard(None):
        return False
    try:
        _u32.EmptyClipboard()
        buf = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(buf)
        handle = _k32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            return False
        ptr = _k32.GlobalLock(handle)
        ctypes.memmove(ptr, buf, size)
        _k32.GlobalUnlock(handle)
        _u32.SetClipboardData(CF_UNICODETEXT, handle)
        return True
    except OSError:
        return False
    finally:
        _u32.CloseClipboard()


class ClipboardWatcher:
    """Polls the clipboard and holds at most one pending suggestion."""

    def __init__(self, enabled: Callable[[], bool],
                 known: Callable[[str], bool]) -> None:
        self.enabled = enabled
        self.known = known
        self.pending: str | None = None
        self._last_seen: str | None = None
        self._dismissed: set[str] = set()
        self._stop = threading.Event()

    def start(self) -> None:
        if not _IS_WIN:
            return
        # Seed with whatever is already copied so launching the app doesn't
        # immediately pop a suggestion for an old link.
        self._last_seen = read_clipboard()
        threading.Thread(target=self._loop, daemon=True,
                         name="clipboard").start()

    def stop(self) -> None:
        self._stop.set()

    def ignore(self, text: str) -> None:
        """Don't offer a link this app itself just copied."""
        self._last_seen = text
        self._dismissed.add(text)
        if self.pending == text:
            self.pending = None

    def dismiss(self) -> None:
        if self.pending:
            self._dismissed.add(self.pending)
        self.pending = None

    def _loop(self) -> None:
        while not self._stop.wait(0.7):
            if not self.enabled():
                self.pending = None
                continue
            try:
                text = read_clipboard()
            except Exception:
                continue
            if not text or text == self._last_seen:
                continue
            self._last_seen = text
            candidate = text.strip()
            if not URL_RE.match(candidate):
                continue
            if candidate in self._dismissed or self.known(candidate):
                continue
            self.pending = candidate
