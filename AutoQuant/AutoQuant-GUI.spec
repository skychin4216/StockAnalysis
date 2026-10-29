# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files

datas = [('data', 'data'), ('..\\app\\src\\main\\assets\\usecases', 'app\\src\\main\\assets\\usecases'), ('..\\app\\src\\main\\assets\\data', 'app\\src\\main\\assets\\data'), ('..\\data\\kline_store.json', 'data'), ('..\\smalltools\\_records', '_records'), ('cloud_config.json', '.'), ('ai_keys.properties', '.')]
datas += collect_data_files('akshare')


a = Analysis(
    ['run_gui.py'],
    pathex=['..\\smalltools'],
    binaries=[],
    datas=datas,
    hiddenimports=['backtest_selection', 'charset_normalizer', 'screen_smalltools', '_publish_candidates', '_technicals', '_walk_forward', '_recent_regime', '_update_cache_inc', 'auto_fit_backtest', 'usecase_pipeline', '_trade_params', '_t_range', '_trade_gateway', '_rt_quote', '_data_mode', '_t_decision', '_dip_scan', '_dip_confirm', '_ssa', '_hot_sector_pool', '_market_support', '_kline_store', '_alpha158', '_factor_ic', '_lgb_rank', '_vnpy_broker', '_auction', '_stop_order', '_exchange', 'cloud_download', '_review_tools', '_table_img', '_chip_dist', '_sector_quote', '_board_peg_report'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PySide6', 'fitz', 'pymupdf', 'pymupdf_layout', 'pymupdf4llm', 'onnxruntime'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='AutoQuant-GUI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='AutoQuant-GUI',
)
