"""Windows Registry HKCU Autostart Manager for Sonivelt Receiver.

Manages automatic startup on user logon via:
HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run
Does not require administrator privileges.
"""

from __future__ import annotations

import os
import sys
from typing import Optional

try:
    import winreg
except ImportError:
    winreg = None

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
DEFAULT_ENTRY_NAME = "Sonivelt"


def get_default_autostart_command() -> str:
    """Builds the recommended execution command for background system startup."""
    from sonivelt.paths import is_frozen

    if is_frozen():
        return f'"{os.path.abspath(sys.executable)}"'

    python_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(python_dir, "pythonw.exe")
    exec_bin = pythonw if os.path.isfile(pythonw) else sys.executable

    # Target main application entry point
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    main_script = os.path.join(project_root, "sonivelt", "main.py")

    return f'"{exec_bin}" "{main_script}"'


def get_registry_autostart_value(entry_name: str = DEFAULT_ENTRY_NAME) -> str:
    """Queries an entry in HKCU Run key; returns empty string if not found or winreg unavailable."""
    if winreg is None:
        return ""
    if not entry_name or not str(entry_name).strip() or "\x00" in entry_name:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, entry_name)
            return str(val)
    except (FileNotFoundError, OSError, ValueError):
        return ""


def set_registry_autostart(entry_name: str, command: str, enable: bool) -> None:
    """Enables or disables autostart in HKCU Run key idempotently."""
    if winreg is None:
        return
    if not entry_name or not str(entry_name).strip() or "\x00" in entry_name:
        raise ValueError("Invalid registry entry name")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
        if enable:
            winreg.SetValueEx(key, entry_name, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, entry_name)
            except (FileNotFoundError, OSError, ValueError):
                pass


def is_autostart_enabled(entry_name: str = DEFAULT_ENTRY_NAME) -> bool:
    """Checks whether the autostart entry is currently registered."""
    return bool(get_registry_autostart_value(entry_name))


def enable_autostart(entry_name: str = DEFAULT_ENTRY_NAME, command: Optional[str] = None) -> bool:
    """Enables autostart with the specified command or default command."""
    if not entry_name or not str(entry_name).strip() or "\x00" in entry_name:
        return False
    cmd = command or get_default_autostart_command()
    try:
        set_registry_autostart(entry_name, cmd, enable=True)
        return is_autostart_enabled(entry_name)
    except (OSError, ValueError):
        return False


def disable_autostart(entry_name: str = DEFAULT_ENTRY_NAME) -> bool:
    """Disables autostart by removing the registry value."""
    if not entry_name or not str(entry_name).strip() or "\x00" in entry_name:
        return False
    try:
        set_registry_autostart(entry_name, "", enable=False)
        return not is_autostart_enabled(entry_name)
    except (OSError, ValueError):
        return False


def toggle_autostart(enable: bool, entry_name: str = DEFAULT_ENTRY_NAME, command: Optional[str] = None) -> bool:
    """Toggles autostart on or off according to the boolean parameter."""
    if enable:
        return enable_autostart(entry_name, command)
    else:
        return disable_autostart(entry_name)
