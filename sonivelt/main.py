"""Application Entry Point for Sonivelt Windows Audio Receiver.

Supports both interactive Windows System Tray execution (via pystray) and
headless / background service operation with automatic fallback.

Usage:
    python -m sonivelt.main
    python -m sonivelt.main --headless --port 5005
    python main.py --name "Sala de Estar"
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from typing import Optional

from sonivelt import autostart
from sonivelt.config import ConfigManager, DEFAULT_CONFIG_PATH
from sonivelt.receiver import create_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("sonivelt.main")


def parse_args(args: Optional[list] = None) -> argparse.Namespace:
    """Parses command-line arguments for the main application."""
    parser = argparse.ArgumentParser(
        description="Sonivelt Windows Audio Receiver & System Tray UI"
    )
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="Device name advertised via AirPlay/mDNS (overrides config.json)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="RTSP server TCP port (1024-65535, overrides config.json)",
    )
    parser.add_argument(
        "--engine",
        type=str,
        choices=["auto", "python", "uxplay"],
        default=None,
        help="Audio receiver engine backend (overrides config.json)",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to custom configuration JSON file",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=False,
        help="Run in headless console mode without system tray UI",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        default=False,
        help="Alias for --headless: disables system tray UI",
    )
    parser.add_argument(
        "--pin",
        type=str,
        default=None,
        help="Optional 4-digit PIN code for AirPlay 2 pairing (overrides config.json)",
    )
    parser.add_argument(
        "--autostart",
        action="store_true",
        default=False,
        help="Enable Windows logon autostart in HKCU registry on launch",
    )
    parser.add_argument(
        "--mini-player",
        action="store_true",
        default=False,
        help="Launch the floating Mini Player UI directly",
    )
    parser.add_argument(
        "--no-mini-player",
        action="store_true",
        default=False,
        help="Do not automatically open the floating Mini Player when starting the tray UI",
    )
    parser.add_argument(
        "--managed-by-tray",
        action="store_true",
        default=False,
        help="Internal flag indicating the Mini Player is supervised by the Tray App",
    )
    return parser.parse_args(args)


def run_headless_supervision(config: ConfigManager) -> int:
    """Runs receiver engine in headless console mode with stdin and signal supervision."""
    logger.info(
        "Starting Sonivelt in headless mode (Device: '%s', Port: %d, Engine: %s)",
        config.device_name,
        config.port,
        config.engine,
    )
    engine = create_engine(
        name=config.device_name,
        port=config.port,
        engine_type=config.engine,
        pin=config.get("pin") if hasattr(config, "get") else None,
    )

    stop_event = threading.Event()

    def signal_handler(signum, frame):
        logger.info("Received termination signal (%s), shutting down...", signum)
        stop_event.set()

    try:
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
    except (ValueError, AttributeError):
        pass

    def stdin_listener():
        """Listens for 'quit' on stdin for non-interactive / piped termination."""
        try:
            for line in sys.stdin:
                if line.strip().lower() == "quit":
                    stop_event.set()
                    break
        except Exception:
            pass

    stdin_thread = threading.Thread(
        target=stdin_listener,
        daemon=True,
        name="Main-StdinListener",
    )
    stdin_thread.start()

    media_hook = None
    try:
        from sonivelt.media_keys import get_media_key_hook
        media_hook = get_media_key_hook()
        media_hook.set_active_checker(lambda: engine.is_alive())
        media_hook.start()
    except Exception as e:
        logger.debug("Failed to start media key hook in headless mode: %s", e)

    try:
        engine.start()
        stop_event.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if media_hook:
            try:
                media_hook.stop()
            except Exception:
                pass
        engine.stop()

    return 0


def main(argv: Optional[list] = None) -> int:
    """Main application lifecycle controller."""
    args = parse_args(argv)

    if getattr(args, "mini_player", False):
        from scripts.media_controller import main as mini_player_main

        result = mini_player_main(managed_by_tray=bool(getattr(args, "managed_by_tray", False)))
        return int(result or 0)

    # Initialize configuration
    cfg_path = args.config if args.config else DEFAULT_CONFIG_PATH
    config = ConfigManager(cfg_path)

    # Apply command-line overrides
    updates = {}
    if args.name is not None:
        updates["device_name"] = args.name.strip()
    if args.port is not None:
        updates["port"] = args.port
    if args.engine is not None:
        updates["engine"] = args.engine
    if getattr(args, "pin", None) is not None:
        updates["pin"] = args.pin.strip()
    if updates:
        config.update(updates, save=False)

    # Handle autostart sync if requested
    if args.autostart:
        autostart.enable_autostart()
        config.set_autostart(True)

    # Determine if headless mode is requested or required
    force_headless = bool(
        args.headless
        or args.no_tray
        or os.environ.get("AIRPLAY_HEADLESS") == "1"
        or os.environ.get("HEADLESS")
    )

    if not force_headless:
        mutex_handle = None
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            from sonivelt.single_instance import (
                acquire_single_instance_mutex,
                focus_existing_window,
                release_single_instance_mutex,
            )

            mutex_handle = acquire_single_instance_mutex("Local\\SoniveltTrayApp")
            if mutex_handle is None:
                logger.info("Sonivelt is already running; focusing Mini Player if open.")
                focus_existing_window("Sonivelt")
                return 0

        try:
            from sonivelt.tray import AirPlayTrayApp

            app = AirPlayTrayApp(
                config_manager=config,
                engine=None,
                autostart_engine=True,
                autostart_mini_player=not bool(getattr(args, "no_mini_player", False)),
            )

            def signal_handler(signum, frame):
                logger.info("Termination signal received, stopping tray app...")
                app.stop()

            try:
                signal.signal(signal.SIGINT, signal_handler)
                signal.signal(signal.SIGTERM, signal_handler)
            except (ValueError, AttributeError):
                pass

            app.run()
            return 0
        except Exception as e:
            logger.warning(
                "System tray initialization failed (%s); falling back to headless console mode.",
                e,
            )
            try:
                app.stop()
            except Exception:
                pass
        finally:
            if mutex_handle:
                release_single_instance_mutex(mutex_handle)

    return run_headless_supervision(config)


if __name__ == "__main__":
    sys.exit(main())
