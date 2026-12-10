# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = ['pystray._win32', 'idx3', 'idx3net', 'idx3sched', 'idx3lat', 'idx3popup', 'idx3options', 'idx3dash', 'idx3dashwindow', 'idx3startup', 'idx3cat', 'idx3hb', 'idx3own']
hiddenimports += collect_submodules('tkinter')
# optional, imported late by idx3own.pdf_text, so PyInstaller cannot see it
hiddenimports += collect_submodules('pypdf')


a = Analysis(
    ['idx3tray.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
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
    name='IDXAlert3',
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
)
