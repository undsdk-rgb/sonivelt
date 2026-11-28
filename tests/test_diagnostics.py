"""Unit tests for Sonivelt Environment Diagnostics (Requirement R1)."""

from __future__ import annotations

import json
from unittest import mock
import pytest

from sonivelt.diagnostics import (
    check_audio_devices,
    check_bonjour,
    check_runtimes,
    check_winget,
    format_human_readable,
    main,
    run_full_diagnostics,
)


class TestDiagnosticsRealEnvironment:
    """Tests executing against the real host environment."""

    def test_check_bonjour_structure(self):
        result = check_bonjour()
        assert isinstance(result, dict)
        required_keys = {
            "installed",
            "service_name",
            "service_status",
            "process_running",
            "process_pid",
            "dnssd_dll_system32",
            "dnssd_dll_syswow64",
            "dnssd_dll_paths",
            "install_dir",
            "version",
            "zeroconf_fallback_available",
            "ready",
            "recommendation",
        }
        assert required_keys.issubset(result.keys())
        assert isinstance(result["installed"], bool)
        assert isinstance(result["process_running"], bool)
        assert isinstance(result["ready"], bool)
        assert isinstance(result["zeroconf_fallback_available"], bool)
        assert isinstance(result["dnssd_dll_paths"], list)
        assert result["service_name"] == "Bonjour Service"

    def test_check_winget_structure(self):
        result = check_winget()
        assert isinstance(result, dict)
        assert "available" in result
        assert "version" in result
        assert "path" in result
        assert "apple_bonjour_available" in result
        assert "install_command" in result
        assert result["install_command"] == "winget install Apple.Bonjour"
        if result["available"]:
            assert result["version"] is not None
            assert result["path"] is not None

    def test_check_runtimes_structure(self):
        result = check_runtimes()
        assert isinstance(result, dict)
        assert "python" in result
        assert "pip" in result
        assert "uv" in result
        assert "dotnet" in result
        assert "git" in result
        assert "compilers" in result
        assert "powershell" in result

        py = result["python"]
        assert "version" in py
        assert "executable" in py
        assert "architecture" in py
        assert "is_64bit" in py
        assert py["version"].startswith("3.")
        assert isinstance(py["is_64bit"], bool)

        dotnet = result["dotnet"]
        assert isinstance(dotnet["runtimes"], list)
        assert isinstance(dotnet["sdks"], list)
        assert isinstance(dotnet["has_desktop_runtime"], bool)
        assert isinstance(dotnet["has_sdk"], bool)

    def test_check_audio_devices_structure(self):
        result = check_audio_devices()
        assert isinstance(result, dict)
        assert "sounddevice_available" in result
        assert "host_apis" in result
        assert "wasapi_available" in result
        assert "directsound_available" in result
        assert "output_devices" in result
        assert "ready" in result
        assert isinstance(result["output_devices"], list)

        if result["sounddevice_available"]:
            assert isinstance(result["host_apis"], list)
            assert isinstance(result["wasapi_available"], bool)
            assert isinstance(result["directsound_available"], bool)

    def test_run_full_diagnostics_structure(self):
        data = run_full_diagnostics()
        assert isinstance(data, dict)
        assert "timestamp" in data
        assert "os_info" in data
        assert "bonjour" in data
        assert "winget" in data
        assert "runtimes" in data
        assert "audio" in data
        assert "summary" in data

        summary = data["summary"]
        assert "ready" in summary
        assert "bonjour_ready" in summary
        assert "audio_ready" in summary
        assert "python_ready" in summary
        assert isinstance(summary["warnings"], list)
        assert isinstance(summary["errors"], list)
        assert isinstance(summary["recommendations"], list)

    def test_format_human_readable(self):
        data = run_full_diagnostics()
        formatted = format_human_readable(data)
        assert isinstance(formatted, str)
        assert "Sonivelt Windows Audio Receiver" in formatted
        assert "[1] Bonjour / mDNS Service" in formatted
        assert "[2] Windows Package Manager (winget)" in formatted
        assert "[3] Runtimes & Development Tools" in formatted
        assert "[4] Audio Output Subsystem" in formatted
        assert "DIAGNOSTICS RESULT:" in formatted


class TestDiagnosticsMockedScenarios:
    """Tests evaluating edge cases, missing components, and fallback behaviors."""

    def test_bonjour_missing_with_zeroconf_fallback(self):
        """When Bonjour is missing, zeroconf should act as fallback and recommend winget."""
        with mock.patch("sonivelt.diagnostics._run_command") as mock_cmd, \
             mock.patch("sonivelt.diagnostics.os.path.exists", return_value=False), \
             mock.patch("sonivelt.diagnostics.winreg", None):
            # sc.exe query fails
            mock_cmd.return_value = (-1, "", "Service not found")

            # Mock zeroconf import available
            with mock.patch.dict("sys.modules", {"zeroconf": mock.MagicMock()}):
                result = check_bonjour()

                assert result["installed"] is False
                assert result["service_status"] == "NOT_FOUND"
                assert result["process_running"] is False
                assert result["zeroconf_fallback_available"] is True
                assert result["ready"] is True
                assert "winget install Apple.Bonjour" in result["recommendation"]
                assert "zeroconf fallback" in result["recommendation"]

    def test_bonjour_and_zeroconf_both_missing(self):
        """When neither Bonjour nor zeroconf is available, ready must be False."""
        with mock.patch("sonivelt.diagnostics._run_command", return_value=(-1, "", "Not found")), \
             mock.patch("sonivelt.diagnostics.os.path.exists", return_value=False), \
             mock.patch("sonivelt.diagnostics.winreg", None), \
             mock.patch.dict("sys.modules", {"zeroconf": None}):
            # Force ImportError when importing zeroconf
            with mock.patch("builtins.__import__", side_effect=ImportError("No module named 'zeroconf'")):
                result = check_bonjour()
                assert result["ready"] is False
                assert "Neither Apple Bonjour nor Python zeroconf is available" in result["recommendation"]

    def test_bonjour_stopped_recommends_start_service(self):
        """When Bonjour is installed but stopped, recommendation should note start-service and fallback."""
        with mock.patch("sonivelt.diagnostics._run_command") as mock_cmd, \
             mock.patch("sonivelt.diagnostics.os.path.exists", return_value=True), \
             mock.patch("sonivelt.diagnostics.winreg", None):
            # sc.exe query returns STOPPED
            mock_cmd.side_effect = [
                (0, "STATE: 1 STOPPED", ""),  # sc.exe query
                (0, "", ""),                  # tasklist
            ]
            with mock.patch.dict("sys.modules", {"zeroconf": mock.MagicMock()}):
                result = check_bonjour()
                assert result["installed"] is True
                assert result["service_status"] == "STOPPED"
                assert result["ready"] is True
                assert "net start" in result["recommendation"]

    def test_winget_missing_handled_gracefully(self):
        """When winget is not in PATH or localappdata, check_winget returns clean dict."""
        with mock.patch("shutil.which", return_value=None), \
             mock.patch("os.path.exists", return_value=False):
            result = check_winget()
            assert result["available"] is False
            assert result["version"] is None
            assert result["path"] is None
            assert result["apple_bonjour_available"] is False
            assert result["install_command"] == "winget install Apple.Bonjour"

    def test_audio_devices_missing_handled_gracefully(self):
        """When audio output cannot be detected, ready is False with error message."""
        with mock.patch.dict("sys.modules", {"sounddevice": None}), \
             mock.patch("sonivelt.diagnostics._run_command", return_value=(-1, "", "No WMI devices")):
            with mock.patch("builtins.__import__", side_effect=ImportError("No sounddevice")):
                result = check_audio_devices()
                assert result["ready"] is False
                assert len(result["output_devices"]) == 0


class TestDiagnosticsCLI:
    """Tests CLI entry point with flags."""

    def test_cli_json_output(self, capsys):
        code = main(["--json"])
        assert code == 0
        captured = capsys.readouterr()
        parsed = json.loads(captured.out)
        assert isinstance(parsed, dict)
        assert "timestamp" in parsed
        assert "summary" in parsed
        assert parsed["summary"]["ready"] is True

    def test_cli_human_readable_output(self, capsys):
        code = main([])
        assert code == 0
        captured = capsys.readouterr()
        assert "Sonivelt Windows Audio Receiver" in captured.out
        assert "DIAGNOSTICS RESULT: [ READY ]" in captured.out

    def test_cli_exit_code_1_on_unready(self):
        with mock.patch("sonivelt.diagnostics.run_full_diagnostics") as mock_diag:
            mock_diag.return_value = {
                "summary": {
                    "ready": False,
                    "warnings": [],
                    "errors": ["Fatal error: No audio output"],
                    "recommendations": ["Fix audio driver"],
                }
            }
            code = main(["--json"])
            assert code == 1
