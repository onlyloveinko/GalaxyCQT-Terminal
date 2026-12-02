# -*- mode: python ; coding: utf-8 -*-
# Windows 上在仓库根目录执行：
#   pyinstaller packaging/wuyin-desk.spec
# 产物在 dist/无垠Desk/无垠Desk.exe

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = collect_data_files("wuyin_desk")
hidden = collect_submodules("ccxt") + [
    "ccxt.pro",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
]

a = Analysis(
    ["src/wuyin_desk/__main__.py"],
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
    name="无垠Desk",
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
    name="无垠Desk",
)
