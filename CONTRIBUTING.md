# Contributing to Sonivelt

Thank you for your interest in improving **Sonivelt**! We welcome community contributions, bug reports, documentation enhancements, and feature proposals.

---

## Getting Started

### 1. Prerequisites
- Windows 10 or Windows 11 (64-bit).
- Python 3.10 or higher.
- Git.

### 2. Fork and Clone
```powershell
git clone https://github.com/<your-username>/sonivelt.git
cd sonivelt
```

### 3. Setup Virtual Environment
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e ".[dev]"
```

---

## Codebase Architecture

The project is organized into modular packages:

- `sonivelt/`
  - `main.py`: Main supervisor, argument parser, and runtime entry point.
  - `receiver.py`: Standalone CLI audio receiver coordinator and engine factory.
  - `config.py`: Atomic configuration manager (`config.json`) with RFC validation.
  - `autostart.py`: Non-elevated Windows Registry (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`) integration.
  - `diagnostics.py`: Environmental health-check utility (ports, Bonjour/Zeroconf, audio endpoints, firewall).
  - `dacp.py`: Digital Audio Control Protocol client for reverse iOS playback controls.
  - `mediaremote.py`: AirPlay 2 MediaRemote reverse command dispatcher.
- `sonivelt/engine/`
  - `base.py`: Abstract base class definition (`BaseReceiverEngine`).
  - `python_engine.py`: Pure Python RAOP/RTSP and RTP audio receiver (zero external binary dependencies).
  - `uxplay_engine.py`: Native C/C++ backend runner with WASAPI audio sink.
  - `log_parser.py`: Real-time state machine parsing receiver output.
- `sonivelt/tray/`
  - `app.py`: Background system tray supervisor via `pystray`.
  - `dialogs.py`: Modern dialog prompt for device renaming.
  - `icons.py`: High-resolution dynamic state icon generator via `Pillow`.
- `scripts/`
  - `configure_firewall.ps1`: Self-elevating PowerShell firewall rule configurator.
  - `diagnose_env.ps1`: Comprehensive PowerShell environment inspector.
  - `media_controller.py`: Apple Music / Dynamic Island hybrid mini floating player with live album art, independent volume, and DACP/MediaRemote reverse controls.
- `tests/`
  - 155 automated unit and integration tests covering 4 tiers of system behavior.

---

## Testing Guidelines

Before opening a pull request, ensure all tests pass:

```powershell
# Run complete test suite with verbose reporting
python run_tests.py

# Or invoke pytest directly
python -m pytest tests/ -v
```

### Test Tiers:
- **Tier 1 (Feature Coverage)**: Isolated unit tests for mDNS, RTSP, audio devices, and tray components.
- **Tier 2 (Boundary & Corner Cases)**: Stress tests for invalid ports, long Unicode device names, corrupted configs, and missing devices.
- **Tier 3 (Cross-Feature Combinations)**: Concurrency, quick start/stop cycles, and registry persistence.
- **Tier 4 (End-to-End Workloads)**: Synthetic network and audio handshake simulations.

---

## Development Guidelines

1. **Coding Style**:
   - Follow PEP 8 guidelines.
   - Use explicit type annotations (`from __future__ import annotations`).
   - Write descriptive docstrings for public classes and functions.
2. **Commit Messages**:
   - Keep commit messages concise and descriptive (e.g., `feat(engine): add buffer underrun recovery`).
3. **Branching**:
   - Create a feature branch: `git checkout -b feature/your-feature-name`
   - Or a bugfix branch: `git checkout -b fix/issue-description`
4. **Pull Requests**:
   - Reference any related issues.
   - Describe what changed and include steps to verify the behavior on Windows 10/11.
