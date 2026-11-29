"""MediaRemote and Reverse Control Handler for Sonivelt.

Implements AirPlay 2 MediaRemote reverse commands (Play, Pause, Next, Previous)
and integrates DACP and local system fallback.
"""

from __future__ import annotations

import enum
import http.client
import ipaddress
import logging
import os
import plistlib
import socket
import subprocess
from typing import Optional, Tuple

logger = logging.getLogger("sonivelt.mediaremote")

CREATE_NO_WINDOW = 0x08000000


class ModernMediaRemoteCommand(enum.IntEnum):
    """AirPlay 2 MediaRemote command codes."""
    PLAY = 0
    PAUSE = 1
    TOGGLE_PLAY_PAUSE = 2
    STOP = 3
    NEXT_TRACK = 4
    PREV_TRACK = 5


def get_client_connection_info() -> Tuple[Optional[str], Optional[int]]:
    """Detects client IP and remote port connected to AirPlay RTSP ports or uxplay.exe PID."""
    airplay_ports = {5000, 5001, 7000}
    uxplay_pids: set[str] = set()
    try:
        from sonivelt.wasapi_volume import find_process_pids
        uxplay_pids = {str(p) for p in find_process_pids(("uxplay.exe",))}
    except Exception:
        pass

    ipv6_fallback: Tuple[Optional[str], Optional[int]] = (None, None)
    try:
        raw = subprocess.check_output(
            ["netstat", "-ano", "-p", "tcp"],
            creationflags=CREATE_NO_WINDOW,
        )
        output = raw.decode("latin1", errors="replace")
        for line in output.splitlines():
            parts = line.split()
            if len(parts) < 4 or parts[3].upper() != "ESTABLISHED":
                continue
            local_addr = parts[1]
            remote_addr = parts[2]
            pid_str = parts[4] if len(parts) >= 5 else ""
            if ":" not in local_addr or ":" not in remote_addr:
                continue
            try:
                local_port = int(local_addr.rsplit(":", 1)[1])
            except ValueError:
                continue
            if local_port not in airplay_ports and pid_str not in uxplay_pids:
                continue

            ip, port_str = remote_addr.rsplit(":", 1)
            ip = ip.strip("[]").split("%", 1)[0]
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if addr.is_loopback or addr.is_unspecified:
                continue
            try:
                rport: Optional[int] = int(port_str)
            except ValueError:
                rport = None
            if "." in ip:
                return ip, rport
            if ipv6_fallback[0] is None:
                ipv6_fallback = (ip, rport)
    except Exception as e:
        logger.debug("Failed to detect client connection info: %s", e)
    return ipv6_fallback


def build_mediaremote_plist(command: ModernMediaRemoteCommand, binary: bool = True) -> bytes:
    """Builds an AirPlay 2 sendMediaRemoteCommand property list payload."""
    payload = {
        "type": "sendMediaRemoteCommand",
        "modernMediaRemoteCommand": int(command),
    }
    fmt = plistlib.FMT_BINARY if binary else plistlib.FMT_XML
    return plistlib.dumps(payload, fmt=fmt)


def send_mediaremote_command(command: ModernMediaRemoteCommand, fallback_dacp: bool = True) -> bool:
    """Attempts to dispatch a MediaRemote reverse command to the connected client.
    
    Tries:
    1. Direct AirPlay 2 event channel HTTP POST /command
    2. DACP protocol command fallback via sonivelt.dacp (if fallback_dacp=True)
    """
    client_ip, client_port = get_client_connection_info()
    if not client_ip:
        logger.info("No active AirPlay client detected for MediaRemote command.")
        return False

    bplist_data = build_mediaremote_plist(command, binary=True)

    # 1. Try sending POST /command to candidate ports on the client
    # AirPlay clients accept event commands on their active reverse channel port
    candidate_ports = [p for p in (client_port, 7000, 5000, 3689, 49152) if p]
    for port in candidate_ports:
        conn: Optional[http.client.HTTPConnection] = None
        try:
            conn = http.client.HTTPConnection(client_ip, int(port), timeout=0.5)
            conn.request(
                "POST",
                "/command",
                body=bplist_data,
                headers={"Content-Type": "application/x-apple-binary-plist"},
            )
            resp = conn.getresponse()
            if resp.status in (200, 204):
                logger.info("MediaRemote %s sent successfully to %s:%d", command.name, client_ip, port)
                return True
        except Exception:
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    if not fallback_dacp:
        return False

    # 2. Fallback to DACP if available
    from sonivelt.dacp import send_dacp_command
    dacp_cmd_map = {
        ModernMediaRemoteCommand.PLAY: "play",
        ModernMediaRemoteCommand.PAUSE: "pause",
        ModernMediaRemoteCommand.TOGGLE_PLAY_PAUSE: "playpause",
        ModernMediaRemoteCommand.STOP: "pause",
        ModernMediaRemoteCommand.NEXT_TRACK: "nextitem",
        ModernMediaRemoteCommand.PREV_TRACK: "previtem",
    }
    dacp_cmd = dacp_cmd_map.get(command, "playpause")
    dacp_ok = send_dacp_command(dacp_cmd, client_ip=client_ip)
    if dacp_ok:
        logger.info("Dispatched %s via DACP fallback to %s", dacp_cmd, client_ip)
        return True

    return False


if __name__ == "__main__":
    import sys
    cmd_name = sys.argv[1].upper() if len(sys.argv) > 1 else "TOGGLE_PLAY_PAUSE"
    cmd_enum = getattr(ModernMediaRemoteCommand, cmd_name, ModernMediaRemoteCommand.TOGGLE_PLAY_PAUSE)
    success = send_mediaremote_command(cmd_enum)
    sys.exit(0 if success else 1)
