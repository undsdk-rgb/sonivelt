"""Tests for Windows Media Keys and DACP / MediaRemote Reverse Controls."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest

from sonivelt.dacp import (
    DACPRegistry,
    _clean_header_value,
    dispatch_remote_action,
    read_dacp_credentials,
    send_dacp_command,
)
from sonivelt.media_keys import (
    MEDIA_KEY_ACTIONS,
    VK_MEDIA_NEXT_TRACK,
    VK_MEDIA_PLAY_PAUSE,
    VK_MEDIA_PREV_TRACK,
    VK_MEDIA_STOP,
    MediaKeyHook,
)


class TestDACPRegistry:
    def test_register_and_retrieve_endpoint(self):
        reg = DACPRegistry()
        reg.register_endpoint("50379D516B134549", "192.168.1.50", 50123)
        ep = reg.get_endpoint_for_id("50379D516B134549")
        assert ep == ("192.168.1.50", 50123)

        # Case-insensitive lookup
        ep_lower = reg.get_endpoint_for_id("50379d516b134549")
        assert ep_lower == ("192.168.1.50", 50123)

        # Zero-padded mDNS ID matches unpadded client.dacp ID
        reg.register_endpoint("0033087860C440DB", "192.168.1.101", 56553)
        assert reg.get_endpoint_for_id("33087860C440DB") == ("192.168.1.101", 56553)
        assert reg.get_endpoint_for_id("0033087860c440db") == ("192.168.1.101", 56553)

    def test_candidate_ports_for_ip(self):
        reg = DACPRegistry()
        reg.register_endpoint("DEV1", "192.168.1.60", 49152)
        reg.register_endpoint("DEV2", "192.168.1.60", 52345)
        ports = reg.get_candidate_ports_for_ip("192.168.1.60")
        assert 49152 in ports
        assert 52345 in ports


class TestDACPCredentials:
    def test_clean_header_value(self):
        assert _clean_header_value("DACP-ID: 123456", "DACP-ID:") == "123456"
        assert _clean_header_value("active-remote: 98765", "Active-Remote:") == "98765"
        assert _clean_header_value("  RawValue  ", "Prefix:") == "RawValue"

    def test_read_dacp_credentials_with_prefix(self):
        with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as f:
            f.write("DACP-ID: 50379D516B134549\nActive-Remote: 1681514420\n")
            temp_path = f.name

        try:
            creds = read_dacp_credentials(temp_path)
            assert creds is not None
            dacp_id, active_remote = creds
            assert dacp_id == "50379D516B134549"
            assert active_remote == "1681514420"
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

    def test_read_dacp_credentials_raw_lines(self):
        with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as f:
            f.write("AABBCCDD\n998877\n")
            temp_path = f.name

        try:
            creds = read_dacp_credentials(temp_path)
            assert creds is not None
            assert creds == ("AABBCCDD", "998877")
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

    def test_read_dacp_credentials_missing_file(self):
        assert read_dacp_credentials("C:/non_existent_dacp_file.dacp") is None


class TestDACPCommandDispatch:
    @patch("http.client.HTTPConnection")
    def test_send_dacp_command_success(self, mock_http_conn):
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_conn = MagicMock()
        mock_conn.getresponse.return_value = mock_resp
        mock_http_conn.return_value = mock_conn

        with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as f:
            f.write("DACP-ID: TESTID\nActive-Remote: 12345\n")
            temp_path = f.name

        try:
            res = send_dacp_command("nextitem", client_ip="127.0.0.1", dacp_file_path=temp_path)
            assert res is True
            assert mock_conn.request.called
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

    @patch("http.client.HTTPConnection")
    def test_dispatch_remote_action_routes_correctly(self, mock_http_conn):
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_conn = MagicMock()
        mock_conn.getresponse.return_value = mock_resp
        mock_http_conn.return_value = mock_conn

        with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as f:
            f.write("DACP-ID: TESTID\nActive-Remote: 12345\n")
            temp_path = f.name

        try:
            for action in ("playpause", "nextitem", "previtem", "pause"):
                res = dispatch_remote_action(action, client_ip="127.0.0.1", dacp_file_path=temp_path)
                assert res is True
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)


class TestMediaKeyHook:
    def test_media_key_constants_and_actions(self):
        assert MEDIA_KEY_ACTIONS[VK_MEDIA_PLAY_PAUSE] == "playpause"
        assert MEDIA_KEY_ACTIONS[VK_MEDIA_NEXT_TRACK] == "nextitem"
        assert MEDIA_KEY_ACTIONS[VK_MEDIA_PREV_TRACK] == "previtem"
        assert MEDIA_KEY_ACTIONS[VK_MEDIA_STOP] == "pause"

    def test_hook_lifecycle(self):
        hook = MediaKeyHook()
        assert not hook.is_running()

        if sys.platform == "win32":
            started = hook.start()
            assert started is True
            assert hook.is_running()
            hook.stop()
            assert not hook.is_running()
        else:
            assert hook.start() is False

    def test_hook_dispatch_action(self):
        called_action = []
        hook = MediaKeyHook(on_media_key_callback=lambda act: called_action.append(act))

        with patch("sonivelt.dacp.dispatch_remote_action", return_value=True):
            hook._dispatch_action("nextitem")
            time.sleep(0.3)

        assert "nextitem" in called_action


def test_get_client_ip_ignores_unrelated_ports_like_50005():
    """Verifies netstat parser checks exact local AirPlay ports and ignores :50005 substring matches."""
    from sonivelt.dacp import get_client_ip

    fake_netstat = (
        "  TCP    192.168.1.109:50005    57.144.164.145:443     ESTABLISHED     11312\r\n"
        "  TCP    [fe80::7f66:93f1:cd07:83c2%3]:5001  [fe80::101c:b5af:c5f4:4eb0%3]:56554  ESTABLISHED  21136\r\n"
        "  TCP    192.168.1.109:5001     192.168.1.101:56554    ESTABLISHED     21136\r\n"
    ).encode("latin1")

    with patch("subprocess.check_output", return_value=fake_netstat):
        assert get_client_ip() == "192.168.1.101"

    fake_no_airplay = (
        "  TCP    192.168.1.109:50005    57.144.164.145:443     ESTABLISHED     11312\r\n"
    ).encode("latin1")
    with patch("subprocess.check_output", return_value=fake_no_airplay):
        assert get_client_ip() is None


def test_send_dacp_command_prefers_mdns_endpoint_over_netstat_ip():
    """Verifies mDNS-resolved DACP endpoint (with leading-zero tolerance) takes priority over netstat."""
    from sonivelt.dacp import dacp_registry

    dacp_registry.register_endpoint("0033087860C440DB", "192.168.1.101", 56553)
    with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as f:
        f.write("33087860C440DB\n3737823397\n")
        temp_path = f.name

    seen_urls = []
    mock_resp = MagicMock()
    mock_resp.status = 200

    def fake_conn_factory(host, port, timeout=1.5):
        conn = MagicMock()
        def _req(method, path, headers=None):
            seen_urls.append(f"http://{host}:{port}{path}")
        conn.request.side_effect = _req
        conn.getresponse.return_value = mock_resp
        return conn

    try:
        with patch("sonivelt.dacp.get_client_ip", return_value="10.0.0.99"):
            with patch("sonivelt.dacp.start_dacp_discovery"):
                with patch("http.client.HTTPConnection", side_effect=fake_conn_factory):
                    ok = send_dacp_command("pause", dacp_file_path=temp_path)
        assert ok is True
        assert seen_urls[0] == "http://192.168.1.101:56553/ctrl-int/1/pause"
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)

    def test_hook_action_resolver_translates_playpause(self):
        called_action = []
        dispatched = []
        hook = MediaKeyHook(on_media_key_callback=lambda act: called_action.append(act))
        hook.set_action_resolver(lambda act: "pause" if act == "playpause" else act)

        with patch("sonivelt.dacp.dispatch_remote_action", side_effect=lambda a: dispatched.append(a) or True):
            hook._dispatch_action("playpause")
            time.sleep(0.3)

        assert dispatched == ["pause"]
        assert called_action == ["pause"]


class TestPlaybackStateStore:
    def test_atomic_update_toggle_and_reset(self, tmp_path):
        from sonivelt.playback_state import (
            read_playback_state,
            reset_playback_state,
            update_playback_state,
        )

        state_file = str(tmp_path / "playback_state.json")
        initial = read_playback_state(state_file)
        assert initial["connected"] is False
        assert initial["is_paused"] is False
        assert initial["action_seq"] == 0

        s1 = update_playback_state(
            state_file,
            connected=True,
            toggle_pause=True,
            increment_seq=True,
            last_action="playpause",
            source="media_key",
        )
        assert s1["is_paused"] is True
        assert s1["action_seq"] == 1
        assert s1["source"] == "media_key"

        s2 = update_playback_state(
            state_file,
            toggle_pause=True,
            increment_seq=True,
            last_action="playpause",
            source="media_key",
        )
        assert s2["is_paused"] is False
        assert s2["action_seq"] == 2

        s3 = reset_playback_state(state_file)
        assert s3["connected"] is False
        assert s3["is_paused"] is False
        assert s3["action_seq"] == 2


def test_dacp_registry_unregister_id():
    reg = DACPRegistry()
    reg.register_endpoint("00AABBCC", "192.168.1.77", 51234)
    assert reg.get_endpoint_for_id("AABBCC") == ("192.168.1.77", 51234)
    reg.unregister_id("aabbcc")
    assert reg.get_endpoint_for_id("00AABBCC") is None
    assert reg.get_candidate_ports_for_ip("192.168.1.77") == []


def test_send_dacp_command_bonjour_fallback_when_zeroconf_empty(tmp_path):
    """Verifies Bonjour dns-sd fallback resolves DACP endpoint when Zeroconf cache is empty."""
    from sonivelt.dacp import dacp_registry

    dacp_file = tmp_path / "client.dacp"
    dacp_file.write_text("FEEDBEEF1234\n99887766\n", encoding="utf-8")
    dacp_registry.unregister_id("FEEDBEEF1234")

    def fake_dnssd(args, timeout=0.8, stop_pattern=None):
        if args[0] == "-B":
            return ["15:00:00.000  Add  2  3 local.  _dacp._tcp.  iTunes_Ctrl_00FEEDBEEF1234"]
        if args[0] == "-L":
            return ["iTunes_Ctrl_00FEEDBEEF1234._dacp._tcp.local. can be reached at iPhone.local.:54321 (interface 3)"]
        return []

    seen_urls = []
    mock_resp = MagicMock()
    mock_resp.status = 200

    def fake_conn(host, port, timeout=1.5):
        conn = MagicMock()
        conn.request.side_effect = lambda m, p, headers=None: seen_urls.append(f"http://{host}:{port}{p}")
        conn.getresponse.return_value = mock_resp
        return conn

    with patch("shutil.which", return_value="C:\\Windows\\System32\\dns-sd.exe"):
        with patch("sonivelt.dacp._run_dnssd_brief", side_effect=fake_dnssd):
            with patch("sonivelt.dacp._resolve_mdns_host_ipv4", return_value="192.168.1.120"):
                with patch("sonivelt.dacp.start_dacp_discovery"):
                    with patch("sonivelt.dacp.get_client_ip", return_value=None):
                        with patch("http.client.HTTPConnection", side_effect=fake_conn):
                            ok = send_dacp_command("play", dacp_file_path=str(dacp_file))

    assert ok is True
    assert seen_urls == ["http://192.168.1.120:54321/ctrl-int/1/play"]
    dacp_registry.unregister_id("FEEDBEEF1234")


def test_media_key_hook_ll_fallback_when_register_hotkey_fails():
    """Verifies WH_KEYBOARD_LL fallback activates cleanly when RegisterHotKey fails (e.g. error 1409)."""
    if sys.platform != "win32":
        pytest.skip("Win32-only test")

    import ctypes

    hook = MediaKeyHook()
    with patch.object(ctypes.windll.user32, "RegisterHotKey", return_value=0):
        with patch.object(ctypes.windll.kernel32, "GetLastError", return_value=1409):
            with patch.object(ctypes.windll.user32, "SetWindowsHookExW", return_value=123456) as mock_set_hook:
                with patch.object(ctypes.windll.user32, "UnhookWindowsHookEx", return_value=1) as mock_unhook:
                    started = hook.start()
                    assert started is True
                    assert hook.is_running() is True
                    mock_set_hook.assert_called_once()
                    hook.stop()
                    assert not hook.is_running()
                    mock_unhook.assert_called_once_with(123456)
