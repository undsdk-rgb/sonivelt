"""DACP (Digital Audio Control Protocol) helper for Sonivelt.

Allows sending Play/Pause, Next Track, Previous Track, and Volume commands
back to the streaming iOS / iPadOS / macOS client over HTTP with dynamic mDNS port discovery.
"""

from __future__ import annotations

import http.client
import ipaddress
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("sonivelt.dacp")

CREATE_NO_WINDOW = 0x08000000
ALLOWED_DACP_COMMANDS = frozenset({"playpause", "pause", "play", "nextitem", "previtem"})


def _normalize_dacp_id(dacp_id: str) -> str:
    """Normalizes DACP hex IDs so zero-padded mDNS IDs match UxPlay's unpadded client.dacp."""
    raw = (dacp_id or "").strip().upper()
    if not raw:
        return ""
    stripped = raw.lstrip("0")
    return stripped or "0"


class DACPRegistry:
    """Thread-safe cache of discovered DACP mDNS services and active sessions."""

    def __init__(self):
        self._lock = threading.Lock()
        # Map: normalized dacp_id (uppercase hex without leading zeros) -> (ip, port)
        self._endpoints_by_id: Dict[str, Tuple[str, int]] = {}
        # List of recent endpoints: (ip, port, timestamp)
        self._recent_endpoints: List[Tuple[str, int, float]] = []
        self._zeroconf = None
        self._browser = None

    def register_endpoint(self, dacp_id: str, ip: str, port: int) -> None:
        """Registers a discovered DACP endpoint after rejecting loopback/unspecified IPs."""
        try:
            addr = ipaddress.ip_address((ip or "").split("%", 1)[0])
            if addr.is_loopback or addr.is_unspecified:
                logger.warning("Ignoring unsafe DACP endpoint IP: %s", ip)
                return
        except ValueError:
            logger.warning("Ignoring invalid DACP endpoint IP: %s", ip)
            return

        with self._lock:
            clean_id = _normalize_dacp_id(dacp_id)
            if clean_id:
                self._endpoints_by_id[clean_id] = (ip, port)
            self._recent_endpoints = [
                e for e in self._recent_endpoints if not (e[0] == ip and e[1] == port)
            ]
            self._recent_endpoints.append((ip, port, time.time()))
            logger.info("Registered DACP service for ID %s at %s:%d", clean_id or dacp_id, ip, port)

    def get_endpoint_for_id(self, dacp_id: str) -> Optional[Tuple[str, int]]:
        """Finds (ip, port) mapped to a specific DACP-ID (tolerant to leading-zero padding)."""
        with self._lock:
            clean_id = _normalize_dacp_id(dacp_id)
            return self._endpoints_by_id.get(clean_id)

    def unregister_id(self, dacp_id: str) -> None:
        """Removes a previously registered DACP-ID endpoint when mDNS withdraws it."""
        clean_id = _normalize_dacp_id(dacp_id)
        if not clean_id:
            return
        with self._lock:
            removed = self._endpoints_by_id.pop(clean_id, None)
            if removed is not None:
                self._recent_endpoints = [
                    e for e in self._recent_endpoints if not (e[0] == removed[0] and e[1] == removed[1])
                ]
                logger.info("Unregistered stale DACP service for ID %s (%s:%d)", clean_id, removed[0], removed[1])

    def get_candidate_ports_for_ip(self, ip: str) -> List[int]:
        """Returns candidate ports discovered for a given IP."""
        with self._lock:
            ports = []
            for ep_ip, port, _ in reversed(self._recent_endpoints):
                if ep_ip == ip and port not in ports:
                    ports.append(port)
            for (ep_ip, port) in self._endpoints_by_id.values():
                if ep_ip == ip and port not in ports:
                    ports.append(port)
            return ports

    def start_mdns_discovery(self) -> None:
        """Starts background Zeroconf browser for _dacp._tcp.local."""
        with self._lock:
            if self._zeroconf is not None:
                return
            try:
                from zeroconf import IPVersion, ServiceBrowser, Zeroconf

                class DACPServiceListener:
                    def __init__(self, registry: DACPRegistry):
                        self._registry = registry

                    @staticmethod
                    def _extract_dacp_id(name: str) -> str:
                        if "iTunes_Ctrl_" in name:
                            part = name.split("iTunes_Ctrl_", 1)[1]
                            return part.split(".", 1)[0]
                        return ""

                    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
                        try:
                            info = zc.get_service_info(type_, name)
                            if info and info.parsed_addresses() and info.port:
                                addrs = info.parsed_addresses()
                                ipv4 = next((a for a in addrs if "." in a), None)
                                ip = (ipv4 or addrs[0]).split("%", 1)[0]
                                port = info.port
                                dacp_id = self._extract_dacp_id(name)
                                self._registry.register_endpoint(dacp_id, ip, port)
                        except Exception as ex:
                            logger.debug("Error processing DACP mDNS service %s: %s", name, ex)

                    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
                        dacp_id = self._extract_dacp_id(name)
                        if dacp_id:
                            self._registry.unregister_id(dacp_id)

                    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
                        self.add_service(zc, type_, name)

                self._zeroconf = Zeroconf(ip_version=IPVersion.V4Only)
                self._browser = ServiceBrowser(
                    self._zeroconf, "_dacp._tcp.local.", DACPServiceListener(self)
                )
                logger.info("DACP mDNS discovery started.")
            except Exception as e:
                logger.debug("Could not start Zeroconf DACP discovery: %s", e)

    def stop_mdns_discovery(self) -> None:
        """Stops background Zeroconf browser."""
        with self._lock:
            if self._zeroconf:
                try:
                    self._zeroconf.close()
                except Exception:
                    pass
                self._zeroconf = None
                self._browser = None


# Global registry singleton
dacp_registry = DACPRegistry()


def start_dacp_discovery() -> None:
    """Convenience helper to start background DACP mDNS listener."""
    dacp_registry.start_mdns_discovery()


def stop_dacp_discovery() -> None:
    """Convenience helper to stop background DACP mDNS listener."""
    dacp_registry.stop_mdns_discovery()


def _run_dnssd_brief(args: List[str], timeout: float = 0.8, stop_pattern: Optional[re.Pattern] = None) -> List[str]:
    """Runs dns-sd.exe briefly and returns captured stdout lines before terminating."""
    dns_sd = shutil.which("dns-sd")
    if not dns_sd:
        return []

    flags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc: Optional[subprocess.Popen] = None
    lines: List[str] = []
    try:
        proc = subprocess.Popen(
            [dns_sd] + args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )

        def _reader():
            if not proc or not proc.stdout:
                return
            for line in iter(proc.stdout.readline, ""):
                s = line.strip()
                if s:
                    lines.append(s)
                    if stop_pattern and stop_pattern.search(s):
                        break

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        t.join(timeout=timeout)
    except Exception as e:
        logger.debug("dns-sd command %s failed: %s", args, e)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=0.3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
    return lines


def _resolve_mdns_host_ipv4(hostname: str, timeout: float = 0.7) -> Optional[str]:
    """Resolves a .local mDNS hostname to a non-loopback IPv4 address."""
    clean_host = (hostname or "").strip().rstrip(".")
    if not clean_host:
        return None
    try:
        for res in socket.getaddrinfo(clean_host, None, socket.AF_INET):
            ip = res[4][0]
            addr = ipaddress.ip_address(ip)
            if not addr.is_loopback and not addr.is_unspecified:
                return ip
    except Exception:
        pass

    addr_re = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
    for line in _run_dnssd_brief(["-G", "v4", f"{clean_host}."], timeout=timeout, stop_pattern=addr_re):
        m = addr_re.search(line)
        if m:
            ip = m.group(1)
            try:
                addr = ipaddress.ip_address(ip)
                if not addr.is_loopback and not addr.is_unspecified:
                    return ip
            except ValueError:
                continue
    return None


def _discover_dacp_via_bonjour(dacp_id: str = "", timeout: float = 1.6) -> Optional[Tuple[str, int]]:
    """Discovers a DACP endpoint using Windows Bonjour (dns-sd.exe) when Zeroconf is blocked."""
    if not shutil.which("dns-sd"):
        return None

    target_norm = _normalize_dacp_id(dacp_id) if dacp_id else ""
    browse_re = re.compile(r"\bAdd\b.*\b_dacp\._tcp\.\s+(iTunes_Ctrl_\S+)", re.IGNORECASE)
    browse_lines = _run_dnssd_brief(["-B", "_dacp._tcp", "local"], timeout=min(0.8, timeout * 0.5))

    candidates: List[Tuple[str, str]] = []
    for line in browse_lines:
        m = browse_re.search(line)
        if not m:
            continue
        instance = m.group(1).strip()
        inst_id = instance.split("iTunes_Ctrl_", 1)[1] if "iTunes_Ctrl_" in instance else ""
        if target_norm and _normalize_dacp_id(inst_id) == target_norm:
            candidates.insert(0, (instance, inst_id))
        else:
            candidates.append((instance, inst_id))

    if not candidates and dacp_id:
        raw_id = dacp_id.strip().upper()
        candidates.append((f"iTunes_Ctrl_{raw_id}", raw_id))

    lookup_re = re.compile(r"can be reached at\s+([^\s:]+):(\d+)", re.IGNORECASE)
    for instance, inst_id in candidates:
        lookup_lines = _run_dnssd_brief(
            ["-L", instance, "_dacp._tcp", "local"],
            timeout=min(0.9, timeout * 0.55),
            stop_pattern=lookup_re,
        )
        for line in lookup_lines:
            m = lookup_re.search(line)
            if not m:
                continue
            host, port_str = m.group(1), m.group(2)
            try:
                port = int(port_str)
            except ValueError:
                continue
            ip = _resolve_mdns_host_ipv4(host, timeout=0.6)
            if ip:
                dacp_registry.register_endpoint(inst_id or dacp_id, ip, port)
                return ip, port
    return None


def get_client_ip(target_port: int = 5001) -> Optional[str]:
    """Queries netstat for the connected client IP on AirPlay RTSP ports or uxplay.exe PID."""
    airplay_ports = {target_port, target_port - 1, 5000, 5001, 7000}
    uxplay_pids: set[str] = set()
    try:
        from sonivelt.wasapi_volume import find_process_pids
        uxplay_pids = {str(p) for p in find_process_pids(("uxplay.exe",))}
    except Exception:
        pass

    ipv6_fallback: Optional[str] = None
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

            ip = remote_addr.rsplit(":", 1)[0].strip("[]").split("%", 1)[0]
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if addr.is_loopback or addr.is_unspecified:
                continue
            if "." in ip:
                return ip
            if ipv6_fallback is None and not ip.lower().startswith("fe80:"):
                ipv6_fallback = ip
    except Exception as e:
        logger.debug("Failed to detect client IP via netstat: %s", e)
    return ipv6_fallback


def _clean_header_value(line: str, prefix: str) -> str:
    """Strips header prefix if present (e.g. 'DACP-ID: 1234' -> '1234')."""
    s = line.strip()
    if s.lower().startswith(prefix.lower()):
        return s.split(":", 1)[1].strip()
    return s


def read_dacp_credentials(dacp_file_path: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """Reads DACP-ID and Active-Remote credentials exported by UxPlay or stored locally.

    Returns:
        (dacp_id, active_remote) tuple, or None if not found/invalid.
    """
    from sonivelt.paths import get_run_dir

    candidates = []
    if dacp_file_path:
        candidates.append(dacp_file_path)
    # Default project run path
    run_dir = get_run_dir()
    candidates.append(os.path.join(run_dir, "client.dacp"))
    # Home folder fallbacks
    user_home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or ""
    if user_home:
        candidates.append(os.path.join(user_home, ".uxplay.dacp"))
    candidates.append(os.path.join(run_dir, ".uxplay.dacp"))

    for path in candidates:
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = [l.strip() for l in f.readlines() if l.strip()]
                if len(lines) >= 2:
                    dacp_id = ""
                    active_remote = ""
                    for line in lines:
                        if line.lower().startswith("dacp-id:"):
                            dacp_id = _clean_header_value(line, "DACP-ID:")
                        elif line.lower().startswith("active-remote:"):
                            active_remote = _clean_header_value(line, "Active-Remote:")

                    if not dacp_id:
                        dacp_id = _clean_header_value(lines[0], "DACP-ID:")
                    if not active_remote:
                        active_remote = _clean_header_value(lines[1], "Active-Remote:")

                    if dacp_id and active_remote:
                        return dacp_id, active_remote
            except Exception as e:
                logger.debug("Error reading %s: %s", path, e)
    return None


def send_dacp_command(
    command: str = "playpause",
    client_ip: Optional[str] = None,
    dacp_file_path: Optional[str] = None,
) -> bool:
    """Sends a DACP playback command to the connected client.

    Supported commands:
        'playpause', 'pause', 'play', 'nextitem', 'previtem'
    """
    # Auto-ensure mDNS discovery is running
    if command not in ALLOWED_DACP_COMMANDS:
        logger.warning("Rejected unsupported DACP command: %s", command)
        return False

    start_dacp_discovery()

    creds = read_dacp_credentials(dacp_file_path)
    dacp_id = creds[0] if creds else ""
    active_remote = creds[1] if creds else ""

    ep = dacp_registry.get_endpoint_for_id(dacp_id) if dacp_id else None
    bonjour_queried = False
    if dacp_id and ep is None and not client_ip:
        # Allow a brief window on cold start for Zeroconf _dacp._tcp.local. to resolve
        for _ in range(5):
            time.sleep(0.1)
            ep = dacp_registry.get_endpoint_for_id(dacp_id)
            if ep is not None:
                break
        if ep is None:
            ep = _discover_dacp_via_bonjour(dacp_id)
            bonjour_queried = True

    net_ip = None if client_ip else get_client_ip()
    candidate_targets: List[Tuple[str, int]] = []

    def _add_target(target_ip: Optional[str], target_port: int) -> None:
        if not target_ip:
            return
        pair = (target_ip, int(target_port))
        if pair not in candidate_targets:
            candidate_targets.append(pair)

    if client_ip:
        if ep:
            _add_target(client_ip, ep[1])
        for p in dacp_registry.get_candidate_ports_for_ip(client_ip):
            _add_target(client_ip, p)
        _add_target(client_ip, 3689)
    else:
        # Prefer mDNS-discovered (ip, port) for the active DACP-ID first
        if ep:
            _add_target(ep[0], ep[1])
            for p in dacp_registry.get_candidate_ports_for_ip(ep[0]):
                _add_target(ep[0], p)
            _add_target(ep[0], 3689)
        if net_ip:
            for p in dacp_registry.get_candidate_ports_for_ip(net_ip):
                _add_target(net_ip, p)
            _add_target(net_ip, 3689)

    if not candidate_targets and not bonjour_queried and not client_ip:
        ep = _discover_dacp_via_bonjour(dacp_id)
        bonjour_queried = True
        if ep:
            _add_target(ep[0], ep[1])

    if not candidate_targets:
        logger.warning("Could not determine client IP for DACP command.")
        return False

    headers = {}
    if active_remote:
        clean_remote = re.sub(r"[\r\n\x00]", "", active_remote)
        if clean_remote:
            headers["Active-Remote"] = clean_remote

    tried_targets: set[Tuple[str, int]] = set()

    def _try_send(target_ip: str, port: int) -> bool:
        tried_targets.add((target_ip, port))
        conn: Optional[http.client.HTTPConnection] = None
        try:
            conn = http.client.HTTPConnection(target_ip, int(port), timeout=1.5)
            conn.request("GET", f"/ctrl-int/1/{command}", headers=headers)
            resp = conn.getresponse()
            if resp.status in (200, 204):
                logger.info("DACP %s sent to %s:%d: HTTP %s", command, target_ip, port, resp.status)
                return True
        except Exception as e:
            logger.debug("DACP attempt on %s:%d failed: %s", target_ip, port, e)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        return False

    for target_ip, port in candidate_targets:
        if _try_send(target_ip, port):
            return True

    # If cached endpoint failed (e.g. iOS rotated DACP port or Zeroconf was blocked), refresh via Bonjour
    if not bonjour_queried and not client_ip:
        refreshed = _discover_dacp_via_bonjour(dacp_id)
        if refreshed and refreshed not in tried_targets:
            if _try_send(refreshed[0], refreshed[1]):
                return True

    logger.warning("All DACP attempts for '%s' failed (%s)", command, candidate_targets)
    return False


def dispatch_remote_action(action: str, client_ip: Optional[str] = None, dacp_file_path: Optional[str] = None) -> bool:
    """Dispatches a media action ('playpause', 'nextitem', 'previtem', 'pause', 'play')
    first via DACP and then via MediaRemote fallback.
    """
    # 1. Try DACP
    if send_dacp_command(action, client_ip=client_ip, dacp_file_path=dacp_file_path):
        return True

    # 2. Try MediaRemote fallback
    try:
        from sonivelt.mediaremote import ModernMediaRemoteCommand, send_mediaremote_command
        map_cmd = {
            "playpause": ModernMediaRemoteCommand.TOGGLE_PLAY_PAUSE,
            "play": ModernMediaRemoteCommand.PLAY,
            "pause": ModernMediaRemoteCommand.PAUSE,
            "nextitem": ModernMediaRemoteCommand.NEXT_TRACK,
            "previtem": ModernMediaRemoteCommand.PREV_TRACK,
        }
        cmd = map_cmd.get(action.lower(), ModernMediaRemoteCommand.TOGGLE_PLAY_PAUSE)
        return send_mediaremote_command(cmd, fallback_dacp=False)
    except Exception as e:
        logger.debug("MediaRemote fallback error: %s", e)

    return False


if __name__ == "__main__":
    import sys
    cmd_arg = sys.argv[1] if len(sys.argv) > 1 else "playpause"
    success = dispatch_remote_action(cmd_arg)
    sys.exit(0 if success else 1)
