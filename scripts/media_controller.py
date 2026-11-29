"""Mini Floating Media Player & Controller for Sonivelt.

Apple Music / macOS Dynamic Island Hybrid MiniPlayer:
- Dual-mode Hybrid Architecture:
  * Compact Pill Bar (480x64 px): 100% rounded capsule with thumbnail, clean titles,
    crisp vector controls, volume slider, and expand trigger.
  * Expanded Card (480x215 px): Prominent 130x130 px album art, interactive scrubber
    with current time and remaining countdown (-X:XX), vector controls, independent volume.
- Zero redundancy: Clean focus on song title and artist/album, without repeated "AirPlay" labels.
- Independent software volume control (run/volume.txt): Does not modify Windows global master volume.
- Modern vector icons matching Apple SF Symbols (Play, Pause, Prev, Next, Speaker, Pin, Chevron).
- Real-time Windows Dark Mode / Light Mode auto-synchronization (via darkdetect).
- Pairing PIN banner for AirPlay 2 setup.
- Always-on-top toggle (📌) with persistent window position saving (player_geometry.json).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import json
import logging
import os
import queue
import sys
import threading
import time
from typing import Dict, Optional, Tuple
import urllib.parse
import urllib.request

import customtkinter as ctk
import darkdetect
from PIL import Image, ImageDraw, ImageFont

# Disable CustomTkinter dynamic cross-monitor DPI re-scaling loop and assign dedicated Taskbar AppID
try:
    ctk.deactivate_automatic_dpi_awareness()
except Exception:
    pass

if sys.platform == "win32":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Sonivelt.MiniPlayer")
    except Exception:
        pass

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sonivelt.dacp import dispatch_remote_action, start_dacp_discovery
from sonivelt.media_keys import get_media_key_hook
from sonivelt.mediaremote import get_client_connection_info
from sonivelt.playback_state import read_playback_state, update_playback_state
from sonivelt.wasapi_volume import read_saved_volume_ratio, set_uxplay_volume

logger = logging.getLogger("sonivelt.mini_player")

# Configure strict 64-bit safe Win32 prototypes when running on Windows
_USER32 = None
_DWMAPI = None
if sys.platform == "win32":
    try:
        _USER32 = ctypes.windll.user32
        _DWMAPI = ctypes.windll.dwmapi
        _LONG_PTR = ctypes.c_ssize_t

        _USER32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        _USER32.GetAncestor.restype = wintypes.HWND

        _USER32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        _USER32.SetWindowPos.restype = wintypes.BOOL

        _USER32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        _USER32.SendMessageW.restype = _LONG_PTR

        _USER32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        _USER32.LoadImageW.restype = wintypes.HANDLE

        _USER32.DestroyIcon.argtypes = [wintypes.HANDLE]
        _USER32.DestroyIcon.restype = wintypes.BOOL

        _USER32.GetSystemMetrics.argtypes = [ctypes.c_int]
        _USER32.GetSystemMetrics.restype = ctypes.c_int

        _USER32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        _USER32.ShowWindow.restype = wintypes.BOOL

        _USER32.IsIconic.argtypes = [wintypes.HWND]
        _USER32.IsIconic.restype = wintypes.BOOL

        _get_win_long = getattr(_USER32, "GetWindowLongPtrW", _USER32.GetWindowLongW)
        _set_win_long = getattr(_USER32, "SetWindowLongPtrW", _USER32.SetWindowLongW)
        _get_win_long.argtypes = [wintypes.HWND, ctypes.c_int]
        _get_win_long.restype = _LONG_PTR
        _set_win_long.argtypes = [wintypes.HWND, ctypes.c_int, _LONG_PTR]
        _set_win_long.restype = _LONG_PTR

        _DWMAPI.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        _DWMAPI.DwmSetWindowAttribute.restype = ctypes.c_long
    except Exception:
        _USER32 = None
        _DWMAPI = None


def enable_dark_titlebar(hwnd: int, dark_mode: bool = True) -> None:
    """Enables Windows 10/11 immersive dark mode and native rounded corners."""
    if sys.platform != "win32" or not hwnd or _DWMAPI is None:
        return
    try:
        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        DWMWCP_ROUND = 2

        val = ctypes.c_int(1 if dark_mode else 0)
        res = _DWMAPI.DwmSetWindowAttribute(
            hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(val), ctypes.sizeof(val)
        )
        if res != 0:
            _DWMAPI.DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1,
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
        corner_pref = ctypes.c_int(DWMWCP_ROUND)
        _DWMAPI.DwmSetWindowAttribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref)
        )
    except Exception:
        pass


def apply_taskbar_window_styles(hwnd: int) -> None:
    """Applies WS_EX_APPWINDOW and WS_MINIMIZEBOX so the frameless window shows on the Windows Taskbar."""
    if sys.platform != "win32" or not hwnd or _USER32 is None:
        return
    try:
        GWL_STYLE = -16
        GWL_EXSTYLE = -20
        WS_MINIMIZEBOX = 0x00020000
        WS_SYSMENU = 0x00080000
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020

        ex_style = _get_win_long(hwnd, GWL_EXSTYLE)
        new_ex = (ex_style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
        if new_ex != ex_style:
            _set_win_long(hwnd, GWL_EXSTYLE, new_ex)

        style = _get_win_long(hwnd, GWL_STYLE)
        new_style = style | WS_MINIMIZEBOX | WS_SYSMENU
        if new_style != style:
            _set_win_long(hwnd, GWL_STYLE, new_style)

        _USER32.SetWindowPos(
            hwnd, 0, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    except Exception:
        pass


def generate_vector_glyph(
    icon_name: str,
    size: int = 16,
    color_light: str = "#2C2C2E",
    color_dark: str = "#F2F2F7",
) -> ctk.CTkImage:
    """Generates crisp, antialiased Apple SF-Symbol style vector icons."""
    scale = 3
    s = size * scale

    def _draw_glyph(color_hex: str) -> Image.Image:
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Parse color
        c = color_hex.lstrip("#")
        rgba = tuple(int(c[i : i + 2], 16) for i in (0, 2, 4)) + (255,)

        pad = int(1.5 * scale)

        if icon_name == "play":
            # Right pointing triangle
            pts = [(pad, pad), (pad, s - pad), (s - pad, s // 2)]
            draw.polygon(pts, fill=rgba)

        elif icon_name == "pause":
            # Two rounded vertical bars
            w_bar = int(s * 0.28)
            gap = int(s * 0.24)
            left1 = int((s - (w_bar * 2 + gap)) / 2)
            left2 = left1 + w_bar + gap
            draw.rounded_rectangle([left1, pad, left1 + w_bar, s - pad], radius=2 * scale, fill=rgba)
            draw.rounded_rectangle([left2, pad, left2 + w_bar, s - pad], radius=2 * scale, fill=rgba)

        elif icon_name == "prev":
            # Double left triangles + bar
            h_mid = s // 2
            half_w = int(s * 0.42)
            # Left bar
            draw.line([(pad, pad), (pad, s - pad)], fill=rgba, width=int(2 * scale))
            # Left triangle
            draw.polygon([(pad + 2 * scale, h_mid), (pad + half_w, pad), (pad + half_w, s - pad)], fill=rgba)
            # Right triangle
            draw.polygon([(pad + half_w, h_mid), (s - pad, pad), (s - pad, s - pad)], fill=rgba)

        elif icon_name == "next":
            # Double right triangles + bar
            h_mid = s // 2
            half_w = int(s * 0.42)
            # Left triangle
            draw.polygon([(pad, pad), (pad, s - pad), (pad + half_w, h_mid)], fill=rgba)
            # Right triangle
            draw.polygon([(pad + half_w, pad), (pad + half_w, s - pad), (s - pad - 2 * scale, h_mid)], fill=rgba)
            # Right bar
            draw.line([(s - pad, pad), (s - pad, s - pad)], fill=rgba, width=int(2 * scale))

        elif icon_name in ("speaker", "speaker_muted"):
            # Speaker cone
            pts = [
                (pad, int(s * 0.35)),
                (int(s * 0.32), int(s * 0.35)),
                (int(s * 0.62), int(s * 0.1)),
                (int(s * 0.62), int(s * 0.9)),
                (int(s * 0.32), int(s * 0.65)),
                (pad, int(s * 0.65)),
            ]
            draw.polygon(pts, fill=rgba)
            if icon_name == "speaker":
                # Clean sound wave arcs
                draw.arc([int(s * 0.45), int(s * 0.22), int(s * 0.85), int(s * 0.78)], start=-55, end=55, fill=rgba, width=int(1.8 * scale))
                draw.arc([int(s * 0.55), int(s * 0.08), int(s * 1.05), int(s * 0.92)], start=-55, end=55, fill=rgba, width=int(1.8 * scale))
            else:
                # Diagonal mute slash
                draw.line([(int(s * 0.72), int(s * 0.28)), (int(s * 0.96), int(s * 0.72))], fill=rgba, width=int(2 * scale))
                draw.line([(int(s * 0.96), int(s * 0.28)), (int(s * 0.72), int(s * 0.72))], fill=rgba, width=int(2 * scale))

        elif icon_name == "pin":
            # Classic pushpin glyph scaled proportionally so the needle is clearly visible
            cx = s // 2
            cap_w = int(s * 0.24)
            waist_w = int(s * 0.14)
            flange_w = int(s * 0.34)
            draw.rounded_rectangle(
                [cx - cap_w, int(s * 0.10), cx + cap_w, int(s * 0.25)],
                radius=max(2, int(s * 0.06)),
                fill=rgba,
            )
            draw.rectangle(
                [cx - waist_w, int(s * 0.22), cx + waist_w, int(s * 0.48)],
                fill=rgba,
            )
            draw.rounded_rectangle(
                [cx - flange_w, int(s * 0.45), cx + flange_w, int(s * 0.58)],
                radius=max(2, int(s * 0.06)),
                fill=rgba,
            )
            needle_w = max(2, int(s * 0.10))
            draw.polygon(
                [
                    (cx - needle_w // 2, int(s * 0.58)),
                    (cx + needle_w // 2, int(s * 0.58)),
                    (cx, int(s * 0.92)),
                ],
                fill=rgba,
            )

        elif icon_name == "chevron_down":
            # Smooth downward chevron
            w2 = s // 2
            pts = [(pad + 2 * scale, int(s * 0.35)), (w2, int(s * 0.72)), (s - pad - 2 * scale, int(s * 0.35))]
            draw.line(pts[:2], fill=rgba, width=int(2.2 * scale))
            draw.line(pts[1:], fill=rgba, width=int(2.2 * scale))

        elif icon_name == "chevron_up":
            # Smooth upward chevron
            w2 = s // 2
            pts = [(pad + 2 * scale, int(s * 0.65)), (w2, int(s * 0.28)), (s - pad - 2 * scale, int(s * 0.65))]
            draw.line(pts[:2], fill=rgba, width=int(2.2 * scale))
            draw.line(pts[1:], fill=rgba, width=int(2.2 * scale))

        elif icon_name == "minimize":
            # Clean minimal horizontal bar
            y_mid = s // 2
            offset = int(2 * scale)
            draw.line([(pad + offset, y_mid), (s - pad - offset, y_mid)], fill=rgba, width=int(2.2 * scale))

        elif icon_name == "close":
            # Clean minimal cross
            offset = int(2.5 * scale)
            draw.line([(pad + offset, pad + offset), (s - pad - offset, s - pad - offset)], fill=rgba, width=int(2 * scale))
            draw.line([(pad + offset, s - pad - offset), (s - pad - offset, pad + offset)], fill=rgba, width=int(2 * scale))

        return img.resize((size, size), Image.Resampling.LANCZOS)

    img_l = _draw_glyph(color_light)
    img_d = _draw_glyph(color_dark)
    return ctk.CTkImage(light_image=img_l, dark_image=img_d, size=(size, size))


def render_rounded_cover(image: Image.Image, size: int = 80, radius: int = 14) -> Image.Image:
    """Crops and resizes an image to a square with smooth rounded corners."""
    scale = 2
    w_target = size * scale
    rad = radius * scale

    w, h = image.size
    min_dim = min(w, h)
    left = (w - min_dim) // 2
    top = (h - min_dim) // 2
    cropped = image.crop((left, top, left + min_dim, top + min_dim))
    resized = cropped.resize((w_target, w_target), Image.Resampling.LANCZOS).convert("RGBA")

    mask = Image.new("L", (w_target, w_target), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle([0, 0, w_target, w_target], radius=rad, fill=255)

    output = Image.new("RGBA", (w_target, w_target), (0, 0, 0, 0))
    output.paste(resized, (0, 0), mask)

    return output.resize((size, size), Image.Resampling.LANCZOS)


def is_valid_cover_image(image: Optional[Image.Image]) -> bool:
    """Returns True when the loaded image is real artwork (ignores UxPlay's 1x1 dummy PNG)."""
    if image is None:
        return False
    w, h = image.size
    return w > 2 and h > 2


def fetch_itunes_artwork(
    title: str,
    artist: str = "",
    album: str = "",
    timeout: float = 4.0,
) -> Optional[Image.Image]:
    """Queries the public iTunes Search API for track artwork as a fallback when AirPlay omits cover art."""
    clean_title = (title or "").strip()
    clean_artist = (artist or "").strip()
    clean_album = (album or "").strip()
    if not clean_title:
        return None

    term = " ".join(part for part in (clean_artist, clean_title) if part)
    query = urllib.parse.urlencode({"term": term, "entity": "song", "limit": "5"})
    url = f"https://itunes.apple.com/search?{query}"

    try:
        https_opener = urllib.request.build_opener(urllib.request.HTTPSHandler)
        req = urllib.request.Request(url, headers={"User-Agent": "Sonivelt/1.0"})
        with https_opener.open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        results = payload.get("results") or []
        if not results:
            return None

        chosen = results[0]
        title_l = clean_title.lower()
        artist_l = clean_artist.lower()
        album_l = clean_album.lower()
        for item in results:
            track_name = str(item.get("trackName", "")).lower()
            artist_name = str(item.get("artistName", "")).lower()
            coll_name = str(item.get("collectionName", "")).lower()
            if title_l in track_name and (not artist_l or artist_l in artist_name):
                chosen = item
                if album_l and album_l in coll_name:
                    break

        art_url = chosen.get("artworkUrl100") or chosen.get("artworkUrl60")
        if not art_url:
            return None
        art_url = art_url.replace("100x100bb", "300x300bb").replace("60x60bb", "300x300bb")

        parsed_art = urllib.parse.urlparse(art_url)
        art_host = (parsed_art.hostname or "").lower()
        if parsed_art.scheme != "https" or not (
            art_host.endswith(".mzstatic.com") or art_host.endswith(".apple.com")
        ):
            return None

        art_req = urllib.request.Request(art_url, headers={"User-Agent": "Sonivelt/1.0"})
        with https_opener.open(art_req, timeout=timeout) as img_resp:
            if img_resp.status != 200:
                return None
            max_art_bytes = 5 * 1024 * 1024
            raw_bytes = img_resp.read(max_art_bytes + 1)
            if len(raw_bytes) > max_art_bytes:
                return None

        with Image.open(io.BytesIO(raw_bytes)) as loaded:
            img = loaded.copy()
        return img if is_valid_cover_image(img) else None
    except Exception:
        return None


def _draw_double_eighth_note(draw: ImageDraw.ImageDraw, s: int, note_color: Tuple[int, int, int, int]) -> None:
    """Draws crisp vector double-beamed eighth notes centered inside a square canvas of size s."""
    w_stem = max(2, int(s * 0.055))
    head1_cx = int(s * 0.38)
    head1_cy = int(s * 0.68)
    rx = int(s * 0.11)
    ry = int(s * 0.08)

    head2_cx = int(s * 0.64)
    head2_cy = int(s * 0.58)

    top_y1 = int(s * 0.28)
    top_y2 = int(s * 0.20)
    beam_h = int(s * 0.10)

    draw.ellipse([head1_cx - rx, head1_cy - ry, head1_cx + rx, head1_cy + ry], fill=note_color)
    draw.ellipse([head2_cx - rx, head2_cy - ry, head2_cx + rx, head2_cy + ry], fill=note_color)

    stem1_x = head1_cx + rx - w_stem // 2
    stem2_x = head2_cx + rx - w_stem // 2
    draw.rectangle([stem1_x - w_stem // 2, top_y1, stem1_x + w_stem // 2, head1_cy], fill=note_color)
    draw.rectangle([stem2_x - w_stem // 2, top_y2, stem2_x + w_stem // 2, head2_cy], fill=note_color)

    pts = [
        (stem1_x - w_stem // 2, top_y1),
        (stem2_x + w_stem // 2, top_y2),
        (stem2_x + w_stem // 2, top_y2 + beam_h),
        (stem1_x - w_stem // 2, top_y1 + beam_h),
    ]
    draw.polygon(pts, fill=note_color)


def generate_taskbar_icon(icon_path: str) -> str:
    """Generates a solid Apple Music red (#FA243C, no gradient) multi-size ICO icon for the taskbar."""
    s = 256
    rad = 56
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle([0, 0, s - 1, s - 1], radius=rad, fill=(250, 36, 60, 255))
    _draw_double_eighth_note(draw, s, (255, 255, 255, 255))
    os.makedirs(os.path.dirname(os.path.abspath(icon_path)), exist_ok=True)
    canvas.save(icon_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128)])
    return icon_path


def generate_gradient_placeholder(size: int = 80, radius: int = 14, is_active: bool = False) -> Image.Image:
    """Generates an aesthetic vector placeholder cover without font emoji dependencies."""
    scale = 3
    s = size * scale
    rad = radius * scale

    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    if is_active:
        # Apple Music Coral-Red to Deep Purple/Indigo gradient
        for i in range(s):
            t = i / float(s)
            r = int(250 * (1 - t) + 94 * t)
            g = int(36 * (1 - t) + 92 * t)
            b = int(60 * (1 - t) + 230 * t)
            draw.line([(0, i), (s, i)], fill=(r, g, b, 255))

        _draw_double_eighth_note(draw, s, (255, 255, 255, 245))
    else:
        # Subtle slate gray gradient in idle
        for i in range(s):
            t = i / float(s)
            val = int(45 * (1 - t) + 26 * t)
            draw.line([(0, i), (s, i)], fill=(val, val, val + 2, 255))

        # Single gray note
        note_color = (140, 140, 150, 200)
        w_stem = max(2, int(s * 0.055))
        head_cx = int(s * 0.45)
        head_cy = int(s * 0.65)
        rx = int(s * 0.12)
        ry = int(s * 0.09)
        top_y = int(s * 0.25)

        draw.ellipse([head_cx - rx, head_cy - ry, head_cx + rx, head_cy + ry], fill=note_color)
        stem_x = head_cx + rx - w_stem // 2
        draw.rectangle([stem_x - w_stem // 2, top_y, stem_x + w_stem // 2, head_cy], fill=note_color)
        draw.ellipse([stem_x, top_y - int(s * 0.05), stem_x + int(s * 0.16), top_y + int(s * 0.14)], fill=note_color)

    # Mask with rounded corners (no outer border outline)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s, s], radius=rad, fill=255)

    final_img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    final_img.paste(canvas, (0, 0), mask)

    return final_img.resize((size, size), Image.Resampling.LANCZOS)


class MiniAirPlayPlayer:
    """Apple Music Hybrid Retractable MiniPlayer for Sonivelt."""

    WINDOW_WIDTH = 660
    HEIGHT_COLLAPSED = 64
    HEIGHT_EXPANDED = 240

    def __init__(self, root: Optional[ctk.CTk] = None, managed_by_tray: bool = False):
        self.root = root if root is not None else ctk.CTk()
        self._managed_by_tray = bool(managed_by_tray)
        self.root.title("Sonivelt")
        self.root.resizable(False, False)
        self.root.overrideredirect(True)

        # Runtime directories
        from sonivelt.paths import get_run_dir

        self.run_dir = get_run_dir()
        os.makedirs(self.run_dir, exist_ok=True)
        self.metadata_path = os.path.join(self.run_dir, "metadata.txt")
        self.cover_path = os.path.join(self.run_dir, "cover.jpg")
        self.pin_path = os.path.join(self.run_dir, "pin.txt")
        self.dacp_path = os.path.join(self.run_dir, "client.dacp")
        self.volume_path = os.path.join(self.run_dir, "volume.txt")
        self.playback_state_path = os.path.join(self.run_dir, "playback_state.json")
        self.geometry_file = os.path.join(self.run_dir, "player_geometry.json")
        self.icon_path = os.path.join(self.run_dir, "player_icon.ico")

        # State flags
        saved_vol_ratio = read_saved_volume_ratio(self.volume_path, default=0.70)
        self._is_expanded = False
        self._current_vol = int(round(saved_vol_ratio * 100))
        self._is_muted = self._current_vol == 0
        self._is_paused = False
        self._is_connected = False
        self._is_track_empty = True
        self._always_on_top = True
        self._is_minimized = False
        self._uxplay_pid: Optional[int] = None
        self._vol_lock = threading.Lock()
        self._vol_pending: Optional[Tuple[float, bool]] = None
        self._vol_worker_running = False
        self._dragging = False
        self._compact_vol_packed = True
        self._compact_thumb_packed = True
        self._compact_info_packed = True
        self._current_pin: Optional[str] = None
        self._media_hook = None
        self._cover_signature: Optional[Tuple[float, int]] = None
        self._cached_cover_source: str = ""
        self._cached_cover_hash: str = ""
        self._itunes_cache: Dict[str, Optional[Image.Image]] = {}
        self._itunes_inflight: set[str] = set()
        self._current_theme = "dark"
        self._hicons: list[int] = []
        self._queue_after_id = None
        self._progress_after_id = None
        self._local_pause_override_until: float = 0.0

        # Real-time track progress (populated from UxPlay when available)
        self._progress_elapsed: Optional[float] = None
        self._progress_total: Optional[float] = None
        self._last_action_seq: int = int(
            read_playback_state(self.playback_state_path).get("action_seq", 0) or 0
        )
        self._transient_status_text: str = ""
        self._transient_status_until: float = 0.0
        self._current_track_hash = ""
        self._is_running = True
        self._stop_event = threading.Event()
        self._ui_queue: queue.Queue = queue.Queue()

        # Pre-cache vector icons and taskbar icon
        self._init_icons()
        self._init_taskbar_icon()

        # Initial theme setup
        self._sync_system_theme()

        # Restore saved coordinates and expanded state
        self._restore_geometry()
        self.root.attributes("-topmost", self._always_on_top)
        self.root.update_idletasks()

        self._build_ui()
        self.root.update_idletasks()
        self._apply_window_styles()
        self.root.update()
        self.root.deiconify()
        self.root.lift()
        self._apply_window_styles()
        self.root.after(250, lambda: self._apply_window_styles() if self._is_running else None)
        self._queue_after_id = self.root.after(100, self._drain_ui_queue)

        self._start_background_polling()
        self._start_progress_timer()
        self._start_theme_monitor()
        self._start_media_keys()
        try:
            start_dacp_discovery()
        except Exception:
            pass
        self._apply_wasapi_volume_async(0.0 if self._is_muted else self._current_vol / 100.0, self._is_muted)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<Map>", self._on_window_map)

    def _get_top_hwnd(self) -> int:
        """Returns the true Windows top-level HWND for both frameless and standard modes."""
        if sys.platform != "win32" or _USER32 is None:
            return 0
        try:
            wid = self.root.winfo_id()
            hwnd = _USER32.GetAncestor(wid, 2)  # GA_ROOT
            return int(hwnd or wid)
        except Exception:
            return 0

    def _init_taskbar_icon(self) -> None:
        """Generates and binds the solid #FA243C taskbar icon."""
        try:
            generate_taskbar_icon(self.icon_path)
            if os.path.isfile(self.icon_path) and sys.platform == "win32":
                self.root.iconbitmap(self.icon_path)
        except Exception:
            pass

    def _apply_win32_hicon(self, hwnd: int) -> None:
        """Loads 16x16 and 32x32 HICONs from player_icon.ico and sets WM_SETICON directly."""
        if sys.platform != "win32" or _USER32 is None or not os.path.isfile(self.icon_path):
            return
        try:
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            WM_SETICON = 0x0080
            ICON_SMALL = 0
            ICON_BIG = 1
            if not self._hicons:
                h_sm = _USER32.LoadImageW(None, self.icon_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
                h_bg = _USER32.LoadImageW(None, self.icon_path, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
                self._hicons = [h for h in (h_sm, h_bg) if h]
            if len(self._hicons) >= 1:
                _USER32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, self._hicons[0])
            if len(self._hicons) >= 2:
                _USER32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, self._hicons[1])
        except Exception:
            pass

    def _apply_window_styles(self) -> None:
        """Applies DWM rounded corners, solid taskbar icon, and WS_EX_APPWINDOW visibility."""
        hwnd = self._get_top_hwnd()
        if not hwnd:
            return
        if os.path.isfile(self.icon_path) and sys.platform == "win32":
            try:
                self.root.iconbitmap(self.icon_path)
            except Exception:
                pass
            self._apply_win32_hicon(hwnd)
            wid = self.root.winfo_id()
            if wid and wid != hwnd:
                self._apply_win32_hicon(wid)
        enable_dark_titlebar(hwnd, dark_mode=(self._current_theme == "dark"))
        apply_taskbar_window_styles(hwnd)

    def _init_icons(self) -> None:
        """Initializes and caches Apple SF Symbol vector glyphs."""
        # Clean adaptive icons
        self.icon_play = generate_vector_glyph("play", size=14, color_light="#FFFFFF", color_dark="#FFFFFF")
        self.icon_pause = generate_vector_glyph("pause", size=14, color_light="#FFFFFF", color_dark="#FFFFFF")
        self.icon_prev = generate_vector_glyph("prev", size=14, color_light="#3C3C43", color_dark="#EBEBF5")
        self.icon_next = generate_vector_glyph("next", size=14, color_light="#3C3C43", color_dark="#EBEBF5")
        self.icon_speaker = generate_vector_glyph("speaker", size=13, color_light="#8E8E93", color_dark="#8E8E93")
        self.icon_muted = generate_vector_glyph("speaker_muted", size=13, color_light="#FA243C", color_dark="#FA243C")
        self.icon_pin = generate_vector_glyph("pin", size=13, color_light="#8E8E93", color_dark="#8E8E93")
        self.icon_pin_active = generate_vector_glyph("pin", size=13, color_light="#FA243C", color_dark="#FA243C")
        self.icon_close = generate_vector_glyph("close", size=11, color_light="#FA243C", color_dark="#FA243C")
        self.icon_minimize = generate_vector_glyph("minimize", size=12, color_light="#FA243C", color_dark="#FA243C")
        self.icon_chevron_down = generate_vector_glyph("chevron_down", size=12, color_light="#FA243C", color_dark="#FA243C")
        self.icon_chevron_up = generate_vector_glyph("chevron_up", size=12, color_light="#FA243C", color_dark="#FA243C")

    def _sync_system_theme(self) -> None:
        """Detects Windows system theme (Dark/Light) and updates UI."""
        theme = darkdetect.theme()
        mode = "dark" if theme and theme.lower() == "dark" else ("light" if theme else "dark")
        self._current_theme = mode
        ctk.set_appearance_mode(mode)
        try:
            enable_dark_titlebar(self._get_top_hwnd(), dark_mode=(mode == "dark"))
        except Exception:
            pass

    def _schedule_ui(self, func, *args) -> None:
        """Queues a UI callback safely from any thread (drained strictly on the main thread)."""
        if not self._is_running or self._stop_event.is_set():
            return
        self._ui_queue.put((func, args))

    def _drain_ui_queue(self) -> None:
        """Drains pending UI updates on the Tkinter main thread without cross-thread Tcl calls."""
        if not self._is_running:
            return
        try:
            while True:
                func, args = self._ui_queue.get_nowait()
                if self._is_running:
                    func(*args)
        except queue.Empty:
            pass
        except Exception:
            pass
        if self._is_running:
            try:
                self._queue_after_id = self.root.after(100, self._drain_ui_queue)
            except Exception:
                pass

    def _start_theme_monitor(self) -> None:
        """Watches for Windows theme changes in background."""
        def monitor():
            while self._is_running and not self._stop_event.wait(2.0):
                theme = darkdetect.theme()
                mode = "dark" if theme and theme.lower() == "dark" else ("light" if theme else "dark")
                if mode != self._current_theme:
                    self._current_theme = mode
                    self._schedule_ui(self._sync_system_theme)

        threading.Thread(target=monitor, daemon=True, name="ThemeMonitor").start()

    def _restore_geometry(self) -> None:
        """Restores saved coordinates and expansion state."""
        saved_h = self.HEIGHT_COLLAPSED
        if os.path.isfile(self.geometry_file):
            try:
                with open(self.geometry_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                x = data.get("x")
                y = data.get("y")
                self._always_on_top = bool(data.get("always_on_top", True))
                self._is_expanded = bool(data.get("expanded", False))
                saved_h = self.HEIGHT_EXPANDED if self._is_expanded else self.HEIGHT_COLLAPSED
                if x is not None and y is not None:
                    if sys.platform == "win32" and _USER32 is not None:
                        vx = _USER32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
                        vy = _USER32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
                        vw = _USER32.GetSystemMetrics(78) or self.root.winfo_screenwidth()
                        vh = _USER32.GetSystemMetrics(79) or self.root.winfo_screenheight()
                    else:
                        vx, vy = 0, 0
                        vw = self.root.winfo_screenwidth()
                        vh = self.root.winfo_screenheight()
                    if vx - 100 <= x <= vx + vw - 100 and vy <= y <= vy + vh - 60:
                        self.root.geometry(f"{self.WINDOW_WIDTH}x{saved_h}+{x}+{y}")
                        return
            except Exception:
                pass

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        cx = max(0, (sw - self.WINDOW_WIDTH) // 2)
        cy = max(0, (sh - saved_h) // 2)
        self.root.geometry(f"{self.WINDOW_WIDTH}x{saved_h}+{cx}+{cy}")

    def _save_geometry(self) -> None:
        """Persists window coordinates and expansion state."""
        try:
            x = self.root.winfo_x()
            y = self.root.winfo_y()
            data = {
                "x": x,
                "y": y,
                "always_on_top": self._always_on_top,
                "expanded": self._is_expanded,
            }
            tmp = f"{self.geometry_file}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, self.geometry_file)
        except Exception:
            pass

    def on_minimize(self) -> None:
        """Minimizes the frameless Mini Player cleanly via Win32 ShowWindow without flashing a native frame."""
        self._hide_tooltip()
        self._is_minimized = True
        if sys.platform == "win32" and _USER32 is not None:
            hwnd = self._get_top_hwnd()
            if hwnd:
                SW_MINIMIZE = 6
                _USER32.ShowWindow(hwnd, SW_MINIMIZE)
                return
        self.root.iconify()

    def _on_window_map(self, event=None) -> None:
        """Restores topmost state and taskbar styles when restored from minimized state."""
        if event is not None and event.widget is not self.root:
            return
        if self._is_minimized:
            if sys.platform == "win32" and _USER32 is not None:
                hwnd = self._get_top_hwnd()
                if hwnd and _USER32.IsIconic(hwnd):
                    return
            elif self.root.state() == "iconic":
                return
            self._is_minimized = False
            self.root.attributes("-topmost", self._always_on_top)
            self.root.update_idletasks()
            self._apply_window_styles()

    def on_close(self) -> None:
        self._is_running = False
        self._stop_event.set()
        if self._queue_after_id is not None:
            try:
                self.root.after_cancel(self._queue_after_id)
            except Exception:
                pass
            self._queue_after_id = None
        if self._progress_after_id is not None:
            try:
                self.root.after_cancel(self._progress_after_id)
            except Exception:
                pass
            self._progress_after_id = None
        self._hide_tooltip()
        self._save_geometry()
        if self._media_hook:
            try:
                self._media_hook.stop()
            except Exception:
                pass
        if sys.platform == "win32" and _USER32 is not None:
            for hicon in self._hicons:
                try:
                    _USER32.DestroyIcon(hicon)
                except Exception:
                    pass
            self._hicons.clear()
        self.root.destroy()

    def _hide_tooltip(self, _event=None) -> None:
        after_id = getattr(self, "_tooltip_after_id", None)
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except Exception:
                pass
            self._tooltip_after_id = None
        win = getattr(self, "_tooltip_win", None)
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
            self._tooltip_win = None

    def _attach_tooltip(self, widget, text_provider) -> None:
        """Attaches a subtle delayed hover tooltip to an action button."""
        def _show() -> None:
            if not self._is_running:
                return
            self._hide_tooltip()
            label_text = text_provider() if callable(text_provider) else str(text_provider)
            try:
                win = ctk.CTkToplevel(self.root)
                win.overrideredirect(True)
                win.attributes("-topmost", True)
                win.configure(fg_color=("#1C1C1E", "#2C2C35"))
                lbl = ctk.CTkLabel(
                    win,
                    text=label_text,
                    font=ctk.CTkFont(family="Segoe UI", size=11),
                    text_color="#FFFFFF",
                    padx=8,
                    pady=3,
                )
                lbl.pack()
                win.update_idletasks()
                wx = widget.winfo_rootx() + (widget.winfo_width() // 2) - (win.winfo_reqwidth() // 2)
                wy = widget.winfo_rooty() - win.winfo_reqheight() - 6
                if wy < 0:
                    wy = widget.winfo_rooty() + widget.winfo_height() + 6
                win.geometry(f"+{max(0, wx)}+{wy}")
                self._tooltip_win = win
            except Exception:
                pass

        def _on_enter(_event=None) -> None:
            self._hide_tooltip()
            self._tooltip_after_id = self.root.after(350, _show)

        widget.bind("<Enter>", _on_enter, add="+")
        widget.bind("<Leave>", self._hide_tooltip, add="+")
        widget.bind("<Button-1>", self._hide_tooltip, add="+")

    def _start_media_keys(self) -> None:
        if self._managed_by_tray:
            return
        try:
            self._media_hook = get_media_key_hook()
            self._media_hook.set_active_checker(lambda: self._is_connected)
            self._media_hook.set_action_resolver(
                lambda act: ("play" if self._is_paused else "pause") if act == "playpause" else act
            )
            self._media_hook.set_media_key_callback(self._on_hardware_media_key)
            self._media_hook.start()
        except Exception:
            pass

    def _on_hardware_media_key(self, action: str) -> None:
        def _update():
            if action in ("playpause", "pause", "play"):
                if action == "pause":
                    self._is_paused = True
                elif action == "play":
                    self._is_paused = False
                else:
                    self._is_paused = not self._is_paused
                self._update_playback_button_state()
                self._publish_local_playback_state(action)
            elif action == "nextitem":
                self._show_transient_track_status("⏭ Próxima Faixa...")
                self._progress_elapsed = 0.0
                self._progress_total = None
                self._is_paused = False
                self._update_playback_button_state()
                self._render_progress_ui()
                self._publish_local_playback_state("nextitem")
            elif action == "previtem":
                self._show_transient_track_status("⏮ Faixa Anterior...")
                self._progress_elapsed = 0.0
                self._progress_total = None
                self._is_paused = False
                self._update_playback_button_state()
                self._render_progress_ui()
                self._publish_local_playback_state("previtem")
        self._schedule_ui(_update)

    def _build_ui(self) -> None:
        # Seamless edge-to-edge Background Container (Windows 11 DWM rounds corners natively)
        self.root.configure(fg_color=("#F7F7F8", "#18181D"))
        self.container = ctk.CTkFrame(
            self.root,
            corner_radius=0,
            fg_color=("#F7F7F8", "#18181D"),
            border_width=0,
        )
        self.container.pack(fill="both", expand=True, padx=0, pady=0)

        # Optional PIN Banner (AirPlay 2)
        self.pin_frame = ctk.CTkFrame(self.container, corner_radius=10, fg_color="#854D0E")
        self.lbl_pin = ctk.CTkLabel(
            self.pin_frame,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color="#FEF08A",
        )
        self.lbl_pin.pack(fill="x", padx=10, pady=4)

        # ====================================================================
        # 1. COMPACT PILL BAR (Always present at the top)
        # ====================================================================
        self.pill_bar = ctk.CTkFrame(self.container, fg_color="transparent")
        self.pill_bar.pack(fill="x", padx=16, pady=(14, 10))

        # Mini Cover Thumbnail (40x40 px)
        self.lbl_thumb = ctk.CTkLabel(self.pill_bar, text="", width=40, height=40)
        self.lbl_thumb.pack(side="left", padx=(0, 10))

        # Header title shown only in expanded mode (replaces duplicate mini thumbnail and title)
        self.lbl_header = ctk.CTkLabel(
            self.pill_bar,
            text="Sonivelt",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=("#8E8E93", "#8E8E93"),
        )

        # Right Actions: Close, Expand/Collapse, Pin, Volume Slider, Mute Button
        # Packed on right FIRST to guarantee they are never clipped by expandable labels!
        self.actions_col = ctk.CTkFrame(self.pill_bar, fg_color="transparent")
        self.actions_col.pack(side="right")

        self.btn_close = ctk.CTkButton(
            self.actions_col,
            text="",
            image=self.icon_close,
            width=24,
            height=24,
            corner_radius=12,
            fg_color="transparent",
            hover_color=("#E5E5EA", "#2C2C35"),
            command=self.on_close,
        )
        self.btn_close.pack(side="right", padx=(2, 0))

        self.btn_minimize = ctk.CTkButton(
            self.actions_col,
            text="",
            image=self.icon_minimize,
            width=24,
            height=24,
            corner_radius=12,
            fg_color="transparent",
            hover_color=("#E5E5EA", "#2C2C35"),
            command=self.on_minimize,
        )
        self.btn_minimize.pack(side="right", padx=(2, 0))

        self.btn_expand = ctk.CTkButton(
            self.actions_col,
            text="",
            image=self.icon_chevron_down,
            width=26,
            height=26,
            corner_radius=13,
            fg_color="transparent",
            hover_color=("#E5E5EA", "#2C2C35"),
            command=self.toggle_expand,
        )
        self.btn_expand.pack(side="right", padx=(2, 0))

        self.btn_pin = ctk.CTkButton(
            self.actions_col,
            text="",
            image=self.icon_pin_active if self._always_on_top else self.icon_pin,
            width=26,
            height=26,
            corner_radius=13,
            fg_color="transparent",
            hover_color=("#E5E5EA", "#2C2C35"),
            command=self.toggle_always_on_top,
        )
        self.btn_pin.pack(side="right", padx=(2, 4))

        self._attach_tooltip(
            self.btn_pin,
            lambda: "Desafixar do topo (Sempre visível)" if self._always_on_top else "Fixar no topo (Sempre visível)",
        )
        self._attach_tooltip(
            self.btn_expand,
            lambda: "Retrair player" if self._is_expanded else "Expandir player",
        )
        self._attach_tooltip(self.btn_minimize, "Minimizar")
        self._attach_tooltip(self.btn_close, "Fechar Mini Player")

        # Independent Volume Slider (Compact)
        self.vol_scale = ctk.CTkSlider(
            self.actions_col,
            from_=0,
            to=100,
            number_of_steps=100,
            width=70,
            height=12,
            corner_radius=6,
            progress_color="#FA243C",
            button_color=("#1C1C1E", "#FFFFFF"),
            button_hover_color="#FA243C",
            button_length=10,
            command=self.on_volume_change,
        )
        self.vol_scale.set(self._current_vol)
        self.vol_scale.pack(side="right", padx=(2, 2))

        # Volume Mute Icon button
        self.btn_mute = ctk.CTkButton(
            self.actions_col,
            text="",
            image=self.icon_muted if self._is_muted else self.icon_speaker,
            width=24,
            height=24,
            corner_radius=12,
            fg_color="transparent",
            hover_color=("#E5E5EA", "#2C2C35"),
            command=self.on_mute,
        )
        self.btn_mute.pack(side="right", padx=(2, 2))

        # Center Controls: Prev, Play/Pause, Next
        self.ctrl_compact = ctk.CTkFrame(self.pill_bar, fg_color="transparent")
        self.ctrl_compact.pack(side="right", padx=(4, 10))

        self.btn_prev = ctk.CTkButton(
            self.ctrl_compact,
            text="",
            image=self.icon_prev,
            width=30,
            height=30,
            corner_radius=15,
            fg_color="transparent",
            hover_color=("#E5E5EA", "#2C2C35"),
            command=self.on_prev,
        )
        self.btn_prev.pack(side="left", padx=1)

        self.btn_playpause = ctk.CTkButton(
            self.ctrl_compact,
            text="",
            image=self.icon_pause,
            width=34,
            height=34,
            corner_radius=17,
            fg_color="#FA243C",
            hover_color="#E01A31",
            command=self.on_playpause,
        )
        self.btn_playpause.pack(side="left", padx=2)

        self.btn_next = ctk.CTkButton(
            self.ctrl_compact,
            text="",
            image=self.icon_next,
            width=30,
            height=30,
            corner_radius=15,
            fg_color="transparent",
            hover_color=("#E5E5EA", "#2C2C35"),
            command=self.on_next,
        )
        self.btn_next.pack(side="left", padx=1)

        # Title & Artist Column (Packed LAST with expand=True to take middle remaining space)
        self.info_col = ctk.CTkFrame(self.pill_bar, fg_color="transparent")
        self.info_col.pack(side="left", fill="both", expand=True)

        self.lbl_title = ctk.CTkLabel(
            self.info_col,
            text="Aguardando música...",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=("#1C1C1E", "#FAFAFC"),
            anchor="w",
        )
        self.lbl_title.pack(fill="x")

        self.lbl_artist = ctk.CTkLabel(
            self.info_col,
            text="Conecte seu iPhone",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=("#8E8E93", "#A1A1AA"),
            anchor="w",
        )
        self.lbl_artist.pack(fill="x")

        # ====================================================================
        # 2. EXPANDED CONTENT AREA (Scrubber, Big Cover Art)
        # ====================================================================
        self.expanded_frame = ctk.CTkFrame(self.container, fg_color="transparent")

        # Large Album Cover
        self.lbl_large_cover = ctk.CTkLabel(self.expanded_frame, text="", width=125, height=125)
        self.lbl_large_cover.pack(side="left", padx=(10, 14), pady=6)

        # Scrubber & Extended Details Column
        self.exp_details = ctk.CTkFrame(self.expanded_frame, fg_color="transparent")
        self.exp_details.pack(side="left", fill="both", expand=True, padx=(0, 10), pady=6)

        # Title and Artist inside expanded area
        self.lbl_exp_title = ctk.CTkLabel(
            self.exp_details,
            text="Aguardando música...",
            font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
            text_color=("#1C1C1E", "#FAFAFC"),
            anchor="w",
        )
        self.lbl_exp_title.pack(fill="x")

        self.lbl_exp_artist = ctk.CTkLabel(
            self.exp_details,
            text="Conecte seu iPhone via AirPlay",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=("#8E8E93", "#A1A1AA"),
            anchor="w",
        )
        self.lbl_exp_artist.pack(fill="x", pady=(1, 6))

        # Scrubber Progress Bar & Timestamps
        self.scrub_container = ctk.CTkFrame(self.exp_details, fg_color="transparent")
        self.scrub_container.pack(fill="x", pady=(2, 4))

        self.scrub_bar = ctk.CTkProgressBar(
            self.scrub_container,
            height=4,
            corner_radius=2,
            fg_color=("#E5E5EA", "#2E2E38"),
            progress_color="#FA243C",
        )
        self.scrub_bar.set(0.0)
        self.scrub_bar.pack(fill="x", pady=(0, 2))

        self.time_row = ctk.CTkFrame(self.scrub_container, fg_color="transparent")
        self.time_row.pack(fill="x")
        self.lbl_tcur = ctk.CTkLabel(self.time_row, text="0:00", font=ctk.CTkFont(size=9), text_color="#8E8E93")
        self.lbl_tcur.pack(side="left")
        self.lbl_trem = ctk.CTkLabel(self.time_row, text="--:--", font=ctk.CTkFont(size=9), text_color="#8E8E93")
        self.lbl_trem.pack(side="right")

        # Independent Volume Details in Expanded Mode
        self.vol_exp_row = ctk.CTkFrame(self.exp_details, fg_color="transparent")
        self.vol_exp_row.pack(fill="x", pady=(6, 0))

        self.lbl_vol_icon = ctk.CTkLabel(
            self.vol_exp_row,
            text="",
            image=self.icon_muted if self._is_muted else self.icon_speaker,
        )
        self.lbl_vol_icon.pack(side="left", padx=(0, 6))

        self.vol_scale_exp = ctk.CTkSlider(
            self.vol_exp_row,
            from_=0,
            to=100,
            number_of_steps=100,
            height=12,
            corner_radius=6,
            progress_color="#FA243C",
            button_color=("#1C1C1E", "#FFFFFF"),
            button_hover_color="#FA243C",
            command=self.on_volume_change,
        )
        self.vol_scale_exp.set(self._current_vol)
        self.vol_scale_exp.pack(side="left", fill="x", expand=True)

        self.lbl_vol_pct = ctk.CTkLabel(
            self.vol_exp_row,
            text=f"{self._current_vol}%",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color="#8E8E93",
            width=36,
        )
        self.lbl_vol_pct.pack(side="left", padx=(4, 0))

        # Non-blocking hardware SetWindowPos dragging (eliminates flicker & modal-loop races)
        def start_drag(event):
            self._dragging = True
            self._drag_start_x = event.x_root - self.root.winfo_x()
            self._drag_start_y = event.y_root - self.root.winfo_y()

        def do_drag(event):
            if not self._dragging:
                return
            x = int(event.x_root - self._drag_start_x)
            y = int(event.y_root - self._drag_start_y)
            if sys.platform == "win32" and _USER32 is not None:
                hwnd = self._get_top_hwnd()
                if hwnd:
                    SWP_NOSIZE = 0x0001
                    SWP_NOZORDER = 0x0004
                    SWP_NOACTIVATE = 0x0010
                    _USER32.SetWindowPos(hwnd, 0, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
                    return
            self.root.geometry(f"+{x}+{y}")

        def stop_drag(_event):
            if self._dragging:
                self._dragging = False
                self._save_geometry()

        for widget in (
            self.container,
            self.pill_bar,
            self.lbl_thumb,
            self.info_col,
            self.lbl_title,
            self.lbl_artist,
            self.lbl_header,
            self.expanded_frame,
            self.lbl_large_cover,
            self.exp_details,
            self.lbl_exp_title,
            self.lbl_exp_artist,
        ):
            widget.bind("<Button-1>", start_drag)
            widget.bind("<B1-Motion>", do_drag)
            widget.bind("<ButtonRelease-1>", stop_drag)

        # Initial cover rendering
        self._update_cover_image(is_active=False)

        # Apply expansion state
        if self._is_expanded:
            self._apply_expanded_view()
        else:
            self._apply_collapsed_view()

    def toggle_expand(self) -> None:
        """Toggles between compact capsule pill and expanded card view."""
        self._is_expanded = not self._is_expanded
        if self._is_expanded:
            self._apply_expanded_view()
        else:
            self._apply_collapsed_view()
        self._save_geometry()

    def _apply_collapsed_view(self) -> None:
        if hasattr(self, "lbl_header"):
            self.lbl_header.pack_forget()
        self.expanded_frame.pack_forget()
        self.btn_expand.configure(image=self.icon_chevron_down)
        self.root.geometry(f"{self.WINDOW_WIDTH}x{self.HEIGHT_COLLAPSED}")

        # Restore compact thumbnail and volume controls in top pill bar
        if hasattr(self, "lbl_thumb") and not getattr(self, "_compact_thumb_packed", True):
            self.lbl_thumb.pack(side="left", padx=(0, 10))
            self._compact_thumb_packed = True
        if hasattr(self, "vol_scale") and not getattr(self, "_compact_vol_packed", False):
            self.vol_scale.pack(side="right", padx=(2, 2))
            if hasattr(self, "btn_mute"):
                self.btn_mute.pack(side="right", padx=(2, 2))
            self._compact_vol_packed = True
        if hasattr(self, "info_col") and not getattr(self, "_compact_info_packed", True):
            self.info_col.pack(side="left", fill="both", expand=True)
            self._compact_info_packed = True

    def _apply_expanded_view(self) -> None:
        # Hide compact-only elements: duplicate thumbnail, duplicate title, duplicate volume
        if hasattr(self, "lbl_thumb"):
            self.lbl_thumb.pack_forget()
            self._compact_thumb_packed = False
        if hasattr(self, "info_col"):
            self.info_col.pack_forget()
            self._compact_info_packed = False
        if hasattr(self, "vol_scale"):
            try:
                self.vol_scale.pack_forget()
            except Exception:
                pass
        if hasattr(self, "btn_mute"):
            try:
                self.btn_mute.pack_forget()
            except Exception:
                pass
        self._compact_vol_packed = False

        if hasattr(self, "lbl_header"):
            self.lbl_header.pack(side="left", padx=(4, 0))

        self.expanded_frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.btn_expand.configure(image=self.icon_chevron_up)
        self.root.geometry(f"{self.WINDOW_WIDTH}x{self.HEIGHT_EXPANDED}")

    def _apply_cover_pil(self, img: Optional[Image.Image], source: str, track_hash: str, is_active: bool) -> None:
        """Renders either a real PIL cover or the active/idle gradient placeholder."""
        if img is not None:
            thumb_pil = render_rounded_cover(img, size=40, radius=8)
            large_pil = render_rounded_cover(img, size=125, radius=14)
        else:
            thumb_pil = generate_gradient_placeholder(size=40, radius=8, is_active=is_active)
            large_pil = generate_gradient_placeholder(size=125, radius=14, is_active=is_active)

        self._ctk_thumb = ctk.CTkImage(light_image=thumb_pil, dark_image=thumb_pil, size=(40, 40))
        self.lbl_thumb.configure(image=self._ctk_thumb)

        self._ctk_large = ctk.CTkImage(light_image=large_pil, dark_image=large_pil, size=(125, 125))
        self.lbl_large_cover.configure(image=self._ctk_large)

        self._cached_cover_source = source
        self._cached_cover_hash = track_hash

    def _lookup_itunes_cover(self, track_hash: str, title: str, artist: str, album: str) -> None:
        """Fetches album artwork asynchronously via iTunes Search API when AirPlay sends no art."""
        try:
            art = fetch_itunes_artwork(title=title, artist=artist, album=album)
            self._itunes_cache[track_hash] = art
            if art is not None and self._is_running:
                def _apply_if_current():
                    if (
                        self._current_track_hash == track_hash
                        and not self._is_track_empty
                        and self._cached_cover_source != "file"
                    ):
                        self._apply_cover_pil(art, source="itunes", track_hash=track_hash, is_active=True)
                self._schedule_ui(_apply_if_current)
        finally:
            self._itunes_inflight.discard(track_hash)

    def _update_cover_image(
        self,
        is_active: bool = False,
        track_hash: str = "",
        title: str = "",
        artist: str = "",
        album: str = "",
    ) -> None:
        """Loads valid AirPlay cover art, falls back to iTunes Search, or displays gradient placeholder."""
        if not is_active:
            self._cover_signature = None
            if self._cached_cover_source != "placeholder_idle":
                self._apply_cover_pil(None, source="placeholder_idle", track_hash="", is_active=False)
            return

        # 1. Prefer real cover image written by UxPlay (-ca), ignoring 1x1 dummy PNGs.
        if os.path.isfile(self.cover_path):
            try:
                st = os.stat(self.cover_path)
                sig = (st.st_mtime, st.st_size)
                if sig == self._cover_signature and self._cached_cover_source == "file":
                    return
                if sig != self._cover_signature:
                    with Image.open(self.cover_path) as loaded:
                        if is_valid_cover_image(loaded):
                            self._cover_signature = sig
                            self._apply_cover_pil(loaded.copy(), source="file", track_hash=track_hash, is_active=True)
                            return
                        # Dummy 1x1 PNG from UxPlay: record signature so we don't re-open every tick
                        self._cover_signature = sig
            except Exception:
                pass

        # 2. Check cached online artwork fallback for the current track
        if track_hash and track_hash in self._itunes_cache:
            cached_art = self._itunes_cache[track_hash]
            if cached_art is not None:
                if self._cached_cover_source != "itunes" or self._cached_cover_hash != track_hash:
                    self._apply_cover_pil(cached_art, source="itunes", track_hash=track_hash, is_active=True)
                return
        elif track_hash and title and track_hash not in self._itunes_inflight:
            self._itunes_inflight.add(track_hash)
            threading.Thread(
                target=self._lookup_itunes_cover,
                args=(track_hash, title, artist, album),
                daemon=True,
                name="MiniPlayer-ArtworkLookup",
            ).start()

        # 3. Active gradient placeholder (only re-render if not already showing for this track)
        if self._cached_cover_source != "placeholder_active" or self._cached_cover_hash != track_hash:
            self._apply_cover_pil(None, source="placeholder_active", track_hash=track_hash, is_active=True)

    def toggle_always_on_top(self) -> None:
        self._always_on_top = not self._always_on_top
        self.root.attributes("-topmost", self._always_on_top)
        self.btn_pin.configure(image=self.icon_pin_active if self._always_on_top else self.icon_pin)
        self._save_geometry()

    def _update_playback_button_state(self) -> None:
        if self._is_paused:
            self.btn_playpause.configure(image=self.icon_play, fg_color="#16A34A", hover_color="#15803D")
        else:
            self.btn_playpause.configure(image=self.icon_pause, fg_color="#FA243C", hover_color="#E01A31")

    def _publish_local_playback_state(self, action: str) -> None:
        """Persists UI/hotkey state changes to shared playback_state.json."""
        try:
            state = update_playback_state(
                self.playback_state_path,
                connected=self._is_connected or os.path.isfile(self.dacp_path),
                is_paused=self._is_paused,
                is_muted=self._is_muted,
                elapsed_sec=self._progress_elapsed,
                duration_sec=self._progress_total,
                progress_updated_at=time.time(),
                last_action=action,
                increment_seq=True,
                source="mini_player",
            )
            self._last_action_seq = int(state.get("action_seq", self._last_action_seq) or self._last_action_seq)
        except Exception:
            pass

    def _show_transient_track_status(self, text: str, duration: float = 1.8) -> None:
        self._transient_status_text = text
        self._transient_status_until = time.time() + duration
        self.lbl_title.configure(text=text)
        self.lbl_exp_title.configure(text=text)

    def on_playpause(self) -> None:
        self._is_paused = not self._is_paused
        self._local_pause_override_until = time.time() + 1.2
        self._update_playback_button_state()
        self._render_progress_ui()
        action = "pause" if self._is_paused else "play"
        self._publish_local_playback_state(action)
        threading.Thread(target=lambda: dispatch_remote_action(action), daemon=True).start()

    def on_next(self) -> None:
        self._show_transient_track_status("⏭ Próxima Faixa...")
        self._progress_elapsed = 0.0
        self._progress_total = None
        self._is_paused = False
        self._update_playback_button_state()
        self._render_progress_ui()
        self._publish_local_playback_state("nextitem")
        threading.Thread(target=lambda: dispatch_remote_action("nextitem"), daemon=True).start()

    def on_prev(self) -> None:
        self._show_transient_track_status("⏮ Faixa Anterior...")
        self._progress_elapsed = 0.0
        self._progress_total = None
        self._is_paused = False
        self._update_playback_button_state()
        self._render_progress_ui()
        self._publish_local_playback_state("previtem")
        def _dispatch():
            dispatch_remote_action("previtem")
            dispatch_remote_action("previtem")
        threading.Thread(target=_dispatch, daemon=True).start()

    def on_mute(self) -> None:
        self._is_muted = not self._is_muted
        if self._is_muted:
            self.btn_mute.configure(image=self.icon_muted)
            self.lbl_vol_icon.configure(image=self.icon_muted)
            self._write_independent_volume(0.0)
        else:
            self.btn_mute.configure(image=self.icon_speaker)
            self.lbl_vol_icon.configure(image=self.icon_speaker)
            self._write_independent_volume(self._current_vol / 100.0)
        try:
            update_playback_state(self.playback_state_path, is_muted=self._is_muted)
        except Exception:
            pass

    def on_volume_change(self, val: float) -> None:
        new_vol = int(float(val))
        self._current_vol = new_vol
        ratio = max(0.0, min(1.0, new_vol / 100.0))

        # Sync both sliders
        if hasattr(self, "vol_scale"):
            self.vol_scale.set(new_vol)
        if hasattr(self, "vol_scale_exp"):
            self.vol_scale_exp.set(new_vol)
        if hasattr(self, "lbl_vol_pct"):
            self.lbl_vol_pct.configure(text=f"{new_vol}%")

        if self._is_muted and new_vol > 0:
            self._is_muted = False
            self.btn_mute.configure(image=self.icon_speaker)
            self.lbl_vol_icon.configure(image=self.icon_speaker)

        self._write_independent_volume(ratio)

    def _apply_wasapi_volume_async(self, ratio: float, muted: bool) -> None:
        """Queues a coalesced WASAPI ISimpleAudioVolume update for uxplay.exe."""
        with self._vol_lock:
            self._vol_pending = (max(0.0, min(1.0, float(ratio))), bool(muted))
            if self._vol_worker_running:
                return
            self._vol_worker_running = True

        def _worker():
            while True:
                with self._vol_lock:
                    pending = self._vol_pending
                    self._vol_pending = None
                    if pending is None:
                        self._vol_worker_running = False
                        return
                lvl, is_muted = pending
                try:
                    set_uxplay_volume(lvl, muted=is_muted, target_pid=self._uxplay_pid)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True, name="MiniPlayer-WasapiVolume").start()

    def _write_independent_volume(self, ratio: float) -> None:
        """Persists volume ratio and applies it exclusively to uxplay.exe via WASAPI."""
        self._apply_wasapi_volume_async(ratio, self._is_muted)
        try:
            tmp = f"{self.volume_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(f"{ratio:.3f}\n")
            os.replace(tmp, self.volume_path)
        except Exception:
            pass

    def _show_pin(self, pin: str) -> None:
        if self._current_pin != pin:
            self._current_pin = pin
            self.lbl_pin.configure(text=f"🔑 PIN de Pareamento: {pin}")
            self.pin_frame.pack(fill="x", before=self.pill_bar, padx=12, pady=(6, 0))
            h = (self.HEIGHT_EXPANDED if self._is_expanded else self.HEIGHT_COLLAPSED) + 35
            self.root.geometry(f"{self.WINDOW_WIDTH}x{h}")

    def _hide_pin(self) -> None:
        if self._current_pin is not None:
            self._current_pin = None
            self.pin_frame.pack_forget()
            h = self.HEIGHT_EXPANDED if self._is_expanded else self.HEIGHT_COLLAPSED
            self.root.geometry(f"{self.WINDOW_WIDTH}x{h}")

    def _render_progress_ui(self) -> None:
        """Updates progress bar and time labels from current elapsed/total values."""
        if self._is_track_empty or not self._is_connected or self._progress_elapsed is None:
            self.scrub_bar.set(0.0)
            self.lbl_tcur.configure(text="0:00")
            self.lbl_trem.configure(text="--:--")
            return

        elapsed_int = max(0, int(self._progress_elapsed))
        m, s = divmod(elapsed_int, 60)
        self.lbl_tcur.configure(text=f"{m}:{s:02d}")

        if self._progress_total is not None and self._progress_total > 0:
            total_int = int(self._progress_total)
            ratio = min(1.0, elapsed_int / max(1, total_int))
            rem = max(0, total_int - elapsed_int)
            rm, rs = divmod(rem, 60)
            self.scrub_bar.set(ratio)
            self.lbl_trem.configure(text=f"-{rm}:{rs:02d}")
        else:
            self.scrub_bar.set(0.0)
            self.lbl_trem.configure(text="--:--")

    def _tick_progress(self) -> None:
        """Main-thread 1-second progress tick (avoids cross-thread race with _is_paused)."""
        if not self._is_running:
            return
        if self._is_connected and not self._is_paused and not self._is_track_empty:
            if self._progress_elapsed is None:
                self._progress_elapsed = 0.0
            else:
                self._progress_elapsed += 1.0

            if self._progress_total is not None and self._progress_total > 0:
                self._progress_elapsed = min(self._progress_elapsed, self._progress_total)

            self._render_progress_ui()

        try:
            self._progress_after_id = self.root.after(1000, self._tick_progress)
        except Exception:
            self._progress_after_id = None

    def _start_progress_timer(self) -> None:
        """Schedules the main-thread 1-second progress timer."""
        if self._progress_after_id is None and self._is_running:
            try:
                self._progress_after_id = self.root.after(1000, self._tick_progress)
            except Exception:
                pass

    def _apply_playback_state(self, state: dict) -> None:
        """Applies shared playback_state.json updates from Tray App media keys and UxPlay."""
        if not isinstance(state, dict):
            return

        new_pid = state.get("uxplay_pid")
        if new_pid and int(new_pid) != self._uxplay_pid:
            self._uxplay_pid = int(new_pid)
            self._apply_wasapi_volume_async(0.0 if self._is_muted else self._current_vol / 100.0, self._is_muted)

        src = state.get("source", "")
        last_act = state.get("last_action", "")
        paused = bool(state.get("is_paused", False))

        # Protect recent local UI pause/play toggle from stale trailing UxPlay updates
        ignore_uxplay_flip = (
            src == "uxplay"
            and time.time() < self._local_pause_override_until
            and last_act not in ("pause", "silence_pause", "audio_active")
        )

        if not ignore_uxplay_flip and paused != self._is_paused:
            self._is_paused = paused
            self._update_playback_button_state()
            self._render_progress_ui()

        seq = int(state.get("action_seq", 0) or 0)
        if seq != self._last_action_seq:
            self._last_action_seq = seq
            if src == "media_key":
                self._local_pause_override_until = time.time() + 1.2
                if last_act == "nextitem":
                    self._show_transient_track_status("⏭ Próxima Faixa...")
                    self._progress_elapsed = 0.0
                    self._progress_total = None
                    self._render_progress_ui()
                elif last_act == "previtem":
                    self._show_transient_track_status("⏮ Faixa Anterior...")
                    self._progress_elapsed = 0.0
                    self._progress_total = None
                    self._render_progress_ui()

        elapsed_val = state.get("elapsed_sec")
        duration_val = state.get("duration_sec")
        if src == "uxplay" and elapsed_val is not None:
            effective_paused = self._is_paused if ignore_uxplay_flip else paused
            new_elapsed = max(0.0, float(elapsed_val))
            if not effective_paused:
                updated_at = float(state.get("progress_updated_at") or 0.0)
                if updated_at > 0:
                    new_elapsed += max(0.0, time.time() - updated_at)
            new_total = float(duration_val) if (duration_val is not None and float(duration_val) > 0) else None
            if new_total is not None:
                new_elapsed = min(new_elapsed, new_total)
            self._progress_elapsed = new_elapsed
            self._progress_total = new_total
            self._render_progress_ui()

    def _start_background_polling(self) -> None:
        def poll():
            tick_count = 0
            while self._is_running and not self._stop_event.wait(0.25):
                # Fast poll (every 250ms): shared playback_state.json for responsive media keys & pause sync
                pb_state = read_playback_state(self.playback_state_path)
                self._schedule_ui(self._apply_playback_state, pb_state)

                tick_count = (tick_count + 1) % 4
                if tick_count != 1:
                    continue

                # 1. PIN file
                if os.path.isfile(self.pin_path):
                    try:
                        with open(self.pin_path, "r", encoding="utf-8", errors="ignore") as pf:
                            pin_val = pf.read().strip()
                        if pin_val:
                            self._schedule_ui(self._show_pin, pin_val)
                        else:
                            self._schedule_ui(self._hide_pin)
                    except Exception:
                        pass
                else:
                    self._schedule_ui(self._hide_pin)

                # 2. Metadata file
                title = ""
                artist = ""
                album = ""
                if os.path.isfile(self.metadata_path):
                    try:
                        with open(self.metadata_path, "r", encoding="utf-8", errors="ignore") as f:
                            raw = f.read()
                        meta = {}
                        for line in raw.replace("\x00", "").splitlines():
                            line_s = line.strip()
                            if ":" in line_s:
                                k, v = line_s.split(":", 1)
                                meta[k.strip().lower()] = v.strip()
                        title = meta.get("title", "")
                        artist = meta.get("artist", "")
                        album = meta.get("album", "")
                        if not title and not artist:
                            lines = [l.strip() for l in raw.replace("\x00", "").splitlines() if l.strip()]
                            if lines:
                                title = lines[0]
                                artist = lines[1] if len(lines) > 1 else ""
                    except Exception:
                        pass

                # 3. Connection detection
                has_active = bool(pb_state.get("connected")) or os.path.isfile(self.dacp_path)
                if not has_active:
                    ip, _ = get_client_connection_info()
                    if ip:
                        has_active = True

                self._schedule_ui(self._update_track_info, title, artist, album, has_active)

        threading.Thread(target=poll, daemon=True, name="MiniPlayer-Poller").start()

    def _update_track_info(self, title: str, artist: str, album: str, connected: bool) -> None:
        self._is_connected = connected
        track_hash = f"{title}_{artist}_{album}"
        if track_hash != self._current_track_hash:
            had_previous = bool(self._current_track_hash)
            self._current_track_hash = track_hash
            if had_previous or self._progress_elapsed is None:
                self._progress_elapsed = 0.0
                self._progress_total = None
            self._transient_status_until = 0.0

        self._update_playback_button_state()

        is_empty = not title or title.strip().lower() in ("no data", "none", "")
        self._is_track_empty = is_empty

        if is_empty:
            self._update_cover_image(is_active=False)
            self._render_progress_ui()
            if connected:
                self.lbl_title.configure(text="Dispositivo Conectado")
                self.lbl_artist.configure(text="Pronto para reproduzir")
                self.lbl_exp_title.configure(text="Dispositivo Conectado")
                self.lbl_exp_artist.configure(text="Pronto para reproduzir")
            else:
                self.lbl_title.configure(text="Aguardando música...")
                self.lbl_artist.configure(text="Conecte seu iPhone")
                self.lbl_exp_title.configure(text="Aguardando música...")
                self.lbl_exp_artist.configure(text="Conecte seu iPhone")
            return

        self._update_cover_image(
            is_active=True,
            track_hash=track_hash,
            title=title,
            artist=artist,
            album=album,
        )
        max_len = 34
        if time.time() < self._transient_status_until and self._transient_status_text:
            display_title = self._transient_status_text
        else:
            display_title = title if len(title) <= max_len else title[:max_len - 3] + "..."
        sub = f"{artist} — {album}" if album else artist
        display_artist = sub if len(sub) <= max_len else sub[:max_len - 3] + "..."

        self.lbl_title.configure(text=display_title)
        self.lbl_artist.configure(text=display_artist)
        self.lbl_exp_title.configure(text=display_title)
        self.lbl_exp_artist.configure(text=display_artist)
        self._render_progress_ui()


def main(argv: Optional[list] = None, managed_by_tray: Optional[bool] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--managed-by-tray", action="store_true", default=False)
    parsed, _ = parser.parse_known_args(argv)
    is_managed = bool(parsed.managed_by_tray if managed_by_tray is None else managed_by_tray)

    mutex_handle = None
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        from sonivelt.single_instance import (
            acquire_single_instance_mutex,
            focus_existing_window,
            release_single_instance_mutex,
        )

        mutex_handle = acquire_single_instance_mutex("Local\\SoniveltMiniPlayer")
        if mutex_handle is None:
            focus_existing_window("Sonivelt")
            return 0

    try:
        app = MiniAirPlayPlayer(managed_by_tray=is_managed)
        app.root.mainloop()
        return 0
    finally:
        if mutex_handle:
            release_single_instance_mutex(mutex_handle)


if __name__ == "__main__":
    sys.exit(main())
