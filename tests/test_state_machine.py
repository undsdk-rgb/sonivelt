"""
tests/test_state_machine.py
===========================
Opaque-Box Tests for Receiver State Machine and Log Stream Status Parser.

Covers:
- Tier 1: Feature Coverage (state enum definitions, parser triggers for WAITING, CONNECTED, PLAYING, STOPPED)
- Tier 2: Boundary & Corner Cases (case insensitivity, noise/compiler output filtering, empty/oversized lines, duplicate events)
- Tier 3: Cross-Feature Combinations & Concurrency (observer callback isolation, multi-threaded log feeding)
- Tier 4: Real-World Workloads (full session transcript replay and state transition timeline verification)
"""

import re
import threading
import time
from enum import Enum
from typing import Callable, List, Optional
import pytest


from sonivelt.engine.log_parser import ReceiverState, StatusLogParser, parse_uxplay_progress


# ==============================================================================
# Tier 1: Feature Coverage (Happy-path tests)
# ==============================================================================

def test_tier1_state_enum_definitions():
    """Tier 1: Verifies all mandatory receiver states are defined with user-facing labels."""
    assert ReceiverState.STOPPED.value == "Parado"
    assert ReceiverState.WAITING.value == "Aguardando conexão"
    assert ReceiverState.CONNECTED.value == "Conectado"
    assert ReceiverState.PLAYING.value == "Reproduzindo"


def test_tier1_parser_waiting_log():
    """Tier 1: Parses WAITING tokens from standard protocol and engine logs."""
    parser = StatusLogParser()
    assert parser.parse_line("STATUS:WAITING") == ReceiverState.WAITING
    assert parser.current_state == ReceiverState.WAITING

    parser = StatusLogParser()
    assert parser.parse_line("[AIRPLAY] Listening for connections on port 5000") == ReceiverState.WAITING
    assert parser.current_state == ReceiverState.WAITING


def test_tier1_parser_connected_log():
    """Tier 1: Parses CONNECTED tokens from standard protocol and engine logs."""
    parser = StatusLogParser(ReceiverState.WAITING)
    assert parser.parse_line("STATUS:CONNECTED") == ReceiverState.CONNECTED
    assert parser.current_state == ReceiverState.CONNECTED

    parser = StatusLogParser(ReceiverState.WAITING)
    assert parser.parse_line("[AIRPLAY] Connection request from iPhone de Uendeo") == ReceiverState.CONNECTED
    assert parser.current_state == ReceiverState.CONNECTED


def test_tier1_parser_playing_log():
    """Tier 1: Parses PLAYING tokens from standard protocol and engine logs."""
    parser = StatusLogParser(ReceiverState.CONNECTED)
    assert parser.parse_line("STATUS:PLAYING") == ReceiverState.PLAYING
    assert parser.current_state == ReceiverState.PLAYING

    parser = StatusLogParser(ReceiverState.CONNECTED)
    assert parser.parse_line("[AIRPLAY] Begin streaming audio (ALAC 44.1kHz)") == ReceiverState.PLAYING
    assert parser.current_state == ReceiverState.PLAYING


def test_tier1_parser_stopped_and_teardown_log():
    """Tier 1: Parses STOPPED and TEARDOWN events resetting status back to WAITING or STOPPED."""
    parser = StatusLogParser(ReceiverState.PLAYING)
    assert parser.parse_line("STATUS:STOPPED") == ReceiverState.STOPPED
    assert parser.current_state == ReceiverState.STOPPED

    parser = StatusLogParser(ReceiverState.PLAYING)
    assert parser.parse_line("[AIRPLAY] Session terminated by client") == ReceiverState.WAITING
    assert parser.current_state == ReceiverState.WAITING


# ==============================================================================
# Tier 2: Boundary & Corner Cases
# ==============================================================================

def test_tier2_parser_case_insensitivity():
    """Tier 2: Parser handles lower-case, mixed-case, and whitespace-padded status tokens."""
    parser = StatusLogParser()
    assert parser.parse_line("   status:waiting   ") == ReceiverState.WAITING
    assert parser.parse_line("Status:Connected") == ReceiverState.CONNECTED
    assert parser.parse_line("\tstatus:playing\r\n") == ReceiverState.PLAYING


def test_tier2_parser_unrecognized_noise_lines():
    """Tier 2: Unrelated stdout lines (GStreamer debug, compiler warnings, blank lines) are ignored."""
    parser = StatusLogParser(ReceiverState.WAITING)
    noise_lines = [
        "0:00:01.123456789 1234 0x7f8a9c00 DEBUG wasapisink gstwasapisink.c:500",
        "GStreamer-WARNING **: External clock jitter detected",
        "",
        "   ",
        "--- Starting auxiliary threads ---",
        "Memory allocated: 4096 bytes",
    ]
    for line in noise_lines:
        res = parser.parse_line(line)
        assert res is None
        assert parser.current_state == ReceiverState.WAITING


def test_tier2_parser_oversized_log_line():
    """Tier 2: Extremely long log lines (>64 KB) do not raise memory or recursion errors."""
    parser = StatusLogParser(ReceiverState.WAITING)
    huge_line = "DEBUG: " + ("x" * 65536) + " STATUS:PLAYING"
    res = parser.parse_line(huge_line)
    assert res == ReceiverState.PLAYING
    assert parser.current_state == ReceiverState.PLAYING


def test_tier2_state_duplicate_event_idempotency():
    """Tier 2: Duplicate identical state events do not trigger duplicate observer calls."""
    parser = StatusLogParser(ReceiverState.WAITING)
    events = []
    parser.add_listener(lambda old, new: events.append((old, new)))

    # First PLAYING transition
    parser.parse_line("STATUS:PLAYING")
    assert len(events) == 1

    # Duplicate PLAYING log
    parser.parse_line("STATUS:PLAYING")
    parser.parse_line("[AIRPLAY] Begin streaming audio")
    assert len(events) == 1, "Duplicate events should be suppressed by state machine"


# ==============================================================================
# Tier 3: Cross-Feature Combinations & Concurrency
# ==============================================================================

def test_tier3_state_observer_callback_isolation():
    """Tier 3: An exception raised inside one listener callback does not stop other listeners."""
    parser = StatusLogParser(ReceiverState.STOPPED)
    received = []

    def failing_listener(old, new):
        raise RuntimeError("Faulty observer callback crashed!")

    def working_listener(old, new):
        received.append((old, new))

    parser.add_listener(failing_listener)
    parser.add_listener(working_listener)

    # Should not raise exception
    parser.parse_line("STATUS:WAITING")
    assert len(received) == 1
    assert received[0] == (ReceiverState.STOPPED, ReceiverState.WAITING)


def test_tier3_state_multithreaded_log_feeding():
    """Tier 3: Concurrently feeds log lines from multiple threads without race condition."""
    parser = StatusLogParser(ReceiverState.STOPPED)
    errors = []

    def feed_worker(prefix: str):
        try:
            for i in range(50):
                parser.parse_line(f"{prefix} Line {i}: non-status output")
                if i % 10 == 0:
                    parser.parse_line("STATUS:WAITING")
                elif i % 10 == 5:
                    parser.parse_line("STATUS:CONNECTED")
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=feed_worker, args=(f"Thread-{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"Errors in multithreaded feeding: {errors}"
    assert parser.current_state in [ReceiverState.WAITING, ReceiverState.CONNECTED]


# ==============================================================================
# Tier 4: Real-World Workload Scenarios
# ==============================================================================

def test_tier4_state_full_playback_session_replay():
    """Tier 4: Replays a complete realistic stdout transcript from receiver launch to teardown."""
    transcript = [
        "Sonivelt Audio Receiver v0.1.0 starting...",
        "Initializing WASAPI audio sink (44.1 kHz, 16-bit stereo)...",
        "[AIRPLAY] Listening for connections on port 5000",
        "mDNS service _raop._tcp announced: 001122334455@Sonivelt",
        "Incoming TCP connection from 192.168.1.50:52341",
        "RTSP OPTIONS * received, responding 200 OK",
        "[AIRPLAY] Connection request from iPhone de Uendeo (Apple Music)",
        "RTSP ANNOUNCE received with SDP audio/alac",
        "RTSP SETUP received, allocated RTP audio port 6000",
        "RTSP RECORD received, playback starting",
        "[AIRPLAY] Begin streaming audio (ALAC 44.1kHz)",
        "Buffering 50ms audio chunk...",
        "Buffering 50ms audio chunk...",
        "[AIRPLAY] Playback paused",
        "RTSP RECORD received, resuming playback",
        "[AIRPLAY] Begin streaming audio (ALAC 44.1kHz)",
        "RTSP TEARDOWN received from client",
        "[AIRPLAY] Session terminated by client",
        "Stopping receiver engine...",
        "STATUS:STOPPED",
    ]

    parser = StatusLogParser(ReceiverState.STOPPED)
    transitions = []
    parser.add_listener(lambda old, new: transitions.append((old, new)))

    for line in transcript:
        parser.parse_line(line)

    expected_sequence = [
        (ReceiverState.STOPPED, ReceiverState.WAITING),      # Listening
        (ReceiverState.WAITING, ReceiverState.CONNECTED),    # Connection request / ANNOUNCE
        (ReceiverState.CONNECTED, ReceiverState.PLAYING),    # Begin streaming audio
        (ReceiverState.PLAYING, ReceiverState.CONNECTED),    # Paused
        (ReceiverState.CONNECTED, ReceiverState.PLAYING),    # Resumed
        (ReceiverState.PLAYING, ReceiverState.WAITING),      # Session terminated
        (ReceiverState.WAITING, ReceiverState.STOPPED),      # STATUS:STOPPED
    ]

    assert transitions == expected_sequence, (
        f"State transition mismatch!\nActual: {transitions}\nExpected: {expected_sequence}"
    )
    assert parser.current_state == ReceiverState.STOPPED


def test_uxplay_flush_pause_and_progress_parsing():
    """Verifies RAOP FLUSH transitions PLAYING -> CONNECTED and audio progress parses elapsed/total."""
    parser = StatusLogParser(ReceiverState.PLAYING)
    assert parser.parse_line("Flush with RTP-Info: seq=1234;rtptime=5678") == ReceiverState.CONNECTED
    assert parser.current_state == ReceiverState.CONNECTED

    assert parser.parse_line("audio progress (min:sec):   0:17; remaining:   3:40; track length 3:57") == ReceiverState.PLAYING
    assert parse_uxplay_progress("audio progress (min:sec):   0:17; remaining:   3:40; track length 3:57") == (17, 237)
    assert parse_uxplay_progress("audio progress (min:sec):   1:05; remaining:   2:00; track length 185") == (65, 185)
    assert parse_uxplay_progress("unrelated log line") is None

    # AirPlay 2 http_handler_rate pause/resume transitions
    assert parser.parse_line("http_handler_rate: got rate = 0.000000") == ReceiverState.CONNECTED
    assert parser.current_state == ReceiverState.CONNECTED
    assert parser.parse_line("http_handler_rate: got rate = 1.000000") == ReceiverState.PLAYING
    assert parser.current_state == ReceiverState.PLAYING


def test_uxplay_engine_ignores_stale_progress_after_pause(tmp_path, monkeypatch):
    """Verifies trailing audio progress or metadata after pause does not falsely unpause UI."""
    import time
    from sonivelt.engine.uxplay_engine import UxPlayEngine
    from sonivelt.playback_state import read_playback_state, update_playback_state

    state_file = str(tmp_path / "playback_state.json")
    monkeypatch.setattr("sonivelt.playback_state.DEFAULT_PLAYBACK_STATE_PATH", state_file)
    monkeypatch.setattr("sonivelt.engine.uxplay_engine.read_playback_state", lambda: read_playback_state(state_file))
    monkeypatch.setattr("sonivelt.engine.uxplay_engine.update_playback_state", lambda **kw: update_playback_state(state_file, **kw))

    eng = UxPlayEngine()
    eng._handle_progress_update(18, 160)
    assert read_playback_state(state_file)["is_paused"] is False

    # User pauses via FLUSH
    eng._sync_playback_state_from_log("Flush with RTP-Info: seq=1", ReceiverState.CONNECTED)
    assert read_playback_state(state_file)["is_paused"] is True

    # Trailing identical or cooldown progress tick must keep is_paused=True
    eng._handle_progress_update(18, 160)
    assert read_playback_state(state_file)["is_paused"] is True
    eng._handle_progress_update(19, 160)
    assert read_playback_state(state_file)["is_paused"] is True

    # Audio Metadata while paused must keep is_paused=True
    eng._sync_playback_state_from_log("Audio Metadata", ReceiverState.PLAYING)
    assert read_playback_state(state_file)["is_paused"] is True

    # Once cooldown passes and progress advances, it resumes
    eng._last_explicit_pause_ts = time.time() - 5.0
    eng._handle_progress_update(20, 160)
    assert read_playback_state(state_file)["is_paused"] is False
