"""System Tray Application and Process Supervision for Sonivelt.

Supervises the receiver engine (start, stop, restart, dynamic rename),
manages the Windows system tray icon via pystray, provides a dynamic
Portuguese status menu, and syncs Windows autostart settings.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from typing import Optional, Union

import pystray

from sonivelt import autostart
from sonivelt.config import ConfigManager
from sonivelt.engine.base import BaseReceiverEngine
from sonivelt.engine.log_parser import ReceiverState
from sonivelt.playback_state import read_playback_state, reset_playback_state, update_playback_state
from sonivelt.receiver import create_engine
from sonivelt.tray.dialogs import prompt_device_name, validate_device_name
from sonivelt.tray.icons import get_status_icon, normalize_state

logger = logging.getLogger("sonivelt.tray")

_icon_instance_counter = itertools.count(1)


class AirPlayTrayApp:
    """Windows System Tray supervisor for the Sonivelt Audio Receiver."""

    def __init__(
        self,
        config_manager: Optional[ConfigManager] = None,
        engine: Optional[BaseReceiverEngine] = None,
        autostart_engine: bool = True,
        autostart_mini_player: bool = False,
    ):
        """Initializes the system tray application.

        Args:
            config_manager: Configuration manager instance (created if None).
            engine: Receiver engine instance (created via factory if None).
            autostart_engine: Whether to start the engine automatically on run().
            autostart_mini_player: Whether to open the floating Mini Player on run().
        """
        self._lock = threading.RLock()
        self._config = config_manager or ConfigManager()
        self._autostart_engine = autostart_engine
        self._autostart_mini_player = autostart_mini_player
        self._stop_event = threading.Event()
        self._listener_attached = False
        self._mini_player_proc = None

        if engine is not None:
            self._engine = engine
        else:
            self._engine = create_engine(
                name=self._config.device_name,
                port=self._config.port,
                engine_type=self._config.engine,
                pin=self._config.get("pin") if hasattr(self._config, "get") else None,
            )

        # Reflect current engine state if already initialized
        self._current_state: ReceiverState = getattr(
            self._engine, "current_state", ReceiverState.STOPPED
        )

        # Build pystray icon with dynamic menu
        self._icon: Optional[pystray.Icon] = self._create_tray_icon()
        self._media_hook = None
        self._media_hook_enabled = False

    @property
    def config(self) -> ConfigManager:
        """Returns the configuration manager."""
        return self._config

    @property
    def engine(self) -> BaseReceiverEngine:
        """Returns the supervised receiver engine."""
        return self._engine

    @property
    def icon(self) -> Optional[pystray.Icon]:
        """Returns the underlying pystray.Icon instance."""
        return self._icon

    @property
    def menu(self) -> Optional[pystray.Menu]:
        """Returns the dynamic pystray menu."""
        return self._icon.menu if self._icon else None

    @property
    def current_state(self) -> ReceiverState:
        """Returns the current receiver state."""
        with self._lock:
            return self._current_state

    @property
    def is_running(self) -> bool:
        """Returns True if the engine is currently running."""
        return bool(self._engine.is_running())

    def is_engine_running(self) -> bool:
        """Helper alias for is_running."""
        return self.is_running

    def is_autostart_enabled(self) -> bool:
        """Queries the Windows HKCU Run registry to check autostart status."""
        return autostart.is_autostart_enabled()

    def _get_tooltip_text(self) -> str:
        """Generates dynamic tooltip text for Windows taskbar notification area."""
        return (
            f"AirPlay Receiver — {self._current_state.value}\n"
            f"Dispositivo: {self._config.device_name}"
        )

    def _build_menu(self) -> pystray.Menu:
        """Builds the dynamic 7-element pystray menu."""
        return pystray.Menu(
            # Item 0: Status display header (disabled/unclickable)
            pystray.MenuItem(
                lambda item: f"Status: {self.current_state.value}",
                action=None,
                enabled=False,
            ),
            # Item 1: Start / Stop toggle action
            pystray.MenuItem(
                lambda item: "Parar Receptor" if self.is_running else "Iniciar Receptor",
                action=lambda icon, item: self.toggle_engine(),
            ),
            # Item 2: Restart action
            pystray.MenuItem(
                "Reiniciar Receptor",
                action=lambda icon, item: self.restart_engine(),
            ),
            # Item 3: Rename device modal dialog action
            pystray.MenuItem(
                "Alterar Nome do Dispositivo...",
                action=lambda icon, item: self.change_device_name(blocking=False),
            ),
            # Item 4: Start with Windows toggle action
            pystray.MenuItem(
                "Iniciar com o Windows",
                action=lambda icon, item: self.toggle_autostart(),
                checked=lambda item: self.is_autostart_enabled(),
            ),
            # Item 5: Open Mini Player
            pystray.MenuItem(
                "Abrir Mini Player",
                action=lambda icon, item: self.open_mini_player(),
            ),
            # Item 6: Separator
            pystray.Menu.SEPARATOR,
            # Item 7: Exit action
            pystray.MenuItem(
                "Sair",
                action=lambda icon, item: self.stop(),
            ),
        )

    def _create_tray_icon(self) -> pystray.Icon:
        """Creates the pystray.Icon instance."""
        instance_id = next(_icon_instance_counter)
        return pystray.Icon(
            name=f"Sonivelt_{instance_id}",
            icon=get_status_icon(self._current_state),
            title=self._get_tooltip_text(),
            menu=self._build_menu(),
        )

    def _update_menu(self) -> None:
        """Safely updates menu state in pystray if visible."""
        if self._icon is not None and getattr(self._icon, "visible", False):
            try:
                self._icon.update_menu()
            except Exception as e:
                logger.debug("pystray update_menu ignored: %s", e)

    def _on_engine_state_change(
        self, old_state: ReceiverState, new_state: ReceiverState
    ) -> None:
        """Callback invoked by the engine's log parser when state changes."""
        self.update_status(new_state)

    def update_status(
        self, state: Union[ReceiverState, str], detail: str = ""
    ) -> None:
        """Thread-safe update of tray icon, tooltip, and menu state.

        Args:
            state: ReceiverState enum or string representation.
            detail: Optional detail message.
        """
        norm_state = normalize_state(state)
        with self._lock:
            self._current_state = norm_state
            if self._icon is not None:
                try:
                    self._icon.icon = get_status_icon(norm_state)
                except Exception as e:
                    logger.debug("Failed to update icon image: %s", e)
                try:
                    self._icon.title = self._get_tooltip_text()
                except Exception as e:
                    logger.debug("Failed to update icon title: %s", e)
                self._update_menu()
            self._sync_media_key_hook_for_state(norm_state)

    def start_engine(self) -> bool:
        """Starts the receiver engine."""
        with self._lock:
            if self._engine.is_running():
                return True
            try:
                success = self._engine.start()
                if success:
                    self.update_status(getattr(self._engine, "current_state", ReceiverState.WAITING))
                return success
            except Exception as e:
                logger.error("Failed to start receiver engine: %s", e)
                return False

    def stop_engine(self) -> bool:
        """Stops the receiver engine."""
        with self._lock:
            try:
                success = self._engine.stop()
                self.update_status(ReceiverState.STOPPED)
                return success
            except Exception as e:
                logger.error("Failed to stop receiver engine: %s", e)
                return False

    def toggle_playback(self) -> bool:
        """Sends a play/pause toggle command to the active AirPlay client via DACP."""
        with self._lock:
            if hasattr(self._engine, "send_play_pause"):
                return bool(self._engine.send_play_pause())
            return False

    def toggle_engine(self) -> None:
        """Toggles engine state between running and stopped."""
        if self.is_running:
            self.stop_engine()
        else:
            self.start_engine()

    def restart_engine(self) -> bool:
        """Restarts the receiver engine and refreshes mDNS announcement."""
        with self._lock:
            try:
                success = self._engine.restart()
                if success:
                    self.update_status(getattr(self._engine, "current_state", ReceiverState.WAITING))
                return success
            except Exception as e:
                logger.error("Failed to restart receiver engine: %s", e)
                return False

    def change_device_name(
        self,
        new_name: Optional[str] = None,
        blocking: bool = True,
    ) -> bool:
        """Changes the device name in configuration and active engine.

        Args:
            new_name: Explicit new name, or None to prompt the modal dialog.
            blocking: If False and new_name is None, spawns the prompt in a background thread.

        Returns:
            True if device name was changed, False otherwise.
        """
        if new_name is None and not blocking:
            t = threading.Thread(
                target=self.change_device_name,
                kwargs={"new_name": None, "blocking": True},
                daemon=True,
                name="AirPlay-RenameAction",
            )
            t.start()
            return True

        if new_name is None:
            new_name = prompt_device_name(current_name=self._config.device_name)

        if not new_name:
            return False

        is_valid, sanitized, _ = validate_device_name(new_name, clamp=False)
        if not is_valid:
            return False

        with self._lock:
            # 1. Update config file atomically
            self._config.set_device_name(sanitized)

            # 2. Update active engine without dropping socket/connection
            try:
                self._engine.update_device_name(sanitized)
            except Exception as e:
                logger.warning("Failed to update active engine device name: %s", e)

            # 3. Refresh tooltip and menu
            if self._icon is not None:
                try:
                    self._icon.title = self._get_tooltip_text()
                except Exception:
                    pass
                self._update_menu()

        return True

    def toggle_autostart(self) -> bool:
        """Toggles the Windows HKCU Run registry autostart entry and config."""
        with self._lock:
            target = not self.is_autostart_enabled()
            try:
                autostart.toggle_autostart(target)
                self._config.set_autostart(target)
            except Exception as e:
                logger.error("Failed to toggle autostart: %s", e)
            self._update_menu()
            return self.is_autostart_enabled()

    def open_mini_player(self) -> bool:
        """Launches the floating Mini Player in a background process."""
        import os
        import subprocess
        import sys
        from sonivelt.paths import is_frozen
        from sonivelt.single_instance import focus_existing_window

        with self._lock:
            if self._mini_player_proc is not None and self._mini_player_proc.poll() is None:
                focus_existing_window("Sonivelt")
                return True

        CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
        if is_frozen():
            try:
                proc = subprocess.Popen(
                    [sys.executable, "--mini-player", "--managed-by-tray"],
                    creationflags=CREATE_NO_WINDOW,
                )
                with self._lock:
                    self._mini_player_proc = proc
                return True
            except Exception as e:
                logger.error("Failed to launch Mini Player: %s", e)
                return False

        script_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "media_controller.py")
        )
        if not os.path.isfile(script_path):
            logger.warning("Mini Player script not found at %s", script_path)
            return False

        python_exe = sys.executable
        if sys.platform == "win32" and python_exe.lower().endswith("python.exe"):
            pythonw = python_exe[:-10] + "pythonw.exe"
            if os.path.isfile(pythonw):
                python_exe = pythonw

        try:
            proc = subprocess.Popen(
                [python_exe, script_path, "--managed-by-tray"],
                creationflags=CREATE_NO_WINDOW,
            )
            with self._lock:
                self._mini_player_proc = proc
            return True
        except Exception as e:
            logger.error("Failed to launch Mini Player: %s", e)
            return False

    def _sync_media_key_hook_for_state(self, state: ReceiverState) -> None:
        """Registers global media hotkeys only while an AirPlay client is connected."""
        if not self._media_hook_enabled or self._media_hook is None:
            return
        should_listen = self.is_running and state in (ReceiverState.CONNECTED, ReceiverState.PLAYING)
        try:
            if should_listen:
                if not self._media_hook.is_running():
                    self._media_hook.start()
            else:
                if self._media_hook.is_running():
                    self._media_hook.stop()
        except Exception as e:
            logger.debug("Failed to sync media key hook state: %s", e)

    def _start_active_connection_monitor(self) -> None:
        """Monitors network socket and DACP file to ensure state stays in sync."""
        def monitor():
            import os
            from sonivelt.paths import get_run_dir
            dacp_path = os.path.join(get_run_dir(), "client.dacp")
            while not self._stop_event.is_set():
                time.sleep(1.5)
                if not self.is_running:
                    continue
                if os.path.isfile(dacp_path):
                    if self._current_state in (ReceiverState.WAITING, ReceiverState.STOPPED):
                        self.update_status(ReceiverState.CONNECTED)
                else:
                    if self._current_state in (ReceiverState.PLAYING, ReceiverState.CONNECTED):
                        reset_playback_state()
                        self.update_status(ReceiverState.WAITING)

        t = threading.Thread(target=monitor, daemon=True, name="TrayApp-ConnMonitor")
        t.start()

    def _resolve_media_key_action(self, action: str) -> str:
        """Translates toggle 'playpause' into explicit 'play' or 'pause' based on shared state."""
        if action == "playpause":
            st = read_playback_state()
            return "play" if st.get("is_paused") else "pause"
        return action

    def _start_media_key_hook(self) -> None:
        """Initializes the global Windows media key hook (activated only when connected)."""
        try:
            from sonivelt.dacp import start_dacp_discovery
            start_dacp_discovery()
        except Exception:
            pass
        try:
            from sonivelt.media_keys import get_media_key_hook
            self._media_hook = get_media_key_hook()
            self._media_hook.set_active_checker(
                lambda: self.is_running and self.current_state in (ReceiverState.CONNECTED, ReceiverState.PLAYING)
            )
            self._media_hook.set_action_resolver(self._resolve_media_key_action)
            self._media_hook.set_media_key_callback(self._on_media_key_pressed)
            self._media_hook_enabled = True
            self._sync_media_key_hook_for_state(self._current_state)
        except Exception as e:
            logger.debug("Failed to initialize media key hook: %s", e)

    def _on_media_key_pressed(self, action: str) -> None:
        """Handles feedback and shared state sync when a physical media key is pressed."""
        action_names = {
            "playpause": "Play / Pause",
            "nextitem": "Próxima Faixa",
            "previtem": "Faixa Anterior",
            "pause": "Pausar",
            "play": "Reproduzir",
        }
        name = action_names.get(action, action)
        logger.info("Comando de mídia do teclado executado: %s", name)

        try:
            if action == "playpause":
                state = update_playback_state(
                    connected=True,
                    toggle_pause=True,
                    last_action="playpause",
                    increment_seq=True,
                    source="media_key",
                )
                self.update_status(
                    ReceiverState.CONNECTED if state.get("is_paused") else ReceiverState.PLAYING
                )
            elif action == "pause":
                update_playback_state(
                    connected=True,
                    is_paused=True,
                    last_action="pause",
                    increment_seq=True,
                    source="media_key",
                )
                self.update_status(ReceiverState.CONNECTED)
            elif action == "play":
                update_playback_state(
                    connected=True,
                    is_paused=False,
                    last_action="play",
                    increment_seq=True,
                    source="media_key",
                )
                self.update_status(ReceiverState.PLAYING)
            elif action in ("nextitem", "previtem"):
                update_playback_state(
                    connected=True,
                    is_paused=False,
                    elapsed_sec=0.0,
                    progress_updated_at=time.time(),
                    last_action=action,
                    increment_seq=True,
                    source="media_key",
                )
                self.update_status(ReceiverState.PLAYING)
        except Exception as e:
            logger.debug("Failed to publish media key playback state: %s", e)

        if self._icon is not None:
            try:
                self._icon.title = f"Sonivelt: {name}"
                def _restore():
                    time.sleep(2.0)
                    if self._icon is not None:
                        try:
                            self._icon.title = self._get_tooltip_text()
                        except Exception:
                            pass
                threading.Thread(target=_restore, daemon=True).start()
            except Exception:
                pass

    def run(self) -> None:
        """Runs the system tray application in the current thread (blocking)."""
        self._attach_listener()
        self._start_active_connection_monitor()
        self._start_media_key_hook()
        if self._autostart_engine:
            self.start_engine()
        if self._autostart_mini_player:
            self.open_mini_player()
        if self._icon is not None:
            self._icon.run()

    def run_detached(self) -> None:
        """Runs the system tray icon in a dedicated background thread."""
        self._attach_listener()
        self._start_active_connection_monitor()
        self._start_media_key_hook()
        if self._autostart_engine:
            self.start_engine()
        if self._autostart_mini_player:
            self.open_mini_player()
        if self._icon is not None:
            self._icon.run_detached()

    def _attach_listener(self) -> None:
        """Attaches state change listener to the engine if not already attached."""
        with self._lock:
            if not self._listener_attached:
                try:
                    self._engine.add_state_listener(self._on_engine_state_change)
                    self._listener_attached = True
                except Exception as e:
                    logger.debug("Failed to attach engine state listener: %s", e)

    def _detach_listener(self) -> None:
        """Detaches state change listener from the engine."""
        with self._lock:
            if self._listener_attached:
                try:
                    self._engine.remove_state_listener(self._on_engine_state_change)
                except Exception:
                    pass
                self._listener_attached = False

    def stop(self) -> None:
        """Gracefully terminates engine, detaches listeners, and stops tray icon."""
        with self._lock:
            self._detach_listener()
            self._media_hook_enabled = False
            if self._media_hook:
                try:
                    self._media_hook.stop()
                except Exception as e:
                    logger.debug("Error stopping media key hook: %s", e)
                self._media_hook = None
            try:
                self._engine.stop()
            except Exception as e:
                logger.debug("Error stopping engine on app stop: %s", e)
            if self._icon is not None:
                try:
                    self._icon.stop()
                except Exception as e:
                    logger.debug("Error stopping pystray icon: %s", e)
            if self._mini_player_proc is not None and self._mini_player_proc.poll() is None:
                try:
                    self._mini_player_proc.terminate()
                except Exception as e:
                    logger.debug("Error terminating Mini Player subprocess: %s", e)
                self._mini_player_proc = None
            self.update_status(ReceiverState.STOPPED)
            self._stop_event.set()
