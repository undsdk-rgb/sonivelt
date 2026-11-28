"""Environment Diagnostics Tool for Sonivelt Windows Audio Receiver.

Inspects the system environment for Bonjour/mDNS, winget, runtimes (.NET, Python,
compilers), and audio output endpoints (WASAPI/DirectSound).
Provides automated provisioning recommendations and fallback status.
"""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import platform
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional

# Optional imports handled gracefully
try:
    import winreg
except ImportError:
    winreg = None  # Non-Windows platform fallback (e.g. unit testing)


def _decode_output(raw: bytes) -> str:
    """Safely decode command output across UTF-8, CP1252, CP850 and system OEM codepages."""
    if not raw:
        return ""
    for enc in ("utf-8", "cp1252", "cp850", "oem"):
        try:
            return raw.decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace").strip()


def _run_command(cmd: List[str], timeout: float = 5.0) -> tuple[int, str, str]:
    """Execute a system command safely and return (returncode, stdout, stderr)."""
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            shell=False,
        )
        stdout_str = _decode_output(proc.stdout)
        stderr_str = _decode_output(proc.stderr)
        return proc.returncode, stdout_str, stderr_str
    except (subprocess.SubprocessError, FileNotFoundError, OSError) as e:
        return -1, "", str(e)


def check_bonjour() -> Dict[str, Any]:
    """Check Bonjour / mDNS service, processes, DLLs, and registry on Windows.

    Checks:
      - 'Bonjour Service' state via sc.exe / PowerShell / winreg
      - Active 'mDNSResponder.exe' process
      - dnssd.dll in System32 / SysWOW64
      - Registry keys (HKLM\\SOFTWARE\\Apple Inc.\\Bonjour)
      - Python 'zeroconf' module presence as an RFC-compliant fallback

    Returns structured dictionary with diagnostic results and recommendations.
    """
    result: Dict[str, Any] = {
        "installed": False,
        "service_name": "Bonjour Service",
        "service_status": "NOT_FOUND",
        "process_running": False,
        "process_pid": None,
        "dnssd_dll_system32": False,
        "dnssd_dll_syswow64": False,
        "dnssd_dll_paths": [],
        "install_dir": None,
        "version": None,
        "zeroconf_fallback_available": False,
        "ready": False,
        "recommendation": None,
    }

    # 1. Check Python zeroconf module fallback
    try:
        import zeroconf  # type: ignore # noqa: F401
        result["zeroconf_fallback_available"] = True
    except ImportError:
        result["zeroconf_fallback_available"] = False

    # 2. Check dnssd.dll in system directories
    sys32_dll = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "dnssd.dll")
    syswow_dll = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "SysWOW64", "dnssd.dll")
    if os.path.exists(sys32_dll):
        result["dnssd_dll_system32"] = True
        result["dnssd_dll_paths"].append(sys32_dll)
    if os.path.exists(syswow_dll):
        result["dnssd_dll_syswow64"] = True
        result["dnssd_dll_paths"].append(syswow_dll)

    # 3. Check Apple Inc. Bonjour registry
    if winreg:
        for subkey in [r"SOFTWARE\Apple Inc.\Bonjour", r"SOFTWARE\WOW6432Node\Apple Inc.\Bonjour"]:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as k:
                    try:
                        val, _ = winreg.QueryValueEx(k, "InstallDir")
                        result["install_dir"] = val
                    except OSError:
                        pass
                    try:
                        ver, _ = winreg.QueryValueEx(k, "Version")
                        result["version"] = ver
                    except OSError:
                        pass
                    result["installed"] = True
                    break
            except OSError:
                pass

    # 4. Check Bonjour Service state via sc.exe
    code, stdout, _ = _run_command(["sc.exe", "query", "Bonjour Service"])
    if code == 0:
        result["installed"] = True
        upper_out = stdout.upper()
        if "RUNNING" in upper_out:
            result["service_status"] = "RUNNING"
        elif "STOPPED" in upper_out:
            result["service_status"] = "STOPPED"
        elif "PAUSED" in upper_out:
            result["service_status"] = "PAUSED"
        elif "START_PENDING" in upper_out:
            result["service_status"] = "STARTING"
        else:
            result["service_status"] = "UNKNOWN"
    else:
        # Check via registry if sc.exe failed
        if winreg:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\Bonjour Service") as k:
                    result["installed"] = True
                    try:
                        start_type, _ = winreg.QueryValueEx(k, "Start")
                        # 2=Auto, 3=Manual, 4=Disabled
                        result["service_status"] = "INSTALLED_AUTO" if start_type == 2 else "INSTALLED"
                    except OSError:
                        result["service_status"] = "INSTALLED"
            except OSError:
                pass

    # 5. Check if mDNSResponder.exe is actively running
    code, stdout, _ = _run_command(["tasklist.exe", "/fi", "imagename eq mDNSResponder.exe", "/fo", "csv", "/nh"])
    if code == 0 and "mDNSResponder.exe" in stdout:
        result["process_running"] = True
        parts = stdout.split(",")
        if len(parts) >= 2:
            try:
                result["process_pid"] = int(parts[1].strip('"'))
            except (ValueError, IndexError):
                pass

    # 6. Evaluate readiness and generate recommendations
    is_bonjour_running = (result["service_status"] == "RUNNING") or result["process_running"]
    if is_bonjour_running:
        result["ready"] = True
        result["recommendation"] = "Apple Bonjour Service is running and ready for mDNS discovery."
    elif result["zeroconf_fallback_available"]:
        result["ready"] = True
        if result["installed"]:
            result["recommendation"] = (
                "Bonjour is installed but stopped. Sonivelt can use the Python zeroconf fallback, "
                "or you can start the service with: 'net start \"Bonjour Service\"'."
            )
        else:
            result["recommendation"] = (
                "Apple Bonjour Service not found. Sonivelt will use the built-in Python zeroconf fallback. "
                "For native Apple Bonjour support, install via winget: 'winget install Apple.Bonjour'."
            )
    else:
        result["ready"] = False
        result["recommendation"] = (
            "Neither Apple Bonjour nor Python zeroconf is available. "
            "Install Apple Bonjour using: 'winget install Apple.Bonjour' or install zeroconf: 'pip install zeroconf'."
        )

    return result


def check_winget() -> Dict[str, Any]:
    """Check Windows Package Manager (winget) availability and Apple.Bonjour package availability."""
    result: Dict[str, Any] = {
        "available": False,
        "version": None,
        "path": None,
        "apple_bonjour_available": False,
        "install_command": "winget install Apple.Bonjour",
    }

    winget_path = shutil.which("winget")
    if not winget_path:
        # Check standard WindowsApp directory
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        candidate = os.path.join(local_app_data, r"Microsoft\WindowsApps\winget.exe")
        if os.path.exists(candidate):
            winget_path = candidate

    if winget_path:
        result["available"] = True
        result["path"] = winget_path
        code, stdout, _ = _run_command([winget_path, "--version"])
        if code == 0 and stdout:
            result["version"] = stdout.splitlines()[0].strip()

        # Check if Apple.Bonjour package is available in winget repo
        code, stdout, _ = _run_command([winget_path, "search", "Apple.Bonjour", "--exact", "--source", "winget"], timeout=8.0)
        if code == 0 and "Apple.Bonjour" in stdout:
            result["apple_bonjour_available"] = True

    return result


def _find_msvc_compiler() -> Optional[Dict[str, str]]:
    """Locate Microsoft Visual C++ compiler (cl.exe)."""
    cl_path = shutil.which("cl")
    if cl_path:
        code, _, stderr = _run_command([cl_path], timeout=3.0)
        ver = stderr.splitlines()[0] if stderr else "detected"
        return {"path": cl_path, "version": ver}

    # Search via vswhere.exe if installed
    prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    vswhere = os.path.join(prog_files_x86, r"Microsoft Visual Studio\Installer\vswhere.exe")
    if os.path.exists(vswhere):
        code, stdout, _ = _run_command(
            [vswhere, "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
            timeout=5.0
        )
        if code == 0 and stdout:
            vs_root = stdout.splitlines()[0].strip()
            msvc_glob = os.path.join(vs_root, r"VC\Tools\MSVC\*\bin\Hostx64\x64\cl.exe")
            matches = glob.glob(msvc_glob)
            if matches:
                return {"path": matches[-1], "version": "MSVC (Visual Studio)"}

    return None


def _find_cmake() -> Optional[Dict[str, str]]:
    """Locate CMake executable."""
    cmake_path = shutil.which("cmake")
    if cmake_path:
        code, stdout, _ = _run_command([cmake_path, "--version"], timeout=3.0)
        ver = stdout.splitlines()[0] if stdout else "detected"
        return {"path": cmake_path, "version": ver}

    # Search in Visual Studio CommonExtensions
    prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    cmake_vs_glob = os.path.join(prog_files_x86, r"Microsoft Visual Studio\*\*\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe")
    matches = glob.glob(cmake_vs_glob)
    if matches:
        return {"path": matches[-1], "version": "CMake (Visual Studio)"}

    return None


def _find_ninja() -> Optional[Dict[str, str]]:
    """Locate Ninja executable."""
    ninja_path = shutil.which("ninja")
    if ninja_path:
        code, stdout, _ = _run_command([ninja_path, "--version"], timeout=3.0)
        ver = stdout.splitlines()[0] if stdout else "detected"
        return {"path": ninja_path, "version": ver}

    prog_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    ninja_vs_glob = os.path.join(prog_files_x86, r"Microsoft Visual Studio\*\*\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja\ninja.exe")
    matches = glob.glob(ninja_vs_glob)
    if matches:
        return {"path": matches[-1], "version": "Ninja (Visual Studio)"}

    return None


def check_runtimes() -> Dict[str, Any]:
    """Check installed runtimes, SDKs, compilers, and development tools."""
    result: Dict[str, Any] = {
        "python": {
            "version": platform.python_version(),
            "executable": sys.executable,
            "architecture": platform.architecture()[0],
            "is_64bit": sys.maxsize > 2**32,
        },
        "pip": {
            "available": False,
            "version": None,
        },
        "uv": {
            "available": False,
            "version": None,
            "path": None,
        },
        "dotnet": {
            "available": False,
            "version": None,
            "path": None,
            "runtimes": [],
            "sdks": [],
            "has_desktop_runtime": False,
            "has_sdk": False,
        },
        "git": {
            "available": False,
            "version": None,
            "path": None,
        },
        "compilers": {
            "msvc": None,
            "cmake": None,
            "ninja": None,
            "gcc": None,
            "clang": None,
            "msys2": False,
        },
        "powershell": {
            "pwsh": None,
            "powershell_exe": None,
        },
    }

    # 1. Pip check
    pip_path = shutil.which("pip")
    if pip_path:
        code, stdout, _ = _run_command([pip_path, "--version"])
        if code == 0:
            result["pip"]["available"] = True
            result["pip"]["version"] = stdout.splitlines()[0]
    else:
        try:
            import pip  # type: ignore # noqa: F401
            result["pip"]["available"] = True
            result["pip"]["version"] = getattr(pip, "__version__", "installed")
        except ImportError:
            pass

    # 2. uv check
    uv_path = shutil.which("uv")
    if uv_path:
        result["uv"]["available"] = True
        result["uv"]["path"] = uv_path
        code, stdout, _ = _run_command([uv_path, "--version"])
        if code == 0:
            result["uv"]["version"] = stdout.splitlines()[0]

    # 3. .NET check
    dotnet_path = shutil.which("dotnet")
    if dotnet_path:
        result["dotnet"]["available"] = True
        result["dotnet"]["path"] = dotnet_path
        # List runtimes
        code, stdout, _ = _run_command([dotnet_path, "--list-runtimes"])
        if code == 0:
            lines = [line.strip() for line in stdout.splitlines() if line.strip()]
            result["dotnet"]["runtimes"] = lines
            if any("Microsoft.WindowsDesktop.App" in r for r in lines):
                result["dotnet"]["has_desktop_runtime"] = True
        # List SDKs
        code, stdout, _ = _run_command([dotnet_path, "--list-sdks"])
        if code == 0:
            lines = [line.strip() for line in stdout.splitlines() if line.strip()]
            result["dotnet"]["sdks"] = lines
            if lines:
                result["dotnet"]["has_sdk"] = True
                result["dotnet"]["version"] = lines[-1].split()[0]

    # 4. Git check
    git_path = shutil.which("git")
    if git_path:
        result["git"]["available"] = True
        result["git"]["path"] = git_path
        code, stdout, _ = _run_command([git_path, "--version"])
        if code == 0:
            result["git"]["version"] = stdout.strip()

    # 5. Compilers & Build tools
    msvc_info = _find_msvc_compiler()
    if msvc_info:
        result["compilers"]["msvc"] = msvc_info

    cmake_info = _find_cmake()
    if cmake_info:
        result["compilers"]["cmake"] = cmake_info

    ninja_info = _find_ninja()
    if ninja_info:
        result["compilers"]["ninja"] = ninja_info

    gcc_path = shutil.which("gcc")
    if gcc_path:
        code, stdout, _ = _run_command([gcc_path, "--version"])
        result["compilers"]["gcc"] = {"path": gcc_path, "version": stdout.splitlines()[0] if stdout else "detected"}

    clang_path = shutil.which("clang")
    if clang_path:
        code, stdout, _ = _run_command([clang_path, "--version"])
        result["compilers"]["clang"] = {"path": clang_path, "version": stdout.splitlines()[0] if stdout else "detected"}

    if os.path.exists(r"C:\msys64"):
        result["compilers"]["msys2"] = True

    # 6. PowerShell checks
    pwsh_path = shutil.which("pwsh")
    if pwsh_path:
        code, stdout, _ = _run_command([pwsh_path, "-v"])
        result["powershell"]["pwsh"] = {"path": pwsh_path, "version": stdout.strip()}

    ps_path = shutil.which("powershell")
    if ps_path:
        result["powershell"]["powershell_exe"] = {"path": ps_path}

    return result


def check_audio_devices() -> Dict[str, Any]:
    """Check audio output endpoints, default device, and WASAPI/DirectSound host APIs."""
    result: Dict[str, Any] = {
        "sounddevice_available": False,
        "default_output_device": None,
        "default_output_index": None,
        "host_apis": [],
        "wasapi_available": False,
        "directsound_available": False,
        "output_devices": [],
        "ready": False,
    }

    try:
        import sounddevice as sd  # type: ignore
        result["sounddevice_available"] = True

        apis = sd.query_hostapis()
        api_names = [api["name"] for api in apis]
        result["host_apis"] = api_names
        result["wasapi_available"] = any("WASAPI" in name for name in api_names)
        result["directsound_available"] = any("DirectSound" in name for name in api_names)

        devices = sd.query_devices()
        out_devs = []
        for idx, dev in enumerate(devices):
            if dev["max_output_channels"] > 0:
                hostapi_name = apis[dev["hostapi"]]["name"] if dev["hostapi"] < len(apis) else "Unknown"
                out_devs.append({
                    "index": idx,
                    "name": dev["name"],
                    "hostapi": hostapi_name,
                    "max_output_channels": dev["max_output_channels"],
                    "default_samplerate": dev["default_samplerate"],
                })
        result["output_devices"] = out_devs

        # Determine default output device
        try:
            default_out_idx = sd.default.device[1]
            if default_out_idx is not None and default_out_idx >= 0 and default_out_idx < len(devices):
                result["default_output_index"] = default_out_idx
                result["default_output_device"] = devices[default_out_idx]["name"]
        except Exception:
            pass

        if out_devs:
            result["ready"] = True
    except Exception as e:
        # Fallback query via Windows WMIC / PowerShell if sounddevice is not loaded
        code, stdout, _ = _run_command(
            ["powershell.exe", "-NoProfile", "-Command", "Get-CimInstance Win32_SoundDevice | Select-Object -ExpandProperty Name"],
            timeout=5.0
        )
        if code == 0 and stdout:
            names = [line.strip() for line in stdout.splitlines() if line.strip()]
            for idx, name in enumerate(names):
                result["output_devices"].append({"index": idx, "name": name, "hostapi": "Windows SoundDevice"})
            if names:
                result["default_output_device"] = names[0]
                result["ready"] = True
        result["error"] = str(e)

    return result


def run_full_diagnostics() -> Dict[str, Any]:
    """Aggregate all diagnostic checks into a comprehensive system report."""
    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    bonjour = check_bonjour()
    winget = check_winget()
    runtimes = check_runtimes()
    audio = check_audio_devices()

    warnings: List[str] = []
    errors: List[str] = []
    recommendations: List[str] = []

    # Evaluate Bonjour
    if not bonjour["ready"]:
        errors.append("mDNS discovery unavailable (neither Bonjour Service nor zeroconf installed).")
        recommendations.append("Install Apple Bonjour using: winget install Apple.Bonjour")
        recommendations.append("Or install Python zeroconf using: pip install zeroconf")
    elif bonjour["service_status"] != "RUNNING":
        warnings.append("Bonjour Service is not running; operating via Python zeroconf fallback.")
        if winget["available"] and not bonjour["installed"]:
            recommendations.append("For native Apple Bonjour support, run: winget install Apple.Bonjour")

    # Evaluate Audio
    if not audio["ready"] or not audio["output_devices"]:
        errors.append("No audio output devices detected.")
        recommendations.append("Ensure speakers or headphones are connected and audio drivers installed.")
    elif not audio["wasapi_available"]:
        warnings.append("WASAPI host API not detected; falling back to DirectSound/MME.")

    # Evaluate Python
    py_ver = runtimes["python"]["version"]
    if not runtimes["python"]["is_64bit"]:
        warnings.append(f"Python is 32-bit ({py_ver}). A 64-bit Python installation is recommended.")

    is_overall_ready = (len(errors) == 0) and bonjour["ready"] and audio["ready"]

    return {
        "timestamp": now_utc,
        "os_info": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
        },
        "bonjour": bonjour,
        "winget": winget,
        "runtimes": runtimes,
        "audio": audio,
        "summary": {
            "ready": is_overall_ready,
            "bonjour_ready": bonjour["ready"],
            "audio_ready": audio["ready"],
            "python_ready": True,
            "warnings": warnings,
            "errors": errors,
            "recommendations": recommendations,
        },
    }


def format_human_readable(data: Dict[str, Any]) -> str:
    """Format full diagnostics report for human-friendly terminal display."""
    lines: List[str] = []
    bar = "=" * 76
    lines.append(bar)
    lines.append("  Sonivelt Windows Audio Receiver - Environment Diagnostics")
    lines.append(bar)

    os_info = data.get("os_info", {})
    py_info = data.get("runtimes", {}).get("python", {})
    lines.append(f"OS: {os_info.get('system')} {os_info.get('release')} (Build {os_info.get('version')}, {os_info.get('machine')})")
    lines.append(f"Python: v{py_info.get('version')} ({py_info.get('architecture')}) at {py_info.get('executable')}")
    lines.append("")

    # --- 1. Bonjour / mDNS ---
    lines.append("--- [1] Bonjour / mDNS Service (Requirement R1) ---")
    b = data.get("bonjour", {})
    if b.get("service_status") == "RUNNING":
        lines.append(f"  [OK] Bonjour Service status: RUNNING (DisplayName: {b.get('service_name')})")
    elif b.get("service_status") == "STOPPED":
        lines.append("  [WARN] Bonjour Service status: STOPPED")
    else:
        lines.append(f"  [WARN] Bonjour Service: NOT DETECTED (Status: {b.get('service_status')})")

    if b.get("process_running"):
        lines.append(f"  [OK] Active Process: mDNSResponder.exe (PID {b.get('process_pid') or 'active'})")
    else:
        lines.append("  [INFO] Active Process: mDNSResponder.exe not currently running")

    dlls = b.get("dnssd_dll_paths", [])
    if dlls:
        lines.append("  [OK] dnssd.dll detected in system:")
        for dll in dlls:
            lines.append(f"       - {dll}")
    else:
        lines.append("  [WARN] dnssd.dll not found in standard system directories")

    if b.get("version"):
        lines.append(f"  [OK] Bonjour Version in Registry: {b.get('version')}")

    if b.get("zeroconf_fallback_available"):
        lines.append("  [OK] Python Zeroconf module: INSTALLED & READY (RFC 6762/6763 fallback)")
    else:
        lines.append("  [WARN] Python Zeroconf module: NOT INSTALLED")

    if b.get("recommendation"):
        lines.append(f"  --> Note: {b.get('recommendation')}")
    lines.append("")

    # --- 2. Winget Package Manager ---
    lines.append("--- [2] Windows Package Manager (winget) ---")
    w = data.get("winget", {})
    if w.get("available"):
        lines.append(f"  [OK] winget detected: version {w.get('version')} ({w.get('path')})")
        if w.get("apple_bonjour_available"):
            lines.append(f"  [OK] Package 'Apple.Bonjour' available via winget repository")
            lines.append(f"       Provision command: {w.get('install_command')}")
        else:
            lines.append("  [INFO] Package 'Apple.Bonjour' query completed")
    else:
        lines.append("  [WARN] winget is not available on PATH")
    lines.append("")

    # --- 3. Runtimes & Development Tools ---
    lines.append("--- [3] Runtimes & Development Tools ---")
    r = data.get("runtimes", {})
    pip_info = r.get("pip", {})
    if pip_info.get("available"):
        lines.append(f"  [OK] pip: {pip_info.get('version')}")
    else:
        lines.append("  [WARN] pip: not available")

    uv_info = r.get("uv", {})
    if uv_info.get("available"):
        lines.append(f"  [OK] uv: {uv_info.get('version')}")
    else:
        lines.append("  [INFO] uv: not installed (pip available as package manager)")

    dotnet_info = r.get("dotnet", {})
    if dotnet_info.get("available"):
        desktop_mark = "[OK]" if dotnet_info.get("has_desktop_runtime") else "[INFO]"
        lines.append(f"  {desktop_mark} .NET Runtime: {len(dotnet_info.get('runtimes', []))} runtime(s) installed")
        if dotnet_info.get("has_desktop_runtime"):
            lines.append("       - Microsoft.WindowsDesktop.App present")
        sdk_mark = "[OK]" if dotnet_info.get("has_sdk") else "[INFO]"
        lines.append(f"  {sdk_mark} .NET SDKs: {len(dotnet_info.get('sdks', []))} SDK(s) found")
    else:
        lines.append("  [INFO] .NET: dotnet.exe not on PATH")

    git_info = r.get("git", {})
    if git_info.get("available"):
        lines.append(f"  [OK] Git: {git_info.get('version')}")
    else:
        lines.append("  [INFO] Git: not found on PATH")

    compilers = r.get("compilers", {})
    if compilers.get("msvc"):
        lines.append(f"  [OK] MSVC (cl.exe): {compilers['msvc'].get('path')}")
    if compilers.get("cmake"):
        lines.append(f"  [OK] CMake: {compilers['cmake'].get('path')}")
    if compilers.get("ninja"):
        lines.append(f"  [OK] Ninja: {compilers['ninja'].get('path')}")
    if compilers.get("gcc"):
        lines.append(f"  [OK] GCC: {compilers['gcc'].get('path')}")
    if compilers.get("clang"):
        lines.append(f"  [OK] Clang: {compilers['clang'].get('path')}")
    if not any(compilers.values()):
        lines.append("  [INFO] Native C/C++ compilers: Pure Python stack selected (no compiler required)")
    lines.append("")

    # --- 4. Audio Subsystem ---
    lines.append("--- [4] Audio Output Subsystem (WASAPI / DirectSound) ---")
    a = data.get("audio", {})
    if a.get("sounddevice_available"):
        lines.append(f"  [OK] SoundDevice: Host APIs detected: {', '.join(a.get('host_apis', []))}")
        wasapi_mark = "[OK]" if a.get("wasapi_available") else "[WARN]"
        lines.append(f"  {wasapi_mark} Windows WASAPI: {'AVAILABLE' if a.get('wasapi_available') else 'UNAVAILABLE'}")
        ds_mark = "[OK]" if a.get("directsound_available") else "[WARN]"
        lines.append(f"  {ds_mark} Windows DirectSound: {'AVAILABLE' if a.get('directsound_available') else 'UNAVAILABLE'}")
        lines.append(f"  [OK] Default Output Device: {a.get('default_output_device') or 'Default'}")
        lines.append(f"  [OK] Total Output Endpoints: {len(a.get('output_devices', []))}")
    else:
        lines.append("  [WARN] SoundDevice module not loaded; fell back to Windows SoundDevice query")
        lines.append(f"  [OK] Output devices found: {len(a.get('output_devices', []))}")
    lines.append("")

    # --- Summary ---
    lines.append(bar)
    s = data.get("summary", {})
    if s.get("ready"):
        lines.append("  DIAGNOSTICS RESULT: [ READY ] - System meets all requirements for AirPlay Receiver")
    else:
        lines.append("  DIAGNOSTICS RESULT: [ ATTENTION REQUIRED ] - Missing components detected")

    if s.get("warnings"):
        lines.append("  Warnings:")
        for w_item in s.get("warnings", []):
            lines.append(f"    - {w_item}")

    if s.get("errors"):
        lines.append("  Errors:")
        for e_item in s.get("errors", []):
            lines.append(f"    - {e_item}")

    if s.get("recommendations"):
        lines.append("  Recommendations:")
        for rec in s.get("recommendations", []):
            lines.append(f"    - {rec}")

    lines.append(bar)
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entry point for environment diagnostics."""
    parser = argparse.ArgumentParser(
        prog="sonivelt-diagnostics",
        description="Sonivelt Windows Audio Receiver Environment Diagnostics Tool (R1)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output diagnostics in JSON format for automated tooling and CI",
    )
    args = parser.parse_args(argv)

    diag_data = run_full_diagnostics()

    if args.json:
        print(json.dumps(diag_data, indent=2, ensure_ascii=False))
    else:
        print(format_human_readable(diag_data))

    # Exit code: 0 if ready, 1 if critical error
    return 0 if diag_data["summary"]["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
