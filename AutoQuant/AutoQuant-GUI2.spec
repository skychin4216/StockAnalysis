# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files

datas = [('data', 'data'), ('..\\smalltools\\_kline_cache.json', '.'), ('..\\smalltools\\_records', '_records'), ('cloud_config.json', '.'), ('ai_keys.properties', '.')]
datas += collect_data_files('akshare')


a = Analysis(
    ['run_gui.py'],
    pathex=['..\\smalltools'],
    binaries=[],
    datas=datas,
    hiddenimports=['backtest_selection', 'charset_normalizer', 'screen_smalltools', '_publish_candidates', '_walk_forward', '_recent_regime', '_update_cache_inc', 'auto_fit_backtest'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PySide6'],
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
    name='AutoQuant-GUI2',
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
