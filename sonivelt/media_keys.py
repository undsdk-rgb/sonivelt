"""Windows Global Media Hotkey Manager for Sonivelt.

Registers Windows global hotkeys for media controls via RegisterHotKey:
- Play / Pause (VK_MEDIA_PLAY_PAUSE = 0xB3)
- Next Track   (VK_MEDIA_NEXT_TRACK = 0xB0)
- Prev Track   (VK_MEDIA_PREV_TRACK = 0xB1)
- Stop         (VK_MEDIA_STOP = 0xB2)

Uses RegisterHotKey on a dedicated message thread, which ONLY captures these 4
media keys and NEVER touches normal typing keys or notebook volume keys.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import sys
import threading
from typing import Callable, Dict, Optional, Tuple

logger = logging.getLogger("sonivelt.media_keys")

# Win32 Constants
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
MOD_NOREPEAT = 0x4000
WH_KEYBOARD_LL = 13
HC_ACTION = 0

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]

HOTKEY_DEFINITIONS: Dict[int, Tuple[int, str]] = {
    101: (VK_MEDIA_PLAY_PAUSE, "playpause"),
    102: (VK_MEDIA_NEXT_TRACK, "nextitem"),
    103: (VK_MEDIA_PREV_TRACK, "previtem"),
    104: (VK_MEDIA_STOP, "pause"),
}

MEDIA_KEY_ACTIONS = {
    vk: action for _, (vk, action) in HOTKEY_DEFINITIONS.items()
}


class MediaKeyHook:
    """Manages Windows global hotkeys for media playback control."""

    def __init__(
        self,
        is_active_checker: Optional[Callable[[], bool]] = None,
        on_media_key_callback: Optional[Callable[[str], None]] = None,
    ):
        """Initializes the media key listener.

        Args:
            is_active_checker: Optional callable returning True if AirPlay session is active.
            on_media_key_callback: Optional callback receiving the action name when a key is pressed.
        """
        self._is_active_checker = is_active_checker
        self._on_media_key_callback = on_media_key_callback
        self._action_resolver: Optional[Callable[[str], str]] = None
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._stop_event = threading.Event()
        self._is_running = False
        self._registered_ids = []
        self._lock = threading.Lock()

    def set_active_checker(self, checker: Callable[[], bool]) -> None:
        """Sets the active session checker callback."""
        with self._lock:
            self._is_active_checker = checker

    def set_media_key_callback(self, callback: Callable[[str], None]) -> None:
        """Sets the media key notification callback."""
        with self._lock:
            self._on_media_key_callback = callback

    def set_action_resolver(self, resolver: Optional[Callable[[str], str]]) -> None:
        """Sets an optional resolver converting generic actions (e.g. 'playpause') into explicit ones."""
        with self._lock:
            self._action_resolver = resolver

    def is_running(self) -> bool:
        """Returns True if the hotkey thread is alive and listening."""
        with self._lock:
            return self._is_running

    def start(self) -> bool:
        """Starts the global hotkey listener on a dedicated daemon thread."""
        if sys.platform != "win32":
            logger.info("MediaKeyHook is only supported on Windows.")
            return False

        with self._lock:
            if self._is_running:
                return True

            self._stop_event.clear()
            ready_event = threading.Event()

            self._thread = threading.Thread(
                target=self._hotkey_thread_main,
                args=(ready_event,),
                name="MediaHotKey-Thread",
                daemon=True,
            )
            self._thread.start()

        # Wait briefly for thread to register hotkeys
        ready_event.wait(timeout=2.0)
        return self._is_running

    def stop(self) -> None:
        """Unregisters hotkeys and terminates the message pump thread."""
        with self._lock:
            if not self._is_running:
                return

            self._is_running = False
            self._stop_event.set()

            if self._thread_id and sys.platform == "win32":
                try:
                    user32 = ctypes.windll.user32
                    user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
                except Exception as e:
                    logger.debug("Failed to post WM_QUIT to hotkey thread: %s", e)

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = None

    def _is_session_active(self) -> bool:
        """Checks whether an AirPlay session is currently active."""
        with self._lock:
            checker = self._is_active_checker
        if not checker:
            return True
        try:
            return bool(checker())
        except Exception:
            return True

    def _hotkey_thread_main(self, ready_event: threading.Event) -> None:
        """Thread body registering hotkeys (with WH_KEYBOARD_LL fallback) and running message loop."""
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        self._thread_id = kernel32.GetCurrentThreadId()

        # Register only the media keys
        registered = []
        fallback_vks: Dict[int, str] = {}
        for hk_id, (vk, action) in HOTKEY_DEFINITIONS.items():
            kernel32.SetLastError(0)
            res = user32.RegisterHotKey(None, hk_id, MOD_NOREPEAT, vk)
            if res:
                registered.append(hk_id)
            else:
                err = kernel32.GetLastError()
                logger.warning("Could not register hotkey 0x%02X (id %d, winerr=%d); enabling LL fallback", vk, hk_id, err)
                fallback_vks[vk] = action

        self._registered_ids = registered

        # Install WH_KEYBOARD_LL strictly for any media VKs that failed RegisterHotKey (e.g. error 1409)
        ll_hook = None
        ll_proc_ref = None
        if fallback_vks:
            try:
                LRESULT = ctypes.c_ssize_t
                HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
                user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
                user32.SetWindowsHookExW.restype = wintypes.HHOOK
                user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
                user32.CallNextHookEx.restype = LRESULT
                user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
                user32.UnhookWindowsHookEx.restype = wintypes.BOOL

                def _ll_keyboard_proc(n_code: int, w_param: int, l_param: int) -> int:
                    if n_code == HC_ACTION and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN) and l_param:
                        kb = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                        action = fallback_vks.get(int(kb.vkCode))
                        if action is not None and self._is_session_active():
                            logger.info("Media LL-hook 0x%02X triggered -> %s", kb.vkCode, action)
                            self._dispatch_action(action)
                            return 1
                    return user32.CallNextHookEx(ll_hook, n_code, w_param, l_param)

                ll_proc_ref = HOOKPROC(_ll_keyboard_proc)
                ll_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, ll_proc_ref, 0, 0)
                if not ll_hook:
                    logger.warning("Failed to install WH_KEYBOARD_LL fallback (winerr=%d)", kernel32.GetLastError())
            except Exception as e:
                logger.warning("WH_KEYBOARD_LL fallback setup failed: %s", e)
                ll_hook = None

        with self._lock:
            self._is_running = (len(registered) > 0) or bool(ll_hook)

        ready_event.set()
        logger.info("Media keys ready (hotkeys=%d, ll_fallback=%s).", len(registered), bool(ll_hook))

        try:
            msg = wintypes.MSG()
            while not self._stop_event.is_set():
                res = user32.GetMessageW(ctypes.byref(msg), 0, 0, 0)
                if res <= 0:
                    break

                if msg.message == WM_HOTKEY:
                    hk_id = msg.wParam
                    if hk_id in HOTKEY_DEFINITIONS:
                        _, action = HOTKEY_DEFINITIONS[hk_id]
                        if self._is_session_active():
                            logger.info("Media hotkey %d triggered -> %s", hk_id, action)
                            self._dispatch_action(action)

                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if ll_hook:
                try:
                    user32.UnhookWindowsHookEx(ll_hook)
                except Exception:
                    pass
                ll_proc_ref = None
            for hk_id in self._registered_ids:
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
            self._registered_ids = []
            with self._lock:
                self._is_running = False
            logger.info("Media hotkeys unregistered.")

    def _dispatch_action(self, action: str) -> None:
        """Resolves and dispatches media action asynchronously."""
        effective_action = action
        with self._lock:
            resolver = self._action_resolver
            callback = self._on_media_key_callback
        if resolver:
            try:
                effective_action = resolver(action) or action
            except Exception as e:
                logger.debug("Media key action resolver failed: %s", e)

        def _worker():
            try:
                from sonivelt.dacp import dispatch_remote_action
                success = dispatch_remote_action(effective_action)
                logger.debug("Dispatched %s: success=%s", effective_action, success)
            except Exception as e:
                logger.error("Failed to dispatch media key action %s: %s", effective_action, e)

            if callback:
                try:
                    callback(effective_action)
                except Exception as e:
                    logger.debug("Media key notification callback failed: %s", e)

        threading.Thread(target=_worker, daemon=True, name=f"MediaKeyDispatcher-{effective_action}").start()


# Global default hook instance
_default_hook: Optional[MediaKeyHook] = None
_default_hook_lock = threading.Lock()


def get_media_key_hook() -> MediaKeyHook:
    """Returns or creates the singleton MediaKeyHook instance."""
    global _default_hook
    with _default_hook_lock:
        if _default_hook is None:
            _default_hook = MediaKeyHook()
        return _default_hook
