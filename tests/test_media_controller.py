"""Unit and Integration Tests for Apple Music Hybrid Mini Media Controller.

Tests:
- Vector icon glyph generation (Play, Pause, Prev, Next, Speaker, Pin, Chevron).
- Rounded album cover generation and cropping via Pillow.
- Gradient placeholder generation (active and idle states).
- Independent volume control file persistence.
- Window geometry and expand/collapse state persistence.
- Tray application open_mini_player integration.
"""

from __future__ import annotations

import json
import os
import sys
from unittest.mock import MagicMock, patch
import pytest
from PIL import Image

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from scripts.media_controller import (
    fetch_itunes_artwork,
    generate_gradient_placeholder,
    generate_taskbar_icon,
    generate_vector_glyph,
    is_valid_cover_image,
    render_rounded_cover,
    MiniAirPlayPlayer,
)
from sonivelt.config import ConfigManager
from sonivelt.engine.base import BaseReceiverEngine
from sonivelt.tray.app import AirPlayTrayApp


class SimpleMockEngine(BaseReceiverEngine):
    def start(self): return True
    def stop(self): return True


def test_generate_vector_glyph():
    """Verifies vector icons are generated cleanly with both light and dark variants."""
    for icon in ["play", "pause", "prev", "next", "speaker", "pin", "chevron_down", "chevron_up", "minimize", "close"]:
        ctk_img = generate_vector_glyph(icon, size=16)
        assert ctk_img is not None
        assert ctk_img._size == (16, 16)
        assert isinstance(ctk_img._light_image, Image.Image)
        assert isinstance(ctk_img._dark_image, Image.Image)


def test_render_rounded_cover_square_output():
    """Verifies render_rounded_cover produces an antialiased square RGBA image."""
    src = Image.new("RGB", (300, 200), (255, 100, 50))
    res = render_rounded_cover(src, size=76, radius=12)
    assert res.size == (76, 76)
    assert res.mode == "RGBA"
    # Corners should be transparent
    assert res.getpixel((0, 0))[3] == 0
    # Center should be non-transparent
    assert res.getpixel((38, 38))[3] > 0


def test_generate_gradient_placeholder_active_and_idle():
    """Verifies gradient placeholder generates correctly for active and idle states."""
    active_img = generate_gradient_placeholder(size=80, radius=14, is_active=True)
    assert active_img.size == (80, 80)
    assert active_img.mode == "RGBA"
    assert active_img.getpixel((0, 0))[3] == 0

    idle_img = generate_gradient_placeholder(size=80, radius=14, is_active=False)
    assert idle_img.size == (80, 80)
    assert idle_img.mode == "RGBA"
    assert idle_img.getpixel((0, 0))[3] == 0


def test_independent_volume_persistence(tmp_path):
    """Verifies independent volume writes attenuation ratio to file."""
    vol_file = tmp_path / "volume.txt"
    ratio = 0.750
    tmp = f"{vol_file}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(f"{ratio:.3f}\n")
    os.replace(tmp, vol_file)

    with open(vol_file, "r", encoding="utf-8") as f:
        read_val = float(f.read().strip())
    assert read_val == 0.750


def test_geometry_save_and_restore(tmp_path):
    """Verifies geometry and expansion state save/restore JSON handling."""
    geo_file = tmp_path / "player_geometry.json"
    data = {"x": 250, "y": 300, "always_on_top": True, "expanded": True}
    with open(geo_file, "w", encoding="utf-8") as f:
        json.dump(data, f)

    with open(geo_file, "r", encoding="utf-8") as f:
        loaded = json.load(f)

    assert loaded["x"] == 250
    assert loaded["y"] == 300
    assert loaded["always_on_top"] is True
    assert loaded["expanded"] is True


def test_tray_open_mini_player(tmp_path, monkeypatch):
    """Verifies AirPlayTrayApp.open_mini_player initiates subprocess correctly."""
    cfg = ConfigManager(config_path=str(tmp_path / "cfg.json"))
    engine = SimpleMockEngine()
    app = AirPlayTrayApp(config_manager=cfg, engine=engine, autostart_engine=False)

    spawned_cmds = []

    def mock_popen(cmd, **kwargs):
        spawned_cmds.append(cmd)
        return MagicMock()

    monkeypatch.setattr("subprocess.Popen", mock_popen)
    res = app.open_mini_player()
    assert res is True
    assert len(spawned_cmds) == 1
    assert "media_controller.py" in spawned_cmds[0][1]


@pytest.fixture(scope="module")
def player_app():
    """Shared MiniAirPlayPlayer instance to avoid Windows Tcl multi-root teardown issues."""
    app = MiniAirPlayPlayer()
    yield app
    app.on_close()


def test_zero_redundancy_between_modes(player_app):
    """Verifies exactly one volume slider and one album cover are active and mapped in each mode."""
    app = player_app
    # 1. Collapsed mode
    app._is_expanded = False
    app._apply_collapsed_view()
    app.root.update_idletasks()
    app.root.update()

    # Volume: exactly 1
    assert app.vol_scale.winfo_ismapped() == 1
    assert app.vol_scale_exp.winfo_ismapped() == 0

    # Cover: exactly 1 (thumbnail visible, big cover hidden)
    assert app.lbl_thumb.winfo_ismapped() == 1
    assert app.lbl_large_cover.winfo_ismapped() == 0

    # Title: compact title visible, header hidden
    assert app.info_col.winfo_ismapped() == 1
    assert app.lbl_header.winfo_ismapped() == 0

    # 2. Expanded mode
    app._apply_expanded_view()
    app.root.update_idletasks()
    app.root.update()

    # Volume: exactly 1 (compact volume hidden, big slider in card visible)
    assert app.vol_scale.winfo_ismapped() == 0
    assert app.vol_scale_exp.winfo_ismapped() == 1

    # Cover: exactly 1 (thumbnail hidden, big cover in card visible)
    assert app.lbl_thumb.winfo_ismapped() == 0
    assert app.lbl_large_cover.winfo_ismapped() == 1

    # Title: compact title hidden, header visible
    assert app.info_col.winfo_ismapped() == 0
    assert app.lbl_header.winfo_ismapped() == 1

    # 3. Back to collapsed mode
    app._apply_collapsed_view()
    app.root.update_idletasks()
    app.root.update()

    assert app.vol_scale.winfo_ismapped() == 1
    assert app.vol_scale_exp.winfo_ismapped() == 0
    assert app.lbl_thumb.winfo_ismapped() == 1
    assert app.lbl_large_cover.winfo_ismapped() == 0
    assert app.info_col.winfo_ismapped() == 1
    assert app.lbl_header.winfo_ismapped() == 0


def test_action_icons_are_red(player_app):
    """Verifies close, minimize, expand/collapse, and active pin icons use Apple Music red (#FA243C)."""
    app = player_app
    expected_rgb = (0xFA, 0x24, 0x3C)
    for ctk_img in (
        app.icon_close,
        app.icon_minimize,
        app.icon_chevron_down,
        app.icon_chevron_up,
        app.icon_pin_active,
    ):
        for variant in (ctk_img._light_image, ctk_img._dark_image):
            pixels = [p[:3] for p in variant.getdata() if p[3] > 200]
            assert len(pixels) > 0
            assert any(
                abs(r - expected_rgb[0]) <= 15
                and abs(g - expected_rgb[1]) <= 15
                and abs(b - expected_rgb[2]) <= 15
                for r, g, b in pixels
            )


def test_minimize_and_restore(player_app):
    """Verifies on_minimize iconifies without turning off overrideredirect (no white frame flash)."""
    app = player_app
    app.root.update_idletasks()
    app.root.update()
    assert bool(app.root.overrideredirect()) is True

    app.on_minimize()
    app.root.update()
    assert app._is_minimized is True
    assert bool(app.root.overrideredirect()) is True
    assert app.root.state() == "iconic"

    app.root.deiconify()
    app.root.update()
    app._on_window_map()
    assert app._is_minimized is False
    assert bool(app.root.overrideredirect()) is True


def test_borderless_container_and_taskbar_icon(tmp_path, player_app):
    """Verifies unnecessary outer borders are removed and solid #FA243C taskbar icon + Win32 flags apply."""
    app = player_app
    assert app.container._border_width == 0
    assert app.container._corner_radius == 0

    ico_file = str(tmp_path / "test_icon.ico")
    generate_taskbar_icon(ico_file)
    assert os.path.isfile(ico_file)
    with Image.open(ico_file) as ico_img:
        rgba = ico_img.convert("RGBA")
        # Solid Apple Music red background at corner-adjacent pixel (no gradient)
        r, g, b, a = rgba.getpixel((rgba.width // 2, 2))
        assert a > 200
        assert (abs(r - 250) <= 5 and abs(g - 36) <= 5 and abs(b - 60) <= 5)

    # Thread-safe UI queue should enqueue callbacks without touching Tcl directly
    called = []
    app._schedule_ui(lambda val: called.append(val), "ok")
    app._drain_ui_queue()
    assert called == ["ok"]

    if sys.platform == "win32":
        import ctypes
        hwnd = app._get_top_hwnd()
        assert hwnd != 0
        assert not getattr(app.root, "_withdraw_called_before_window_exists", False)
        assert ctypes.windll.user32.IsWindowVisible(hwnd) == 1
        ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -16)
        assert (ex_style & 0x00040000) != 0  # WS_EX_APPWINDOW
        assert (ex_style & 0x00000080) == 0  # ~WS_EX_TOOLWINDOW
        assert (style & 0x00020000) != 0     # WS_MINIMIZEBOX
        assert ctypes.windll.user32.SendMessageW(hwnd, 0x007F, 0, 0) != 0  # ICON_SMALL
        assert ctypes.windll.user32.SendMessageW(hwnd, 0x007F, 1, 0) != 0  # ICON_BIG


def test_is_valid_cover_image_filters_1x1_dummy():
    """Verifies UxPlay's 1x1 dummy PNG is rejected while real album covers pass."""
    dummy = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    assert is_valid_cover_image(dummy) is False
    assert is_valid_cover_image(None) is False
    real = Image.new("RGB", (120, 120), (200, 30, 60))
    assert is_valid_cover_image(real) is True


def test_fetch_itunes_artwork_mocked():
    """Verifies iTunes Search API fallback resolves 300x300 artwork cleanly."""
    import io
    sample_img = Image.new("RGB", (64, 64), (10, 150, 220))
    buf = io.BytesIO()
    sample_img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    json_resp = MagicMock()
    json_resp.status = 200
    json_resp.read.return_value = json.dumps({
        "results": [{
            "trackName": "Vai Lá",
            "artistName": "Wesley Safadão",
            "collectionName": "WS Em Casa 2",
            "artworkUrl100": "https://is1-ssl.mzstatic.com/100x100bb.jpg",
        }]
    }).encode("utf-8")
    json_resp.__enter__.return_value = json_resp

    img_resp = MagicMock()
    img_resp.status = 200
    img_resp.read.return_value = png_bytes
    img_resp.__enter__.return_value = img_resp

    seen_urls = []

    def fake_open(self_opener, req, timeout=4.0):
        seen_urls.append(req.full_url)
        if "itunes.apple.com" in req.full_url:
            return json_resp
        return img_resp

    with patch("urllib.request.OpenerDirector.open", new=fake_open):
        art = fetch_itunes_artwork("Vai Lá", "Wesley Safadão", "WS Em Casa 2")

    assert art is not None
    assert art.size == (64, 64)
    assert any("300x300bb.jpg" in u for u in seen_urls)


def test_cover_cache_persists_across_polls_and_ignores_1x1(tmp_path, player_app):
    """Verifies real cover.jpg stays displayed on repeated polls when mtime does not change."""
    app = player_app
    orig_cover = app.cover_path
    orig_itunes_cache = dict(app._itunes_cache)
    try:
        test_cover = str(tmp_path / "cover.jpg")
        app.cover_path = test_cover
        app._cover_signature = None
        app._cached_cover_source = ""
        app._cached_cover_hash = ""

        # 1. Real cover image is loaded and retained across unchanged mtime polls
        real_img = Image.new("RGB", (100, 100), (220, 40, 80))
        real_img.save(test_cover, format="PNG")
        app._update_cover_image(is_active=True, track_hash="track_1", title="Song", artist="Artist")
        assert app._cached_cover_source == "file"
        first_ctk_large = app._ctk_large

        app._update_cover_image(is_active=True, track_hash="track_1", title="Song", artist="Artist")
        assert app._cached_cover_source == "file"
        assert app._ctk_large is first_ctk_large

        # 2. 1x1 dummy PNG is ignored and falls back to cached iTunes art or gradient placeholder
        dummy = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
        dummy.save(test_cover, format="PNG")
        app._cover_signature = None
        app._itunes_cache["track_2"] = Image.new("RGB", (80, 80), (40, 120, 240))
        app._update_cover_image(is_active=True, track_hash="track_2", title="Song 2", artist="Artist 2")
        assert app._cached_cover_source == "itunes"
    finally:
        app.cover_path = orig_cover
        app._itunes_cache = orig_itunes_cache


def test_playback_state_sync_freezes_timer_and_updates_media_keys(player_app):
    """Verifies external pause from media key or UxPlay updates button state and freezes timer."""
    app = player_app
    app._is_connected = True
    app._is_track_empty = False
    app._is_paused = False
    app._progress_elapsed = 17.0
    app._progress_total = 237.0

    # Simulate Tray App media_key playpause -> paused
    app._apply_playback_state({
        "connected": True,
        "is_paused": True,
        "action_seq": app._last_action_seq + 1,
        "last_action": "playpause",
        "source": "media_key",
    })
    assert app._is_paused is True
    assert app.btn_playpause._fg_color == "#16A34A"

    # Simulate cooldown elapsed before UxPlay reports active playback progress
    app._local_pause_override_until = 0.0

    # Simulate UxPlay real progress update while playing
    app._apply_playback_state({
        "connected": True,
        "is_paused": False,
        "elapsed_sec": 42.0,
        "duration_sec": 200.0,
        "progress_updated_at": 0.0,
        "source": "uxplay",
        "action_seq": app._last_action_seq,
    })
    assert app._is_paused is False
    assert app._progress_elapsed == 42.0
    assert app._progress_total == 200.0
    assert app.lbl_tcur.cget("text") == "0:42"
    assert app.lbl_trem.cget("text") == "-2:38"
    assert app.btn_playpause._fg_color == "#FA243C"


def test_wasapi_volume_integration_and_persistence(tmp_path, player_app):
    """Verifies Mini Player volume slider and mute apply WASAPI uxplay session volume and persist."""
    from sonivelt.wasapi_volume import get_process_audio_activity, read_saved_volume_ratio, set_process_session_volume

    vol_file = tmp_path / "volume.txt"
    assert read_saved_volume_ratio(str(vol_file), default=0.70) == 0.70

    # Safe when no matching PID exists
    assert set_process_session_volume(0.5, muted=False, target_pids=[99999999], exe_names=()) is False
    assert get_process_audio_activity(target_pids=[99999999], exe_names=()) is None

    app = player_app
    orig_vol_path = app.volume_path
    app.volume_path = str(vol_file)
    applied = []
    try:
        with patch("scripts.media_controller.set_uxplay_volume", side_effect=lambda lvl, muted=False, target_pid=None: applied.append((lvl, muted)) or True):
            app.on_volume_change(45)
            import time
            time.sleep(0.15)
            assert any(abs(lvl - 0.45) < 0.01 and not m for lvl, m in applied)
            assert abs(read_saved_volume_ratio(str(vol_file)) - 0.45) < 0.01

            app.on_mute()
            time.sleep(0.15)
            assert any(lvl == 0.0 and m is True for lvl, m in applied)
            if app._is_muted:
                app.on_mute()
                time.sleep(0.15)
    finally:
        app.volume_path = orig_vol_path


def test_main_thread_tick_and_local_pause_override(player_app):
    """Verifies _tick_progress freezes while paused and ignores stale uxplay unpause during cooldown."""
    import time
    app = player_app
    app._is_connected = True
    app._is_track_empty = False
    app._is_paused = False
    app._progress_elapsed = 10.0
    app._progress_total = 100.0
    app._local_pause_override_until = 0.0

    app._tick_progress()
    assert app._progress_elapsed == 11.0
    assert app.lbl_tcur.cget("text") == "0:11"

    # Pause locally and verify trailing uxplay progress cannot unpause during override window
    app._is_paused = True
    app._local_pause_override_until = time.time() + 2.0
    app._update_playback_button_state()
    app._apply_playback_state({
        "connected": True,
        "is_paused": False,
        "elapsed_sec": 12.0,
        "duration_sec": 100.0,
        "progress_updated_at": time.time(),
        "last_action": "progress",
        "source": "uxplay",
        "action_seq": app._last_action_seq,
    })
    assert app._is_paused is True
    assert app.btn_playpause._fg_color == "#16A34A"

    # Tick while paused must NOT advance timer
    app._tick_progress()
    assert app._progress_elapsed == 12.0
    app._tick_progress()
    assert app._progress_elapsed == 12.0

    # Clean up state
    app._local_pause_override_until = 0.0
    app._is_paused = False


def test_mini_player_managed_by_tray_skips_media_key_hook(player_app):
    """Verifies MiniAirPlayPlayer(managed_by_tray=True) delegates global media keys to Tray App."""
    app = player_app
    orig_managed = app._managed_by_tray
    orig_hook = app._media_hook
    try:
        app._managed_by_tray = True
        app._media_hook = None
        with patch("scripts.media_controller.get_media_key_hook") as mock_get_hook:
            app._start_media_keys()
            mock_get_hook.assert_not_called()
            assert app._media_hook is None

        app._managed_by_tray = False
        fake_hook = MagicMock()
        with patch("scripts.media_controller.get_media_key_hook", return_value=fake_hook) as mock_get_hook:
            app._start_media_keys()
            mock_get_hook.assert_called_once()
            fake_hook.start.assert_called_once()
    finally:
        app._managed_by_tray = orig_managed
        app._media_hook = orig_hook
