"""In-memory dynamic status icons for Sonivelt Windows System Tray.

Generates antialiased, color-coded icons representing receiver states
(Stopped, Waiting, Connected, Playing) with multi-resolution DPI support
and LRU caching.
"""

from __future__ import annotations

import functools
from typing import Dict, Tuple, Union

from PIL import Image, ImageDraw

from sonivelt.engine.log_parser import ReceiverState

# Color specifications for each ReceiverState
# High contrast across both Windows 10/11 Dark Mode and Light Mode taskbars.
STATE_PALETTES: Dict[ReceiverState, Dict[str, Tuple[int, int, int, int]]] = {
    ReceiverState.STOPPED: {
        "fill": (100, 116, 139, 255),      # Slate Gray (#64748B)
        "outline": (71, 85, 105, 255),     # Dark Slate (#475569)
        "symbol": (248, 250, 252, 240),    # Off-white (#F8FAFC)
    },
    ReceiverState.WAITING: {
        "fill": (10, 132, 255, 255),       # Vibrant Apple Blue (#0A84FF)
        "outline": (0, 86, 179, 255),      # Navy Accent (#0056B3)
        "symbol": (255, 255, 255, 255),    # White
    },
    ReceiverState.CONNECTED: {
        "fill": (245, 158, 11, 255),       # Amber / Orange (#F59E0B)
        "outline": (217, 119, 6, 255),     # Dark Amber (#D97706)
        "symbol": (255, 255, 255, 255),    # White
    },
    ReceiverState.PLAYING: {
        "fill": (34, 197, 94, 255),        # Vivid Emerald Green (#22C55E)
        "outline": (22, 163, 74, 255),     # Dark Green (#16A34A)
        "symbol": (255, 255, 255, 255),    # White
    },
}


def normalize_state(state: Union[ReceiverState, str, None]) -> ReceiverState:
    """Normalizes an enum member or string representation to ReceiverState.

    Handles:
      - ReceiverState enum instances (e.g. ReceiverState.WAITING)
      - String enum member names (e.g. "WAITING", "waiting")
      - Portuguese display labels (e.g. "Aguardando conexão", "parado")
      - Invalid/None inputs (defaults safely to ReceiverState.STOPPED)
    """
    if isinstance(state, ReceiverState):
        return state
    if isinstance(state, str):
        cleaned = state.strip().lower()
        for member in ReceiverState:
            if cleaned == member.name.lower() or cleaned == member.value.lower():
                return member
    return ReceiverState.STOPPED


def _draw_icon_geometry(state: ReceiverState, size: Tuple[int, int]) -> Image.Image:
    """Draws an antialiased RGBA status icon using 4x supersampling."""
    scale = 4
    target_w = max(16, size[0])
    target_h = max(16, size[1])
    w, h = target_w * scale, target_h * scale

    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    margin = 4 * scale
    circle_box = (margin, margin, w - margin, h - margin)
    cx, cy = w / 2, h / 2

    palette = STATE_PALETTES.get(state, STATE_PALETTES[ReceiverState.STOPPED])
    draw.ellipse(circle_box, fill=palette["fill"], outline=palette["outline"], width=2 * scale)

    sym_color = palette["symbol"]

    if state == ReceiverState.STOPPED:
        # Centered stop square
        sq = 7 * scale
        draw.rectangle((cx - sq, cy - sq, cx + sq, cy + sq), fill=sym_color)

    elif state == ReceiverState.WAITING:
        # Broadcast pulse: center dot and concentric radio wave arcs
        dot_r = 3 * scale
        draw.ellipse((cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r), fill=sym_color)
        arc_box1 = (cx - 9 * scale, cy - 9 * scale, cx + 9 * scale, cy + 9 * scale)
        draw.arc(arc_box1, start=200, end=340, fill=sym_color, width=2 * scale)
        arc_box2 = (cx - 15 * scale, cy - 15 * scale, cx + 15 * scale, cy + 15 * scale)
        draw.arc(arc_box2, start=210, end=330, fill=sym_color, width=2 * scale)

    elif state == ReceiverState.CONNECTED:
        # Checkmark confirmation cue
        pts = [
            (cx - 8 * scale, cy),
            (cx - 2 * scale, cy + 6 * scale),
            (cx + 9 * scale, cy - 6 * scale),
        ]
        draw.line(pts, fill=sym_color, width=3 * scale, joint="curve")

    elif state == ReceiverState.PLAYING:
        # Right-facing play triangle
        tri = [
            (cx - 5 * scale, cy - 9 * scale),
            (cx - 5 * scale, cy + 9 * scale),
            (cx + 9 * scale, cy),
        ]
        draw.polygon(tri, fill=sym_color)

    return canvas.resize((target_w, target_h), resample=Image.Resampling.LANCZOS)


@functools.lru_cache(maxsize=32)
def _get_cached_icon(state: ReceiverState, width: int, height: int) -> Image.Image:
    """Internal LRU-cached icon generator."""
    return _draw_icon_geometry(state, (width, height))


def get_status_icon(
    state: Union[ReceiverState, str, None] = ReceiverState.STOPPED,
    size: Tuple[int, int] = (64, 64),
) -> Image.Image:
    """Returns a high-contrast, antialiased PIL RGBA status icon.

    Args:
        state: ReceiverState enum, Portuguese label, or status token string.
        size: Target dimensions in pixels (default: (64, 64)).

    Returns:
        PIL.Image.Image in RGBA format ready for pystray.
    """
    try:
        if size is None or not isinstance(size, (tuple, list)) or len(size) < 2:
            w, h = 64, 64
        else:
            w, h = int(size[0]), int(size[1])
            if w < 16 or h < 16:
                w, h = 64, 64
    except (TypeError, ValueError, IndexError):
        w, h = 64, 64

    normalized = normalize_state(state)
    return _get_cached_icon(normalized, w, h).copy()
