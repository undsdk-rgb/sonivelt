"""Abstract Receiver Engine Interface for Sonivelt Audio Receiver."""

from __future__ import annotations

import abc
import logging
import threading
from typing import Callable, List, Optional

from sonivelt.engine.log_parser import ReceiverState, StateChangeListener, StatusLogParser

logger = logging.getLogger(__name__)


class EngineError(Exception):
    """Base exception for all AirPlay receiver engine errors."""
    pass


class EngineStartError(EngineError):
    """Raised when an engine fails to start (e.g., port bound, binary missing)."""
    pass


class EngineStopError(EngineError):
    """Raised when an engine encounters a failure during stop."""
    pass


class BaseReceiverEngine(abc.ABC):
    """Abstract base class for all AirPlay audio receiver engines.

    Subclasses:
    - PythonReceiverEngine: Pure Python RAOP receiver (zeroconf + RTSP + WASAPI sounddevice).
    - UxPlayEngine: Subprocess wrapper around UxPlay (-vs 0 -as wasapisink).
    """

    def __init__(
        self,
        name: str = "Sonivelt",
        port: int = 5000,
        log_parser: Optional[StatusLogParser] = None,
    ):
        self.name: str = name
        self.port: int = port
        self.log_parser: StatusLogParser = log_parser or StatusLogParser(ReceiverState.STOPPED)
        self._is_running: bool = False
        self._on_status_change: Optional[Callable[[str], None]] = None
        self._lock: threading.RLock = threading.RLock()

    @property
    def current_state(self) -> ReceiverState:
        """Returns the current state of the receiver engine."""
        return self.log_parser.current_state

    @property
    def state_history(self) -> List[ReceiverState]:
        """Returns the state transition history."""
        return self.log_parser.history

    def set_status_callback(self, callback: Callable[[str], None]) -> None:
        """Sets callback invoked on status changes with status string (e.g. 'WAITING')."""
        self._on_status_change = callback

    def add_state_listener(self, callback: StateChangeListener) -> None:
        """Registers a listener for receiver state changes: callback(old_state, new_state)."""
        self.log_parser.add_listener(callback)

    def remove_state_listener(self, callback: StateChangeListener) -> None:
        """Removes a registered state change listener."""
        self.log_parser.remove_listener(callback)

    def _notify_status(self, status: str, detail: str = "") -> None:
        """Emits standardized protocol status messages and updates the state machine."""
        print(f"STATUS:{status}", flush=True)
        if detail:
            print(f"[AIRPLAY] {detail}", flush=True)
        self.log_parser.parse_line(f"STATUS:{status}")
        if self._on_status_change:
            try:
                self._on_status_change(status)
            except Exception as e:
                logger.warning("Status callback raised exception: %s", e)

    def emit_status(self, state: ReceiverState, detail: str = "") -> None:
        """Helper to emit status line using ReceiverState enum."""
        self._notify_status(state.name, detail)

    @abc.abstractmethod
    def start(self) -> bool:
        """Starts the receiver engine and begins listening for AirPlay connections."""
        pass

    @abc.abstractmethod
    def stop(self) -> bool:
        """Stops the receiver engine and releases all resources."""
        pass

    def is_alive(self) -> bool:
        """Returns True if the engine is active."""
        return self._is_running

    def is_running(self) -> bool:
        """Alias for is_alive."""
        return self._is_running

    def send_play_pause(self) -> bool:
        """Sends play/pause command to active client if supported by engine."""
        return False

    def update_device_name(self, new_name: str) -> None:
        """Updates the announced device name."""
        self.name = new_name

    def restart(self, name: Optional[str] = None, port: Optional[int] = None) -> bool:
        """Restarts the engine, optionally applying a new device name and/or port."""
        with self._lock:
            self.stop()
            if name is not None:
                self.name = name
            if port is not None:
                self.port = port
            return self.start()

    def __enter__(self) -> "BaseReceiverEngine":
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()


# Alias for backwards compatibility / explorer 2 references
BaseEngine = BaseReceiverEngine
