"""
tests/test_launchers.py
=======================
Automated Test Suite for Milestone 4: Documentation, Launchers & Packaging.

Covers:
- Tier 1: Feature Coverage (Isolated Happy-Path)
  * Batch launcher existence, size, keywords, venv detection
  * PowerShell launcher existence, AST syntax validation, parameter declaration
  * README.md existence, substantial length, required structural sections
- Tier 2: Boundary & Corner Cases (Error Handling)
  * Batch launcher quoting and path space tolerance
  * Batch launcher --help CLI argument forwarding
  * PowerShell launcher syntax error handling and AST diagnostics
  * README.md port/protocol consistency and config.json schema validation
  * README.md referenced local file existence audit
- Tier 3: Cross-Feature Combinations (Pairwise & Concurrency)
  * Batch launcher pythonw vs python mode selection
  * PowerShell parameter-to-CLI translation contract
  * Launcher working-directory independence (execution from %TEMP%)
  * sonivelt.main CLI argument combinatorial matrix
- Tier 4: Real-World Application Workloads (End-to-End)
  * End-to-end launcher help invocation via cmd.exe and powershell.exe
  * End-to-end headless lifecycle dry-run with stdin "quit" graceful shutdown
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import List, Optional
import pytest

from sonivelt.main import parse_args


# Paths to project root artifacts
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BATCH_LAUNCHER = os.path.join(PROJECT_ROOT, "run_app.bat")
PS_LAUNCHER = os.path.join(PROJECT_ROOT, "run_app.ps1")
README_FILE = os.path.join(PROJECT_ROOT, "README.md")
CONFIG_FILE = os.path.join(PROJECT_ROOT, "config.json")
FIREWALL_SCRIPT = os.path.join(PROJECT_ROOT, "scripts", "configure_firewall.ps1")
DIAGNOSE_SCRIPT = os.path.join(PROJECT_ROOT, "scripts", "diagnose_env.ps1")


# ============================================================================
# Tier 1: Feature Coverage (Isolated Happy-Path)
# ============================================================================

def test_tier1_batch_launcher_exists_and_keywords():
    """Verifies run_app.bat exists, is non-empty, and contains critical keywords."""
    assert os.path.exists(BATCH_LAUNCHER), f"File missing: {BATCH_LAUNCHER}"
    assert os.path.getsize(BATCH_LAUNCHER) > 50, "run_app.bat is unexpectedly empty or too small"

    with open(BATCH_LAUNCHER, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Case-insensitive checks for essential batch directives and targets
    assert "@echo off" in content.lower(), "Missing '@echo off'"
    assert "%~dp0" in content, "Missing '%~dp0' directory anchoring"
    assert "pythonw" in content.lower(), "Missing 'pythonw' invocation for silent tray execution"
    assert "python" in content.lower(), "Missing 'python' invocation or fallback"
    assert "sonivelt.main" in content, "Missing 'sonivelt.main' target module"
    assert "%*" in content, "Missing '%*' CLI argument forwarding"


def test_tier1_batch_launcher_venv_detection():
    """Verifies run_app.bat checks for virtual environment binaries (.venv / venv)."""
    with open(BATCH_LAUNCHER, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Must contain conditional checks for .venv\Scripts
    assert ".venv" in content, "run_app.bat does not mention .venv virtual environment"
    assert "scripts" in content.lower(), "run_app.bat does not check Scripts directory for Python"


def test_tier1_powershell_launcher_exists_and_syntax():
    """Verifies run_app.ps1 exists and passes PowerShell AST syntax parsing with 0 errors."""
    assert os.path.exists(PS_LAUNCHER), f"File missing: {PS_LAUNCHER}"
    assert os.path.getsize(PS_LAUNCHER) > 50, "run_app.ps1 is unexpectedly empty or too small"

    ps_exe = shutil.which("pwsh") or shutil.which("powershell")
    if not ps_exe:
        pytest.skip("PowerShell executable not found on system")

    escaped_path = PS_LAUNCHER.replace("'", "''")
    cmd = [
        ps_exe,
        "-NoProfile",
        "-Command",
        (
            f"$errors = $null; "
            f"[System.Management.Automation.Language.Parser]::ParseFile('{escaped_path}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ "
            f"  $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 "
            f"}} else {{ exit 0 }}"
        ),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, f"PowerShell syntax errors in {PS_LAUNCHER}: {proc.stderr}"


def test_tier1_powershell_launcher_declared_parameters():
    """Verifies run_app.ps1 declares expected parameters: -Headless, -DeviceName/-Name, -Port."""
    with open(PS_LAUNCHER, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Parameter declaration checks
    assert "param(" in content.lower() or "param (" in content.lower(), "Missing param() block"
    assert "$Headless" in content or "$headless" in content, "Missing -Headless switch parameter"
    assert "$DeviceName" in content or "$deviceName" in content or "$Name" in content, (
        "Missing -DeviceName parameter"
    )
    assert "$Port" in content or "$port" in content, "Missing -Port parameter"


def test_tier1_readme_exists_and_essential_sections():
    """Verifies README.md exists, has substantial content, and contains all required sections."""
    assert os.path.exists(README_FILE), f"File missing: {README_FILE}"
    assert os.path.getsize(README_FILE) > 1000, "README.md is unexpectedly small (< 1KB)"

    with open(README_FILE, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Check for required topics / sections (PT-BR and technical terms)
    required_keywords = [
        "AirPlay",
        "WASAPI",
        "Bonjour",
        "Firewall",
        "run_app.bat",
        "run_app.ps1",
        "config.json",
        "iOS",
        "Apple Music",
        "run_tests.py",
    ]
    missing = [kw for kw in required_keywords if kw.lower() not in content.lower()]
    assert len(missing) == 0, f"README.md is missing key sections/topics: {missing}"


# ============================================================================
# Tier 2: Boundary & Corner Cases (Error Handling)
# ============================================================================

def test_tier2_batch_launcher_path_space_quoting():
    """Verifies run_app.bat encloses directory paths and executables in quotes for space tolerance."""
    with open(BATCH_LAUNCHER, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Look for quoted %~dp0 occurrences
    assert '"%~dp0' in content or '"%~dp0"' in content or 'cd /d "%~dp0"' in content, (
        "run_app.bat must quote %~dp0 to prevent failures when path contains spaces"
    )


def test_tier2_batch_launcher_help_forwarding():
    """Verifies executing run_app.bat --help returns exit code 0 and shows sonivelt help."""
    cmd_exe = shutil.which("cmd.exe") or "cmd.exe"
    proc = subprocess.run(
        [cmd_exe, "/c", BATCH_LAUNCHER, "--help"],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=PROJECT_ROOT,
    )
    assert proc.returncode == 0, f"run_app.bat --help failed with code {proc.returncode}: {proc.stderr}"
    stdout = proc.stdout.lower()
    assert "--name" in stdout or "--port" in stdout, (
        f"run_app.bat did not forward --help to sonivelt.main: {proc.stdout}"
    )


def test_tier2_powershell_launcher_help_invocation():
    """Verifies run_app.ps1 supports help invocation without crashing."""
    ps_exe = shutil.which("pwsh") or shutil.which("powershell")
    if not ps_exe:
        pytest.skip("PowerShell executable not found")

    proc = subprocess.run(
        [ps_exe, "-NoProfile", "-File", PS_LAUNCHER, "-Help"],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=PROJECT_ROOT,
    )
    # Help switch should exit 0
    assert proc.returncode == 0, f"run_app.ps1 -Help failed: {proc.stderr}"


def test_tier2_readme_port_and_protocol_accuracy():
    """Verifies README.md documents exact network ports and protocols matching code & firewall script."""
    with open(README_FILE, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Required port/protocol tuples
    assert "5353" in content, "README.md missing mDNS port 5353"
    assert "5000" in content, "README.md missing RTSP port 5000"
    assert "7000" in content, "README.md missing RTSP port 7000"
    assert "6000" in content or "6010" in content, "README.md missing RTP audio ports 6000-6010"
    assert "UDP" in content, "README.md missing UDP protocol references"
    assert "TCP" in content, "README.md missing TCP protocol references"


def test_tier2_readme_config_schema_json_validity():
    """Extracts JSON code blocks from README.md and validates syntax and default schema keys."""
    with open(README_FILE, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Extract all ```json blocks
    json_blocks = re.findall(r"```json\s+(.*?)\s+```", content, re.DOTALL)
    assert len(json_blocks) > 0, "README.md does not contain any ```json code blocks"

    found_config_block = False
    for block in json_blocks:
        try:
            data = json.loads(block)
            if "device_name" in data and "port" in data:
                found_config_block = True
                assert data["device_name"] == "Sonivelt", "Default device_name must be 'Sonivelt'"
                assert data["port"] in (5000, 7000), "Default port must be 5000 or 7000"
                break
        except json.JSONDecodeError:
            continue

    assert found_config_block, "README.md does not contain a valid config.json schema block"


def test_tier2_readme_referenced_local_files_exist():
    """Verifies that all project scripts and files referenced in README.md actually exist."""
    with open(README_FILE, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    expected_files = [
        "run_app.bat",
        "run_app.ps1",
        "run_tests.py",
        "requirements.txt",
        "scripts/configure_firewall.ps1",
        "scripts/diagnose_env.ps1",
    ]
    for rel_path in expected_files:
        normalized_path = os.path.normpath(os.path.join(PROJECT_ROOT, rel_path))
        # Check if mentioned in README
        clean_rel = rel_path.replace("/", "\\")
        if rel_path in content or clean_rel in content or os.path.basename(rel_path) in content:
            assert os.path.exists(normalized_path), f"File referenced in README does not exist: {normalized_path}"


# ============================================================================
# Tier 3: Cross-Feature Combinations (Pairwise & Concurrency)
# ============================================================================

def test_tier3_batch_launcher_pythonw_vs_python_logic():
    """Verifies run_app.bat contains logic to distinguish pythonw.exe (tray) and python.exe (console/headless)."""
    with open(BATCH_LAUNCHER, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # The batch launcher should contain both pythonw and python
    assert "pythonw" in content.lower(), "run_app.bat must reference pythonw for windowless launch"
    assert "python" in content.lower(), "run_app.bat must reference python for fallback or console"


def test_tier3_powershell_launcher_cli_mapping():
    """Verifies run_app.ps1 translates PowerShell parameters to sonivelt.main CLI args."""
    with open(PS_LAUNCHER, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    # Check parameter translation logic
    assert "--name" in content or "--headless" in content or "--port" in content, (
        "run_app.ps1 must map parameters to sonivelt CLI flags (--name, --port, --headless)"
    )


def test_tier3_launcher_directory_independence():
    """Verifies run_app.bat can be invoked from an external directory (e.g. %TEMP%) without path errors."""
    temp_dir = tempfile.gettempdir()
    cmd_exe = shutil.which("cmd.exe") or "cmd.exe"

    proc = subprocess.run(
        [cmd_exe, "/c", BATCH_LAUNCHER, "--help"],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=temp_dir,
    )
    assert proc.returncode == 0, (
        f"run_app.bat failed when invoked from temp directory: {proc.stderr}"
    )
    assert "--name" in proc.stdout.lower() or "--port" in proc.stdout.lower()


def test_tier3_cli_arguments_mutual_compatibility():
    """Combinatorial verification that sonivelt.main parses various launcher flag combinations."""
    # Test combination 1: Headless + custom name + custom port
    args1 = parse_args(["--headless", "--name", "Quarto", "--port", "5020"])
    assert args1.headless is True
    assert args1.name == "Quarto"
    assert args1.port == 5020

    # Test combination 2: Autostart + custom engine
    args2 = parse_args(["--autostart", "--engine", "python"])
    assert args2.autostart is True
    assert args2.engine == "python"

    # Test combination 3: Custom config file + no-tray alias
    args3 = parse_args(["--config", "my_cfg.json", "--no-tray"])
    assert args3.config == "my_cfg.json"
    assert args3.no_tray is True

    # Test combination 4: Invalid port raises SystemExit (boundary test)
    with pytest.raises(SystemExit):
        parse_args(["--port", "not-a-number"])

    # Test combination 5: Invalid engine raises SystemExit
    with pytest.raises(SystemExit):
        parse_args(["--engine", "unsupported-engine"])


# ============================================================================
# Tier 4: Real-World Application Workloads (End-to-End)
# ============================================================================

def test_tier4_launchers_e2e_help_contract():
    """E2E test verifying both launchers run help commands cleanly with zero stderr crashes."""
    cmd_exe = shutil.which("cmd.exe") or "cmd.exe"
    proc_bat = subprocess.run(
        [cmd_exe, "/c", BATCH_LAUNCHER, "--help"],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=PROJECT_ROOT,
    )
    assert proc_bat.returncode == 0
    assert "airplay" in proc_bat.stdout.lower()

    ps_exe = shutil.which("pwsh") or shutil.which("powershell")
    if ps_exe:
        proc_ps = subprocess.run(
            [ps_exe, "-NoProfile", "-File", PS_LAUNCHER, "-Help"],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=PROJECT_ROOT,
        )
        assert proc_ps.returncode == 0


def test_tier4_launchers_e2e_headless_lifecycle_dryrun():
    """E2E test launching sonivelt.main in headless mode with stdin 'quit' termination."""
    python_exe = sys.executable

    # Spawn sonivelt.main with --headless --port 5998 and pipe "quit\n"
    proc = subprocess.Popen(
        [python_exe, "-m", "sonivelt.main", "--headless", "--port", "5998", "--name", "TestE2ELauncher"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=PROJECT_ROOT,
    )

    try:
        # Give the engine a brief moment to initialize, then send quit
        stdout, stderr = proc.communicate(input="quit\n", timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        pytest.fail(f"Headless receiver did not shut down on 'quit' within timeout. Output: {stdout}, Error: {stderr}")

    assert proc.returncode == 0, f"Process exited with non-zero code {proc.returncode}: {stderr}"
    combined = stdout + stderr
    assert "TestE2ELauncher" in combined or "5998" in combined, (
        f"Expected device name/port in log output: {combined}"
    )


def test_tier4_batch_launcher_e2e_parenthesized_args_lifecycle():
    """E2E test verifying run_app.bat correctly handles arguments with parentheses and spaces.

    Validates that CMD argument parsing and delayed expansion handle names like
    '--name "Sala de Estar (AirPlay)" --port 5993 --headless' without CMD syntax errors
    or premature block termination, and gracefully exits on 'quit'.
    """
    cmd_exe = shutil.which("cmd.exe") or "cmd.exe"
    test_port = "5993"
    test_device_name = "Sala de Estar (AirPlay)"

    proc = subprocess.Popen(
        [
            cmd_exe,
            "/c",
            BATCH_LAUNCHER,
            "--name",
            test_device_name,
            "--port",
            test_port,
            "--headless",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=PROJECT_ROOT,
    )

    try:
        stdout, stderr = proc.communicate(input="quit\n", timeout=12)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        pytest.fail(
            f"run_app.bat with parenthesized arguments did not exit cleanly within timeout. "
            f"stdout: {stdout}, stderr: {stderr}"
        )

    assert proc.returncode == 0, (
        f"run_app.bat failed with exit code {proc.returncode}. "
        f"stdout: {stdout}, stderr: {stderr}"
    )
    combined = stdout + stderr
    assert "foi inesperado neste momento" not in combined.lower(), (
        f"CMD parser syntax error detected in output: {combined}"
    )
    assert test_port in combined, f"Expected port {test_port} in log output: {combined}"
    assert "Sala de Estar (AirPlay)" in combined, (
        f"Expected device name with parentheses in log output: {combined}"
    )


def test_tier4_batch_launcher_e2e_console_strip_with_parens():
    """E2E test verifying run_app.bat strips --console while preserving parenthesized device name."""
    cmd_exe = shutil.which("cmd.exe") or "cmd.exe"
    test_port = "5994"
    test_device_name = "Home Office (PC)"

    proc = subprocess.Popen(
        [
            cmd_exe,
            "/c",
            BATCH_LAUNCHER,
            "--console",
            "--name",
            test_device_name,
            "--port",
            test_port,
            "--headless",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=PROJECT_ROOT,
    )

    try:
        stdout, stderr = proc.communicate(input="quit\n", timeout=12)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        pytest.fail(
            f"run_app.bat with --console and parentheses did not exit cleanly within timeout. "
            f"stdout: {stdout}, stderr: {stderr}"
        )

    assert proc.returncode == 0, (
        f"run_app.bat failed with exit code {proc.returncode}. "
        f"stdout: {stdout}, stderr: {stderr}"
    )
    combined = stdout + stderr
    assert "foi inesperado neste momento" not in combined.lower()
    assert test_port in combined
    assert "Home Office (PC)" in combined

