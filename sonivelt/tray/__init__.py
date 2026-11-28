"""Windows System Tray UI and Process Supervision for Sonivelt.

Provides tray icon management, dynamic status indicators, renaming modal dialog,
and process supervision for background audio receiver execution.
"""

from __future__ import annotations

from sonivelt.tray.app import AirPlayTrayApp
from sonivelt.tray.dialogs import prompt_device_name, validate_device_name
from sonivelt.tray.icons import get_status_icon

__all__ = [
    "AirPlayTrayApp",
    "get_status_icon",
    "prompt_device_name",
    "validate_device_name",
]
