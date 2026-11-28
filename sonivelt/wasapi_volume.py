"""Per-process Windows WASAPI audio session volume control for Sonivelt.

Adjusts ISimpleAudioVolume exclusively for ``uxplay.exe`` audio sessions in the
Windows Volume Mixer without modifying the system global master volume or the
remote iOS device volume. Implemented via pure ctypes COM with zero external
dependencies.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
import sys
import uuid
from typing import Iterable, Optional, Set

logger = logging.getLogger("sonivelt.wasapi_volume")


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, value: str) -> "_GUID":
        u = uuid.UUID(value)
        g = cls()
        ctypes.memmove(ctypes.byref(g), u.bytes_le, 16)
        return g


if sys.platform == "win32":
    _CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
    _IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _IID_IAudioSessionManager2 = _GUID.from_str("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
    _IID_IAudioSessionControl2 = _GUID.from_str("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
    _IID_ISimpleAudioVolume = _GUID.from_str("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
    _IID_IAudioMeterInformation = _GUID.from_str("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")

    _CLSCTX_INPROC_SERVER = 0x1
    _CLSCTX_LOCAL_SERVER = 0x4
    _CLSCTX_ALL = _CLSCTX_INPROC_SERVER | _CLSCTX_LOCAL_SERVER
    _E_RENDER = 0
    _E_MULTIMEDIA = 1
    _COINIT_MULTITHREADED = 0x0
    _TH32CS_SNAPPROCESS = 0x00000002

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]


def _vt_call(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    """Returns a bound COM vtable function pointer for slot `index`."""
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return fn_type(vtbl[index])


def _release(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr and ptr.value:
        try:
            _vt_call(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass


def find_process_pids(exe_names: Iterable[str] = ("uxplay.exe",)) -> Set[int]:
    """Enumerates running Windows PIDs matching any executable name in `exe_names`."""
    pids: Set[int] = set()
    if sys.platform != "win32":
        return pids

    targets = {name.lower() for name in exe_names}
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    snap = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
    if not snap or snap == INVALID_HANDLE_VALUE:
        return pids

    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                if entry.szExeFile.lower() in targets:
                    pids.add(int(entry.th32ProcessID))
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return pids


def _visit_process_audio_sessions(
    pids: Set[int],
    visitor,
) -> bool:
    """Iterates Windows WASAPI audio sessions belonging to `pids` and invokes `visitor(ctl_ptr)`."""
    if sys.platform != "win32" or not pids:
        return False

    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long

    hr_init = ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
    did_init = hr_init in (0, 1)  # S_OK or S_FALSE

    enum_ptr = ctypes.c_void_p()
    dev_ptr = ctypes.c_void_p()
    mgr_ptr = ctypes.c_void_p()
    sess_enum_ptr = ctypes.c_void_p()
    matched_any = False

    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_MMDeviceEnumerator),
            None,
            _CLSCTX_ALL,
            ctypes.byref(_IID_IMMDeviceEnumerator),
            ctypes.byref(enum_ptr),
        )
        if hr != 0 or not enum_ptr.value:
            return False

        hr = _vt_call(
            enum_ptr, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        )(enum_ptr, _E_RENDER, _E_MULTIMEDIA, ctypes.byref(dev_ptr))
        if hr != 0 or not dev_ptr.value:
            return False

        hr = _vt_call(
            dev_ptr, 3, ctypes.c_long, ctypes.POINTER(_GUID), wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        )(dev_ptr, ctypes.byref(_IID_IAudioSessionManager2), _CLSCTX_ALL, None, ctypes.byref(mgr_ptr))
        if hr != 0 or not mgr_ptr.value:
            return False

        hr = _vt_call(mgr_ptr, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
            mgr_ptr, ctypes.byref(sess_enum_ptr)
        )
        if hr != 0 or not sess_enum_ptr.value:
            return False

        count = ctypes.c_int(0)
        hr = _vt_call(sess_enum_ptr, 3, ctypes.c_long, ctypes.POINTER(ctypes.c_int))(
            sess_enum_ptr, ctypes.byref(count)
        )
        if hr != 0 or count.value <= 0:
            return False

        for idx in range(count.value):
            ctl_ptr = ctypes.c_void_p()
            ctl2_ptr = ctypes.c_void_p()
            try:
                hr = _vt_call(
                    sess_enum_ptr, 4, ctypes.c_long, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
                )(sess_enum_ptr, idx, ctypes.byref(ctl_ptr))
                if hr != 0 or not ctl_ptr.value:
                    continue

                hr = _vt_call(
                    ctl_ptr, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
                )(ctl_ptr, ctypes.byref(_IID_IAudioSessionControl2), ctypes.byref(ctl2_ptr))
                if hr != 0 or not ctl2_ptr.value:
                    continue

                sess_pid = wintypes.DWORD(0)
                hr = _vt_call(ctl2_ptr, 14, ctypes.c_long, ctypes.POINTER(wintypes.DWORD))(
                    ctl2_ptr, ctypes.byref(sess_pid)
                )
                if hr != 0 or int(sess_pid.value) not in pids:
                    continue

                if visitor(ctl_ptr):
                    matched_any = True
            finally:
                _release(ctl2_ptr)
                _release(ctl_ptr)
    except Exception as e:
        logger.debug("WASAPI session enumeration error: %s", e)
    finally:
        _release(sess_enum_ptr)
        _release(mgr_ptr)
        _release(dev_ptr)
        _release(enum_ptr)
        if did_init:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass

    return matched_any


def set_process_session_volume(
    level: float,
    muted: bool = False,
    target_pids: Optional[Iterable[int]] = None,
    exe_names: Iterable[str] = ("uxplay.exe",),
) -> bool:
    """Sets Windows WASAPI session volume and mute state for matching process PIDs.

    Returns True if at least one matching audio session was updated.
    """
    if sys.platform != "win32":
        return False

    clamped = max(0.0, min(1.0, float(level)))
    pids: Set[int] = {int(p) for p in target_pids if p} if target_pids else set()
    pids.update(find_process_pids(exe_names))
    if not pids:
        return False

    def _apply_volume(ctl_ptr: ctypes.c_void_p) -> bool:
        vol_ptr = ctypes.c_void_p()
        try:
            hr = _vt_call(
                ctl_ptr, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
            )(ctl_ptr, ctypes.byref(_IID_ISimpleAudioVolume), ctypes.byref(vol_ptr))
            if hr != 0 or not vol_ptr.value:
                return False
            hr_v = _vt_call(vol_ptr, 3, ctypes.c_long, ctypes.c_float, ctypes.c_void_p)(
                vol_ptr, ctypes.c_float(clamped), None
            )
            hr_m = _vt_call(vol_ptr, 5, ctypes.c_long, wintypes.BOOL, ctypes.c_void_p)(
                vol_ptr, wintypes.BOOL(1 if muted else 0), None
            )
            return hr_v == 0 or hr_m == 0
        finally:
            _release(vol_ptr)

    return _visit_process_audio_sessions(pids, _apply_volume)


def get_process_audio_activity(
    target_pids: Optional[Iterable[int]] = None,
    exe_names: Iterable[str] = ("uxplay.exe",),
) -> Optional[tuple[int, float]]:
    """Returns (best_session_state, max_peak) for matching process PIDs, or None if no session exists.

    session_state: 0=Inactive, 1=Active, 2=Expired.
    """
    if sys.platform != "win32":
        return None

    pids: Set[int] = {int(p) for p in target_pids if p} if target_pids else set()
    pids.update(find_process_pids(exe_names))
    if not pids:
        return None

    best_state = -1
    max_peak = 0.0
    found = False

    def _read_activity(ctl_ptr: ctypes.c_void_p) -> bool:
        nonlocal best_state, max_peak, found
        state_val = ctypes.c_int(0)
        hr_s = _vt_call(ctl_ptr, 3, ctypes.c_long, ctypes.POINTER(ctypes.c_int))(
            ctl_ptr, ctypes.byref(state_val)
        )
        if hr_s == 0:
            found = True
            if state_val.value == 1 or best_state == -1:
                best_state = int(state_val.value)

        meter_ptr = ctypes.c_void_p()
        try:
            hr_m = _vt_call(
                ctl_ptr, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
            )(ctl_ptr, ctypes.byref(_IID_IAudioMeterInformation), ctypes.byref(meter_ptr))
            if hr_m == 0 and meter_ptr.value:
                peak_val = ctypes.c_float(0.0)
                hr_p = _vt_call(meter_ptr, 3, ctypes.c_long, ctypes.POINTER(ctypes.c_float))(
                    meter_ptr, ctypes.byref(peak_val)
                )
                if hr_p == 0:
                    found = True
                    max_peak = max(max_peak, float(peak_val.value))
        finally:
            _release(meter_ptr)
        return True

    _visit_process_audio_sessions(pids, _read_activity)
    if not found:
        return None
    return best_state, max_peak


def get_uxplay_audio_activity(target_pid: Optional[int] = None) -> Optional[tuple[int, float]]:
    """Returns (session_state, peak_level) for running uxplay.exe audio sessions."""
    pids = [target_pid] if target_pid else None
    return get_process_audio_activity(target_pids=pids, exe_names=("uxplay.exe",))


def set_uxplay_volume(
    level: float,
    muted: bool = False,
    target_pid: Optional[int] = None,
) -> bool:
    """Applies independent volume (0.0-1.0) and mute state to running uxplay.exe audio sessions."""
    pids = [target_pid] if target_pid else None
    return set_process_session_volume(level=level, muted=muted, target_pids=pids, exe_names=("uxplay.exe",))


def read_saved_volume_ratio(volume_file_path: Optional[str] = None, default: float = 0.70) -> float:
    """Reads saved volume ratio (0.0-1.0) from run/volume.txt."""
    path = volume_file_path or os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "run", "volume.txt")
    )
    if not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            val = float(f.read().strip())
        return max(0.0, min(1.0, val))
    except Exception:
        return default
