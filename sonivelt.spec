# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec file for Sonivelt Windows Audio Receiver."""

from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = []
binaries = []
hiddenimports = [
    "scripts.media_controller",
    "sonivelt.tray",
    "sonivelt.tray.app",
    "sonivelt.tray.dialogs",
    "sonivelt.tray.icons",
    "sonivelt.engine.python_engine",
    "sonivelt.engine.uxplay_engine",
    "sonivelt.mediaremote",
    "sonivelt.media_keys",
    "sonivelt.single_instance",
    "sonivelt.wasapi_volume",
    "pystray._win32",
    "zeroconf._utils.ipaddress",
    "zeroconf._handlers.answers",
]

for pkg in ("customtkinter", "darkdetect", "sounddevice", "cryptography"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

hiddenimports += collect_submodules("zeroconf")

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "numpy.testing"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Sonivelt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/sonivelt.ico",
)
