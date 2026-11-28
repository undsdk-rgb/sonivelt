"""
tests/test_config_registry.py
=============================
Opaque-Box Tests for Configuration Persistence and Windows Registry Autostart.

Covers:
- Tier 1: Feature Coverage (load defaults, save/reload config, schema keys, HKCU Run key access, set autostart)
- Tier 2: Boundary & Corner Cases (corrupted JSON recovery, whitespace/empty name fallback, invalid port clamping, delete non-existent key)
- Tier 3: Cross-Feature Combinations & Concurrency (rapid toggle cycles on/off/on/off, atomic write pattern)
- Tier 4: Real-World Workloads (complete user rename and autostart workflow with verification)
"""

import os
import json
import winreg
import uuid
import tempfile
from typing import Dict, Any
import pytest


from sonivelt.config import (
    DEFAULT_CONFIG,
    load_config_file,
    save_config_file,
    ConfigManager,
)
from sonivelt.autostart import (
    RUN_KEY_PATH,
    DEFAULT_ENTRY_NAME,
    get_registry_autostart_value,
    set_registry_autostart,
    is_autostart_enabled,
    enable_autostart,
    disable_autostart,
    toggle_autostart,
)


# ==============================================================================
# Tier 1: Feature Coverage (Happy-path tests)
# ==============================================================================

def test_tier1_config_load_defaults(tmp_path):
    """Tier 1: Loading from a non-existent file returns default configuration."""
    cfg_file = str(tmp_path / "non_existent_config.json")
    cfg = load_config_file(cfg_file)
    assert cfg["device_name"] == "Sonivelt"
    assert cfg["port"] == 5000
    assert cfg["engine"] == "auto"
    assert cfg["autostart"] is False
    assert cfg["audio_sink"] == "wasapisink"
    assert cfg["low_latency"] is True


def test_tier1_config_save_and_reload(tmp_path):
    """Tier 1: Saves custom configuration and reloads without loss of data."""
    cfg_file = str(tmp_path / "custom_config.json")
    custom = {
        "device_name": "Quarto Principal",
        "port": 7000,
        "engine": "python",
        "autostart": True,
        "audio_sink": "wasapisink",
        "low_latency": False,
    }
    save_config_file(cfg_file, custom)
    reloaded = load_config_file(cfg_file)
    assert reloaded == custom


def test_tier1_config_schema_validation(tmp_path):
    """Tier 1: Schema enforces correct types for all fields."""
    cfg_file = str(tmp_path / "schema_check.json")
    save_config_file(cfg_file, DEFAULT_CONFIG)
    loaded = load_config_file(cfg_file)

    assert isinstance(loaded["device_name"], str)
    assert isinstance(loaded["port"], int)
    assert isinstance(loaded["engine"], str)
    assert isinstance(loaded["autostart"], bool)
    assert isinstance(loaded["audio_sink"], str)
    assert isinstance(loaded["low_latency"], bool)


def test_tier1_registry_read_run_key():
    """Tier 1: Opens HKCU Run key with read permissions without requiring admin elevation."""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
        num_subkeys, num_values, _ = winreg.QueryInfoKey(key)
        assert num_values >= 0


def test_tier1_registry_write_and_verify_autostart():
    """Tier 1: Writes a test autostart entry, reads it back, and deletes it."""
    test_entry = f"AirPlayTest_{uuid.uuid4().hex[:8]}"
    test_cmd = r'"C:\Python314\pythonw.exe" "C:\Airplay-local\sonivelt\main.py"'

    try:
        set_registry_autostart(test_entry, test_cmd, enable=True)
        read_val = get_registry_autostart_value(test_entry)
        assert read_val == test_cmd
    finally:
        set_registry_autostart(test_entry, "", enable=False)
        assert get_registry_autostart_value(test_entry) == ""


# ==============================================================================
# Tier 2: Boundary & Corner Cases
# ==============================================================================

def test_tier2_config_corrupted_json_recovery(tmp_path):
    """Tier 2: Corrupted or truncated JSON file safely falls back to defaults without crashing."""
    cfg_file = str(tmp_path / "corrupt_config.json")
    with open(cfg_file, "w", encoding="utf-8") as f:
        f.write('{"device_name": "Broken", "port": 5000, --TRUNCATED--')

    loaded = load_config_file(cfg_file)
    assert loaded == DEFAULT_CONFIG


def test_tier2_config_device_name_empty_or_whitespace(tmp_path):
    """Tier 2: Empty or whitespace-only device name falls back to 'Sonivelt'."""
    cfg_file = str(tmp_path / "empty_name_config.json")
    with open(cfg_file, "w", encoding="utf-8") as f:
        json.dump({"device_name": "   \t\n  "}, f)

    loaded = load_config_file(cfg_file)
    assert loaded["device_name"] == "Sonivelt"


def test_tier2_config_invalid_port_range(tmp_path):
    """Tier 2: Out of range ports (e.g. 80, 70000, -1) fall back to default port 5000."""
    invalid_ports = [0, 80, 65536, -500, "not_a_port"]
    for bad_port in invalid_ports:
        cfg_file = str(tmp_path / f"bad_port_{uuid.uuid4().hex[:4]}.json")
        with open(cfg_file, "w", encoding="utf-8") as f:
            json.dump({"port": bad_port}, f)
        loaded = load_config_file(cfg_file)
        assert loaded["port"] == 5000, f"Failed for bad port {bad_port}"


def test_tier2_registry_delete_nonexistent_key():
    """Tier 2: Deleting a non-existent autostart entry does not raise FileNotFoundError."""
    non_existent = f"NonExistent_{uuid.uuid4().hex}"
    # Should not raise exception
    set_registry_autostart(non_existent, "", enable=False)
    assert get_registry_autostart_value(non_existent) == ""


# ==============================================================================
# Tier 3: Cross-Feature Combinations & Concurrency
# ==============================================================================

def test_tier3_registry_toggle_cycles():
    """Tier 3: Rapidly toggles autostart (on -> off -> on -> off) with state verification."""
    test_entry = f"AirPlayToggleTest_{uuid.uuid4().hex[:8]}"
    test_cmd = r'"C:\Python314\pythonw.exe" "C:\Airplay-local\sonivelt\main.py"'

    try:
        # 1. Enable
        set_registry_autostart(test_entry, test_cmd, enable=True)
        assert get_registry_autostart_value(test_entry) == test_cmd

        # 2. Disable
        set_registry_autostart(test_entry, "", enable=False)
        assert get_registry_autostart_value(test_entry) == ""

        # 3. Enable again
        set_registry_autostart(test_entry, test_cmd, enable=True)
        assert get_registry_autostart_value(test_entry) == test_cmd

        # 4. Disable again
        set_registry_autostart(test_entry, "", enable=False)
        assert get_registry_autostart_value(test_entry) == ""
    finally:
        set_registry_autostart(test_entry, "", enable=False)


def test_tier3_config_atomic_file_write(tmp_path):
    """Tier 3: Atomic write replaces target file atomically without leaving temporary artifacts."""
    cfg_file = str(tmp_path / "atomic_config.json")
    initial_cfg = dict(DEFAULT_CONFIG)
    save_config_file(cfg_file, initial_cfg, atomic=True)

    # Update 10 times in rapid succession
    for i in range(10):
        updated_cfg = dict(DEFAULT_CONFIG)
        updated_cfg["device_name"] = f"PC Device #{i}"
        save_config_file(cfg_file, updated_cfg, atomic=True)
        reloaded = load_config_file(cfg_file)
        assert reloaded["device_name"] == f"PC Device #{i}"

    # Verify no orphan .tmp files in folder
    tmp_files = [f for f in os.listdir(str(tmp_path)) if f.endswith(".tmp")]
    assert len(tmp_files) == 0, f"Orphan temporary files found: {tmp_files}"


# ==============================================================================
# Tier 4: Real-World Workload Scenarios
# ==============================================================================

def test_tier4_config_user_rename_and_autostart_workflow(tmp_path):
    """Tier 4: Realistic user flow updating device name, port, and autostart registration."""
    cfg_file = str(tmp_path / "config.json")
    test_entry = f"AirPlayWorkflow_{uuid.uuid4().hex[:8]}"
    app_cmd = r'"C:\Python314\pythonw.exe" "C:\Airplay-local\sonivelt\main.py"'

    try:
        # Step 1: User launches app for first time (defaults generated)
        cfg = load_config_file(cfg_file)
        assert cfg["device_name"] == "Sonivelt"
        assert cfg["autostart"] is False

        # Step 2: User changes name via Tray UI to "Home Studio"
        cfg["device_name"] = "Home Studio"
        cfg["port"] = 5002
        save_config_file(cfg_file, cfg)

        # Step 3: User marks "Iniciar com o Windows"
        cfg["autostart"] = True
        save_config_file(cfg_file, cfg)
        set_registry_autostart(test_entry, app_cmd, enable=True)

        # Step 4: Verification after simulated app restart
        reloaded_cfg = load_config_file(cfg_file)
        assert reloaded_cfg["device_name"] == "Home Studio"
        assert reloaded_cfg["port"] == 5002
        assert reloaded_cfg["autostart"] is True
        assert get_registry_autostart_value(test_entry) == app_cmd

        # Step 5: User unchecks "Iniciar com o Windows"
        reloaded_cfg["autostart"] = False
        save_config_file(cfg_file, reloaded_cfg)
        set_registry_autostart(test_entry, "", enable=False)

        final_cfg = load_config_file(cfg_file)
        assert final_cfg["autostart"] is False
        assert get_registry_autostart_value(test_entry) == ""
    finally:
        set_registry_autostart(test_entry, "", enable=False)


def test_tier4_config_manager_observer_and_helpers(tmp_path):
    """Tier 4: Verify ConfigManager thread-safety, properties, and observer callbacks."""
    cfg_file = str(tmp_path / "mgr_config.json")
    mgr = ConfigManager(cfg_file)

    assert mgr.device_name == "Sonivelt"
    assert mgr.port == 5000
    assert mgr.autostart is False

    events = []

    def on_change(cfg):
        events.append(dict(cfg))

    mgr.add_listener(on_change)

    # 1. Update device name
    mgr.set_device_name("Living Room")
    assert mgr.device_name == "Living Room"
    assert len(events) == 1
    assert events[-1]["device_name"] == "Living Room"

    # 2. Update port
    mgr.set_port(7000)
    assert mgr.port == 7000
    assert len(events) == 2
    assert events[-1]["port"] == 7000

    # 3. Update autostart
    mgr.set_autostart(True)
    assert mgr.autostart is True
    assert len(events) == 3
    assert events[-1]["autostart"] is True

    # 4. Remove listener
    mgr.remove_listener(on_change)
    mgr.set_device_name("Bed Room")
    assert len(events) == 3  # No new event after removal

    # 5. Reload from file
    reloaded = mgr.reload()
    assert reloaded["device_name"] == "Bed Room"


def test_tier4_autostart_helper_functions():
    """Tier 4: Verify high-level autostart convenience functions."""
    test_entry = f"AirPlayHelperTest_{uuid.uuid4().hex[:8]}"
    test_cmd = r'"C:\Python314\pythonw.exe" "C:\Airplay-local\sonivelt\main.py"'

    try:
        assert is_autostart_enabled(test_entry) is False

        # Enable via helper
        res = enable_autostart(test_entry, test_cmd)
        assert res is True
        assert is_autostart_enabled(test_entry) is True
        assert get_registry_autostart_value(test_entry) == test_cmd

        # Toggle off
        res_off = toggle_autostart(False, test_entry)
        assert res_off is True
        assert is_autostart_enabled(test_entry) is False

        # Toggle on
        res_on = toggle_autostart(True, test_entry, test_cmd)
        assert res_on is True
        assert is_autostart_enabled(test_entry) is True

        # Disable
        res_dis = disable_autostart(test_entry)
        assert res_dis is True
        assert is_autostart_enabled(test_entry) is False
    finally:
        disable_autostart(test_entry)

