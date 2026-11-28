"""Pure Python AirPlay / RAOP Audio Receiver Engine.

Implements:
- mDNS announcement via Zeroconf (_raop._tcp.local.)
- Multi-client threaded RTSP server handling OPTIONS, ANNOUNCE, SETUP, RECORD, PAUSE, TEARDOWN, FLUSH
- RTP UDP audio stream listener
- Low-latency PCM audio playback via WASAPI (sounddevice)
- Dynamic device rename support
"""

from __future__ import annotations

import logging
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

import sounddevice as sd
from zeroconf import IPVersion, ServiceInfo, Zeroconf

from sonivelt.engine.base import BaseReceiverEngine, EngineStartError, EngineStopError
from sonivelt.engine.log_parser import ReceiverState, StatusLogParser

logger = logging.getLogger(__name__)

AIRPLAY_SERVICE_TYPE = "_raop._tcp.local."
AIRPLAY_V2_SERVICE_TYPE = "_airplay._tcp.local."
MAX_RTSP_HEADER_BYTES = 16384
MAX_RTSP_CLIENTS = 16
DEFAULT_RAOP_PROPERTIES: Dict[str, str] = {
    "ch": "2",          # Audio channels: 2 (stereo)
    "sr": "44100",      # Sample rate: 44.1 kHz
    "ss": "16",         # Sample size: 16-bit
    "tp": "UDP",        # Transport protocol: UDP
    "pw": "false",      # Password required: false
    "sm": "false",      # Seamless mode
    "sv": "false",      # Software volume
    "ek": "1",          # Encryption key type (1 = Apple Lossless)
    "et": "0,1",        # Supported encryption types
    "cn": "0,1",        # Audio codecs (0=PCM, 1=ALAC)
    "txtvers": "1",     # TXT record version
}


def _get_mac_address() -> str:
    """Returns a 12-character uppercase hexadecimal MAC address without separators."""
    node = uuid.getnode()
    return f"{node:012X}"[-12:]


def _format_raop_name(mac_address: str, device_name: str) -> str:
    """Formats full service instance name: <MAC_CLEAN>@<DeviceName>._raop._tcp.local."""
    clean_mac = mac_address.replace(":", "").replace("-", "").upper()
    prefix = f"{clean_mac}@"
    # RFC 1035 §2.3.1: Each DNS label cannot exceed 63 octets in UTF-8
    max_name_bytes = 63 - len(prefix.encode("utf-8"))
    encoded = device_name.encode("utf-8")
    if len(encoded) > max_name_bytes:
        truncated = encoded[:max_name_bytes].decode("utf-8", errors="ignore")
    else:
        truncated = device_name
    return f"{prefix}{truncated}.{AIRPLAY_SERVICE_TYPE}"


class PythonReceiverEngine(BaseReceiverEngine):
    """Production-grade pure Python AirPlay / RAOP audio receiver engine."""

    def __init__(
        self,
        name: str = "Sonivelt",
        port: int = 5000,
        host: str = "0.0.0.0",  # nosec B104 - AirPlay/RAOP LAN discovery requires binding all interfaces
        log_parser: Optional[StatusLogParser] = None,
    ):
        super().__init__(name=name, port=port, log_parser=log_parser)
        self.host = host
        self.mac_address = _get_mac_address()

        # Network server components
        self._server_sock: Optional[socket.socket] = None
        self._accept_thread: Optional[threading.Thread] = None
        self._client_sockets: List[socket.socket] = []

        # RTP UDP socket
        self.server_rtp_sock: Optional[socket.socket] = None
        self.server_rtp_port: int = 0
        self._rtp_thread: Optional[threading.Thread] = None

        # Audio stream
        self._audio_stream: Optional[sd.RawOutputStream] = None

        # mDNS
        self._zeroconf: Optional[Zeroconf] = None
        self._service_info: Optional[ServiceInfo] = None
        self._airplay_service_info: Optional[ServiceInfo] = None
        self._bonjour_procs: List[subprocess.Popen] = []

        # Protocol state
        self.session_id: Optional[str] = None
        self.protocol_state: str = "INIT"  # INIT -> ANNOUNCED -> READY -> PLAYING
        self.client_rtp_port: int = 0
        self.received_audio_packets: int = 0
        self.received_packet_bytes: int = 0
        self._active_client_sock: Optional[socket.socket] = None
        self._active_client_ip: Optional[str] = None

    def start(self) -> bool:
        """Starts the RTSP server, RTP listener, audio pipeline, and mDNS announcement."""
        with self._lock:
            if self._is_running:
                return True

            logger.info("Starting PythonReceiverEngine on port %s (name: %s)", self.port, self.name)

            # 1. Start RTSP TCP server socket
            try:
                self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self._server_sock.bind((self.host, self.port))
                self._server_sock.listen(5)
                # If port was 0, capture actual assigned port
                self.port = self._server_sock.getsockname()[1]
            except Exception as e:
                if self._server_sock:
                    self._server_sock.close()
                    self._server_sock = None
                raise EngineStartError(f"Failed to bind RTSP TCP port {self.port}: {e}") from e

            # 2. Allocate UDP socket for RTP audio stream (prefer 6000-6010 to match firewall rules)
            self.server_rtp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.server_rtp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
            bound = False
            for port_candidate in range(6000, 6011):
                try:
                    self.server_rtp_sock.bind((self.host, port_candidate))
                    self.server_rtp_port = port_candidate
                    bound = True
                    break
                except OSError:
                    continue
            if not bound:
                try:
                    self.server_rtp_sock.bind((self.host, 0))
                    self.server_rtp_port = self.server_rtp_sock.getsockname()[1]
                except Exception as e:
                    self._server_sock.close()
                    self._server_sock = None
                    raise EngineStartError(f"Failed to bind RTP UDP socket: {e}") from e

            self._is_running = True
            self.protocol_state = "INIT"

            # 3. Start background threads
            self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True, name="RTSP-Accept")
            self._accept_thread.start()

            self._rtp_thread = threading.Thread(target=self._rtp_listen_loop, daemon=True, name="RTP-Listen")
            self._rtp_thread.start()

            # 4. Register mDNS / Zeroconf announcement
            self._register_mdns()

            # 5. Notify status: WAITING
            self._notify_status("WAITING", f"Listening for connections on port {self.port}")
            return True

    def _register_mdns(self) -> None:
        """Publishes the RAOP and AirPlay services on mDNS using Zeroconf and native Bonjour."""
        try:
            full_name = _format_raop_name(self.mac_address, self.name)
            props_bytes = {k.encode("utf-8"): v.encode("utf-8") for k, v in DEFAULT_RAOP_PROPERTIES.items()}

            # Determine local network IP addresses (exclude 127.0.0.1 if real LAN IP exists)
            local_ips: List[str] = []
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.connect(("8.8.8.8", 80))
                detected_ip = s.getsockname()[0]
                s.close()
                if detected_ip and detected_ip != "127.0.0.1":
                    local_ips.append(detected_ip)
            except Exception:
                pass

            try:
                hostname = socket.gethostname()
                for ip in socket.gethostbyname_ex(hostname)[2]:
                    if ip and not ip.startswith("127.") and ip not in local_ips:
                        local_ips.append(ip)
            except Exception:
                pass

            if not local_ips:
                local_ips = ["127.0.0.1"]

            addresses = [socket.inet_aton(ip) for ip in local_ips]

            host_clean = self.name.replace(" ", "-").encode("utf-8")[:50].decode("utf-8", errors="ignore")
            server_host = f"{host_clean}.local."

            # 1. Register _raop._tcp.local.
            self._service_info = ServiceInfo(
                type_=AIRPLAY_SERVICE_TYPE,
                name=full_name,
                addresses=addresses,
                port=self.port,
                properties=props_bytes,
                server=server_host,
            )

            # 2. Register _airplay._tcp.local. (for iOS Control Center & modern AirPlay discovery)
            clean_mac = self.mac_address.replace(":", "").replace("-", "").upper()
            formatted_mac = ":".join(clean_mac[i:i+2] for i in range(0, 12, 2))
            airplay_props: Dict[str, str] = {
                "deviceid": formatted_mac,
                "features": "0x1E",
                "model": "AirPort10,115",
                "srcvers": "220.68",
                "flags": "0x4",
                "vv": "2",
            }
            airplay_props_bytes = {k.encode("utf-8"): v.encode("utf-8") for k, v in airplay_props.items()}
            airplay_full_name = f"{self.name}.{AIRPLAY_V2_SERVICE_TYPE}"

            self._airplay_service_info = ServiceInfo(
                type_=AIRPLAY_V2_SERVICE_TYPE,
                name=airplay_full_name,
                addresses=addresses,
                port=self.port,
                properties=airplay_props_bytes,
                server=server_host,
            )

            if self._zeroconf is None:
                self._zeroconf = Zeroconf(ip_version=IPVersion.V4Only)
            self._zeroconf.register_service(self._service_info)
            self._zeroconf.register_service(self._airplay_service_info)
            logger.info("Registered mDNS services via Zeroconf on port %s", self.port)

            # 3. If native Apple Bonjour (dns-sd.exe) is available, also register with the system Bonjour daemon
            dns_sd_path = shutil.which("dns-sd")
            if dns_sd_path:
                creation_flags = 0x08000000 if sys.platform == "win32" else 0
                raop_short_name = full_name.replace(f".{AIRPLAY_SERVICE_TYPE}", "")
                raop_cmd = [
                    dns_sd_path, "-R", raop_short_name, "_raop._tcp", "local", str(self.port)
                ] + [f"{k}={v}" for k, v in DEFAULT_RAOP_PROPERTIES.items()]
                try:
                    p1 = subprocess.Popen(raop_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creation_flags)
                    self._bonjour_procs.append(p1)
                except Exception as e:
                    logger.debug("Bonjour RAOP register notice: %s", e)

                airplay_cmd = [
                    dns_sd_path, "-R", self.name, "_airplay._tcp", "local", str(self.port)
                ] + [f"{k}={v}" for k, v in airplay_props.items()]
                try:
                    p2 = subprocess.Popen(airplay_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=creation_flags)
                    self._bonjour_procs.append(p2)
                except Exception as e:
                    logger.debug("Bonjour AirPlay register notice: %s", e)
                logger.info("Registered mDNS services directly with Apple Bonjour daemon.")

        except Exception as e:
            logger.warning("mDNS registration notice: %s", e)

    def _unregister_mdns(self) -> None:
        """Unregisters mDNS services from Zeroconf and terminates Bonjour daemon processes."""
        for p in self._bonjour_procs:
            try:
                p.terminate()
                p.kill()
            except Exception:
                pass
        self._bonjour_procs.clear()

        if self._zeroconf:
            if self._service_info:
                try:
                    self._zeroconf.unregister_service(self._service_info)
                except Exception as e:
                    logger.warning("mDNS unregister notice: %s", e)
                self._service_info = None
            if self._airplay_service_info:
                try:
                    self._zeroconf.unregister_service(self._airplay_service_info)
                except Exception as e:
                    logger.warning("mDNS unregister airplay notice: %s", e)
                self._airplay_service_info = None

    def update_device_name(self, new_name: str) -> None:
        """Dynamically re-announces the device on mDNS with a new name."""
        with self._lock:
            self.name = new_name
            if self._is_running and self._zeroconf:
                self._unregister_mdns()
                self._register_mdns()

    def _init_audio(self) -> None:
        """Initializes low-latency WASAPI PCM output stream."""
        if self._audio_stream is not None:
            return
        try:
            self._audio_stream = sd.RawOutputStream(
                samplerate=44100,
                channels=2,
                dtype="int16",
                blocksize=1024,
            )
            self._audio_stream.start()
            logger.info("Initialized WASAPI audio output stream at 44.1 kHz stereo.")
        except Exception as e:
            logger.warning("Could not initialize audio output device (may be headless/virtual): %s", e)
            self._audio_stream = None

    def _close_audio(self) -> None:
        """Closes the audio output stream."""
        if self._audio_stream is not None:
            try:
                self._audio_stream.stop()
                self._audio_stream.close()
            except Exception as e:
                logger.warning("Audio stream close notice: %s", e)
            self._audio_stream = None

    def _accept_loop(self) -> None:
        """Accepts incoming RTSP client connections."""
        while self._is_running and self._server_sock:
            try:
                self._server_sock.settimeout(0.5)
                client_sock, addr = self._server_sock.accept()
                logger.info("Accepted incoming client connection from %s", addr)
                with self._lock:
                    if len(self._client_sockets) >= MAX_RTSP_CLIENTS:
                        logger.warning("Max RTSP client limit (%d) reached; rejecting %s", MAX_RTSP_CLIENTS, addr)
                        try:
                            client_sock.close()
                        except OSError:
                            pass
                        continue
                    self._client_sockets.append(client_sock)
                threading.Thread(
                    target=self._handle_client,
                    args=(client_sock, addr),
                    daemon=True,
                    name="RTSP-Client",
                ).start()
            except (socket.timeout, OSError):
                continue

    def _handle_client(self, client_sock: socket.socket, addr: Any = None) -> None:
        """Processes RTSP requests for a single client connection."""
        client_sock.settimeout(2.0)
        buffer = ""
        try:
            while self._is_running:
                try:
                    data = client_sock.recv(4096)
                except (socket.timeout, OSError):
                    if not self._is_running:
                        break
                    continue

                if not data:
                    break

                buffer += data.decode("utf-8", errors="replace")

                if "\r\n\r\n" not in buffer and len(buffer) > MAX_RTSP_HEADER_BYTES:
                    logger.warning("[%s] RTSP header exceeded %d bytes; closing connection", addr, MAX_RTSP_HEADER_BYTES)
                    try:
                        client_sock.sendall(b"RTSP/1.0 413 Request Entity Too Large\r\n\r\n")
                    except OSError:
                        pass
                    break

                while "\r\n\r\n" in buffer:
                    header_part, rest = buffer.split("\r\n\r\n", 1)
                    lines = header_part.split("\r\n")
                    request_line = lines[0]
                    headers: Dict[str, str] = {}
                    for line in lines[1:]:
                        if ":" in line:
                            k, v = line.split(":", 1)
                            headers[k.strip().lower()] = v.strip()

                    try:
                        content_length = int(headers.get("content-length", 0))
                    except (ValueError, TypeError):
                        content_length = 0
                    if content_length < 0:
                        content_length = 0
                    elif content_length > 65536:
                        content_length = 65536

                    if len(rest) < content_length:
                        # Wait for full body
                        break

                    body = rest[:content_length]
                    buffer = rest[content_length:]

                    safe_req_line = re.sub(r"[\r\n\x00-\x1f\x7f]", " ", request_line)
                    logger.info("[%s] Incoming request: %s", addr, safe_req_line)
                    response = self._process_request(request_line, headers, body, client_sock=client_sock)
                    logger.info("[%s] Response: %s", addr, response.split("\r\n")[0])
                    client_sock.sendall(response.encode("utf-8"))
        except (ConnectionError, OSError):
            pass
        except Exception as e:
            logger.warning("RTSP client handler warning: %s", e)
        finally:
            with self._lock:
                if client_sock in self._client_sockets:
                    self._client_sockets.remove(client_sock)
                if (client_sock == self._active_client_sock or self._active_client_sock is None or not self._client_sockets) and self.protocol_state != "INIT":
                    self.protocol_state = "INIT"
                    self.session_id = None
                    self._active_client_sock = None
                    self._active_client_ip = None
                    self._close_audio()
                    self._notify_status("WAITING", "Client disconnected")
            try:
                client_sock.close()
            except OSError:
                pass

    def _process_request(
        self,
        request_line: str,
        headers: Dict[str, str],
        body: str,
        client_sock: Optional[socket.socket] = None,
    ) -> str:
        """Processes an RTSP request and returns the RFC-compliant response."""
        parts = request_line.split()
        if len(parts) < 3:
            return "RTSP/1.0 400 Bad Request\r\n\r\n"

        method, uri, protocol = parts[0], parts[1], parts[2]
        cseq = headers.get("cseq", "")

        if protocol.startswith("HTTP"):
            logger.info("Handling HTTP AirPlay request: %s %s", method, uri)
            clean_mac = self.mac_address.replace(":", "").replace("-", "").upper()
            formatted_mac = ":".join(clean_mac[i:i+2] for i in range(0, 12, 2))
            if method == "GET" and (uri in ("/info", "/server-info") or "info" in uri):
                plist_body = (
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                    '<plist version="1.0">\n'
                    '<dict>\n'
                    f'  <key>deviceid</key><string>{formatted_mac}</string>\n'
                    '  <key>features</key><integer>30</integer>\n'
                    '  <key>model</key><string>AirPort10,115</string>\n'
                    f'  <key>name</key><string>{xml_escape(self.name)}</string>\n'
                    '  <key>protovers</key><string>1.0</string>\n'
                    '  <key>srcvers</key><string>220.68</string>\n'
                    '</dict>\n'
                    '</plist>\n'
                )
                return (
                    f"HTTP/1.1 200 OK\r\n"
                    f"Content-Type: text/x-apple-plist+xml\r\n"
                    f"Content-Length: {len(plist_body.encode('utf-8'))}\r\n\r\n"
                    f"{plist_body}"
                )
            return "HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"

        if not cseq:
            return "RTSP/1.0 400 Bad Request\r\n\r\n"

        supported_methods = [
            "OPTIONS", "ANNOUNCE", "SETUP", "RECORD", "PAUSE",
            "TEARDOWN", "FLUSH", "SET_PARAMETER", "GET_PARAMETER",
        ]
        if method not in supported_methods:
            return f"RTSP/1.0 405 Method Not Allowed\r\nCSeq: {cseq}\r\n\r\n"

        with self._lock:
            if method == "OPTIONS":
                return (
                    f"RTSP/1.0 200 OK\r\n"
                    f"CSeq: {cseq}\r\n"
                    f"Public: OPTIONS, ANNOUNCE, SETUP, RECORD, PAUSE, TEARDOWN, FLUSH, SET_PARAMETER, GET_PARAMETER\r\n"
                    f"Audio-Jack-Status: connected\r\n\r\n"
                )

            elif method == "ANNOUNCE":
                if self.protocol_state in ("READY", "PLAYING"):
                    return f"RTSP/1.0 455 Method Not Valid in This State\r\nCSeq: {cseq}\r\n\r\n"

                if "application/sdp" in headers.get("content-type", "") and "AppleLossless" in body:
                    self.protocol_state = "ANNOUNCED"
                    self._active_client_sock = client_sock
                    client_name = headers.get("user-agent", "Apple Device")
                    self._notify_status("CONNECTED", f"Connection request from {client_name}")
                    return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"
                elif not body or "m=audio" not in body:
                    return f"RTSP/1.0 400 Malformed SDP\r\nCSeq: {cseq}\r\n\r\n"

                self.protocol_state = "ANNOUNCED"
                self._active_client_sock = client_sock
                client_name = headers.get("user-agent", "Apple Device")
                self._notify_status("CONNECTED", f"Connection request from {client_name}")
                return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"

            elif method == "SETUP":
                if self.protocol_state != "ANNOUNCED":
                    return f"RTSP/1.0 455 Method Not Valid in This State\r\nCSeq: {cseq}\r\n\r\n"

                transport = headers.get("transport", "")
                m = re.search(r"control_port=(\d+)", transport)
                if m:
                    self.client_rtp_port = int(m.group(1))

                self.session_id = secrets.token_hex(8)
                self.protocol_state = "READY"
                self._active_client_sock = client_sock
                if client_sock is not None:
                    try:
                        self._active_client_ip = client_sock.getpeername()[0]
                    except OSError:
                        self._active_client_ip = None
                resp_transport = (
                    f"RTP/AVP/UDP;unicast;mode=record;"
                    f"server_port={self.server_rtp_port};"
                    f"control_port={self.server_rtp_port + 1};"
                    f"timing_port={self.server_rtp_port + 2}"
                )
                return (
                    f"RTSP/1.0 200 OK\r\n"
                    f"CSeq: {cseq}\r\n"
                    f"Transport: {resp_transport}\r\n"
                    f"Session: {self.session_id}\r\n\r\n"
                )

            elif method == "RECORD":
                req_session = headers.get("session")
                if self.protocol_state != "READY":
                    return f"RTSP/1.0 455 Method Not Valid in This State\r\nCSeq: {cseq}\r\n\r\n"
                if not req_session or req_session != self.session_id:
                    return f"RTSP/1.0 454 Session Not Found\r\nCSeq: {cseq}\r\n\r\n"

                self.protocol_state = "PLAYING"
                self._init_audio()
                self._notify_status("PLAYING", "Begin streaming audio")
                return (
                    f"RTSP/1.0 200 OK\r\n"
                    f"CSeq: {cseq}\r\n"
                    f"Session: {self.session_id}\r\n"
                    f"Audio-Latency: 11025\r\n\r\n"
                )

            elif method == "PAUSE":
                req_session = headers.get("session")
                if self.session_id and req_session != self.session_id:
                    return f"RTSP/1.0 454 Session Not Found\r\nCSeq: {cseq}\r\n\r\n"
                self.protocol_state = "READY"
                self._notify_status("CONNECTED", "Playback paused")
                return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"

            elif method == "TEARDOWN":
                req_session = headers.get("session")
                if not req_session or req_session != self.session_id:
                    return f"RTSP/1.0 454 Session Not Found\r\nCSeq: {cseq}\r\n\r\n"

                self.protocol_state = "INIT"
                self.session_id = None
                self._active_client_sock = None
                self._active_client_ip = None
                self._close_audio()
                self._notify_status("WAITING", "Session terminated by client")
                return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"

            elif method in ("SET_PARAMETER", "GET_PARAMETER"):
                return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"

            elif method == "FLUSH":
                return f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\n\r\n"

        return f"RTSP/1.0 400 Bad Request\r\nCSeq: {cseq}\r\n\r\n"

    def _rtp_listen_loop(self) -> None:
        """Listens for UDP audio packets and streams them to the WASAPI output device."""
        if not self.server_rtp_sock:
            return
        self.server_rtp_sock.settimeout(0.5)

        while self._is_running:
            try:
                data, addr = self.server_rtp_sock.recvfrom(4096)
                expected_ip = self._active_client_ip
                if expected_ip and addr and addr[0] != expected_ip:
                    continue
                with self._lock:
                    self.received_audio_packets += 1
                    self.received_packet_bytes += len(data)

                # Standard RTP header is 12 bytes
                if len(data) > 12 and self._audio_stream is not None:
                    payload = data[12:]
                    try:
                        self._audio_stream.write(payload)
                    except Exception:
                        pass
            except (socket.timeout, OSError):
                continue

    def stop(self) -> bool:
        """Stops the engine and releases network ports, mDNS, and audio streams."""
        with self._lock:
            if not self._is_running:
                return True

            self._is_running = False
            self.protocol_state = "INIT"
            self.session_id = None
            self._active_client_sock = None
            self._active_client_ip = None

            # 1. Unregister mDNS
            self._unregister_mdns()
            if self._zeroconf:
                try:
                    self._zeroconf.close()
                except Exception:
                    pass
                self._zeroconf = None

            # 2. Close RTSP client sockets
            for sock in list(self._client_sockets):
                try:
                    sock.close()
                except OSError:
                    pass
            self._client_sockets.clear()

            # 3. Close RTSP server socket
            if self._server_sock:
                try:
                    self._server_sock.close()
                except OSError:
                    pass
                self._server_sock = None

            # 4. Close RTP UDP socket
            if self.server_rtp_sock:
                try:
                    self.server_rtp_sock.close()
                except OSError:
                    pass
                self.server_rtp_sock = None

            # 5. Close audio output stream
            self._close_audio()

            # 6. Notify STOPPED status
            self._notify_status("STOPPED", "Session terminated")
            return True
