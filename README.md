# Sonivelt — AirPlay Audio Receiver for Windows 10/11

> 🇧🇷 **Documentação em Português**: [README.pt-BR.md](README.pt-BR.md)

[![Python Version](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6.svg)](https://microsoft.com/windows)
[![Tests](https://img.shields.io/badge/tests-155%20passed%20(100%25)-brightgreen.svg)](run_tests.py)
[![Audio Pipeline](https://img.shields.io/badge/audio-WASAPI%20%7C%2044.1kHz%2016--bit-orange.svg)]()
[![License](https://img.shields.io/badge/license-MIT-green.svg)](pyproject.toml)

**Sonivelt** is a lightweight, responsive open-source audio receiver that transforms your Windows 10 or 11 PC into a high-fidelity **AirPlay / RAOP** audio endpoint. 

Engineered **strictly for audio**—eliminating unwanted video windows, screen mirroring overhead, and GPU resource contention—it lets you effortlessly stream music and podcasts from your **iPhone**, **iPad**, or **Mac** (including **Apple Music**, Spotify, YouTube Music, and Tidal) straight to your computer speakers or headphones with **ultra-low latency**, CD-quality sound (44.1 kHz 16-bit PCM), and seamless Windows integration.

In addition to receiving audio, Sonivelt features **two-way reverse media control** via **DACP / MediaRemote** and an included **Mini Floating Player**, allowing you to play, pause, skip tracks, and adjust volume on your iOS device directly from Windows.

> **Quick Download (Windows 10/11):** Grab `Sonivelt.exe` or `Sonivelt-win64.zip` from [GitHub Releases](https://github.com/undsdk-rgb/sonivelt/releases), or build locally with `.\scripts\build_exe.ps1`.

---

## Key Highlights

- 🎵 **Pure Audio Streaming**: No screen mirror latency or black video windows. Lightweight background operation.
- ⚡ **WASAPI Low-Latency Audio**: Native Windows Audio Session API integration for jitter-free, bit-perfect playback.
- 🔄 **Two-Way Remote Control (DACP & MediaRemote)**: Control iPhone/iPad playback (Play, Pause, Next, Prev, Volume) directly from your PC and via physical multimedia keyboard keys.
- 🎛️ **Apple Music / macOS Hybrid MiniPlayer**: Floating frameless desktop controller with dual modes (compact capsule pill and expanded artwork card), live album cover rendering, independent software volume control, and auto Dark/Light mode theme synchronization.
- 🛡️ **Dual-Engine Architecture with Automatic Fallback**:
  - **Pure Python Engine**: Complete RAOP/RTSP and RTP audio receiver implemented in Python—runs instantly with **zero external binary dependencies**.
  - **High-Performance UxPlay Engine**: Native C/C++ backend utilizing the WASAPI audio sink for optimal efficiency.
  - Automatically selects the best available engine (`"engine": "auto"`).
- 🔔 **Discreet System Tray Supervisor**: Colored status indicators (Waiting, Connected, Playing, Stopped), non-admin Windows startup registration (`HKCU`), one-click Mini Player launcher, and live mDNS device renaming.
- 🔒 **One-Click Firewall Setup**: Automated self-elevating PowerShell script configures private network rules safely.
- 🧪 **Enterprise-Grade Test Suite**: 155 automated unit and integration tests across 4 rigorous tiers.

---

## Architecture Overview

```text
+-------------------------------------------------------------------------+
|                           iOS / iPadOS Client                           |
|       (Apple Music / Control Center / System Media Player)              |
+-------------------------------------------------------------------------+
       | (mDNS Discovery: UDP 5353)          ^ (Reverse Control: DACP/HTTP)
       | _raop._tcp.local.                   | Play, Pause, Next, Prev, Vol
       v                                     |
+-----------------------+          +---------------------------------------+
|  mDNS Responder       |          |  AirPlay / RAOP Receiver Engine       |
|  (Apple Bonjour or    |          |  (Native UxPlay with wasapisink or    |
|   Python Zeroconf)    |          |   Pure Python RAOP/RTSP Engine)       |
+-----------------------+          +---------------------------------------+
                                                     | (RTP Audio: UDP 6000-6010)
                                                     v
                                   +---------------------------------------+
                                   |  Windows Audio Subsystem (WASAPI)     |
                                   |  Default Endpoint: 44.1 kHz 16-bit PCM|
                                   +---------------------------------------+
                                                     ^
                                                     | State & Events
+----------------------------------------------------+--------------------+
|                                                                         |
|  [System Tray App (pystray)]        [Apple Music Hybrid MiniPlayer (CTk)]|
|  - Dynamic Color Status Ring        - Capsule Pill (540x64) & Card       |
|  - Start / Stop / Restart Engine    - Live Album Art & Rounded Cover     |
|  - Dynamic Device Renaming Modal    - Scrubber & Countdown Time (-M:SS)  |
|  - "Abrir Mini Player" Quick Access - Independent Volume (run/volume.txt)|
|  - Windows Startup Toggle (HKCU)    - Vector Controls (⏮, ▶/⏸, ⏭, DACP) |
+-------------------------------------------------------------------------+
```

---

## Table of Contents

1. [Quick Start (End Users)](#quick-start-end-users)
2. [How to Stream from iPhone / iPad](#how-to-stream-from-iphone--ipad)
3. [Mini Floating Player & Remote Control](#mini-floating-player--remote-control)
4. [System Tray Controls](#system-tray-controls)
5. [Windows Firewall Configuration](#windows-firewall-configuration)
6. [Developer Guide & Manual Setup](#developer-guide--manual-setup)
7. [Engine Distribution Strategy](#engine-distribution-strategy)
8. [Configuration Reference (`config.json`)](#configuration-reference-configjson)
9. [Troubleshooting & Diagnostics](#troubleshooting--diagnostics)
10. [Automated Tests](#automated-tests)
11. [Contributing & License](#contributing--license)

---

## Quick Start (End Users)

You can launch Sonivelt in seconds without manual environment configuration:

> [!TIP]
> **Windows Installer (`.exe`) vs. Script (`.bat`)**: For maximum convenience, pre-packaged `.exe` releases for end users are distributed via **GitHub Releases** (note: Windows SmartScreen may show a warning on first launch for unsigned binaries). The repository keeps `run_app.bat` and `run_app.ps1` so the launch process remains 100% transparent and auditable.

### 1. Configure the Windows Firewall (One-Time Setup)
Right-click `scripts\configure_firewall.ps1` and choose **Run with PowerShell** (or run in an elevated terminal):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\configure_firewall.ps1
```

### 2. Start Sonivelt
Double-click **`run_app.bat`** in Windows Explorer, or run the PowerShell launcher:
```powershell
powershell -ExecutionPolicy Bypass -File run_app.ps1
```

- The launcher automatically detects your Python environment, sets up dependencies if needed, and launches the application quietly in the **System Tray** next to the Windows clock.
- The tray icon will appear in **Blue** (indicating it is advertising on the local network and waiting for incoming connections).

---

## How to Stream from iPhone / iPad

1. **Connect to the same Wi-Fi**: Ensure your iPhone, iPad, or Mac is on the same local Wi-Fi network as your Windows PC.
2. **Open Control Center on iOS**:
   - *Face ID iPhones*: Swipe down from the top-right corner of the screen.
   - *Home Button iPhones*: Swipe up from the bottom edge of the screen.
3. **Tap the AirPlay Icon**:
   - In the media playback card, tap the AirPlay audio icon (concentric circles with an upward triangle).
4. **Select Your Computer**:
   - Tap **"Sonivelt"** (or your custom device name) under "Speakers & TVs".
5. **Press Play**:
   - Start any music in **Apple Music**, Spotify, YouTube Music, or Podcasts.
   - Audio will stream directly to your Windows default audio device.
   - The Sonivelt tray icon will turn **Green** (*Playing*).

---

## Mini Floating Player & Remote Control

Sonivelt includes a modern **Apple Music / macOS Dynamic Island Hybrid MiniPlayer** that gives you a premium desktop media experience with reverse controls:

```powershell
python scripts/media_controller.py
```
*(You can also launch it anytime by right-clicking the system tray icon and selecting **"Abrir Mini Player"**).*

### Key Capabilities:
- **Dual-Mode Hybrid Interface**:
  - **Compact Pill Bar (`660x64 px`)**: Minimal floating capsule with rounded album thumbnail (`40x40 px`), scrolling song title and artist without redundant labels, crisp vector playback controls, independent volume slider, pin toggle (`📌`), expansion chevron (`⌄`), minimize (`—`), and close (`✕`) buttons.
  - **Expanded Card (`660x240 px`)**: Large high-definition album artwork (`130x130 px`) with smooth rounded corners, prominent title and artist/album typography, interactive progress scrubber with current timestamp and remaining countdown (`-M:SS`), and a wide volume slider with live percentage indicator (e.g. `70%`).
- **Zero Visual Redundancy**:
  - In expanded mode, the compact thumbnail, compact title, and compact volume are dynamically hidden, ensuring **strictly 1 cover, 1 title, and 1 volume slider** are displayed on screen at all times.
- **Live Album Art Extraction**:
  - Uses native UxPlay `-ca run/cover.jpg` integration to extract and render the real streaming cover art with antialiased rounded borders (with a vector gradient fallback when idle).
- **Independent Software Volume Control (`run/volume.txt`)**:
  - Operates as a local software attenuator (range: `0.000` to `1.000`). Adjusting volume in the Mini Player attenuates only the AirPlay stream **without modifying Windows global master volume**.
- **Real-Time Windows Theme Synchronization**:
  - Seamlessly auto-detects Windows Dark Mode and Light Mode in real-time via `darkdetect`, automatically updating colors, borders, and vector glyphs.
- **Reverse Transport & Keyboard Controls**:
  - Control iPhone / iPad playback (**Play**, **Pause**, **Next Track**, **Previous Track**) using the UI buttons or physical multimedia keyboard keys via **DACP** and **AirPlay 2 MediaRemote**.
- **Borderless Native Window, Smooth Multi-Monitor Dragging & Taskbar Presence**:
  - Clean edge-to-edge card with native Windows 11 DWM rounded corners (zero outer rectangular borders), GPU-composited native dragging across monitors with different DPI scales (`WM_NCLBUTTONDOWN`), persistent coordinates (`run/player_geometry.json`), and continuous Windows Taskbar presence with a solid `#FA243C` icon.

> [!NOTE]
> **Playback Queue ("Up Next" / "Seguintes")**: Due to Apple's AirPlay security sandbox, iOS devices only broadcast metadata and cover art for the **currently playing track**; the upcoming queue is not exposed to third-party local network receivers. However, clicking **Next Track (⏭)** sends an immediate DACP command to advance the iPhone's queue, instantly updating the title, artist, and cover on Windows.

---

## System Tray Controls

Right-clicking the tray icon next to the Windows clock opens the control menu:

| Menu Item | Action |
|---|---|
| **Status Indicator** | Live textual display of connection state (*Waiting*, *Connected*, *Playing*, *Stopped*). |
| **Start / Stop Receiver** | Toggles the receiver engine process on and off. |
| **Restart Receiver** | Soft-restarts the audio engine and refreshes mDNS announcements. |
| **Change Device Name...** | Opens a modal dialog to rename the receiver (e.g., *"Living Room PC"*). Validates UTF-8 up to 50 bytes per RFC 1035 and updates `config.json` immediately. |
| **Abrir Mini Player** | Launches or brings the Apple Music Hybrid MiniPlayer to front. |
| **Start with Windows** | Checkbox that registers `pythonw.exe` into `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`. Requires **no admin rights**. |
| **Exit** | Shuts down the engine and tray supervisor cleanly. |

### Status Colors:
- ⚪ **Gray**: Receiver stopped / inactive.
- 🔵 **Blue**: Listening on mDNS and waiting for connection.
- 🟠 **Orange**: Handshake established with Apple device.
- 🟢 **Green**: Streaming 44.1 kHz PCM audio actively over WASAPI.

---

## Windows Firewall Configuration

AirPlay requires inbound access on specific local ports. The included automated setup script configures these rules exclusively for **Private** and **Domain** network profiles:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\configure_firewall.ps1
```

### Port Mapping Reference:
| Rule Name | Protocol | Port(s) | Description |
|---|---|---|---|
| `Sonivelt-mDNS` | **UDP** | `5353` | mDNS service announcement (`_raop._tcp.local.`) |
| `Sonivelt-RTSP` | **TCP** | `5000, 7000` | RTSP stream setup, ANNOUNCE, and session control |
| `Sonivelt-Audio` | **UDP** | `6000-6010` | Real-time RTP audio packet streaming |

> [!NOTE]
> Rules are never enabled on the **Public** profile to ensure your PC remains safe on public Wi-Fi networks.

---

## Developer Guide & Manual Setup

### 1. Clone the Repository
```powershell
git clone https://github.com/<your-username>/sonivelt.git
cd sonivelt
```

### 2. Environment Setup
```powershell
# Create virtual environment
python -m venv .venv

# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Install dependencies and dev tools
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e ".[dev]"
```

### 3. Run Diagnostics
Check environment readiness (Bonjour services, WASAPI endpoints, port conflicts, firewall):
```powershell
python -m sonivelt.diagnostics
```

### 4. Running Execution Modes
- **System Tray Mode (Default)**:
  ```powershell
  python -m sonivelt.main
  ```
- **Headless Console Mode (Servers / SSH)**:
  ```powershell
  python -m sonivelt.main --headless
  ```
- **Standalone Audio Engine CLI**:
  ```powershell
  python -m sonivelt.receiver --name "Sonivelt" --port 5000 --engine auto
  ```

---

## Engine Distribution Strategy

To balance repository lightness with maximum performance, Sonivelt employs a **modular hybrid strategy**:

1. **Pure Python Engine (`PythonReceiverEngine`)**:
   - Standard out-of-the-box engine.
   - Built entirely on Python standard library sockets, `zeroconf`, and `sounddevice`.
   - **Zero external binaries**: You can clone the repo and run it immediately without downloading C++ compilers or extra packages.

2. **Native UxPlay Engine (`UxPlayEngine`)**:
   - High-efficiency C/C++ backend configured with `-vs 0 -as wasapisink -nh`.
   - To keep the git repository lightweight and avoid storing 400+ MB of DLLs in Git history, precompiled binaries for Windows are distributed through **GitHub Releases**.
   - Simply extract the release archive into `bin/uxplay/`. The application will detect it automatically when `"engine": "auto"` is configured.

---

## Configuration Reference (`config.json`)

Saved automatically in the project root with atomic writes (`os.replace`) to prevent file corruption:

```json
{
  "device_name": "Sonivelt",
  "port": 5000,
  "engine": "auto",
  "autostart": false,
  "audio_sink": "wasapisink",
  "low_latency": true
}
```

| Parameter | Type | Default | Description |
|---|---|---|---|
| `device_name` | string | `"Sonivelt"` | Device name broadcasted over mDNS (RFC 1035 compliant). |
| `port` | integer | `5000` | RTSP TCP port (valid range: 1024–65535). |
| `engine` | string | `"auto"` | Receiver engine: `"auto"`, `"python"`, or `"uxplay"`. |
| `autostart` | boolean | `false` | Enable/disable automatic startup with Windows. |
| `audio_sink` | string | `"wasapisink"` | Backend audio sink for native engine. |
| `low_latency` | boolean | `true` | Minimizes audio buffer size for near-zero delay. |

---

## Troubleshooting & Diagnostics

| Issue | Probable Cause | Recommended Resolution |
|---|---|---|
| **PC not showing on iPhone** | Windows Firewall blocking mDNS or RTSP ports. | Run `scripts\configure_firewall.ps1`. Ensure your network profile in Windows is set to **Private**. |
| **PC not showing on iPhone** | Wi-Fi AP Isolation or Guest network. | Make sure PC and iPhone are connected to the same Wi-Fi SSID and router. Disable "AP Isolation" in router settings. |
| **Port already bound (5000)** | Another program or service is using port 5000. | Change `"port": 5005` in `config.json` or pass `--port 5005` in CLI. |
| **Bonjour warning** | Apple Bonjour service is not installed. | Sonivelt automatically falls back to embedded Python `zeroconf`. If you want Apple Bonjour, install via `winget install Apple.Bonjour`. |
| **No audio output** | Wrong default audio device or volume muted. | Verify default playback device in Windows Sound Settings. Run `python -m sonivelt.diagnostics` to inspect WASAPI endpoints. |

---

## Automated Tests

Sonivelt includes **155 automated unit and integration tests** ensuring stability across all system layers.

To run the complete test suite:
```powershell
python run_tests.py
```
Or directly with pytest:
```powershell
python -m pytest tests/ -v
```

---

## Contributing & License

Contributions, issues, and feature requests are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) for details on code style, testing, and submission guidelines.

This project is open-source software licensed under the **MIT License**. See [pyproject.toml](pyproject.toml) for details.
