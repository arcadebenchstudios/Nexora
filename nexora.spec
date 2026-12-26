# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone Nexora executables (Windows & Linux)."""
import os
from PyInstaller.utils.hooks import collect_submodules

block_cipher = None

datas = [
    ("frontend", "frontend"),
]

hiddenimports = (
    collect_submodules("backend")
    + collect_submodules("uvicorn")
    + collect_submodules("websockets")
    + [
        "multipart",
        "python_multipart",
        "email.mime.multipart",
        "sqlite3",
        "PIL._tkinter_finder",
    ]
)

icon_path = "docs/assets/nexora.ico"
if not os.path.isfile(icon_path):
    icon_path = None

a = Analysis(
    ["nexora_standalone.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "scipy", "numpy", "pandas"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="Nexora",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)
