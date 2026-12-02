# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files

datas = [('data', 'data'), ('..\\app\\src\\main\\assets\\usecases', 'app\\src\\main\\assets\\usecases'), ('..\\app\\src\\main\\assets\\data', 'app\\src\\main\\assets\\data'), ('..\\data\\kline_store.json', 'data'), ('..\\data\\kline_store.json.pklcache', 'data'), ('cloud_config.json', '.'), ('ai_keys.properties', '.')]
datas += collect_data_files('akshare')


a = Analysis(
    ['run_gui.py'],
    pathex=['..\\smalltools', '..\\smalltools\\qmt', '..\\smalltools\\holding', '..\\smalltools\\cloud', '..'],
    binaries=[],
    datas=datas,
    hiddenimports=['backtest_selection', 'charset_normalizer', 'screen_smalltools', 'publish_candidates', 'holding.holdings_daily_mail', 'push_bundle', 'useful_cols', 'account_labels', 't_plan_text', 'table_csv', 'unwind', 'hold_age', 'dividend_watch', 'core.trading.security', 'core.trading.instrument', 'core.algorithms.boll_signal', 'core.broker_api.xtquant_full', 'core.broker_api.qmt', 'holding.holdings_mgmt', 'tt_gap', 'daily_intel', 'technicals', 'walk_forward', 'recent_regime', 'update_cache_inc', 'auto_fit_backtest', 'cybc_pool', 'cybc_cache', 'usecase_pipeline', 'trade_params', 't_range', 'trade_gateway', 'rt_quote', 'data_mode', 't_decision', 'ambush_rank', 'ui.gui.ambush_tab', 'ui.gui.resonance_ambush_tab', 'ui.gui.resonance_trade_tab', 'user_vault', 'resonance_signals', 'candidate_resonance_filter', 'resonance_config', 'resonance_pool', 'resonance_quality', 'resonance_order', 'resonance_range', 'resonance_executor', 'resonance_ambush', 'resonance_order', 'resonance_range', 'resonance_executor', 'resonance_short_bt', 'trend_gate', 'resonance_short_bt', 'ui.gui.memory_body_dialog', 'ui.memory_body', 'dip_scan', 'dip_confirm', 'ssa', 'hot_sector_pool', 'market_support', 'kline_store', 'cloud.cloud_download', 'push_channel', 'apk_picks', 'holdings_mirror_apply', 'review_tools', 'limit_streak_hint', 'limit_streak_bt', 'streak_gate', 'first_limit_gate', 'resonance_gate', 'resonance_gate_run', 'pick_history', 'table_img', 'chip_dist', 'sector_quote', 'board_peg_report', 'ui.gui.qmt_monitor_tab', 'qmt_status', 'qmt_sim_audit', 'qmt_sim_to_view', 'qmt_history_sync', 'qmt_sim_positions', 'qmt_data_source', 'qmt_live', 'engulf_bull', 'alpha158', 'factor_ic', 'lgb_rank', 'vnpy_broker', 'auction', 'stop_order', 'postmortem_agents', 'ma_stack_bt', 'exchange'],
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
