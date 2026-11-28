"""Thread-safe and process-safe shared playback state store for Sonivelt.

Persists active connection, pause state, real track progress, and media-key
action sequence atomically to ``run/playback_state.json`` so the Tray App,
UxPlay engine, and Mini Player subprocess stay synchronized.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, Optional

DEFAULT_PLAYBACK_STATE_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "run", "playback_state.json")
)

_STATE_LOCK = threading.Lock()


def _default_state() -> Dict[str, Any]:
    return {
        "connected": False,
        "is_paused": False,
        "elapsed_sec": None,
        "duration_sec": None,
        "progress_updated_at": 0.0,
        "last_action": "",
        "action_seq": 0,
        "source": "",
        "updated_at": 0.0,
    }


def _read_unlocked(target_path: str) -> Dict[str, Any]:
    state = _default_state()
    if not os.path.isfile(target_path):
        return state
    for _ in range(3):
        try:
            with open(target_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                state.update(loaded)
            return state
        except (OSError, json.JSONDecodeError):
            time.sleep(0.01)
    return state


def _write_unlocked(state: Dict[str, Any], target_path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
    tmp_path = f"{target_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        for attempt in range(4):
            try:
                os.replace(tmp_path, target_path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.015)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def read_playback_state(path: Optional[str] = None) -> Dict[str, Any]:
    """Reads the current shared playback state dictionary."""
    target = path or DEFAULT_PLAYBACK_STATE_PATH
    with _STATE_LOCK:
        return _read_unlocked(target)


def update_playback_state(
    path: Optional[str] = None,
    *,
    toggle_pause: bool = False,
    increment_seq: bool = False,
    **fields: Any,
) -> Dict[str, Any]:
    """Atomically updates fields in the shared playback state file."""
    target = path or DEFAULT_PLAYBACK_STATE_PATH
    with _STATE_LOCK:
        state = _read_unlocked(target)
        if toggle_pause:
            state["is_paused"] = not bool(state.get("is_paused", False))
        for key, value in fields.items():
            state[key] = value
        if increment_seq:
            state["action_seq"] = int(state.get("action_seq", 0) or 0) + 1
        state["updated_at"] = time.time()
        _write_unlocked(state, target)
        return dict(state)


def reset_playback_state(
    path: Optional[str] = None,
    *,
    preserve_seq: bool = True,
) -> Dict[str, Any]:
    """Resets connection/playback fields while optionally preserving action_seq."""
    target = path or DEFAULT_PLAYBACK_STATE_PATH
    with _STATE_LOCK:
        prev = _read_unlocked(target) if preserve_seq else _default_state()
        state = _default_state()
        if preserve_seq:
            state["action_seq"] = int(prev.get("action_seq", 0) or 0)
        state["updated_at"] = time.time()
        _write_unlocked(state, target)
        return dict(state)
