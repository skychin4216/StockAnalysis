# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files

datas = [('data', 'data'), ('..\\app\\src\\main\\assets\\usecases', 'app\\src\\main\\assets\\usecases'), ('..\\app\\src\\main\\assets\\data', 'app\\src\\main\\assets\\data'), ('..\\data\\kline_store.json', 'data'), ('..\\data\\kline_store.json.pklcache', 'data'), ('cloud_config.json', '.'), ('ai_keys.properties', '.')]
datas += collect_data_files('akshare')


a = Analysis(
    ['run_gui.py'],
    pathex=['..\\smalltools', '..'],
    binaries=[],
    datas=datas,
    hiddenimports=['backtest_selection', 'charset_normalizer', 'screen_smalltools', '_publish_candidates', '_holdings_daily_mail', '_push_bundle', '_useful_cols', '_account_labels', '_t_plan_text', '_table_csv', '_unwind', '_hold_age', '_dividend_watch', 'core.trading.security', 'core.trading.instrument', 'core.algorithms.boll_signal', 'core.broker_api.xtquant_full', 'core.broker_api.qmt', '_holdings_mgmt', '_tt_gap', '_daily_intel', '_technicals', '_walk_forward', '_recent_regime', '_update_cache_inc', 'auto_fit_backtest', '_cybc_pool', '_cybc_cache', 'usecase_pipeline', '_trade_params', '_t_range', '_trade_gateway', '_rt_quote', '_data_mode', '_t_decision', '_ambush_rank', 'autoquant.gui.ambush_tab', 'autoquant.gui.resonance_ambush_tab', 'autoquant.gui.resonance_trade_tab', '_user_vault', '_resonance_signals', '_candidate_resonance_filter', '_resonance_config', '_resonance_pool', '_resonance_quality', '_resonance_order', '_resonance_range', '_resonance_executor', '_resonance_ambush', '_resonance_order', '_resonance_range', '_resonance_executor', '_resonance_short_bt', '_trend_gate', '_resonance_short_bt', 'autoquant.gui.memory_body_dialog', 'autoquant.memory_body', '_dip_scan', '_dip_confirm', '_ssa', '_hot_sector_pool', '_market_support', '_kline_store', 'cloud_download', 'push_channel', '_apk_picks', '_holdings_mirror_apply', '_review_tools', '_limit_streak_hint', '_limit_streak_bt', '_streak_gate', '_first_limit_gate', '_resonance_gate', '_resonance_gate_run', '_pick_history', '_table_img', '_chip_dist', '_sector_quote', '_board_peg_report', 'autoquant.gui.qmt_monitor_tab', '_qmt_status', '_qmt_sim_audit', '_qmt_sim_to_view', '_qmt_history_sync', '_qmt_sim_positions', '_qmt_data_source', '_qmt_live', '_engulf_bull', '_alpha158', '_factor_ic', '_lgb_rank', '_vnpy_broker', '_auction', '_stop_order', '_postmortem_agents', '_ma_stack_bt', '_exchange'],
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
