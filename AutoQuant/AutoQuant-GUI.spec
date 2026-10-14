# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files

datas = [('E:\\Android\\StockAnalysis\\AutoQuant\\..\\data\\kline_store.json', 'data'), ('E:\\Android\\StockAnalysis\\AutoQuant\\cloud_config.json', '.'), ('data', 'data'), ('E:\\Android\\StockAnalysis\\AutoQuant\\..\\smalltools\\_records', '_records')]
datas += collect_data_files('akshare')


a = Analysis(
    ['run_gui.py'],
    pathex=['E:\\Android\\StockAnalysis\\AutoQuant\\..\\smalltools'],
    binaries=[],
    datas=datas,
    hiddenimports=['backtest_selection', 'charset_normalizer', 'screen_smalltools', 'autoquant.ai_config', 'autoquant.ai_client', 'autoquant.agent_tools', 'autoquant.agent_loop', 'autoquant.gui.agent_tab', 'smalltools.cos_utils', 'smalltools.cloud_download', 'smalltools.cloud_upload_params', 'smalltools.build_app_params', 'smalltools.auto_cloud_pipeline', 'smalltools.secrets_util', 'auto_fit_backtest', '_full_cycle_backtest', '_walk_forward', '_export_params', '_trade_params', '_t_range',
        '_dip_scan', '_dip_confirm', '_ssa', '_hot_sector_pool', '_market_support', '_t_decision', '_gap_t_study', 'backtest_guangmo', '_technicals'],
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
    name='AutoQuant-GUI',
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
