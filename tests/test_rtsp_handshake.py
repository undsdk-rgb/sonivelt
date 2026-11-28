"""
tests/test_rtsp_handshake.py
============================
Opaque-Box RTSP / RAOP Protocol Handshake and Session Negotiation Tests.

Covers:
- Tier 1: Feature Coverage (OPTIONS, ANNOUNCE with SDP, SETUP RTP port allocation, RECORD, TEARDOWN)
- Tier 2: Boundary & Error Cases (unsupported methods 405, missing CSeq 400, out-of-order RECORD 455, invalid session 454, malformed SDP)
- Tier 3: Cross-Feature Combinations & Concurrency (interleaved CSeq tracking, abrupt client disconnect cleanup)
- Tier 4: Real-World Workloads (full session with RTP UDP packet transfer, rapid 5x reconnect stress test)
"""

import socket
import threading
import time
import re
from typing import Dict, Tuple, Optional
import pytest


class MockRAOPServer:
    """A realistic, RFC-compliant RTSP RAOP mock server for testing client negotiations."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self.host = host
        self.requested_port = port
        self.actual_port = 0
        self.server_socket: Optional[socket.socket] = None
        self.running = False
        self.thread: Optional[threading.Thread] = None

        # Session state
        self.session_id: Optional[str] = None
        self.state = "INIT"  # INIT -> ANNOUNCED -> READY (SETUP) -> PLAYING (RECORD)
        self.client_rtp_port = 0
        self.server_rtp_port = 0
        self.server_rtp_sock: Optional[socket.socket] = None
        self.received_audio_packets = 0
        self.received_packet_bytes = 0
        self.disconnect_handled = False
        self._lock = threading.Lock()

    def start(self):
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server_socket.bind((self.host, self.requested_port))
        self.actual_port = self.server_socket.getsockname()[1]
        self.server_socket.listen(5)
        self.running = True

        # Pre-allocate server RTP UDP socket on an ephemeral port
        self.server_rtp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.server_rtp_sock.bind((self.host, 0))
        self.server_rtp_port = self.server_rtp_sock.getsockname()[1]

        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

        # Audio packet receiver thread
        self.audio_thread = threading.Thread(target=self._rtp_listen_loop, daemon=True)
        self.audio_thread.start()

    def _rtp_listen_loop(self):
        self.server_rtp_sock.settimeout(0.5)
        while self.running:
            try:
                data, _ = self.server_rtp_sock.recvfrom(2048)
                with self._lock:
                    self.received_audio_packets += 1
                    self.received_packet_bytes += len(data)
            except (socket.timeout, OSError):
                continue

    def _accept_loop(self):
        self.server_socket.settimeout(0.5)
        while self.running:
            try:
                client_sock, _ = self.server_socket.accept()
                threading.Thread(target=self._handle_client, args=(client_sock,), daemon=True).start()
            except (socket.timeout, OSError):
                continue

    def _handle_client(self, client_sock: socket.socket):
        client_sock.settimeout(2.0)
        buffer = ""
        try:
            while self.running:
                data = client_sock.recv(4096)
                if not data:
                    with self._lock:
                        self.disconnect_handled = True
                    break
                buffer += data.decode("utf-8", errors="replace")

                while "\r\n\r\n" in buffer:
                    header_part, rest = buffer.split("\r\n\r\n", 1)
                    lines = header_part.split("\r\n")
                    request_line = lines[0]
                    headers = {}
                    for line in lines[1:]:
                        if ":" in line:
                            k, v = line.split(":", 1)
                            headers[k.strip().lower()] = v.strip()

                    # Check Content-Length for body
                    content_length = int(headers.get("content-length", 0))
                    if len(rest) < content_length:
                        # Wait for complete body
                        break
                    body = rest[:content_length]
                    buffer = rest[content_length:]

                    response = self._process_request(request_line, headers, body)
                    client_sock.sendall(response.encode("utf-8"))
        except (socket.timeout, ConnectionError, OSError):
            with self._lock:
                self.disconnect_handled = True
        finally:
            client_sock.close()

    def _process_request(self, request_line: str, headers: Dict[str, str], body: str) -> str:
        parts = request_line.split()
        if len(parts) < 3:
            return "RTSP/1.0 400 Bad Request\r\n\r\n"

        method, uri, protocol = parts[0], parts[1], parts[2]
        cseq = headers.get("cseq")

        if not cseq:
            return "RTSP/1.0 400 Bad Request\r\n\r\n"

        supported_methods = ["OPTIONS", "ANNOUNCE", "SETUP", "RECORD", "TEARDOWN", "FLUSH"]
        if method not in supported_methods:
            return f"RTSP/1.0 405 Method Not Allowed\r\nCSeq: {cseq}\r\n\r\n"

        with self._lock:
            if method == "OPTIONS":
                return (
                    f"RTSP/1.0 200 OK\r\n"
                    f"CSeq: {cseq}\r\n"
                    f"Public: OPTIONS, ANNOUNCE, SETUP, RECORD, TEARDOWN, FLUSH\r\n\r\n"
                )

            elif method == "ANNOUNCE":
                if self.state in ("READY", "PLAYING"):
                    return f"RTSP/1.0 455 Method Not Valid in This State\r\nCSeq: {cseq}\r\n\r\n"

                # Validate SDP payload
                if "application/sdp" in headers.get("content-type", "") and "AppleLossless" in body:
                    self.state = "ANNOUNCED"
                    return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"
                elif not body or "m=audio" not in body:
                    return f"RTSP/1.0 400 Malformed SDP\r\nCSeq: {cseq}\r\n\r\n"
                self.state = "ANNOUNCED"
                return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"

            elif method == "SETUP":
                if self.state != "ANNOUNCED":
                    return f"RTSP/1.0 455 Method Not Valid in This State\r\nCSeq: {cseq}\r\n\r\n"

                transport = headers.get("transport", "")
                # Extract client ports if present
                m = re.search(r"control_port=(\d+)", transport)
                if m:
                    self.client_rtp_port = int(m.group(1))

                self.session_id = "12345678"
                self.state = "READY"
                resp_transport = (
                    f"RTP/AVP/UDP;unicast;mode=record;"
                    f"server_port={self.server_rtp_port};control_port={self.server_rtp_port + 1};timing_port={self.server_rtp_port + 2}"
                )
                return (
                    f"RTSP/1.0 200 OK\r\n"
                    f"CSeq: {cseq}\r\n"
                    f"Transport: {resp_transport}\r\n"
                    f"Session: {self.session_id}\r\n\r\n"
                )

            elif method == "RECORD":
                req_session = headers.get("session")
                if self.state != "READY":
                    return f"RTSP/1.0 455 Method Not Valid in This State\r\nCSeq: {cseq}\r\n\r\n"
                if not req_session or req_session != self.session_id:
                    return f"RTSP/1.0 454 Session Not Found\r\nCSeq: {cseq}\r\n\r\n"

                self.state = "PLAYING"
                return (
                    f"RTSP/1.0 200 OK\r\n"
                    f"CSeq: {cseq}\r\n"
                    f"Session: {self.session_id}\r\n"
                    f"Audio-Latency: 11025\r\n\r\n"
                )

            elif method == "TEARDOWN":
                req_session = headers.get("session")
                if not req_session or req_session != self.session_id:
                    return f"RTSP/1.0 454 Session Not Found\r\nCSeq: {cseq}\r\n\r\n"

                self.state = "INIT"
                self.session_id = None
                return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"

            elif method == "FLUSH":
                return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"

        return "RTSP/1.0 500 Internal Error\r\n\r\n"

    def stop(self):
        self.running = False
        if self.server_socket:
            try:
                self.server_socket.close()
            except OSError:
                pass
        if self.server_rtp_sock:
            try:
                self.server_rtp_sock.close()
            except OSError:
                pass


@pytest.fixture
def rtsp_server():
    server = MockRAOPServer()
    server.start()
    yield server
    server.stop()


def send_rtsp_request(sock: socket.socket, request_text: str) -> str:
    """Helper to send request and read full RTSP response."""
    sock.sendall(request_text.encode("utf-8"))
    response = ""
    while "\r\n\r\n" not in response:
        chunk = sock.recv(2048).decode("utf-8")
        if not chunk:
            break
        response += chunk
    return response


# ==============================================================================
# Tier 1: Feature Coverage (Happy-path tests)
# ==============================================================================

def test_tier1_rtsp_options_method(rtsp_server):
    """Tier 1: Verify OPTIONS returns 200 OK, CSeq reflection, and Public header."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        req = "OPTIONS * RTSP/1.0\r\nCSeq: 1\r\nUser-Agent: AirPlay/320.20\r\n\r\n"
        resp = send_rtsp_request(client, req)
        assert "200 OK" in resp
        assert "CSeq: 1" in resp
        assert "Public:" in resp
        for method in ["OPTIONS", "ANNOUNCE", "SETUP", "RECORD", "TEARDOWN"]:
            assert method in resp
    finally:
        client.close()


def test_tier1_rtsp_announce_with_sdp(rtsp_server):
    """Tier 1: Verify ANNOUNCE with valid SDP returns 200 OK."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        sdp = (
            "v=0\r\n"
            "o=AirTunes 12345 0 IN IP4 127.0.0.1\r\n"
            "s=AirTunes\r\n"
            "t=0 0\r\n"
            "m=audio 0 RTP/AVP 96\r\n"
            "a=rtpmap:96 AppleLossless\r\n"
            "a=fmtp:96 352 0 16 40 10 14 2 255 0 0 44100\r\n"
        )
        req = (
            f"ANNOUNCE rtsp://127.0.0.1/12345 RTSP/1.0\r\n"
            f"CSeq: 2\r\n"
            f"Content-Type: application/sdp\r\n"
            f"Content-Length: {len(sdp)}\r\n\r\n{sdp}"
        )
        resp = send_rtsp_request(client, req)
        assert "200 OK" in resp
        assert "CSeq: 2" in resp
        assert rtsp_server.state == "ANNOUNCED"
    finally:
        client.close()


def test_tier1_rtsp_setup_allocates_rtp_ports(rtsp_server):
    """Tier 1: Verify SETUP returns server_port and Session identifier."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        # 1. Announce
        sdp = "v=0\r\nm=audio 0 RTP/AVP 96\r\na=rtpmap:96 AppleLossless\r\n"
        client.sendall(
            f"ANNOUNCE rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 1\r\n"
            f"Content-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}".encode("utf-8")
        )
        client.recv(1024)

        # 2. Setup
        setup_req = (
            "SETUP rtsp://127.0.0.1/1/stream=0 RTSP/1.0\r\n"
            "CSeq: 2\r\n"
            "Transport: RTP/AVP/UDP;unicast;mode=record;control_port=6001;timing_port=6002\r\n\r\n"
        )
        resp = send_rtsp_request(client, setup_req)
        assert "200 OK" in resp
        assert "CSeq: 2" in resp
        assert "Transport:" in resp
        assert "server_port=" in resp
        assert "Session:" in resp
        assert rtsp_server.state == "READY"
    finally:
        client.close()


def test_tier1_rtsp_record_initiates_streaming(rtsp_server):
    """Tier 1: Verify RECORD transitions session to active streaming state."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        # Handshake sequence: ANNOUNCE -> SETUP -> RECORD
        sdp = "v=0\r\nm=audio 0 RTP/AVP 96\r\na=rtpmap:96 AppleLossless\r\n"
        send_rtsp_request(client, f"ANNOUNCE rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 1\r\nContent-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}")
        setup_resp = send_rtsp_request(client, "SETUP rtsp://127.0.0.1/1/stream=0 RTSP/1.0\r\nCSeq: 2\r\nTransport: RTP/AVP/UDP;unicast;mode=record\r\n\r\n")

        session_id = re.search(r"Session:\s*(\w+)", setup_resp).group(1)

        record_req = f"RECORD rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 3\r\nSession: {session_id}\r\nRange: npt=0-\r\n\r\n"
        resp = send_rtsp_request(client, record_req)
        assert "200 OK" in resp
        assert "CSeq: 3" in resp
        assert rtsp_server.state == "PLAYING"
    finally:
        client.close()


def test_tier1_rtsp_teardown_terminates_session(rtsp_server):
    """Tier 1: Verify TEARDOWN closes active streaming session."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        sdp = "v=0\r\nm=audio 0 RTP/AVP 96\r\na=rtpmap:96 AppleLossless\r\n"
        send_rtsp_request(client, f"ANNOUNCE rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 1\r\nContent-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}")
        setup_resp = send_rtsp_request(client, "SETUP rtsp://127.0.0.1/1/stream=0 RTSP/1.0\r\nCSeq: 2\r\nTransport: RTP/AVP/UDP;unicast;mode=record\r\n\r\n")
        session_id = re.search(r"Session:\s*(\w+)", setup_resp).group(1)
        send_rtsp_request(client, f"RECORD rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 3\r\nSession: {session_id}\r\n\r\n")

        # TEARDOWN
        teardown_req = f"TEARDOWN rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 4\r\nSession: {session_id}\r\n\r\n"
        resp = send_rtsp_request(client, teardown_req)
        assert "200 OK" in resp
        assert "CSeq: 4" in resp
        assert rtsp_server.state == "INIT"
        assert rtsp_server.session_id is None
    finally:
        client.close()


# ==============================================================================
# Tier 2: Boundary & Error Cases
# ==============================================================================

def test_tier2_rtsp_unsupported_method_error(rtsp_server):
    """Tier 2: Unknown or disallowed HTTP/RTSP methods return 405 Method Not Allowed."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        req = "POST /api/upload HTTP/1.1\r\nCSeq: 99\r\n\r\n"
        resp = send_rtsp_request(client, req)
        assert "405 Method Not Allowed" in resp
        assert "CSeq: 99" in resp
    finally:
        client.close()


def test_tier2_rtsp_missing_cseq_header(rtsp_server):
    """Tier 2: Requests without CSeq header are rejected with 400 Bad Request."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        req = "OPTIONS * RTSP/1.0\r\nUser-Agent: CorruptClient\r\n\r\n"
        resp = send_rtsp_request(client, req)
        assert "400 Bad Request" in resp
    finally:
        client.close()


def test_tier2_rtsp_out_of_order_setup_without_announce(rtsp_server):
    """Tier 2: Sending SETUP before ANNOUNCE returns 455 Method Not Valid in This State."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        req = (
            "SETUP rtsp://127.0.0.1/1/stream=0 RTSP/1.0\r\n"
            "CSeq: 1\r\n"
            "Transport: RTP/AVP/UDP;unicast;mode=record;control_port=6001\r\n\r\n"
        )
        resp = send_rtsp_request(client, req)
        assert "455 Method Not Valid in This State" in resp
        assert "CSeq: 1" in resp
    finally:
        client.close()


def test_tier2_python_engine_out_of_order_setup_without_announce():
    """Tier 2: Real PythonReceiverEngine rejects SETUP in INIT state before ANNOUNCE with 455."""
    from sonivelt.engine.python_engine import PythonReceiverEngine

    engine = PythonReceiverEngine(name="TestSetupReject", port=0)
    assert engine.start() is True
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        client.connect(("127.0.0.1", engine.port))
        req = (
            "SETUP rtsp://127.0.0.1/stream RTSP/1.0\r\n"
            "CSeq: 42\r\n"
            "Transport: RTP/AVP/UDP;unicast;mode=record;control_port=6001\r\n\r\n"
        )
        resp = send_rtsp_request(client, req)
        assert "455 Method Not Valid in This State" in resp
        assert "CSeq: 42" in resp
    finally:
        client.close()
        engine.stop()


def test_tier2_rtsp_out_of_order_record_without_setup(rtsp_server):
    """Tier 2: Sending RECORD before SETUP returns 455 Method Not Valid in This State."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        req = "RECORD rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 1\r\nSession: 9999\r\n\r\n"
        resp = send_rtsp_request(client, req)
        assert "455 Method Not Valid in This State" in resp
    finally:
        client.close()


def test_tier2_rtsp_invalid_session_id(rtsp_server):
    """Tier 2: Supplying wrong Session ID returns 454 Session Not Found."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        sdp = "v=0\r\nm=audio 0 RTP/AVP 96\r\na=rtpmap:96 AppleLossless\r\n"
        send_rtsp_request(client, f"ANNOUNCE rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 1\r\nContent-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}")
        send_rtsp_request(client, "SETUP rtsp://127.0.0.1/1/stream=0 RTSP/1.0\r\nCSeq: 2\r\nTransport: RTP/AVP/UDP;unicast;mode=record\r\n\r\n")

        # Send RECORD with completely bogus session ID
        bad_req = "RECORD rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 3\r\nSession: NON_EXISTENT_SESSION_999\r\n\r\n"
        resp = send_rtsp_request(client, bad_req)
        assert "454 Session Not Found" in resp
    finally:
        client.close()


def test_tier2_rtsp_malformed_sdp_payload(rtsp_server):
    """Tier 2: Empty or non-audio SDP payload is rejected safely."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        bad_sdp = "random-unstructured-garbage-data-without-m-audio"
        req = (
            f"ANNOUNCE rtsp://127.0.0.1/1 RTSP/1.0\r\n"
            f"CSeq: 1\r\n"
            f"Content-Type: application/sdp\r\n"
            f"Content-Length: {len(bad_sdp)}\r\n\r\n{bad_sdp}"
        )
        resp = send_rtsp_request(client, req)
        assert "400 Malformed SDP" in resp
    finally:
        client.close()


# ==============================================================================
# Tier 3: Cross-Feature Combinations & Concurrency
# ==============================================================================

def test_tier3_rtsp_interleaved_cseq_tracking(rtsp_server):
    """Tier 3: Server reliably reflects arbitrarily numbered, non-monotonic CSeqs."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        cseqs = [1, 999, 42, 8888, 7]
        for cseq in cseqs:
            req = f"OPTIONS * RTSP/1.0\r\nCSeq: {cseq}\r\n\r\n"
            resp = send_rtsp_request(client, req)
            assert f"CSeq: {cseq}" in resp
    finally:
        client.close()


def test_tier3_rtsp_client_abrupt_disconnect(rtsp_server):
    """Tier 3: Client socket crash/FIN during active negotiation cleans up gracefully."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))

    # Send ANNOUNCE then abruptly close socket without TEARDOWN
    sdp = "v=0\r\nm=audio 0 RTP/AVP 96\r\na=rtpmap:96 AppleLossless\r\n"
    client.sendall(f"ANNOUNCE rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 1\r\nContent-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}".encode())
    client.close()  # Abrupt closure

    # Wait for server thread to detect disconnect
    start = time.time()
    while time.time() - start < 1.5:
        if rtsp_server.disconnect_handled:
            break
        time.sleep(0.05)
    assert rtsp_server.disconnect_handled is True


# ==============================================================================
# Tier 4: Real-World Workload Scenarios
# ==============================================================================

def test_tier4_rtsp_full_session_with_rtp_audio_packets(rtsp_server):
    """Tier 4: Complete real-world session negotiation followed by synthetic RTP UDP packet delivery."""
    client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    client.connect((rtsp_server.host, rtsp_server.actual_port))
    try:
        # 1. OPTIONS
        send_rtsp_request(client, "OPTIONS * RTSP/1.0\r\nCSeq: 1\r\n\r\n")

        # 2. ANNOUNCE
        sdp = "v=0\r\nm=audio 0 RTP/AVP 96\r\na=rtpmap:96 AppleLossless\r\n"
        send_rtsp_request(client, f"ANNOUNCE rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 2\r\nContent-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}")

        # 3. SETUP
        setup_resp = send_rtsp_request(client, "SETUP rtsp://127.0.0.1/1/stream=0 RTSP/1.0\r\nCSeq: 3\r\nTransport: RTP/AVP/UDP;unicast;mode=record\r\n\r\n")
        server_port = int(re.search(r"server_port=(\d+)", setup_resp).group(1))
        session_id = re.search(r"Session:\s*(\w+)", setup_resp).group(1)

        # 4. RECORD
        send_rtsp_request(client, f"RECORD rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 4\r\nSession: {session_id}\r\n\r\n")
        assert rtsp_server.state == "PLAYING"

        # 5. Inject 5 synthetic RTP audio packets via UDP
        udp_sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        synthetic_rtp_header = b"\x80\x60\x00\x01\x00\x00\x00\x00\x12\x34\x56\x78"
        pcm_payload = b"\x00" * 352  # 352 samples of audio payload
        packet = synthetic_rtp_header + pcm_payload

        for _ in range(5):
            udp_sender.sendto(packet, ("127.0.0.1", server_port))
            time.sleep(0.01)
        udp_sender.close()

        # Wait for receiver thread to process packets
        time.sleep(0.1)
        assert rtsp_server.received_audio_packets >= 5
        assert rtsp_server.received_packet_bytes >= 5 * len(packet)

        # 6. TEARDOWN
        send_rtsp_request(client, f"TEARDOWN rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: 5\r\nSession: {session_id}\r\n\r\n")
        assert rtsp_server.state == "INIT"
    finally:
        client.close()


def test_tier4_rtsp_rapid_reconnect_stress(rtsp_server):
    """Tier 4: Rapid sequential connect-disconnect cycles stress test."""
    cycles = 5
    for i in range(cycles):
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.connect((rtsp_server.host, rtsp_server.actual_port))

        resp = send_rtsp_request(client, f"OPTIONS * RTSP/1.0\r\nCSeq: {i + 1}\r\n\r\n")
        assert "200 OK" in resp

        sdp = "v=0\r\nm=audio 0 RTP/AVP 96\r\na=rtpmap:96 AppleLossless\r\n"
        send_rtsp_request(client, f"ANNOUNCE rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: {i + 2}\r\nContent-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}")

        setup_resp = send_rtsp_request(client, f"SETUP rtsp://127.0.0.1/1/stream=0 RTSP/1.0\r\nCSeq: {i + 3}\r\nTransport: RTP/AVP/UDP;unicast;mode=record\r\n\r\n")
        session_id = re.search(r"Session:\s*(\w+)", setup_resp).group(1)

        send_rtsp_request(client, f"TEARDOWN rtsp://127.0.0.1/1 RTSP/1.0\r\nCSeq: {i + 4}\r\nSession: {session_id}\r\n\r\n")
        client.close()

    assert rtsp_server.state == "INIT"
