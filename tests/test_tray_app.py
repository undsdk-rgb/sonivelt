"""Automated Headless Test Suite for Milestone 3 (System Tray UI & Process Supervision).

Covers:
- Dynamic status icon generation via Pillow (antialiasing, colors, multi-res, caching)
- Device name validation and modal rename dialog (RFC 1035 §2.3.1 UTF-8 byte boundary)
- AirPlayTrayApp supervision, dynamic 7-item menu, state propagation, and lifecycle
- CLI argument parsing for sonivelt.main entry point
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
from typing import List, Optional

import pytest
from PIL import Image

from sonivelt.config import ConfigManager
from sonivelt.engine.base import BaseReceiverEngine
from sonivelt.engine.log_parser import ReceiverState
from sonivelt.main import parse_args
from sonivelt.tray.app import AirPlayTrayApp
from sonivelt.tray.dialogs import (
    is_headless,
    prompt_device_name,
    set_dialog_hook,
    validate_device_name,
)
from sonivelt.tray.icons import get_status_icon, normalize_state


# ============================================================================
# Test Harness & Mocks
# ============================================================================

class MockReceiverEngine(BaseReceiverEngine):
    """In-memory mock receiver engine for non-blocking supervision testing."""

    def __init__(self, name: str = "Sonivelt", port: int = 5000):
        super().__init__(name=name, port=port)
        self.start_called: int = 0
        self.stop_called: int = 0
        self.restart_called: int = 0
        self.renamed_to: Optional[str] = None
        self._is_running: bool = False

    def start(self) -> bool:
        self.start_called += 1
        self._is_running = True
        self._notify_status("WAITING", "Mock engine started")
        return True

    def stop(self) -> bool:
        self.stop_called += 1
        self._is_running = False
        self._notify_status("STOPPED", "Mock engine stopped")
        return True

    def restart(self, name: Optional[str] = None, port: Optional[int] = None) -> bool:
        self.restart_called += 1
        self.stop()
        if name is not None:
            self.name = name
        if port is not None:
            self.port = port
        return self.start()

    def update_device_name(self, new_name: str) -> None:
        super().update_device_name(new_name)
        self.renamed_to = new_name

    def is_running(self) -> bool:
        return self._is_running

    def emit_state(self, state: ReceiverState) -> None:
        """Simulates an engine state transition."""
        self._notify_status(state.name)


@pytest.fixture
def temp_config(tmp_path) -> ConfigManager:
    """Fixture providing an isolated ConfigManager with a temporary file."""
    cfg_file = tmp_path / "test_config.json"
    return ConfigManager(str(cfg_file))


@pytest.fixture
def mock_engine() -> MockReceiverEngine:
    """Fixture providing an isolated MockReceiverEngine."""
    return MockReceiverEngine(name="Sonivelt", port=5000)


@pytest.fixture(autouse=True)
def cleanup_dialog_hook():
    """Ensures test dialog hook is reset after each test."""
    yield
    set_dialog_hook(None)


# ============================================================================
# Tier 1: Feature Coverage (Isolated Happy-Path)
# ============================================================================

def test_tier1_icons_return_valid_pil_image():
    """Verifies that all 4 receiver states return a valid RGBA PIL image."""
    for state in ReceiverState:
        img = get_status_icon(state)
        assert isinstance(img, Image.Image), f"Expected PIL Image for {state}"
        assert img.mode == "RGBA", f"Expected RGBA mode for {state}, got {img.mode}"
        assert img.size == (64, 64), f"Default dimensions should be (64, 64), got {img.size}"


def test_tier1_icons_default_and_custom_dimensions():
    """Verifies icon generation across standard Windows tray DPI dimensions."""
    dimensions = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)]
    for size in dimensions:
        img = get_status_icon(ReceiverState.WAITING, size=size)
        assert img.size == size, f"Expected size {size}, got {img.size}"
        assert img.mode == "RGBA"


def test_tier1_icons_color_distinctiveness():
    """Verifies that each status icon renders distinct colors and non-blank content."""
    for state in ReceiverState:
        img = get_status_icon(state, (64, 64))
        bbox = img.getbbox()
        assert bbox is not None, f"Icon for {state} should not be empty/transparent"

        # Sample the center/dominant pixels
        cx, cy = 32, 32
        pixel = img.getpixel((cx, cy))
        assert len(pixel) == 4, "Pixel should be RGBA"

    # Specific color palette dominance checks
    # STOPPED: Slate gray (balanced R, G, B)
    stopped_img = get_status_icon(ReceiverState.STOPPED, (64, 64))
    p_stopped = stopped_img.getpixel((16, 32))  # Inner circle region
    assert abs(p_stopped[0] - p_stopped[1]) < 30 and abs(p_stopped[1] - p_stopped[2]) < 30

    # WAITING: Apple Blue (Blue dominant)
    waiting_img = get_status_icon(ReceiverState.WAITING, (64, 64))
    p_waiting = waiting_img.getpixel((16, 32))
    assert p_waiting[2] > p_waiting[0] + 30, "Blue channel should be dominant in WAITING"

    # CONNECTED: Amber (Red and Green dominant over Blue)
    connected_img = get_status_icon(ReceiverState.CONNECTED, (64, 64))
    p_connected = connected_img.getpixel((16, 32))
    assert p_connected[0] > 150 and p_connected[1] > 100 and p_connected[2] < 100

    # PLAYING: Emerald Green (Green dominant)
    playing_img = get_status_icon(ReceiverState.PLAYING, (64, 64))
    p_playing = playing_img.getpixel((16, 32))
    assert p_playing[1] > p_playing[0] + 20 and p_playing[1] > p_playing[2] + 20


def test_tier1_dialog_validation_valid_names():
    """Verifies validate_device_name accepts valid names and trims whitespace."""
    valid, name, err = validate_device_name("Sonivelt")
    assert valid is True
    assert name == "Sonivelt"
    assert err == ""

    valid, name, err = validate_device_name("  Sala de Estar  ")
    assert valid is True
    assert name == "Sala de Estar"
    assert err == ""

    valid, name, err = validate_device_name("Quarto 1")
    assert valid is True
    assert name == "Quarto 1"


def test_tier1_dialog_prompt_confirmed():
    """Verifies prompt_device_name returns the new name when confirmed via hook."""
    set_dialog_hook(lambda current: "Novo Dispositivo")
    result = prompt_device_name(current_name="Sonivelt")
    assert result == "Novo Dispositivo"


def test_tier1_dialog_prompt_cancelled():
    """Verifies prompt_device_name returns None when cancelled via hook."""
    set_dialog_hook(lambda current: None)
    result = prompt_device_name(current_name="Sonivelt")
    assert result is None


def test_tier1_tray_app_initialization(temp_config, mock_engine):
    """Verifies AirPlayTrayApp initialization, defaults, and property exposure."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    assert app.current_state == ReceiverState.STOPPED
    assert app.is_running is False
    assert app.is_engine_running() is False
    assert app.config is temp_config
    assert app.engine is mock_engine
    assert app.icon is not None
    assert "Parado" in app.icon.title
    assert temp_config.device_name in app.icon.title


def test_tier1_tray_app_menu_structure(temp_config, mock_engine):
    """Verifies the dynamic 8-element pystray menu structure and properties."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    assert app.menu is not None
    items = list(app.menu.items)
    assert len(items) == 8, f"Expected 8 menu items, got {len(items)}"

    # Item 0: Status header (disabled)
    assert "Status: Parado" in items[0].text
    assert items[0].enabled is False

    # Item 1: Start/Stop toggle (enabled, shows Iniciar when stopped)
    assert items[1].text == "Iniciar Receptor"
    assert items[1].enabled is True

    # Item 2: Restart
    assert items[2].text == "Reiniciar Receptor"
    assert items[2].enabled is True

    # Item 3: Rename
    assert items[3].text == "Alterar Nome do Dispositivo..."
    assert items[3].enabled is True

    # Item 4: Autostart (checked boolean property)
    assert items[4].text == "Iniciar com o Windows"
    assert isinstance(items[4].checked, bool)

    # Item 5: Open Mini Player
    assert items[5].text == "Abrir Mini Player"
    assert items[5].enabled is True

    # Item 6: Separator
    assert getattr(items[6], "text", None) in [None, "- - - -"]

    # Item 7: Exit
    assert items[7].text == "Sair"
    assert items[7].enabled is True


# ============================================================================
# Tier 2: Boundary & Corner Cases (Error Handling)
# ============================================================================

def test_tier2_icons_invalid_state_fallback():
    """Verifies resilient fallback to STOPPED for unknown or None states."""
    for invalid in [None, "", "UNKNOWN_STATE", 12345, object()]:
        img = get_status_icon(invalid)
        assert isinstance(img, Image.Image)
        assert img.mode == "RGBA"
        assert img.size == (64, 64)
        assert normalize_state(invalid) == ReceiverState.STOPPED


def test_tier2_icons_state_enum_and_string_equivalence():
    """Verifies enum, string name, and Portuguese label yield identical states."""
    for state in ReceiverState:
        assert normalize_state(state) == state
        assert normalize_state(state.name) == state
        assert normalize_state(state.name.lower()) == state
        assert normalize_state(state.value) == state
        assert normalize_state(state.value.lower()) == state


def test_tier2_dialog_validation_empty_and_whitespace():
    """Verifies rejection of empty, whitespace-only, and non-string inputs."""
    for bad in ["", "   ", "\t\r\n", None, 123]:
        valid, sanitized, err = validate_device_name(bad)
        assert valid is False
        assert sanitized == ""
        assert len(err) > 0


def test_tier2_dialog_validation_unicode_and_emojis():
    """Verifies UTF-8 multi-byte characters, accents, and emojis are preserved."""
    test_cases = [
        "Caixa de Áudio da Sala",
        "AirPlay 🎵 🎧",
        "居間",
        "Música é Vida!",
    ]
    for tc in test_cases:
        valid, sanitized, err = validate_device_name(tc)
        assert valid is True, f"Failed for valid unicode: {tc}"
        assert sanitized == tc
        assert err == ""


def test_tier2_dialog_validation_max_length_boundary():
    """Verifies strict 50-byte RFC 1035 label limit and clamping behavior."""
    # 50 ASCII bytes: Exactly at limit -> valid
    name_50 = "A" * 50
    valid, sanitized, _ = validate_device_name(name_50, clamp=False)
    assert valid is True
    assert len(sanitized.encode("utf-8")) == 50

    # 51 ASCII bytes: Over limit with clamp=False -> invalid
    name_51 = "A" * 51
    valid, sanitized, err = validate_device_name(name_51, clamp=False)
    assert valid is False
    assert "exceder 50 bytes" in err

    # 51 ASCII bytes with clamp=True -> clamped to 50
    valid, sanitized, _ = validate_device_name(name_51, clamp=True)
    assert valid is True
    assert len(sanitized.encode("utf-8")) == 50

    # Multi-byte emoji: 🎵 is 4 bytes. 15 emojis = 60 bytes.
    emojis = "🎵" * 15
    valid, sanitized, err = validate_device_name(emojis, clamp=False)
    assert valid is False
    assert "exceder 50 bytes" in err

    valid, sanitized, _ = validate_device_name(emojis, clamp=True)
    assert valid is True
    assert len(sanitized.encode("utf-8")) <= 50


def test_tier2_dialog_validation_control_characters():
    """Verifies ASCII control characters (0x00-0x1F, 0x7F) are rejected or stripped."""
    from zeroconf import ServiceInfo

    bad_inputs = [
        "\x00",
        "\n",
        "\r",
        "\t",
        "\x7f",
        "Air\x00Play",
        "Air\nPlay",
        "Som\r\nQuarto",
        "Home\tTheater",
        "Audio\x7fBox",
    ]

    for bad in bad_inputs:
        valid, sanitized, err = validate_device_name(bad, clamp=False)
        assert valid is False, f"Expected {bad!r} to be rejected when clamp=False"
        assert sanitized == ""
        assert len(err) > 0

    sanitization_cases = [
        ("Air\x00Play", "AirPlay"),
        ("Air\nPlay", "AirPlay"),
        ("Som\r\nQuarto", "SomQuarto"),
        ("Home\tTheater", "HomeTheater"),
        ("Audio\x7fBox", "AudioBox"),
    ]

    for raw, expected in sanitization_cases:
        valid, sanitized, err = validate_device_name(raw, clamp=True)
        assert valid is True, f"Expected {raw!r} to be valid when clamp=True"
        assert sanitized == expected
        assert err == ""

        # Verify Zeroconf ServiceInfo initialization succeeds without BadTypeInNameException
        info = ServiceInfo(
            "_raop._tcp.local.",
            f"1234567890AB@{sanitized}._raop._tcp.local.",
            port=5000,
            properties={},
            server=f"{sanitized}.local.",
        )
        assert info is not None

    # Control-only inputs with clamp=True must fail as empty after adjustment
    for bad_only in ["\x00", "\x7f", "\x01\x02\x03"]:
        valid, sanitized, err = validate_device_name(bad_only, clamp=True)
        assert valid is False
        assert sanitized == ""
        assert "vazio" in err


def test_tier2_dialog_headless_tk_error_graceful_recovery(monkeypatch):
    """Verifies graceful recovery and return of None in headless test environments."""
    monkeypatch.setenv("AIRPLAY_HEADLESS", "1")
    assert is_headless() is True
    result = prompt_device_name(current_name="Sonivelt")
    assert result is None


def test_tier2_tray_app_stop_idempotency(temp_config, mock_engine):
    """Verifies that calling stop() multiple times is safe and idempotent."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    app.stop()
    app.stop()
    app.stop()
    assert mock_engine.stop_called >= 1
    assert app._stop_event.is_set()
    assert app.current_state == ReceiverState.STOPPED


def test_tier2_tray_app_stop_state_updated(temp_config, mock_engine):
    """Verifies that calling stop() updates current_state to ReceiverState.STOPPED."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    app.update_status(ReceiverState.WAITING)
    assert app.current_state == ReceiverState.WAITING
    app.stop()
    assert app.current_state == ReceiverState.STOPPED


# ============================================================================
# Tier 3: Cross-Feature Combinations (Pairwise & Concurrency)
# ============================================================================

def test_tier3_tray_engine_toggle_start_stop(temp_config, mock_engine):
    """Verifies menu item 1 toggles the receiver between running and stopped."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    items = list(app.menu.items)

    assert app.is_running is False
    assert items[1].text == "Iniciar Receptor"

    # Action: Toggle to Start
    items[1](app.icon)
    assert mock_engine.start_called == 1
    assert app.is_running is True
    assert items[1].text == "Parar Receptor"

    # Action: Toggle to Stop
    items[1](app.icon)
    assert mock_engine.stop_called == 1
    assert app.is_running is False
    assert items[1].text == "Iniciar Receptor"


def test_tier3_tray_engine_restart_action(temp_config, mock_engine):
    """Verifies menu item 2 restarts the receiver engine."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    items = list(app.menu.items)

    items[2](app.icon)
    assert mock_engine.restart_called == 1
    assert app.is_running is True


def test_tier3_tray_autostart_toggle_interaction(temp_config, mock_engine, monkeypatch):
    """Verifies menu item 4 toggles the autostart setting and syncs config."""
    state = {"enabled": False}

    def mock_is_enabled():
        return state["enabled"]

    def mock_toggle(enable):
        state["enabled"] = enable
        return state["enabled"]

    monkeypatch.setattr("sonivelt.autostart.is_autostart_enabled", mock_is_enabled)
    monkeypatch.setattr("sonivelt.autostart.toggle_autostart", mock_toggle)

    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    items = list(app.menu.items)

    assert items[4].checked is False
    assert temp_config.autostart is False

    # Action: Toggle ON
    items[4](app.icon)
    assert state["enabled"] is True
    assert temp_config.autostart is True
    assert items[4].checked is True

    # Action: Toggle OFF
    items[4](app.icon)
    assert state["enabled"] is False
    assert temp_config.autostart is False
    assert items[4].checked is False


def test_tier3_tray_device_rename_flow(temp_config, mock_engine):
    """Verifies renaming updates configuration, active engine, and tray tooltip."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)

    set_dialog_hook(lambda current: "Sala Gourmet")
    success = app.change_device_name(blocking=True)

    assert success is True
    assert temp_config.device_name == "Sala Gourmet"
    assert mock_engine.renamed_to == "Sala Gourmet"
    assert "Sala Gourmet" in app.icon.title


def test_tier3_tray_thread_safe_status_updates(temp_config, mock_engine):
    """Verifies concurrent status updates from multiple background threads."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    errors: List[Exception] = []

    def updater(state: ReceiverState):
        try:
            for _ in range(20):
                app.update_status(state)
        except Exception as e:
            errors.append(e)

    threads = [
        threading.Thread(target=updater, args=(s,), daemon=True)
        for s in [
            ReceiverState.WAITING,
            ReceiverState.CONNECTED,
            ReceiverState.PLAYING,
            ReceiverState.STOPPED,
        ]
    ]

    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)

    assert len(errors) == 0, f"Concurrent status updates raised errors: {errors}"
    assert isinstance(app.current_state, ReceiverState)


# ============================================================================
# Tier 4: Real-World Application Workloads (End-to-End)
# ============================================================================

def test_tier4_tray_e2e_full_state_lifecycle(temp_config, mock_engine):
    """Verifies end-to-end state propagation: WAITING -> CONNECTED -> PLAYING -> STOPPED."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    app._attach_listener()

    # Initial state
    assert app.current_state == ReceiverState.STOPPED
    assert "Parado" in app.icon.title

    # Transition 1: WAITING
    mock_engine.emit_state(ReceiverState.WAITING)
    assert app.current_state == ReceiverState.WAITING
    assert "Aguardando conexão" in app.icon.title

    # Transition 2: CONNECTED
    mock_engine.emit_state(ReceiverState.CONNECTED)
    assert app.current_state == ReceiverState.CONNECTED
    assert "Conectado" in app.icon.title

    # Transition 3: PLAYING
    mock_engine.emit_state(ReceiverState.PLAYING)
    assert app.current_state == ReceiverState.PLAYING
    assert "Reproduzindo" in app.icon.title

    # Transition 4: STOPPED
    mock_engine.emit_state(ReceiverState.STOPPED)
    assert app.current_state == ReceiverState.STOPPED
    assert "Parado" in app.icon.title

    app.stop()


def test_tier4_tray_rename_during_active_session(temp_config, mock_engine):
    """Verifies device renaming while receiver is actively streaming without disruption."""
    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    app._attach_listener()

    # Enter active playback session
    mock_engine.emit_state(ReceiverState.PLAYING)
    assert app.current_state == ReceiverState.PLAYING

    # Rename to Home Theater
    success = app.change_device_name(new_name="Home Theater", blocking=True)
    assert success is True
    assert temp_config.device_name == "Home Theater"
    assert mock_engine.renamed_to == "Home Theater"

    # Verify session remains in PLAYING state and title reflects both state and new name
    assert app.current_state == ReceiverState.PLAYING
    assert "Reproduzindo" in app.icon.title
    assert "Home Theater" in app.icon.title

    app.stop()


def test_tier4_main_cli_argument_parsing():
    """Verifies command-line argument parsing for sonivelt.main entry point."""
    # Full argument set
    args = parse_args([
        "--name", "CustomPC",
        "--port", "5010",
        "--engine", "python",
        "--headless",
        "--autostart",
        "--config", "custom.json",
    ])
    assert args.name == "CustomPC"
    assert args.port == 5010
    assert args.engine == "python"
    assert args.headless is True
    assert args.autostart is True
    assert args.config == "custom.json"

    # Alias --no-tray
    args_alias = parse_args(["--no-tray"])
    assert args_alias.no_tray is True
    assert args_alias.headless is False

    # Defaults
    args_default = parse_args([])
    assert args_default.name is None
    assert args_default.port is None
    assert args_default.engine is None
    assert args_default.headless is False
    assert args_default.autostart is False


def test_tier4_main_tray_fallback_stops_orphan_app(monkeypatch):
    """Verifies that if tray app fails during main(), app.stop() is called before headless fallback."""
    from unittest.mock import MagicMock, patch
    import sonivelt.main as main_mod

    mock_app = MagicMock()
    mock_app.run.side_effect = RuntimeError("Display server error")

    with patch("sonivelt.tray.AirPlayTrayApp", return_value=mock_app):
        with patch("sonivelt.main.run_headless_supervision", return_value=0) as mock_headless:
            monkeypatch.setattr("sys.argv", ["main.py"])
            exit_code = main_mod.main()
            assert exit_code == 0
            mock_app.stop.assert_called_once()
            mock_headless.assert_called_once()


def test_tray_media_keys_active_only_when_connected_and_publishes_state(temp_config, mock_engine, tmp_path, monkeypatch):
    """Verifies MediaKeyHook starts only when connected/playing and publishes playback_state.json."""
    from unittest.mock import MagicMock
    state_file = str(tmp_path / "playback_state.json")
    monkeypatch.setattr("sonivelt.playback_state.DEFAULT_PLAYBACK_STATE_PATH", state_file)
    monkeypatch.setattr("sonivelt.tray.app.update_playback_state",
                        lambda **kw: __import__("sonivelt.playback_state", fromlist=["update_playback_state"]).update_playback_state(state_file, **kw))

    fake_hook = MagicMock()
    fake_hook.is_running.return_value = False
    monkeypatch.setattr("sonivelt.media_keys.get_media_key_hook", lambda: fake_hook)

    app = AirPlayTrayApp(config_manager=temp_config, engine=mock_engine, autostart_engine=False)
    app._attach_listener()
    app._start_media_key_hook()

    # Engine stopped/waiting -> hook must NOT start
    assert fake_hook.start.call_count == 0

    mock_engine.start()
    assert fake_hook.start.call_count == 0

    # Client connects -> hook starts
    mock_engine.emit_state(ReceiverState.CONNECTED)
    assert fake_hook.start.call_count == 1
    fake_hook.is_running.return_value = True

    # Media key playpause resolves explicitly and writes playback_state.json without inverting
    assert app._resolve_media_key_action("playpause") == "pause"
    app._on_media_key_pressed("pause")
    from sonivelt.playback_state import read_playback_state
    st = read_playback_state(state_file)
    assert st["is_paused"] is True
    assert st["last_action"] == "pause"
    assert st["source"] == "media_key"
    assert st["action_seq"] == 1

    # Next press resolves to 'play'
    monkeypatch.setattr("sonivelt.tray.app.read_playback_state", lambda: read_playback_state(state_file))
    assert app._resolve_media_key_action("playpause") == "play"
    app._on_media_key_pressed("play")
    st2 = read_playback_state(state_file)
    assert st2["is_paused"] is False
    assert st2["last_action"] == "play"
    assert st2["action_seq"] == 2

    # Client disconnects -> hook stops to free Windows media keys
    mock_engine.emit_state(ReceiverState.WAITING)
    assert fake_hook.stop.call_count >= 1
    app.stop()


def test_tray_autostart_mini_player_opens_once_and_stops_child(temp_config, mock_engine, monkeypatch):
    """Verifies autostart_mini_player opens Mini Player once with --managed-by-tray and terminates on stop()."""
    from unittest.mock import MagicMock

    spawned = []
    mock_proc = MagicMock()
    mock_proc.poll.return_value = None  # Running

    def fake_popen(cmd, **kwargs):
        spawned.append(cmd)
        return mock_proc

    monkeypatch.setattr("subprocess.Popen", fake_popen)
    monkeypatch.setattr("sonivelt.single_instance.focus_existing_window", lambda *a, **kw: True)

    app = AirPlayTrayApp(
        config_manager=temp_config,
        engine=mock_engine,
        autostart_engine=False,
        autostart_mini_player=True,
    )
    app._icon = MagicMock()
    app.run()

    assert len(spawned) == 1
    assert "--managed-by-tray" in spawned[0]

    # Calling open_mini_player again while child is alive must not spawn duplicate
    assert app.open_mini_player() is True
    assert len(spawned) == 1

    app.stop()
    mock_proc.terminate.assert_called_once()


def test_main_cli_mini_player_flags_and_singleton_mutex():
    """Verifies --no-mini-player / --managed-by-tray CLI flags and Win32 mutex lifecycle."""
    import uuid
    from sonivelt.single_instance import acquire_single_instance_mutex, release_single_instance_mutex

    args_no_mp = parse_args(["--no-mini-player"])
    assert args_no_mp.no_mini_player is True
    assert args_no_mp.managed_by_tray is False

    args_managed = parse_args(["--mini-player", "--managed-by-tray"])
    assert args_managed.mini_player is True
    assert args_managed.managed_by_tray is True

    mutex_name = f"Local\\SoniveltTestMutex_{uuid.uuid4().hex}"
    h1 = acquire_single_instance_mutex(mutex_name)
    assert h1 is not None
    try:
        h2 = acquire_single_instance_mutex(mutex_name)
        if sys.platform == "win32":
            assert h2 is None
    finally:
        release_single_instance_mutex(h1)
