# -*- mode: python ; coding: utf-8 -*-
# Windows 上在仓库根目录执行：
#   pyinstaller packaging/galaxy-cqt.spec
# 产物在 dist/GalaxyCQT/GalaxyCQT.exe

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = collect_data_files("galaxy_cqt")
hidden = collect_submodules("ccxt") + [
    "ccxt.pro",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
]

a = Analysis(
    ["src/galaxy_cqt/__main__.py"],
    pathex=["src"],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GalaxyCQT",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="GalaxyCQT",
)
