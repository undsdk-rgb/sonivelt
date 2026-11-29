"""Windows single-instance named mutex and window focus helpers for Sonivelt."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Optional

ERROR_ALREADY_EXISTS = 183
SW_SHOW = 5
SW_RESTORE = 9


def acquire_single_instance_mutex(name: str) -> Optional[int]:
    """Acquires a named Win32 mutex for single-instance enforcement.

    Returns the mutex handle if this process is the first owner, or None if
    another instance already holds the mutex. On non-Windows platforms returns 1.
    """
    if sys.platform != "win32":
        return 1

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.GetLastError.argtypes = []
    kernel32.GetLastError.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


def release_single_instance_mutex(handle: Optional[int]) -> None:
    """Releases a mutex handle previously acquired with acquire_single_instance_mutex."""
    if sys.platform != "win32" or not handle:
        return
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(wintypes.HANDLE(handle))
    except Exception:
        pass


def focus_existing_window(title: str = "Sonivelt", class_name: Optional[str] = "TkTopLevel") -> bool:
    """Finds an existing window by title/class and brings it to the foreground."""
    if sys.platform != "win32":
        return False

    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL

        hwnd = user32.FindWindowW(class_name, title) if class_name else 0
        if not hwnd:
            hwnd = user32.FindWindowW(None, title)
        if not hwnd:
            return False

        cmd = SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOW
        user32.ShowWindow(hwnd, cmd)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False
