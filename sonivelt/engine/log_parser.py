"""Status log parser and state machine for AirPlay receiver engines.

Matches status events from:
1. Standard protocol status tokens (STATUS:WAITING, STATUS:CONNECTED, etc.)
2. Pure Python RAOP engine stdout ([AIRPLAY] Listening for connections, etc.)
3. UxPlay process stdout/stderr (raop_rtp_mirror listening, RTSP RECORD, etc.)
"""

from __future__ import annotations

import logging
import re
import threading
from enum import Enum
from typing import Callable, List, Optional, Tuple

logger = logging.getLogger(__name__)


class ReceiverState(Enum):
    """AirPlay receiver states with user-facing labels in Portuguese."""
    STOPPED = "Parado"
    WAITING = "Aguardando conexão"
    CONNECTED = "Conectado"
    PLAYING = "Reproduzindo"


# Type alias for state transition callback: (old_state, new_state) -> None
StateChangeListener = Callable[[ReceiverState, ReceiverState], None]


class StatusLogParser:
    """Thread-safe status log parser matching both pure-Python and UxPlay engine logs."""

    # Regex patterns matching status events in priority order
    PATTERNS: List[Tuple[re.Pattern, ReceiverState]] = [
        # Explicit protocol status tokens
        (re.compile(r"STATUS:\s*WAITING", re.IGNORECASE), ReceiverState.WAITING),
        (re.compile(r"STATUS:\s*CONNECTED", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"STATUS:\s*PLAYING", re.IGNORECASE), ReceiverState.PLAYING),
        (re.compile(r"STATUS:\s*PAUSED", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"STATUS:\s*STOPPED", re.IGNORECASE), ReceiverState.STOPPED),

        # Pure Python engine stdout patterns
        (re.compile(r"\[AIRPLAY\]\s*Listening for connections", re.IGNORECASE), ReceiverState.WAITING),
        (re.compile(r"\[AIRPLAY\]\s*Connection request from", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"\[AIRPLAY\]\s*Begin streaming audio", re.IGNORECASE), ReceiverState.PLAYING),
        (re.compile(r"\[AIRPLAY\]\s*Playback paused", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"\[AIRPLAY\]\s*Session terminated", re.IGNORECASE), ReceiverState.WAITING),

        # UxPlay standard log patterns
        (re.compile(r"raop_rtp_mirror.*listening", re.IGNORECASE), ReceiverState.WAITING),
        (re.compile(r"raop_rtp_listen.*bound to port", re.IGNORECASE), ReceiverState.WAITING),
        (re.compile(r"raop_rtp_mirror.*connection from", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"connection request from", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"Open connections:\s*[1-9]", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"RTSP ANNOUNCE received", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"RTSP RECORD received", re.IGNORECASE), ReceiverState.PLAYING),
        (re.compile(r"audio streaming started", re.IGNORECASE), ReceiverState.PLAYING),
        (re.compile(r"Audio Metadata", re.IGNORECASE), ReceiverState.PLAYING),
        (re.compile(r"audio progress", re.IGNORECASE), ReceiverState.PLAYING),
        (re.compile(r"audioFormat=", re.IGNORECASE), ReceiverState.PLAYING),
        (re.compile(r"http_handler_rate:\s*got\s+rate\s*=\s*0(?:\.0+)?\b", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"http_handler_rate:\s*got\s+rate\s*=\s*[1-9]\d*(?:\.\d+)?\b", re.IGNORECASE), ReceiverState.PLAYING),
        (re.compile(r"RTSP PAUSE received", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"(?:Flush with RTP-Info|raop_handler_flush|audio_flush|audio_renderer_flush)", re.IGNORECASE), ReceiverState.CONNECTED),
        (re.compile(r"RTSP TEARDOWN received", re.IGNORECASE), ReceiverState.WAITING),
        (re.compile(r"lost connection with client", re.IGNORECASE), ReceiverState.WAITING),
        (re.compile(r"Open connections:\s*0", re.IGNORECASE), ReceiverState.WAITING),
    ]

    def __init__(self, initial_state: ReceiverState = ReceiverState.STOPPED):
        self.state: ReceiverState = initial_state
        self._listeners: List[StateChangeListener] = []
        self._history: List[ReceiverState] = [initial_state]
        self._lock = threading.Lock()

    @property
    def current_state(self) -> ReceiverState:
        """Returns the current receiver state (thread-safe)."""
        with self._lock:
            return self.state

    @property
    def history(self) -> List[ReceiverState]:
        """Returns a copy of the state transition history (thread-safe)."""
        with self._lock:
            return list(self._history)

    def add_listener(self, callback: StateChangeListener) -> None:
        """Registers an observer callback: callback(old_state, new_state)."""
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: StateChangeListener) -> None:
        """Removes an observer callback."""
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def clear_listeners(self) -> None:
        """Clears all observer callbacks."""
        with self._lock:
            self._listeners.clear()

    def parse_line(self, line: str) -> Optional[ReceiverState]:
        """Parses a single stdout/stderr line and updates state if a transition occurs."""
        if not line or not isinstance(line, str):
            return None

        line_str = line.strip()
        if not line_str:
            return None

        matched_state = None
        for pattern, target_state in self.PATTERNS:
            if pattern.search(line_str):
                matched_state = target_state
                break

        if matched_state is not None:
            self._transition_to(matched_state)
            return matched_state

        return None

    def feed(self, text: str) -> List[ReceiverState]:
        """Feeds a multi-line text block, parsing line by line."""
        transitions: List[ReceiverState] = []
        for line in text.splitlines():
            res = self.parse_line(line)
            if res is not None:
                transitions.append(res)
        return transitions

    def reset(self, initial_state: ReceiverState = ReceiverState.STOPPED) -> None:
        """Resets the state machine to an initial state and clears history."""
        with self._lock:
            self.state = initial_state
            self._history = [initial_state]

    def _transition_to(self, new_state: ReceiverState) -> None:
        """Internal thread-safe transition with exception-isolated observer notification."""
        with self._lock:
            old_state = self.state
            if old_state == new_state:
                return  # Idempotent: no state change
            self.state = new_state
            self._history.append(new_state)
            listeners_copy = list(self._listeners)

        # Notify observers outside the lock with exception isolation
        for listener in listeners_copy:
            try:
                listener(old_state, new_state)
            except Exception as e:
                logger.warning("ReceiverState observer %r raised an exception: %s", listener, e)


_UXPLAY_PROGRESS_RE = re.compile(
    r"audio\s+progress\s*\(min:sec\):\s*(\d+):(\d{2});\s*remaining:\s*[-+]?\d+:\d{2};\s*track\s+length\s+(\d+)(?::(\d{2}))?",
    re.IGNORECASE,
)


def parse_uxplay_progress(line: str) -> Optional[Tuple[int, int]]:
    """Extracts (elapsed_seconds, total_seconds) from UxPlay's 'audio progress' log line."""
    if not line or not isinstance(line, str):
        return None
    match = _UXPLAY_PROGRESS_RE.search(line)
    if not match:
        return None
    el_m = int(match.group(1))
    el_s = int(match.group(2))
    elapsed = el_m * 60 + el_s
    if match.group(4) is not None:
        total = int(match.group(3)) * 60 + int(match.group(4))
    else:
        total = int(match.group(3))
    return elapsed, max(0, total)
