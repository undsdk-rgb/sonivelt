"""Configuration Manager for Sonivelt Windows Audio Receiver.

Handles JSON persistence, default fallback, atomic file writes, schema
validation, and observer notification for runtime setting updates.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from typing import Any, Callable, Dict, List, Optional

from sonivelt.paths import get_base_dir

DEFAULT_CONFIG: Dict[str, Any] = {
    "device_name": "Sonivelt",
    "port": 5000,
    "engine": "auto",
    "autostart": False,
    "audio_sink": "wasapisink",
    "low_latency": True,
}

DEFAULT_CONFIG_PATH = os.path.join(get_base_dir(), "config.json")


def load_config_file(path: str) -> Dict[str, Any]:
    """Loads configuration with safe defaults on missing, empty, or corrupted file."""
    if not os.path.exists(path):
        return dict(DEFAULT_CONFIG)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict):
                return dict(DEFAULT_CONFIG)
            cfg = dict(DEFAULT_CONFIG)
            cfg.update(data)

            # Normalize device_name
            dev_name = cfg.get("device_name")
            if not dev_name or not str(dev_name).strip():
                cfg["device_name"] = DEFAULT_CONFIG["device_name"]
            else:
                cfg["device_name"] = str(dev_name).strip()

            # Normalize port (1024 - 65535)
            try:
                p = int(cfg.get("port", 5000))
                cfg["port"] = p if 1024 <= p <= 65535 else 5000
            except (ValueError, TypeError):
                cfg["port"] = 5000

            # Normalize booleans
            cfg["autostart"] = bool(cfg.get("autostart", False))
            cfg["low_latency"] = bool(cfg.get("low_latency", True))
            return cfg
    except (json.JSONDecodeError, OSError, ValueError, TypeError):
        return dict(DEFAULT_CONFIG)


def save_config_file(path: str, cfg: Dict[str, Any], atomic: bool = True) -> None:
    """Saves configuration atomically (via temporary replacement) or directly."""
    dir_name = os.path.dirname(os.path.abspath(path))
    if dir_name:
        os.makedirs(dir_name, exist_ok=True)
    if atomic:
        fd, tmp_path = tempfile.mkstemp(dir=dir_name or None, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
    else:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)


class ConfigManager:
    """Thread-safe configuration manager with observer change notification."""

    def __init__(self, config_path: Optional[str] = None):
        self._path = os.path.abspath(config_path or DEFAULT_CONFIG_PATH)
        self._lock = threading.RLock()
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._data: Dict[str, Any] = load_config_file(self._path)

    @property
    def config_path(self) -> str:
        return self._path

    @property
    def device_name(self) -> str:
        with self._lock:
            return self._data.get("device_name", DEFAULT_CONFIG["device_name"])

    @property
    def port(self) -> int:
        with self._lock:
            return self._data.get("port", DEFAULT_CONFIG["port"])

    @property
    def engine(self) -> str:
        with self._lock:
            return self._data.get("engine", DEFAULT_CONFIG["engine"])

    @property
    def autostart(self) -> bool:
        with self._lock:
            return self._data.get("autostart", DEFAULT_CONFIG["autostart"])

    @property
    def audio_sink(self) -> str:
        with self._lock:
            return self._data.get("audio_sink", DEFAULT_CONFIG["audio_sink"])

    @property
    def low_latency(self) -> bool:
        with self._lock:
            return self._data.get("low_latency", DEFAULT_CONFIG["low_latency"])

    @property
    def all_settings(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value: Any, save: bool = True) -> None:
        self.update({key: value}, save=save)

    def update(self, updates: Dict[str, Any], save: bool = True) -> None:
        with self._lock:
            new_data = dict(self._data)
            new_data.update(updates)
            # Normalize
            if "device_name" in updates:
                name = str(new_data.get("device_name", "")).strip()
                new_data["device_name"] = name if name else DEFAULT_CONFIG["device_name"]
            if "port" in updates:
                try:
                    p = int(new_data.get("port", 5000))
                    new_data["port"] = p if 1024 <= p <= 65535 else 5000
                except (ValueError, TypeError):
                    new_data["port"] = 5000
            if "autostart" in updates:
                new_data["autostart"] = bool(new_data.get("autostart", False))
            if "low_latency" in updates:
                new_data["low_latency"] = bool(new_data.get("low_latency", True))

            if save:
                save_config_file(self._path, new_data, atomic=True)
            self._data = new_data
            snapshot = dict(self._data)
            listeners_copy = list(self._listeners)

        # Notify observers outside lock with exception isolation
        for listener in listeners_copy:
            try:
                listener(snapshot)
            except Exception:
                pass

    def set_device_name(self, name: str) -> None:
        self.update({"device_name": name})

    def set_port(self, port: int) -> None:
        self.update({"port": port})

    def set_autostart(self, enabled: bool) -> None:
        self.update({"autostart": enabled})

    def reload(self) -> Dict[str, Any]:
        with self._lock:
            self._data = load_config_file(self._path)
            return dict(self._data)

    def add_listener(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)
