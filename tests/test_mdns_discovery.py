"""
tests/test_mdns_discovery.py
============================
Opaque-Box mDNS Discovery and Announcement Tests for AirPlay/RAOP.

Covers:
- Tier 1: Feature Coverage (isolated happy-path discovery, TXT records, MAC formatting, IPv4 resolution)
- Tier 2: Boundary & Corner Cases (UTF-8 unicode names, DNS label 63-byte limits, non-standard ports, minimal TXT)
- Tier 3: Cross-Feature Combinations (concurrent browsers, rapid announce-query)
- Tier 4: Real-World Workload (dynamic rename lifecycle: unregister old name, announce new name, cache refresh)
"""

import socket
import time
import uuid
import threading
from typing import Dict, List, Optional
import pytest
from zeroconf import Zeroconf, ServiceInfo, ServiceBrowser, ServiceListener, IPVersion


AIRPLAY_SERVICE_TYPE = "_raop._tcp.local."
DEFAULT_RAOP_PROPERTIES = {
    "ch": "2",           # Audio channels: 2 (stereo)
    "sr": "44100",       # Sample rate: 44.1 kHz
    "ss": "16",          # Sample size: 16-bit
    "tp": "UDP",         # Transport protocol: UDP
    "pw": "false",       # Password required: false
    "sm": "false",       # Seamless mode
    "sv": "false",       # Software volume
    "ek": "1",           # Encryption key type (1 = Apple Lossless)
    "et": "0,1",         # Supported encryption types
    "cn": "0,1",         # Audio codecs (0=PCM, 1=ALAC)
    "txtvers": "1",      # TXT record version
}


def format_raop_name(mac_address: str, device_name: str) -> str:
    """Format full service instance name: <MAC_CLEAN>@<DeviceName>._raop._tcp.local."""
    clean_mac = mac_address.replace(":", "").replace("-", "").upper()
    return f"{clean_mac}@{device_name}.{AIRPLAY_SERVICE_TYPE}"


def create_raop_service_info(
    mac_address: str,
    device_name: str,
    port: int = 5000,
    properties: Optional[Dict[str, str]] = None,
    ip_address: str = "127.0.0.1"
) -> ServiceInfo:
    """Creates a genuine Zeroconf ServiceInfo for AirPlay/RAOP."""
    full_name = format_raop_name(mac_address, device_name)
    props = properties if properties is not None else DEFAULT_RAOP_PROPERTIES
    # Convert properties to bytes dictionary expected by Zeroconf
    props_bytes = {k.encode("utf-8"): v.encode("utf-8") for k, v in props.items()}
    packed_ip = socket.inet_aton(ip_address)

    return ServiceInfo(
        type_=AIRPLAY_SERVICE_TYPE,
        name=full_name,
        addresses=[packed_ip],
        port=port,
        properties=props_bytes,
        server=f"{device_name.replace(' ', '-')}.local.",
    )


class AirPlayTestListener(ServiceListener):
    """Thread-safe listener collecting discovered RAOP services."""

    def __init__(self):
        self.services: Dict[str, ServiceInfo] = {}
        self.removed_services: List[str] = []
        self._lock = threading.Lock()
        self.event_added = threading.Event()
        self.event_removed = threading.Event()

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name)
        if info:
            with self._lock:
                self.services[name] = info
                self.event_added.set()

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        info = zc.get_service_info(type_, name)
        if info:
            with self._lock:
                self.services[name] = info

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        with self._lock:
            if name in self.services:
                del self.services[name]
            self.removed_services.append(name)
            self.event_removed.set()

    def wait_for_service(self, name_contains: str, timeout: float = 4.0) -> Optional[ServiceInfo]:
        start = time.time()
        while time.time() - start < timeout:
            with self._lock:
                for s_name, s_info in self.services.items():
                    if name_contains in s_name:
                        return s_info
            time.sleep(0.1)
        return None

    def wait_for_removal(self, name_contains: str, timeout: float = 4.0) -> bool:
        start = time.time()
        while time.time() - start < timeout:
            with self._lock:
                for r_name in self.removed_services:
                    if name_contains in r_name:
                        return True
            time.sleep(0.1)
        return False


# ==============================================================================
# Tier 1: Feature Coverage (Happy-path tests)
# ==============================================================================

def test_tier1_mdns_service_registration_and_discovery():
    """Tier 1: Verify RAOP service can be registered and discovered via mDNS."""
    unique_name = f"TestSpeaker-{uuid.uuid4().hex[:6]}"
    mac = "00:11:22:33:44:55"
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        info = create_raop_service_info(mac, unique_name, port=5000)
        zc_server.register_service(info)

        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)
        discovered = listener.wait_for_service(unique_name, timeout=3.0)

        assert discovered is not None, f"Service {unique_name} not discovered within timeout"
        assert discovered.port == 5000
        assert f"@{unique_name}" in discovered.name
    finally:
        zc_server.close()
        zc_client.close()


def test_tier1_mdns_txt_records_required_keys():
    """Tier 1: Verify all mandatory RAOP TXT record keys are present and correctly encoded."""
    unique_name = f"TXTCheck-{uuid.uuid4().hex[:6]}"
    mac = "A1:B2:C3:D4:E5:F6"
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        info = create_raop_service_info(mac, unique_name, port=5000)
        zc_server.register_service(info)

        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)
        discovered = listener.wait_for_service(unique_name, timeout=3.0)
        assert discovered is not None

        # Decode properties
        props = {
            k.decode("utf-8") if isinstance(k, bytes) else k:
            v.decode("utf-8") if isinstance(v, bytes) else str(v)
            for k, v in discovered.properties.items()
        }

        # Check required AirPlay/RAOP keys per Apple specification
        assert props.get("ch") == "2", "Channels must be 2 (stereo)"
        assert props.get("sr") == "44100", "Sample rate must be 44.1 kHz"
        assert props.get("tp") == "UDP", "Transport must be UDP"
        assert props.get("pw") == "false", "Password protection should be false"
        assert props.get("ss") == "16", "Sample size must be 16-bit"
        assert props.get("txtvers") == "1", "TXT record version must be 1"
    finally:
        zc_server.close()
        zc_client.close()


def test_tier1_mdns_mac_address_format():
    """Tier 1: Verify MAC address formatting in RAOP instance name (12 hex digits, uppercase, no colons)."""
    raw_macs = [
        ("00:11:22:33:44:55", "001122334455"),
        ("aa-bb-cc-dd-ee-ff", "AABBCCDDEEFF"),
        ("1234567890AB", "1234567890AB"),
    ]
    for raw, expected in raw_macs:
        name = format_raop_name(raw, "MyDevice")
        assert name.startswith(f"{expected}@MyDevice."), f"Failed for {raw}: got {name}"


def test_tier1_mdns_port_and_ip_resolution():
    """Tier 1: Verify IPv4 address and port are accurately resolved."""
    unique_name = f"IPCheck-{uuid.uuid4().hex[:6]}"
    mac = "11:22:33:44:55:66"
    test_ip = "127.0.0.1"
    test_port = 7000

    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        info = create_raop_service_info(mac, unique_name, port=test_port, ip_address=test_ip)
        zc_server.register_service(info)

        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)
        discovered = listener.wait_for_service(unique_name, timeout=3.0)
        assert discovered is not None
        assert discovered.port == test_port
        resolved_ips = [socket.inet_ntoa(a) for a in discovered.addresses]
        assert test_ip in resolved_ips
    finally:
        zc_server.close()
        zc_client.close()


def test_tier1_mdns_service_unregister():
    """Tier 1: Verify clean unregistration of mDNS service notifies listeners."""
    unique_name = f"UnregCheck-{uuid.uuid4().hex[:6]}"
    mac = "22:33:44:55:66:77"
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        info = create_raop_service_info(mac, unique_name, port=5000)
        zc_server.register_service(info)

        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)
        discovered = listener.wait_for_service(unique_name, timeout=3.0)
        assert discovered is not None

        # Unregister
        zc_server.unregister_service(info)
        removed = listener.wait_for_removal(unique_name, timeout=3.0)
        assert removed is True, "Service removal event was not received by listener"
    finally:
        zc_server.close()
        zc_client.close()


# ==============================================================================
# Tier 2: Boundary & Corner Cases
# ==============================================================================

def test_tier2_mdns_device_name_with_unicode_and_spaces():
    """Tier 2: Handles device names with spaces, accents, and unicode characters."""
    unicode_name = f"Caixa de Som Sala ♫-{uuid.uuid4().hex[:4]}"
    mac = "33:44:55:66:77:88"
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        info = create_raop_service_info(mac, unicode_name, port=5000)
        zc_server.register_service(info)

        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)
        discovered = listener.wait_for_service(unicode_name, timeout=3.0)
        assert discovered is not None
        assert unicode_name in discovered.name
    finally:
        zc_server.close()
        zc_client.close()


def test_tier2_mdns_device_name_at_label_limit():
    """Tier 2: Validates name length within the 63-byte DNS label length restriction."""
    # RFC 1035 limits each DNS label to 63 octets.
    # The label before ._raop._tcp.local is: <12_hex_mac>@<device_name>
    # 12 (mac) + 1 (@) = 13 bytes, so device_name can be up to 50 bytes.
    max_safe_name = f"A{uuid.uuid4().hex[:6]}" + "A" * 38
    mac = "44:55:66:77:88:99"
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        info = create_raop_service_info(mac, max_safe_name, port=5000)
        zc_server.register_service(info)

        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)
        discovered = listener.wait_for_service(max_safe_name, timeout=3.0)
        assert discovered is not None
        assert max_safe_name in discovered.name
    finally:
        zc_server.close()
        zc_client.close()


def test_tier2_mdns_utf8_multibyte_clamping():
    """Tier 2: RFC 1035 §2.3.1 - Ensures multi-byte unicode (emojis, accents) are truncated by UTF-8 bytes to <= 63 octets."""
    from sonivelt.engine.python_engine import _format_raop_name, _get_mac_address, PythonReceiverEngine

    mac = _get_mac_address()
    test_cases = [
        "🎶" * 30,                                  # 30 musical emojis (120 bytes)
        "Sala de Música 🎵 " + "X" * 50,             # Accented characters + emoji + long string
        "日本語オーディオレシーバー" * 5,             # 3-byte CJK characters
        "A" * 100,                                   # Long ASCII string
    ]

    for device_name in test_cases:
        formatted = _format_raop_name(mac, device_name)
        # RFC 1035: Label cannot exceed 63 octets
        instance_label = formatted.split(".")[0]
        label_bytes = instance_label.encode("utf-8")
        assert len(label_bytes) <= 63, f"Label '{instance_label}' exceeds 63 bytes: {len(label_bytes)} octets"
        # Verify valid UTF-8 and no malformed characters
        assert instance_label == label_bytes.decode("utf-8")

        # Verify Zeroconf ServiceInfo accepts the formatted name without raising BadTypeInNameException
        info = ServiceInfo(
            type_=AIRPLAY_SERVICE_TYPE,
            name=formatted,
            port=5000,
            addresses=[socket.inet_aton("127.0.0.1")],
        )
        assert info is not None

    # Verify live PythonReceiverEngine with emoji name starts, registers mDNS, and stops without error
    engine = PythonReceiverEngine(name="🎶" * 30, port=0)
    assert engine.start() is True
    try:
        assert engine.is_running() is True
        assert engine._service_info is not None
        assert len(engine._service_info.name.split(".")[0].encode("utf-8")) <= 63
    finally:
        engine.stop()


def test_tier2_mdns_custom_non_default_ports():
    """Tier 2: Validates advertising on custom and high ephemeral ports."""
    custom_ports = [5002, 7000, 49152]
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)
        for port in custom_ports:
            u_name = f"PortTest-{port}-{uuid.uuid4().hex[:4]}"
            info = create_raop_service_info("55:66:77:88:99:AA", u_name, port=port)
            zc_server.register_service(info)
            discovered = listener.wait_for_service(u_name, timeout=3.0)
            assert discovered is not None
            assert discovered.port == port
            zc_server.unregister_service(info)
    finally:
        zc_server.close()
        zc_client.close()


def test_tier2_mdns_minimal_txt_records():
    """Tier 2: Handles minimal TXT properties without optional metadata."""
    minimal_props = {"ch": "2", "sr": "44100", "tp": "UDP"}
    u_name = f"MinimalTXT-{uuid.uuid4().hex[:4]}"
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        info = create_raop_service_info("66:77:88:99:AA:BB", u_name, port=5000, properties=minimal_props)
        zc_server.register_service(info)

        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)
        discovered = listener.wait_for_service(u_name, timeout=3.0)
        assert discovered is not None
        props = {k.decode("utf-8"): v.decode("utf-8") for k, v in discovered.properties.items()}
        assert props.get("ch") == "2"
        assert props.get("sr") == "44100"
    finally:
        zc_server.close()
        zc_client.close()


# ==============================================================================
# Tier 3: Cross-Feature Combinations & Concurrency
# ==============================================================================

def test_tier3_mdns_multiple_simultaneous_browsers():
    """Tier 3: Multiple independent ServiceBrowsers discover the same service concurrently."""
    u_name = f"MultiBrowser-{uuid.uuid4().hex[:6]}"
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client1 = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client2 = Zeroconf(ip_version=IPVersion.V4Only)
    listener1 = AirPlayTestListener()
    listener2 = AirPlayTestListener()

    try:
        info = create_raop_service_info("77:88:99:AA:BB:CC", u_name, port=5000)
        zc_server.register_service(info)

        b1 = ServiceBrowser(zc_client1, AIRPLAY_SERVICE_TYPE, listener1)
        b2 = ServiceBrowser(zc_client2, AIRPLAY_SERVICE_TYPE, listener2)

        d1 = listener1.wait_for_service(u_name, timeout=3.0)
        d2 = listener2.wait_for_service(u_name, timeout=3.0)

        assert d1 is not None, "Client 1 failed to discover"
        assert d2 is not None, "Client 2 failed to discover"
        assert d1.name == d2.name
    finally:
        zc_server.close()
        zc_client1.close()
        zc_client2.close()


def test_tier3_mdns_concurrent_announce_and_query():
    """Tier 3: Concurrently registers services from background threads while listening."""
    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()
    browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)

    registered_names = []
    errors = []

    def register_worker(index: int):
        try:
            name = f"ConcWorker-{index}-{uuid.uuid4().hex[:4]}"
            mac = f"88:99:AA:BB:CC:{index:02X}"
            info = create_raop_service_info(mac, name, port=5000 + index)
            registered_names.append(name)
            zc_server.register_service(info)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=register_worker, args=(i,)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"Errors during registration: {errors}"

    try:
        for name in registered_names:
            disc = listener.wait_for_service(name, timeout=4.0)
            assert disc is not None, f"Concurrent service {name} was not discovered"
    finally:
        zc_server.close()
        zc_client.close()


# ==============================================================================
# Tier 4: Real-World Workload Scenarios
# ==============================================================================

def test_tier4_mdns_dynamic_rename_lifecycle():
    """Tier 4: Realistic user rename workflow (old name unannounced, new name announced)."""
    mac = "99:AA:BB:CC:DD:EE"
    old_name = f"PC-Windows-Old-{uuid.uuid4().hex[:4]}"
    new_name = f"Sala-de-Estar-New-{uuid.uuid4().hex[:4]}"

    zc_server = Zeroconf(ip_version=IPVersion.V4Only)
    zc_client = Zeroconf(ip_version=IPVersion.V4Only)
    listener = AirPlayTestListener()

    try:
        browser = ServiceBrowser(zc_client, AIRPLAY_SERVICE_TYPE, listener)

        # 1. Announce initial name
        info_old = create_raop_service_info(mac, old_name, port=5000)
        zc_server.register_service(info_old)
        d_old = listener.wait_for_service(old_name, timeout=3.0)
        assert d_old is not None, "Initial service not discovered"

        # 2. Simulate user renaming device via tray dialog:
        # Unregister old service
        zc_server.unregister_service(info_old)
        unreg_ok = listener.wait_for_removal(old_name, timeout=3.0)
        assert unreg_ok is True, "Old service was not removed from mDNS"

        # 3. Register with new name
        info_new = create_raop_service_info(mac, new_name, port=5000)
        zc_server.register_service(info_new)
        d_new = listener.wait_for_service(new_name, timeout=3.0)
        assert d_new is not None, "New service name was not discovered after rename"
        assert d_new.port == 5000
    finally:
        zc_server.close()
        zc_client.close()
