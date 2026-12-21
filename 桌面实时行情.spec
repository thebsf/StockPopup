# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from runpy import run_path

from PyInstaller.utils.win32 import versioninfo

version = run_path(str(Path(SPECPATH) / "ticker" / "__init__.py"))["__version__"]
parts = tuple(map(int, version.split("."))) + (0,)
resource = versioninfo.VSVersionInfo(
    ffi=versioninfo.FixedFileInfo(filevers=parts, prodvers=parts),
    kids=[
        versioninfo.StringFileInfo([
            versioninfo.StringTable("080404B0", [
                versioninfo.StringStruct("FileDescription", "桌面实时行情"),
                versioninfo.StringStruct("ProductName", "桌面实时行情"),
                versioninfo.StringStruct("FileVersion", version),
                versioninfo.StringStruct("ProductVersion", version),
            ]),
        ]),
        versioninfo.VarFileInfo([versioninfo.VarStruct("Translation", [2052, 1200])]),
    ],
)

a = Analysis(
    ['desktop_ticker.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='桌面实时行情',
    version=resource,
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
)
