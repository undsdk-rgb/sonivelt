"""Unit tests for Windows Firewall Automation (Requirement R4)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import pytest

FIREWALL_SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "configure_firewall.ps1")
)
DIAGNOSE_SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "diagnose_env.ps1")
)


class TestFirewallScriptStructure:
    """Static analysis and structure validation of configure_firewall.ps1."""

    def test_scripts_exist(self):
        assert os.path.exists(FIREWALL_SCRIPT), f"File missing: {FIREWALL_SCRIPT}"
        assert os.path.exists(DIAGNOSE_SCRIPT), f"File missing: {DIAGNOSE_SCRIPT}"

    def test_elevation_mechanism_present(self):
        """Verifies UAC detection and Start-Process with -Verb RunAs."""
        with open(FIREWALL_SCRIPT, "r", encoding="utf-8") as f:
            content = f.read()

        assert "Security.Principal.WindowsPrincipal" in content
        assert "Security.Principal.WindowsIdentity" in content
        assert "WindowsBuiltInRole]::Administrator" in content
        assert "Start-Process" in content
        assert "-Verb RunAs" in content
        assert "-ExecutionPolicy Bypass" in content

    def test_rule_names_and_definitions(self):
        """Verifies rule names match specification exactly."""
        with open(FIREWALL_SCRIPT, "r", encoding="utf-8") as f:
            content = f.read()

        expected_rules = [
            "Sonivelt-mDNS",
            "Sonivelt-RTSP",
            "Sonivelt-Audio",
        ]
        for rule_name in expected_rules:
            assert f'"{rule_name}"' in content or f"'{rule_name}'" in content

    def test_port_and_protocol_mappings(self):
        """Verifies ports and protocols:

        - mDNS: UDP 5353
        - RTSP: TCP 5000, 7000
        - Audio: UDP 6000-6010
        """
        with open(FIREWALL_SCRIPT, "r", encoding="utf-8") as f:
            content = f.read()

        # mDNS UDP 5353
        assert re.search(r'Name\s+["\']Sonivelt-mDNS["\']', content)
        assert re.search(r'Protocol\s+["\']UDP["\']', content, re.IGNORECASE)
        assert re.search(r'LocalPort\s+["\']5353["\']', content)

        # RTSP TCP 5000, 7000
        assert re.search(r'Name\s+["\']Sonivelt-RTSP["\']', content)
        assert re.search(r'Protocol\s+["\']TCP["\']', content, re.IGNORECASE)
        assert re.search(r'LocalPort\s+["\']5000,\s*7000["\']', content)

        # Audio UDP 6000-6010
        assert re.search(r'Name\s+["\']Sonivelt-Audio["\']', content)
        assert re.search(r'LocalPort\s+["\']6000-6010["\']', content)

    def test_profile_restrictions_exclude_public(self):
        """Rules must be restricted to Private and Domain profiles (never untrusted Public)."""
        with open(FIREWALL_SCRIPT, "r", encoding="utf-8") as f:
            content = f.read()

        # Profile definition must contain Private and Domain
        assert "'Private'" in content or '"Private"' in content
        assert "'Domain'" in content or '"Domain"' in content
        # Ensure Public is not listed as an active target profile in ruleParams
        rule_params_match = re.search(r'Profile\s*=\s*@\((.*?)\)', content, re.DOTALL)
        assert rule_params_match is not None
        profiles_block = rule_params_match.group(1)
        assert "Public" not in profiles_block

    def test_idempotent_cmdlet_usage(self):
        """Verifies script uses Get-NetFirewallRule to check existence and Set/New appropriately."""
        with open(FIREWALL_SCRIPT, "r", encoding="utf-8") as f:
            content = f.read()

        assert "Get-NetFirewallRule" in content
        assert "Set-NetFirewallRule" in content
        assert "New-NetFirewallRule" in content
        assert "Remove-NetFirewallRule" in content

    def test_script_parameters(self):
        """Verifies -CheckOnly and -Remove switches are properly declared."""
        with open(FIREWALL_SCRIPT, "r", encoding="utf-8") as f:
            content = f.read()

        assert "[switch]$Remove" in content
        assert "[switch]$CheckOnly" in content


class TestPowerShellSyntaxValidation:
    """Validates PowerShell syntax using pwsh/powershell AST parser if available."""

    def test_powershell_syntax_no_errors(self):
        ps_exe = shutil.which("pwsh") or shutil.which("powershell")
        if not ps_exe:
            pytest.skip("PowerShell executable not found")

        for script in (FIREWALL_SCRIPT, DIAGNOSE_SCRIPT):
            cmd = [
                ps_exe,
                "-NoProfile",
                "-Command",
                (
                    f"$errors = $null; "
                    f"[System.Management.Automation.Language.Parser]::ParseFile('{script}', [ref]$null, [ref]$errors); "
                    f"if ($errors.Count -gt 0) {{ "
                    f"  $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 "
                    f"}} else {{ exit 0 }}"
                ),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            assert proc.returncode == 0, f"PowerShell syntax errors in {script}: {proc.stderr}"
