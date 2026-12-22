"""Pure-Python Win32 Unicode clipboard helpers (zero PyQt6 dependency)."""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes


CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL

    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL

    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL

    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE

    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE

    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL

    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = wintypes.LPVOID

    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL

    _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL


def _open_clipboard_with_retry(retries: int = 10, delay_sec: float = 0.03) -> None:
    for attempt in range(retries):
        if _user32.OpenClipboard(None):
            return
        if attempt < retries - 1:
            time.sleep(delay_sec)
    raise OSError("Could not open Windows clipboard (it may be locked by another app).")


def set_clipboard_text(text: str) -> None:
    """Copy Unicode text to the Windows clipboard."""
    if sys.platform != "win32":
        raise NotImplementedError("Win32 clipboard helper is only supported on Windows.")

    encoded = text.encode("utf-16-le") + b"\x00\x00"
    h_mem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
    if not h_mem:
        raise MemoryError("GlobalAlloc failed while copying to clipboard.")

    ptr = _kernel32.GlobalLock(h_mem)
    if not ptr:
        _kernel32.GlobalFree(h_mem)
        raise MemoryError("GlobalLock failed while copying to clipboard.")

    try:
        ctypes.memmove(ptr, encoded, len(encoded))
    finally:
        _kernel32.GlobalUnlock(h_mem)

    try:
        _open_clipboard_with_retry()
    except OSError:
        _kernel32.GlobalFree(h_mem)
        raise

    ownership_transferred = False
    try:
        if not _user32.EmptyClipboard():
            raise OSError("EmptyClipboard failed.")
        if not _user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            raise OSError("SetClipboardData failed.")
        ownership_transferred = True
    finally:
        _user32.CloseClipboard()
        if not ownership_transferred:
            _kernel32.GlobalFree(h_mem)


def get_clipboard_text() -> str:
    """Read Unicode text from the Windows clipboard (returns empty string if unavailable)."""
    if sys.platform != "win32":
        raise NotImplementedError("Win32 clipboard helper is only supported on Windows.")

    _open_clipboard_with_retry()
    try:
        if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        h_mem = _user32.GetClipboardData(CF_UNICODETEXT)
        if not h_mem:
            return ""
        ptr = _kernel32.GlobalLock(h_mem)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(h_mem)
    finally:
        _user32.CloseClipboard()
