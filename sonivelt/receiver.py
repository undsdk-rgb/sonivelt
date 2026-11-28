"""CLI Entry Point for Sonivelt Audio Receiver.

Usage:
    python -m sonivelt.receiver --name "Sonivelt" --port 5000 --engine auto

Standardized stdout protocol:
    STATUS:WAITING
    STATUS:CONNECTED
    STATUS:PLAYING
    STATUS:STOPPED

Send "quit\\n" via stdin or trigger SIGINT/SIGTERM to cleanly stop.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from typing import Optional

from sonivelt.config import load_config_file, DEFAULT_CONFIG_PATH
from sonivelt.engine import (
    BaseReceiverEngine,
    PythonReceiverEngine,
    UxPlayEngine,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("sonivelt.receiver")


def parse_args(args: Optional[list] = None) -> argparse.Namespace:
    """Parses command-line arguments for the receiver CLI."""
    # Preload configuration if available
    cfg = load_config_file(DEFAULT_CONFIG_PATH)

    parser = argparse.ArgumentParser(description="Sonivelt Windows Audio Receiver")
    parser.add_argument(
        "--name",
        type=str,
        default=cfg.get("device_name", "Sonivelt"),
        help="Device name advertised via AirPlay/mDNS (default: 'Sonivelt')",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=cfg.get("port", 5000),
        help="RTSP server TCP port (default: 5000, valid: 1024-65535)",
    )
    parser.add_argument(
        "--engine",
        type=str,
        choices=["auto", "python", "uxplay"],
        default=cfg.get("engine", "auto"),
        help="Audio receiver engine (default: auto)",
    )
    parser.add_argument(
        "--sink",
        type=str,
        default=cfg.get("audio_sink", "wasapisink"),
        help="Audio output sink backend (default: wasapisink)",
    )
    parser.add_argument(
        "--pin",
        type=str,
        default=cfg.get("pin", None),
        help="Optional 4-digit PIN code for AirPlay 2 pairing (default: None)",
    )
    return parser.parse_args(args)


def create_engine(name: str, port: int, engine_type: str, pin: Optional[str] = None) -> BaseReceiverEngine:
    """Factory function creating the requested receiver engine."""
    # Normalize port
    if not (1024 <= port <= 65535):
        logger.warning("Port %s out of valid range (1024-65535); defaulting to 5000.", port)
        port = 5000

    if engine_type == "python":
        return PythonReceiverEngine(name=name, port=port)
    elif engine_type == "uxplay":
        return UxPlayEngine(name=name, port=port, fallback_on_unavailable=False, pin=pin)
    else:  # "auto"
        return UxPlayEngine(name=name, port=port, fallback_on_unavailable=True, pin=pin)


def main() -> int:
    """Main CLI execution loop."""
    args = parse_args()

    # Port normalization
    port = args.port if 1024 <= args.port <= 65535 else 5000
    name = args.name.strip() if args.name and args.name.strip() else "Sonivelt"

    engine = create_engine(name=name, port=port, engine_type=args.engine, pin=args.pin)
    stop_event = threading.Event()

    def signal_handler(signum, frame):
        stop_event.set()

    try:
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
    except (ValueError, AttributeError):
        pass

    def stdin_listener():
        """Reads stdin for graceful shutdown trigger."""
        try:
            for line in sys.stdin:
                if line.strip().lower() == "quit":
                    stop_event.set()
                    break
        except Exception:
            pass

    stdin_thread = threading.Thread(target=stdin_listener, daemon=True, name="Receiver-StdinListener")
    stdin_thread.start()

    try:
        engine.start()
        stop_event.wait()
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()

    return 0


if __name__ == "__main__":
    sys.exit(main())
