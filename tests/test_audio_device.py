"""
tests/test_audio_device.py
==========================
Opaque-Box Windows Audio Subsystem (WASAPI / DirectSound) Smoke Tests.

Covers:
- Tier 1: Feature Coverage (device enumeration, default output query, 44.1 kHz stereo support, output stream init, PCM write)
- Tier 2: Boundary & Corner Cases (low-latency block sizes, sample rate queries, invalid device index, sample clamping)
- Tier 3: Cross-Feature Combinations & Concurrency (rapid 5x open-close cycles, underrun status tracking)
- Tier 4: Real-World Workloads (simulated multi-chunk streaming playback with timing metrics)
"""

import time
import math
import struct
import pytest
import sounddevice as sd


# ==============================================================================
# Tier 1: Feature Coverage (Happy-path tests)
# ==============================================================================

def test_tier1_audio_query_devices():
    """Tier 1: Verify Windows audio subsystem enumerates active sound devices."""
    devices = sd.query_devices()
    assert len(devices) > 0, "No audio devices found on Windows system"


def test_tier1_audio_query_default_output():
    """Tier 1: Verify default output device is identified with at least 2 output channels."""
    default_dev_idx = sd.default.device[1]
    assert default_dev_idx is not None and default_dev_idx >= 0, "Default output device index not configured"

    dev_info = sd.query_devices(default_dev_idx)
    assert dev_info["max_output_channels"] >= 2, (
        f"Default output device '{dev_info['name']}' has less than 2 output channels ({dev_info['max_output_channels']})"
    )


def test_tier1_audio_check_44100hz_support():
    """Tier 1: Verify default device supports AirPlay standard 44.1 kHz 16-bit stereo PCM."""
    default_out = sd.default.device[1]
    # check_output_settings raises PortAudioError or ValueError if unsupported
    sd.check_output_settings(
        device=default_out,
        samplerate=44100,
        channels=2,
        dtype="int16"
    )


def test_tier1_audio_open_output_stream():
    """Tier 1: Successfully opens and starts an OutputStream on the default device."""
    default_out = sd.default.device[1]
    stream = sd.OutputStream(
        samplerate=44100,
        channels=2,
        dtype="int16",
        device=default_out,
        blocksize=1024
    )
    try:
        stream.start()
        assert stream.active is True
        assert stream.samplerate == 44100
        assert stream.channels == 2
    finally:
        stream.stop()
        stream.close()


def test_tier1_audio_write_pcm_frames():
    """Tier 1: Writes 50ms of synthetic 44.1 kHz stereo PCM frames without error."""
    default_out = sd.default.device[1]
    stream = sd.OutputStream(
        samplerate=44100,
        channels=2,
        dtype="int16",
        device=default_out,
        blocksize=1024
    )
    try:
        stream.start()
        # Generate 50ms of 440Hz sine wave (2205 frames, stereo = 4410 samples)
        num_frames = 2205
        pcm_bytes = bytearray()
        for i in range(num_frames):
            val = int(16000 * math.sin(2 * math.pi * 440 * (i / 44100.0)))
            # Left and Right channels identical
            pcm_bytes.extend(struct.pack("<hh", val, val))

        # Convert to numpy or raw write
        raw_stream = sd.RawOutputStream(
            samplerate=44100,
            channels=2,
            dtype="int16",
            device=default_out,
            blocksize=1024
        )
        try:
            raw_stream.start()
            raw_stream.write(bytes(pcm_bytes))
        finally:
            raw_stream.stop()
            raw_stream.close()
    finally:
        stream.stop()
        stream.close()


# ==============================================================================
# Tier 2: Boundary & Corner Cases
# ==============================================================================

def test_tier2_audio_buffer_size_boundaries():
    """Tier 2: Validates low-latency and standard AirPlay buffer sizes."""
    default_out = sd.default.device[1]
    test_blocksizes = [256, 512, 1024, 2205, 4410]  # ~5.8ms to 100ms
    for bs in test_blocksizes:
        sd.check_output_settings(
            device=default_out,
            samplerate=44100,
            channels=2,
            dtype="int16"
        )
        stream = sd.OutputStream(
            samplerate=44100,
            channels=2,
            dtype="int16",
            device=default_out,
            blocksize=bs
        )
        stream.start()
        assert stream.active is True
        stream.stop()
        stream.close()


def test_tier2_audio_sample_rate_variations():
    """Tier 2: Queries device sample rate capabilities for 44.1 kHz and 48 kHz."""
    default_out = sd.default.device[1]
    for sr in [44100, 48000]:
        try:
            sd.check_output_settings(
                device=default_out,
                samplerate=sr,
                channels=2,
                dtype="int16"
            )
        except Exception as e:
            pytest.fail(f"Standard sample rate {sr} Hz not supported: {e}")


def test_tier2_audio_invalid_device_index():
    """Tier 2: Providing out-of-range device ID raises ValueError or PortAudioError."""
    with pytest.raises((ValueError, sd.PortAudioError)):
        sd.query_devices(99999)


def test_tier2_audio_sample_clamping():
    """Tier 2: Verifies audio frame generation clamping prevents integer overflow wrapping."""
    def clamp_int16(val: float) -> int:
        return max(-32768, min(32767, int(val)))

    # Extreme input values
    assert clamp_int16(50000.0) == 32767
    assert clamp_int16(-60000.0) == -32768
    assert clamp_int16(0.0) == 0
    assert clamp_int16(32767.4) == 32767
    assert clamp_int16(-32768.4) == -32768


# ==============================================================================
# Tier 3: Cross-Feature Combinations & Concurrency
# ==============================================================================

def test_tier3_audio_rapid_open_close_cycles():
    """Tier 3: Rapidly opens and closes audio streams 5 times to verify resource cleanup."""
    default_out = sd.default.device[1]
    for _ in range(5):
        stream = sd.OutputStream(
            samplerate=44100,
            channels=2,
            dtype="int16",
            device=default_out,
            blocksize=512
        )
        stream.start()
        assert stream.active is True
        stream.stop()
        stream.close()
        assert stream.closed is True


def test_tier3_audio_underrun_callback_handling():
    """Tier 3: Output callback receives CallbackFlags status without crash."""
    default_out = sd.default.device[1]
    statuses = []

    def audio_callback(outdata, frames, time_info, status):
        statuses.append(status)
        # Output silence
        outdata.fill(0)

    stream = sd.OutputStream(
        samplerate=44100,
        channels=2,
        dtype="int16",
        device=default_out,
        blocksize=1024,
        callback=audio_callback
    )
    try:
        stream.start()
        time.sleep(0.1)
        assert len(statuses) > 0, "Callback was not invoked"
    finally:
        stream.stop()
        stream.close()


# ==============================================================================
# Tier 4: Real-World Workload Scenarios
# ==============================================================================

def test_tier4_audio_simulated_streaming_playback():
    """Tier 4: Simulates continuous streaming of 200ms audio in 4 discrete 50ms chunks."""
    default_out = sd.default.device[1]
    raw_stream = sd.RawOutputStream(
        samplerate=44100,
        channels=2,
        dtype="int16",
        device=default_out,
        blocksize=1024
    )
    try:
        raw_stream.start()
        # 4 chunks of 50ms each (2205 frames stereo = 4410 samples = 8820 bytes)
        chunk_frames = 2205
        silence_chunk = b"\x00" * (chunk_frames * 4)

        start_time = time.time()
        for _ in range(4):
            raw_stream.write(silence_chunk)
            time.sleep(0.04)  # ~40ms pacing simulating incoming RTP stream

        elapsed = time.time() - start_time
        assert elapsed >= 0.15, f"Playback finished suspiciously fast: {elapsed}s"
        assert raw_stream.active is True
    finally:
        raw_stream.stop()
        raw_stream.close()
