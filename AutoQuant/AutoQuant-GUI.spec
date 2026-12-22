# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import collect_submodules

datas = [('data', 'data'), ('..\\app\\src\\main\\assets\\usecases', 'app\\src\\main\\assets\\usecases'), ('..\\app\\src\\main\\assets\\data', 'app\\src\\main\\assets\\data'), ('..\\data\\kline_store.json', 'data'), ('..\\data\\kline_store.json.pklcache', 'data'), ('cloud_config.json', '.'), ('ai_keys.properties', '.')]
binaries = []
hiddenimports = ['backtest_selection', 'charset_normalizer', 'screen_smalltools', 'publish_candidates', 'holding.holdings_daily_mail', 'push.push_bundle', 'util.useful_cols', 'util.account_labels', 't.t_plan_text', 'report.table_csv', 'unwind.unwind', 'screen.hold_age', 'dividend.dividend_watch', 'core.trading.security', 'core.trading.instrument', 'core.algorithms.boll_signal', 'core.broker_api.xtquant_full', 'core.broker_api.qmt', 'core.broker_api.qmt_channels', 'holding.holdings_mgmt', 't.tt_gap', 'news.daily_intel', 'signals.technicals', 'bt.forward.walk_forward', 'tools.recent_regime', 'ingest.update_cache_inc', 'auto_fit_backtest', 'ingest.cybc_pool', 'ingest.cybc_cache', 'usecase_pipeline', 'trade.trade_params', 't.t_range', 'trade.trade_gateway', 'market.rt_quote', 'ingest.data_mode', 't.t_decision', 'screen.ambush_rank', 'ui.gui.ambush_tab', 'util.user_vault', 'resonance.resonance_signals', 'screen.candidate_resonance_filter', 'resonance.resonance_config', 'resonance.resonance_pool', 'resonance.resonance_quality', 'resonance.resonance_order', 'resonance.resonance_range', 'resonance.resonance_executor', 'resonance.resonance_ambush', 'resonance.resonance_order', 'resonance.resonance_range', 'resonance.resonance_executor', 'resonance.resonance_short_bt', 'screen.trend_gate', 'resonance.resonance_short_bt', 'ui.gui.memory_body_dialog', 'ui.memory_body', 'dip.dip_scan', 'dip.dip_confirm', 'tools.ssa', 'tools.data.hot_sector_pool', 'market.market_support', 'kline.kline_store', 'kline.kline_clean', 'smalltools.kline.kline_store', 'smalltools.kline.kline_clean', 'cloud.cloud_download', 'push.push_channel', 'cloud.apk_picks', 'holding.holdings_mirror_apply', 'review.review_tools', 'first_limit.limit_streak_hint', 'first_limit.limit_streak_bt', 'tools.streak_gate', 'first_limit.first_limit_gate', 'resonance.resonance_gate', 'trade.resonance_gate_run', 'pick.pick_history', 'report.table_img', 'signals.chip_dist', 'sector.sector_quote', 'market.board_peg_report', 'ui.gui.qmt_monitor_tab', 'ui.gui.qmt_status_tab', 'ui.gui.paper_monitor_tab', 'ui.gui.auto_trade_tab', 'ui.gui.trade_ops_tab', 'qmt.qmt_status', 'qmt.qmt_signal_eval', 'qmt.qmt_sim_audit', 'qmt.qmt_sim_to_view', 'qmt.qmt_history_sync', 'qmt.qmt_sim_positions', 'qmt.qmt_data_source', 'qmt.qmt_live', 'signals.engulf_bull', 'ai.alpha158', 'bt.factor_ic', 'ai.lgb_rank', 'live.vnpy_broker', 'screen.auction', 'live.stop_order', 'live.auto_orders', 'qmt.qmt_order_keepalive', 'recent_regime', 'ai.postmortem_agents', 'bt.ma_stack_bt', 'bt.exchange', 'bt.pattern.strong_pattern']
datas += collect_data_files('akshare')
datas += collect_data_files('py_mini_racer')
binaries += collect_dynamic_libs('py_mini_racer')
hiddenimports += collect_submodules('ui.gui')
hiddenimports += collect_submodules('smalltools')


a = Analysis(
    ['run_gui.py'],
    pathex=['..\\smalltools', '..\\smalltools\\qmt', '..\\smalltools\\tools', '..\\smalltools\\holding', '..\\smalltools\\cloud', '..'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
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
