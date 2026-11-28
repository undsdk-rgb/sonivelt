"""UxPlay Process Supervisor with Automatic Python Engine Fallback.

Supervises UxPlay in audio-only mode (-vs 0 -as wasapisink -nh) on Windows.
When UxPlay is not installed or fails to launch, gracefully delegates
to PythonReceiverEngine.
"""

from __future__ import annotations

import atexit
import ipaddress
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Optional

from sonivelt.engine.base import BaseReceiverEngine, EngineStartError
from sonivelt.engine.log_parser import ReceiverState, StatusLogParser, parse_uxplay_progress
from sonivelt.engine.python_engine import PythonReceiverEngine
from sonivelt.playback_state import read_playback_state, reset_playback_state, update_playback_state
from sonivelt.wasapi_volume import (
    find_process_pids,
    get_uxplay_audio_activity,
    read_saved_volume_ratio,
    set_uxplay_volume,
)

logger = logging.getLogger(__name__)

# Windows subprocess creation flag to hide console window
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class UxPlayEngine(BaseReceiverEngine):
    """Subprocess supervisor for UxPlay with automatic Python fallback."""

    def __init__(
        self,
        name: str = "Sonivelt",
        port: int = 5000,
        fallback_on_unavailable: bool = True,
        log_parser: Optional[StatusLogParser] = None,
        pin: Optional[str] = None,
    ):
        super().__init__(name=name, port=port, log_parser=log_parser)
        self.fallback_on_unavailable = fallback_on_unavailable
        self.pin = pin
        self._should_run = False
        self._process: Optional[subprocess.Popen] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._activity_thread: Optional[threading.Thread] = None
        self._fallback_engine: Optional[PythonReceiverEngine] = None
        self._using_fallback = False
        self._last_progress_elapsed: Optional[int] = None
        self._last_explicit_pause_ts: float = 0.0
        atexit.register(self.stop)

    @classmethod
    def get_executable(cls) -> Optional[str]:
        """Locates uxplay executable in system PATH or local bin directory."""
        exe = shutil.which("uxplay")
        if exe:
            return exe
        local_bin = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "bin", "uxplay", "uxplay.exe"))
        if os.path.isfile(local_bin):
            return local_bin
        return None

    @classmethod
    def is_available(cls) -> bool:
        """Checks if uxplay executable is found in system PATH or local bin."""
        return cls.get_executable() is not None

    def start(self) -> bool:
        """Starts UxPlay subprocess or falls back to PythonReceiverEngine."""
        with self._lock:
            if self._is_running:
                return True

            exe = self.get_executable()
            if not exe:
                if self.fallback_on_unavailable:
                    logger.info("UxPlay executable not found; activating PythonReceiverEngine fallback.")
                    self._using_fallback = True
                    self._fallback_engine = PythonReceiverEngine(
                        name=self.name,
                        port=self.port,
                        log_parser=self.log_parser,
                    )
                    if self._on_status_change:
                        self._fallback_engine.set_status_callback(self._on_status_change)
                    res = self._fallback_engine.start()
                    self._is_running = self._fallback_engine.is_alive()
                    return res
                else:
                    raise EngineStartError("UxPlay binary 'uxplay' not found in system PATH.")

            # Launch UxPlay with audio-only flags (-vs 0)
            exe_dir = os.path.dirname(exe)
            env = os.environ.copy()
            gst_plugins = os.path.join(exe_dir, "lib", "gstreamer-1.0")
            if os.path.isdir(gst_plugins):
                env["GST_PLUGIN_PATH"] = gst_plugins
            env["PATH"] = f"{exe_dir};{env.get('PATH', '')}"

            # Setup DACP export file and metadata export file
            run_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "run"))
            os.makedirs(run_dir, exist_ok=True)
            run_dir_posix = run_dir.replace("\\", "/")
            dacp_path = f"{run_dir_posix}/client.dacp"
            metadata_path = f"{run_dir_posix}/metadata.txt"
            cover_path = f"{run_dir_posix}/cover.jpg"
            register_path = f"{run_dir_posix}/client.register"
            self.dacp_file = dacp_path
            self.metadata_file = metadata_path
            self.cover_file = cover_path

            # Provide HOME and USERPROFILE pointing to forward-slashed paths for MinGW/MSYS
            env["HOME"] = run_dir_posix
            if "USERPROFILE" not in env:
                env["USERPROFILE"] = run_dir

            cmd = [
                exe,
                "-vs", "0",              # Disable video display (audio only)
                "-as", "autoaudiosink",  # Windows audio sink (wasapi / directsound)
                "-n", self.name,         # Device name
                "-p", str(self.port),    # RTSP port
                "-nh",                   # No display window header
                "-reset", "0",           # Never disconnect or reset on client silence
                "-dacp", dacp_path,      # Export client DACP info for playback control
                "-md", metadata_path,    # Export song metadata (title, artist, album)
                "-ca", cover_path,       # Export cover art (ALAC mode)
                "-d", "1",               # Debug control events (FLUSH/rate/progress) without packet spam
            ]

            cmd.extend(["-reg", register_path])

            if getattr(self, "pin", None):
                cmd.extend(["-pin", str(self.pin)])

            try:
                self._terminate_orphan_uxplay()
                self._cleanup_runtime_files(dacp_path)
                reset_playback_state()
                self._process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                    cwd=exe_dir,
                    env=env,
                    creationflags=CREATE_NO_WINDOW,
                )
                self._is_running = True
                self._should_run = True
                self._using_fallback = False
                self._volume_synced_for_session = False
                self._last_progress_elapsed = None
                self._last_explicit_pause_ts = 0.0
                update_playback_state(uxplay_pid=self._process.pid, source="uxplay")

                self._reader_thread = threading.Thread(
                    target=self._read_output,
                    daemon=True,
                    name="UxPlay-OutputReader",
                )
                self._reader_thread.start()

                self._activity_thread = threading.Thread(
                    target=self._monitor_wasapi_audio_activity,
                    daemon=True,
                    name="UxPlay-WasapiActivity",
                )
                self._activity_thread.start()

                self._notify_status("WAITING", f"UxPlay listening for connections on port {self.port}")
                return True
            except Exception as e:
                self._process = None
                self._is_running = False
                if self.fallback_on_unavailable:
                    logger.warning("UxPlay launch failed (%s); falling back to PythonReceiverEngine.", e)
                    self._using_fallback = True
                    self._fallback_engine = PythonReceiverEngine(
                        name=self.name,
                        port=self.port,
                        log_parser=self.log_parser,
                    )
                    if self._on_status_change:
                        self._fallback_engine.set_status_callback(self._on_status_change)
                    res = self._fallback_engine.start()
                    self._is_running = self._fallback_engine.is_alive()
                    return res
                raise EngineStartError(f"Failed to launch UxPlay subprocess: {e}") from e

    def _read_output(self) -> None:
        """Reads stdout/stderr lines from UxPlay and parses state transitions."""
        if not self._process or not self._process.stdout:
            return

        try:
            pin_file = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "run", "pin.txt"))
            for line in iter(self._process.stdout.readline, ""):
                if not line:
                    break
                stripped = line.strip()
                if stripped:
                    # Check for PIN code notification in output
                    if "pin" in stripped.lower() and any(c.isdigit() for c in stripped):
                        import re
                        pin_match = re.search(r"\b\d{4}\b", stripped)
                        if pin_match:
                            try:
                                with open(pin_file, "w", encoding="utf-8") as pf:
                                    pf.write(pin_match.group(0))
                            except Exception:
                                pass

                    # Check for real-time audio progress (guarded against stale/residual ticks while paused)
                    progress = parse_uxplay_progress(stripped)
                    if progress is not None:
                        elapsed, total = progress
                        self._handle_progress_update(elapsed, total)

                    # Forward line to state machine
                    matched = self.log_parser.parse_line(stripped)
                    if matched:
                        self._sync_playback_state_from_log(stripped, matched)
                        if self._on_status_change:
                            try:
                                self._on_status_change(matched.name)
                            except Exception:
                                pass
        except Exception:
            pass
        finally:
            with self._lock:
                self._is_running = False
                if self._should_run and not self._using_fallback:
                    logger.info("UxPlay process exited unexpectedly; launching auto-recovery watchdog.")
                    threading.Thread(target=self._auto_recover, daemon=True, name="UxPlay-Watchdog").start()

    def _cleanup_runtime_files(self, dacp_path: Optional[str] = None) -> None:
        """Removes stale client.dacp and pin.txt artifacts from terminated sessions."""
        run_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "run"))
        candidates = [
            dacp_path or getattr(self, "dacp_file", None),
            os.path.join(run_dir, "client.dacp"),
            os.path.join(run_dir, "pin.txt"),
        ]
        for path in candidates:
            if path and os.path.isfile(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _terminate_orphan_uxplay(self) -> None:
        """Terminates any leftover uxplay.exe processes holding AirPlay ports before starting a fresh instance."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            pids = find_process_pids(("uxplay.exe",))
            own_pid = self._process.pid if self._process else None
            PROCESS_TERMINATE = 0x0001
            kernel32 = ctypes.windll.kernel32
            for pid in pids:
                if pid == own_pid:
                    continue
                handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
                if handle:
                    try:
                        kernel32.TerminateProcess(handle, 1)
                        logger.info("Terminated orphan uxplay.exe process (PID %s)", pid)
                    finally:
                        kernel32.CloseHandle(handle)
        except Exception as e:
            logger.debug("Orphan uxplay cleanup error: %s", e)

    def _apply_saved_volume_async(self) -> None:
        """Applies the last saved Mini Player volume to the active uxplay.exe audio session."""
        pid = self._process.pid if self._process else None
        if not pid:
            return

        def _worker():
            ratio = read_saved_volume_ratio()
            for delay in (0.0, 0.25, 0.6):
                if delay:
                    time.sleep(delay)
                if not self._is_running:
                    return
                if set_uxplay_volume(ratio, muted=(ratio <= 0.0), target_pid=pid):
                    return

        threading.Thread(target=_worker, daemon=True, name="UxPlay-InitVolume").start()

    def _handle_progress_update(self, elapsed: int, total: int) -> None:
        """Applies UxPlay audio progress without letting trailing ticks unpause a paused session."""
        now = time.time()
        cur = read_playback_state()
        was_paused = bool(cur.get("is_paused", False))
        manual_pause_ts = (
            float(cur.get("updated_at") or 0.0)
            if (was_paused and cur.get("source") in ("media_key", "mini_player"))
            else 0.0
        )
        in_pause_cooldown = (now - max(self._last_explicit_pause_ts, manual_pause_ts)) < 2.5
        advanced = self._last_progress_elapsed is not None and elapsed > self._last_progress_elapsed
        self._last_progress_elapsed = elapsed

        if was_paused and (in_pause_cooldown or not advanced):
            # Preserve paused state & frozen elapsed timestamp; only fill missing duration.
            if total > 0 and not cur.get("duration_sec"):
                update_playback_state(connected=True, duration_sec=float(total), source="uxplay")
            return

        update_playback_state(
            connected=True,
            is_paused=False,
            elapsed_sec=float(elapsed),
            duration_sec=float(total) if total > 0 else None,
            progress_updated_at=now,
            last_action="progress",
            source="uxplay",
        )

    def _monitor_wasapi_audio_activity(self) -> None:
        """Confirms real play/pause state via uxplay.exe WASAPI audio session activity & peak meter."""
        silent_samples = 0
        active_samples = 0
        silence_started_at = 0.0
        while self._is_running and not self._using_fallback:
            time.sleep(0.5)
            if not self._is_running or not self._process:
                break
            pid = self._process.pid
            cur = read_playback_state()
            if not cur.get("connected"):
                silent_samples = 0
                active_samples = 0
                continue
            if cur.get("is_muted") or read_saved_volume_ratio() <= 0.01:
                silent_samples = 0
                active_samples = 0
                continue

            activity = get_uxplay_audio_activity(target_pid=pid)
            if activity is None:
                continue

            sess_state, peak = activity
            now = time.time()
            is_paused = bool(cur.get("is_paused", False))
            is_silent = (sess_state != 1) or (peak <= 0.0002)
            is_active = (sess_state == 1) and (peak > 0.001)

            if not is_paused:
                active_samples = 0
                if is_silent:
                    if silent_samples == 0:
                        silence_started_at = now
                    silent_samples += 1
                    if silent_samples >= 5:
                        elapsed = cur.get("elapsed_sec")
                        updated_at = float(cur.get("progress_updated_at") or 0.0)
                        if elapsed is not None and updated_at > 0:
                            elapsed = float(elapsed) + max(0.0, silence_started_at - updated_at)
                            duration = cur.get("duration_sec")
                            if duration is not None and float(duration) > 0:
                                elapsed = min(float(duration), elapsed)
                        self._last_explicit_pause_ts = now
                        update_playback_state(
                            connected=True,
                            is_paused=True,
                            uxplay_pid=pid,
                            elapsed_sec=elapsed,
                            progress_updated_at=silence_started_at,
                            last_action="silence_pause",
                            source="uxplay",
                        )
                        silent_samples = 0
                else:
                    silent_samples = 0
            else:
                silent_samples = 0
                manual_pause_ts = (
                    float(cur.get("updated_at") or 0.0)
                    if cur.get("source") in ("media_key", "mini_player")
                    else 0.0
                )
                if is_active and (now - max(self._last_explicit_pause_ts, manual_pause_ts)) >= 1.5:
                    active_samples += 1
                    if active_samples >= 2:
                        update_playback_state(
                            connected=True,
                            is_paused=False,
                            uxplay_pid=pid,
                            progress_updated_at=now,
                            last_action="audio_active",
                            source="uxplay",
                        )
                        active_samples = 0
                else:
                    active_samples = 0

    def _sync_playback_state_from_log(self, line: str, state: ReceiverState) -> None:
        """Mirrors UxPlay stdout state transitions into shared playback_state.json."""
        import re
        lower = line.lower()
        pid = self._process.pid if self._process else None
        if state == ReceiverState.PLAYING:
            if not getattr(self, "_volume_synced_for_session", False):
                self._volume_synced_for_session = True
                self._apply_saved_volume_async()
            if "audio metadata" in lower or "audio progress" in lower:
                # Never overwrite is_paused from metadata or already-handled progress lines.
                update_playback_state(connected=True, uxplay_pid=pid, source="uxplay")
            else:
                cur = read_playback_state()
                was_paused = bool(cur.get("is_paused", False))
                manual_pause_ts = (
                    float(cur.get("updated_at") or 0.0)
                    if (was_paused and cur.get("source") in ("media_key", "mini_player"))
                    else 0.0
                )
                if was_paused and (time.time() - max(self._last_explicit_pause_ts, manual_pause_ts)) < 1.5:
                    return
                update_playback_state(
                    connected=True,
                    is_paused=False,
                    uxplay_pid=pid,
                    progress_updated_at=time.time(),
                    last_action="stream",
                    source="uxplay",
                )
        elif state == ReceiverState.CONNECTED:
            is_pause_event = (
                any(tok in lower for tok in ("pause", "flush"))
                or bool(re.search(r"got\s+rate\s*=\s*0(?:\.0+)?\b", lower))
            )
            if is_pause_event:
                self._last_explicit_pause_ts = time.time()
                cur = read_playback_state()
                elapsed = cur.get("elapsed_sec")
                updated_at = float(cur.get("progress_updated_at") or 0.0)
                if elapsed is not None and not cur.get("is_paused") and updated_at > 0:
                    elapsed = float(elapsed) + max(0.0, time.time() - updated_at)
                    duration = cur.get("duration_sec")
                    if duration is not None and float(duration) > 0:
                        elapsed = min(float(duration), elapsed)
                update_playback_state(
                    connected=True,
                    is_paused=True,
                    uxplay_pid=pid,
                    elapsed_sec=elapsed,
                    progress_updated_at=time.time(),
                    last_action="pause",
                    source="uxplay",
                )
            else:
                self._volume_synced_for_session = False
                update_playback_state(connected=True, uxplay_pid=pid, source="uxplay")
        elif state in (ReceiverState.WAITING, ReceiverState.STOPPED):
            self._volume_synced_for_session = False
            self._last_progress_elapsed = None
            self._last_explicit_pause_ts = 0.0
            self._cleanup_runtime_files()
            reset_playback_state()

    def _auto_recover(self) -> None:
        """Watchdog routine to keep receiver alive indefinitely."""
        import time
        time.sleep(1.0)
        with self._lock:
            if self._should_run and not self._is_running:
                try:
                    logger.info("Watchdog restarting UxPlay receiver...")
                    self.start()
                except Exception as e:
                    logger.warning("Watchdog restart attempt failed: %s", e)

    def update_device_name(self, new_name: str) -> None:
        """Updates device name and restarts or re-announces."""
        with self._lock:
            self.name = new_name
            if self._using_fallback and self._fallback_engine:
                self._fallback_engine.update_device_name(new_name)
            elif self._is_running:
                self.restart(name=new_name)

    def stop(self) -> bool:
        """Terminates UxPlay subprocess or stops fallback engine."""
        with self._lock:
            self._should_run = False
            if not self._is_running:
                return True

            self._is_running = False

            if self._using_fallback and self._fallback_engine:
                res = self._fallback_engine.stop()
                self._fallback_engine = None
                return res

            if self._process:
                try:
                    self._process.terminate()
                    self._process.wait(timeout=2.0)
                except (subprocess.TimeoutExpired, OSError):
                    try:
                        self._process.kill()
                    except OSError:
                        pass
                self._process = None

            self._notify_status("STOPPED", "UxPlay session terminated")
            self._cleanup_runtime_files()
            reset_playback_state()
            return True

    def send_play_pause(self) -> bool:
        """Sends a play/pause toggle command via DACP to the connected AirPlay client."""
        from sonivelt.dacp import dispatch_remote_action
        return dispatch_remote_action("playpause", dacp_file_path=getattr(self, "dacp_file", None))

    def send_next_track(self) -> bool:
        """Sends a next-track command via DACP to the connected AirPlay client."""
        from sonivelt.dacp import dispatch_remote_action
        return dispatch_remote_action("nextitem", dacp_file_path=getattr(self, "dacp_file", None))

    def send_prev_track(self) -> bool:
        """Sends a previous-track command via DACP to the connected AirPlay client."""
        from sonivelt.dacp import dispatch_remote_action
        return dispatch_remote_action("previtem", dacp_file_path=getattr(self, "dacp_file", None))

    def _get_client_ip(self) -> Optional[str]:
        """Finds the IP address of the currently connected AirPlay client."""
        if not self._process:
            return None
        try:
            raw = subprocess.check_output(
                ["netstat", "-ano", "-p", "tcp"],
                creationflags=CREATE_NO_WINDOW,
            )
            output = raw.decode("latin1", errors="replace")
            pid = str(self._process.pid)
            for line in output.splitlines():
                if pid in line and "ESTABLISHED" in line:
                    parts = line.split()
                    if len(parts) >= 3:
                        remote = parts[2]
                        # remote is in IP:Port format
                        ip = remote.rsplit(":", 1)[0].strip("[]").split("%", 1)[0]
                        try:
                            addr = ipaddress.ip_address(ip)
                        except ValueError:
                            continue
                        if not addr.is_loopback and not addr.is_unspecified:
                            return ip
        except Exception as e:
            logger.debug("Error querying client IP from netstat: %s", e)
        return None
