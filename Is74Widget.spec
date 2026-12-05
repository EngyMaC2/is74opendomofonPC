# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Is74Widget: onefile, windowed, no UPX.

Checked against PyInstaller 6.22.3 on Linux; the format is valid for >= 6.0.
If the frozen app fails at startup with ModuleNotFoundError, append the missing
module to hiddenimports. Typical candidates: PySide6.QtNetwork, PySide6.QtSvg
(tray icons need them on some Qt builds).
"""

datas = []  # future resources, e.g. [("assets", "assets")]
hiddenimports = []  # see docstring above
excludes = [
    "tkinter",
    "unittest",
    "pydoc",
    "http.server",
    "xmlrpc",
    "pdb",
    "doctest",
    # "email" is intentionally NOT excluded: httpx._models imports
    # email.message, so excluding it breaks the frozen app at startup.
]

a = Analysis(
    ["run_widget.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Is74Widget",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,  # put a real assets/is74.ico here instead of None
)
