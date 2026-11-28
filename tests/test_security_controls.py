"""Security regression tests for OWASP Top 10 controls in Sonivelt."""

from __future__ import annotations

import json
import os
import re
import socket
import tempfile
import time
from unittest.mock import MagicMock, patch

from sonivelt.config import ConfigManager
from sonivelt.dacp import DACPRegistry, send_dacp_command
from sonivelt.engine.python_engine import (
    MAX_RTSP_CLIENTS,
    MAX_RTSP_HEADER_BYTES,
    PythonReceiverEngine,
)
from sonivelt.tray.app import AirPlayTrayApp


def test_python_engine_escapes_xml_in_info_plist():
    """A03: Device name with XML special characters must be escaped in /info plist."""
    engine = PythonReceiverEngine(name='PC <script>&"Test"', port=0, host="127.0.0.1")
    resp = engine._process_request("GET /info HTTP/1.1", {}, "")
    assert "200 OK" in resp
    assert "<script>" not in resp
    assert "&lt;script&gt;&amp;" in resp


def test_python_engine_pause_requires_valid_session():
    """A01: RTSP PAUSE must validate the active Session header."""
    engine = PythonReceiverEngine(name="Test", port=0, host="127.0.0.1")
    engine.protocol_state = "PLAYING"
    engine.session_id = "deadbeefcafebabe"

    bad_resp = engine._process_request("PAUSE rtsp://127.0.0.1/1 RTSP/1.0", {"cseq": "5"}, "")
    assert "454 Session Not Found" in bad_resp

    wrong_resp = engine._process_request(
        "PAUSE rtsp://127.0.0.1/1 RTSP/1.0",
        {"cseq": "6", "session": "00000000"},
        "",
    )
    assert "454 Session Not Found" in wrong_resp

    ok_resp = engine._process_request(
        "PAUSE rtsp://127.0.0.1/1 RTSP/1.0",
        {"cseq": "7", "session": "deadbeefcafebabe"},
        "",
    )
    assert "200 OK" in ok_resp


def test_python_engine_session_id_entropy():
    """A01: Generated session_id uses 16 hex characters (64-bit token_hex(8))."""
    engine = PythonReceiverEngine(name="Test", port=0, host="127.0.0.1")
    engine.protocol_state = "ANNOUNCED"
    resp = engine._process_request(
        "SETUP rtsp://127.0.0.1/1/stream=0 RTSP/1.0",
        {"cseq": "1", "transport": "RTP/AVP/UDP;unicast;mode=record"},
        "",
    )
    m = re.search(r"Session:\s*([0-9a-f]+)", resp)
    assert m is not None
    assert len(m.group(1)) == 16


def test_python_engine_rejects_oversized_rtsp_header():
    """A04: Oversized RTSP headers without CRLFCRLF trigger 413 and close."""
    engine = PythonReceiverEngine(name="Test", port=0, host="127.0.0.1")
    engine._is_running = True
    s_server, s_client = socket.socketpair()
    try:
        s_client.sendall(b"OPTIONS * RTSP/1.0\r\nX-Pad: " + (b"A" * (MAX_RTSP_HEADER_BYTES + 128)))
        s_client.shutdown(socket.SHUT_WR)
        engine._handle_client(s_server, ("127.0.0.1", 12345))
        s_client.settimeout(1.0)
        reply = s_client.recv(1024).decode("utf-8", errors="ignore")
        assert "413" in reply
    finally:
        s_client.close()
        s_server.close()


def test_python_engine_rtp_filters_unmatched_source_ip():
    """A04: RTP UDP loop ignores packets not matching _active_client_ip."""
    engine = PythonReceiverEngine(name="Test", port=0, host="127.0.0.1")
    engine.server_rtp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    engine.server_rtp_sock.bind(("127.0.0.1", 0))
    rtp_port = engine.server_rtp_sock.getsockname()[1]

    engine._is_running = True
    engine._active_client_ip = "192.0.2.55"  # Different from 127.0.0.1

    import threading
    t = threading.Thread(target=engine._rtp_listen_loop, daemon=True)
    t.start()
    try:
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sender.sendto(b"\x80\x60" + b"\x00" * 30, ("127.0.0.1", rtp_port))
        sender.close()
        time.sleep(0.1)
        assert engine.received_audio_packets == 0
    finally:
        engine._is_running = False
        t.join(timeout=1.5)
        engine.server_rtp_sock.close()


def test_dacp_registry_rejects_loopback_and_unspecified_ips():
    """A10: DACPRegistry must reject loopback and unspecified IPs from mDNS."""
    reg = DACPRegistry()
    reg.register_endpoint("AAAA", "127.0.0.1", 3689)
    reg.register_endpoint("BBBB", "::1", 3689)
    reg.register_endpoint("CCCC", "0.0.0.0", 3689)
    assert reg.get_endpoint_for_id("AAAA") is None
    assert reg.get_endpoint_for_id("BBBB") is None
    assert reg.get_endpoint_for_id("CCCC") is None

    reg.register_endpoint("DDDD", "192.168.1.50", 3689)
    assert reg.get_endpoint_for_id("DDDD") == ("192.168.1.50", 3689)


def test_dacp_command_allowlist_and_header_sanitization():
    """A03: DACP rejects arbitrary commands and strips CRLF from Active-Remote."""
    assert send_dacp_command("../admin", client_ip="192.168.1.50") is False

    seen_headers = {}
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_conn = MagicMock()

    def _cap(method, path, headers=None):
        seen_headers.update(headers or {})

    mock_conn.request.side_effect = _cap
    mock_conn.getresponse.return_value = mock_resp

    with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as f:
        f.write("DACP-ID: 1234\nActive-Remote: 999\r\nEvil: injected\n")
        temp_path = f.name

    try:
        with patch("sonivelt.dacp.start_dacp_discovery"):
            with patch("http.client.HTTPConnection", return_value=mock_conn):
                ok = send_dacp_command("play", client_ip="192.168.1.50", dacp_file_path=temp_path)
        assert ok is True
        assert "\r" not in seen_headers.get("Active-Remote", "")
        assert "\n" not in seen_headers.get("Active-Remote", "")
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def test_fetch_itunes_artwork_blocks_untrusted_domains_and_oversized_payload():
    """A10/DoS: fetch_itunes_artwork rejects non-Apple domains and >5MiB responses."""
    from scripts.media_controller import fetch_itunes_artwork

    bad_domain_resp = MagicMock()
    bad_domain_resp.status = 200
    bad_domain_resp.read.return_value = json.dumps({
        "results": [{
            "trackName": "Test",
            "artistName": "Artist",
            "artworkUrl100": "https://evil.example.com/100x100bb.jpg",
        }]
    }).encode("utf-8")
    bad_domain_resp.__enter__.return_value = bad_domain_resp

    with patch("urllib.request.OpenerDirector.open", return_value=bad_domain_resp):
        assert fetch_itunes_artwork("Test", "Artist") is None

    oversized_json_resp = MagicMock()
    oversized_json_resp.status = 200
    oversized_json_resp.read.return_value = json.dumps({
        "results": [{
            "trackName": "Test",
            "artistName": "Artist",
            "artworkUrl100": "https://is1-ssl.mzstatic.com/100x100bb.jpg",
        }]
    }).encode("utf-8")
    oversized_json_resp.__enter__.return_value = oversized_json_resp

    oversized_img_resp = MagicMock()
    oversized_img_resp.status = 200
    oversized_img_resp.read.return_value = b"X" * (5 * 1024 * 1024 + 1)
    oversized_img_resp.__enter__.return_value = oversized_img_resp

    def fake_open(self_opener, req, timeout=4.0):
        if "itunes.apple.com" in req.full_url:
            return oversized_json_resp
        return oversized_img_resp

    with patch("urllib.request.OpenerDirector.open", new=fake_open):
        assert fetch_itunes_artwork("Test", "Artist") is None


def test_tray_app_forwards_pin_to_create_engine(tmp_path):
    """A01: AirPlayTrayApp forwards configured PIN to create_engine."""
    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(json.dumps({"device_name": "PC", "port": 5000, "pin": "4321"}), encoding="utf-8")
    cfg = ConfigManager(str(cfg_file))

    with patch("sonivelt.tray.app.create_engine") as mock_create:
        mock_engine = MagicMock()
        mock_engine.current_state = MagicMock(value="STOPPED")
        mock_create.return_value = mock_engine
        with patch("pystray.Icon"):
            AirPlayTrayApp(config_manager=cfg, engine=None, autostart_engine=False)
        assert mock_create.call_args.kwargs.get("pin") == "4321"


def test_firewall_script_restricts_remote_address_to_localsubnet():
    """A01: configure_firewall.ps1 restricts inbound rules to LocalSubnet."""
    content = open("scripts/configure_firewall.ps1", "r", encoding="utf-8").read()
    assert "RemoteAddress" in content
    assert "LocalSubnet" in content
