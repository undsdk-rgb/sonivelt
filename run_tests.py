"""
run_tests.py
============
Unified Test Runner for Sonivelt Windows Audio Receiver.

Executes the complete opaque-box E2E and unit test suite across Tiers 1-4.
Outputs a structured summary broken down by:
- Feature Equivalence Class
- Testing Tier (Tier 1 to Tier 4)
- Pass / Fail / Skip metrics and execution durations

Usage:
    python run_tests.py
    python run_tests.py --verbose
    python -m pytest tests/ -v
"""

import sys
import os
import time
from typing import Dict, List
import pytest


TIER_NAMES = {
    "tier1": "Tier 1: Feature Coverage (Isolated Happy-Path)",
    "tier2": "Tier 2: Boundary & Corner Cases (Error Handling)",
    "tier3": "Tier 3: Cross-Feature Combinations (Pairwise & Concurrency)",
    "tier4": "Tier 4: Real-World Application Workloads (End-to-End)",
}

MODULE_NAMES = {
    "test_mdns_discovery": "mDNS Zeroconf Discovery & TXT Records",
    "test_rtsp_handshake": "RTSP / RAOP Handshake & Session Negotiation",
    "test_audio_device": "Windows Audio Subsystem (WASAPI Smoke)",
    "test_config_registry": "Configuration Schema & Registry Autostart",
    "test_state_machine": "Receiver State Machine & Log Parser",
    "test_tray_app": "System Tray UI & Process Supervision",
    "test_media_controller": "Floating Mini Player & Media Controller",
    "test_launchers": "Launchers & Packaging (Batch, PS1, README)",
}


class TierSummaryPlugin:
    """Pytest plugin collecting per-tier and per-module results."""

    def __init__(self):
        self.results: List[Dict] = []

    def pytest_runtest_logreport(self, report):
        if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
            node_parts = report.nodeid.split("::")
            file_part = os.path.basename(node_parts[0]).replace(".py", "")
            test_name = node_parts[1] if len(node_parts) > 1 else ""

            # Determine Tier from function name (e.g. test_tier1_...)
            tier_key = "other"
            for k in ["tier1", "tier2", "tier3", "tier4"]:
                if f"_{k}_" in test_name or test_name.startswith(f"{k}_"):
                    tier_key = k
                    break

            self.results.append({
                "nodeid": report.nodeid,
                "file": file_part,
                "test": test_name,
                "tier": tier_key,
                "outcome": report.outcome,
                "duration": getattr(report, "duration", 0.0),
            })


def print_banner(text: str, char: str = "=", width: int = 80):
    print(char * width)
    print(f" {text}")
    print(char * width)


def main():
    print_banner("Sonivelt Windows Audio Receiver - E2E Test Suite")
    print(f"Working Directory: {os.path.abspath(os.getcwd())}")
    print(f"Python Runtime:    {sys.version.split()[0]} ({sys.executable})")
    print()

    plugin = TierSummaryPlugin()
    start_time = time.time()

    # Pass command-line arguments to pytest, default to -v
    pytest_args = sys.argv[1:] if len(sys.argv) > 1 else ["-v", "tests/"]
    exit_code = pytest.main(pytest_args, plugins=[plugin])
    total_elapsed = time.time() - start_time

    # Group results by tier and by module
    tier_counts = {k: {"passed": 0, "failed": 0, "skipped": 0, "total": 0} for k in TIER_NAMES}
    module_counts = {k: {"passed": 0, "failed": 0, "skipped": 0, "total": 0} for k in MODULE_NAMES}

    total_passed = 0
    total_failed = 0
    total_skipped = 0

    for r in plugin.results:
        outcome = r["outcome"]
        t = r["tier"]
        m = r["file"]

        if outcome == "passed":
            total_passed += 1
            if t in tier_counts:
                tier_counts[t]["passed"] += 1
            if m in module_counts:
                module_counts[m]["passed"] += 1
        elif outcome == "failed":
            total_failed += 1
            if t in tier_counts:
                tier_counts[t]["failed"] += 1
            if m in module_counts:
                module_counts[m]["failed"] += 1
        else:
            total_skipped += 1
            if t in tier_counts:
                tier_counts[t]["skipped"] += 1
            if m in module_counts:
                module_counts[m]["skipped"] += 1

        if t in tier_counts:
            tier_counts[t]["total"] += 1
        if m in module_counts:
            module_counts[m]["total"] += 1

    total_tests = total_passed + total_failed + total_skipped

    # Display Breakdown by Feature Class
    print()
    print_banner("Feature Class Test Coverage Breakdown", "-")
    print(f"{'Feature Area':<45} | {'Total':>5} | {'Passed':>6} | {'Failed':>6} | {'Status':>8}")
    print("-" * 80)
    for m_key, m_name in MODULE_NAMES.items():
        c = module_counts[m_key]
        status = "PASS [OK]" if c["failed"] == 0 and c["total"] > 0 else "FAIL"
        print(f"{m_name:<45} | {c['total']:>5} | {c['passed']:>6} | {c['failed']:>6} | {status:>8}")
    print("-" * 80)

    # Display Breakdown by Testing Tier
    print()
    print_banner("Testing Tier Breakdown (Tiers 1 - 4)", "-")
    print(f"{'Tier Equivalence Level':<60} | {'Total':>5} | {'Passed':>6} | {'Status':>8}")
    print("-" * 84)
    for t_key, t_name in TIER_NAMES.items():
        c = tier_counts[t_key]
        status = "PASS [OK]" if c["failed"] == 0 and c["total"] > 0 else "FAIL"
        print(f"{t_name:<60} | {c['total']:>5} | {c['passed']:>6} | {status:>8}")
    print("-" * 84)

    # Overall Summary
    print()
    print_banner("Execution Summary", "=")
    print(f"Total Tests Executed: {total_tests} (Requirement: >= 45 tests)")
    print(f"Passed:               {total_passed}")
    print(f"Failed:               {total_failed}")
    print(f"Skipped:              {total_skipped}")
    print(f"Elapsed Time:         {total_elapsed:.2f} seconds")

    if total_failed == 0 and total_tests >= 45:
        print("\n>>> ALL TESTS PASSED SUCCESSFULLY! Exit Code 0 <<<\n")
        return 0
    else:
        print(f"\n>>> TEST SUITE FAILED (Failed: {total_failed}, Total: {total_tests}) <<<\n")
        return 1 if exit_code == 0 else exit_code


if __name__ == "__main__":
    sys.exit(main())
