"""Path resolution helpers for both source and frozen (PyInstaller) runs."""

from __future__ import annotations

import os
import sys


def is_frozen() -> bool:
    """Returns True when running from a PyInstaller-packaged executable."""
    return bool(getattr(sys, "frozen", False))


def get_base_dir() -> str:
    """Returns the writable application root directory.

    When frozen, this is the directory containing the executable (so config.json
    and run/ live next to Sonivelt.exe). When running from source, this is the
    repository root.
    """
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def get_bundle_dir() -> str:
    """Returns the directory containing bundled read-only resources."""
    if is_frozen():
        return os.path.abspath(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def get_run_dir() -> str:
    """Returns the writable runtime directory (run/)."""
    return os.path.join(get_base_dir(), "run")


def get_bin_dir() -> str:
    """Returns the bin/ directory, preferring an external bin/ next to the exe."""
    external_bin = os.path.join(get_base_dir(), "bin")
    if os.path.isdir(external_bin):
        return external_bin
    return os.path.join(get_bundle_dir(), "bin")
