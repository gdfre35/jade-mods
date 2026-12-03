# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['/home/pc/Downloads/jade-mod-som/jade-bot/bot_app.py'],
    pathex=[],
    binaries=[],
    datas=[('bot-settings.json', '.'), ('jade_bot_probe.so', '.')],
    hiddenimports=['jade_bot', 'injetar_windows', 'injetar_linux'],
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
    name='jade-bot',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
