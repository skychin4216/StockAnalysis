# UI 到功能的映射（自动生成，勿手改）

重跑：python smalltools/_arch_map.py

## APK（Kotlin 调用点）

| 文件 | 行 | 调用 |
|---|---|---|
| AppBackgroundRunner.kt | 907 | com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run("holdings_management", today) |
| AppBackgroundRunner.kt | 987 | com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run("tt_gap", today) |
| AutoPickScheduler.kt | 213 | val common = UseCaseLoader.run("common", tradeDate) |
| DagTradeExecutor.kt | 154 | val result = UseCaseLoader.run( |
| DagTradeExecutor.kt | 873 | val result = UseCaseLoader.run( |
| DeepPipelineTail.kt | 102 | val r = UseCaseLoader.run( |
| DeepPipelineTail.kt | 145 | val common = UseCaseLoader.run("common", tradeDate, onNodeProgress = { _, node -> |
| DeepPipelineTail.kt | 161 | val r = UseCaseLoader.run( |
| DipPageFragment.kt | 697 | private suspend fun markSources( |
| HoldingsMergedFragment.kt | 158 | val res = UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString()) |
| QuantFragmentBase.kt | 583 | val r = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run( |
| QuantWorkbenchFragment.kt | 813 | val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString() |
| QuantWorkbenchFragment.kt | 1617 | val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString() |
| QuickBuildExpertRunner.kt | 124 | val common = UseCaseLoader.run("common", tradeDate, onNodeProgress = { _, node -> |
| QuickBuildExpertRunner.kt | 142 | val r = UseCaseLoader.run( |
| SignalWorkbenchFragment.kt | 499 | val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString()) |
| TopologyEditorActivity.kt | 859 | UseCaseLoader.run(useCaseId, tradeDate) |
| UnwindWorkbenchFragment.kt | 1251 | val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString()) |
| UseCaseExecution.kt | 62 | val result = UseCaseLoader.run( |
| UseCaseExecution.kt | 101 | val result = UseCaseLoader.run( |

## exe / AutoQuant（复用的 smalltools 模块）

| 文件 | 引入的 _模块 |
|---|---|
| _ab_validation.py | _full_cycle_backtest |
| _check_cache_day.py | _full_cycle_backtest |
| _check_ret_meaning.py | _full_cycle_backtest |
| _debug_fit.py | _walk_forward |
| _fit_tier_matrix.py | _ab_validation, _fit_tier_proto |
| _fit_tier_proto.py | _ab_validation, _full_cycle_backtest |
| _fix_cache_order.py | _full_cycle_backtest |
| _holdout_analysis.py | _full_cycle_backtest |
| _market_deja_vu.py | _full_cycle_backtest |
| _self_fit_pipeline.py | _full_cycle_backtest, _market_db, _pool_filters, _trend_proto |
| _stop_profiling.py | _full_cycle_backtest |
| _tier_wf_shrink.py | _fit_tier_matrix, _fit_tier_proto |
| _wf_exp_overseas.py | _overseas_factor, _walk_forward |
| _wf_exp_weak.py | _walk_forward |
| _wf_half_year_compare.py | _full_cycle_backtest, _pool_filters |
| _wf_longbacktest.py | _full_cycle_backtest, _pool_filters |
| _wf_pipeline_vs_smalltools.py | _full_cycle_backtest, _kline_store |
| _wf_vp_hist.py | _full_cycle_backtest, _kline_store |
| autoquant\agent_tools.py | _trade_gateway |
| autoquant\ai_config.py | _sources |
| autoquant\auto_jobs.py | _rt_quote, _t_range, _trade_gateway |
| autoquant\data_freshness.py | _update_cache_inc |
| autoquant\data_service.py | _rotation_engine, _trade_guard |
| autoquant\gui\ambush_tab.py | _ambush_rank |
| autoquant\gui\daemon_center_tab.py | _daemon_ctl |
| autoquant\gui\daemon_tab.py | _publish_candidates |
| autoquant\gui\dip_tab.py | _dip_confirm, _dip_scan, _kline_store |
| autoquant\gui\dividend_tab.py | _dividend_hold, _dividend_watch |
| autoquant\gui\factor_tab.py | _factor_ic, _lgb_rank |
| autoquant\gui\holdings_merged_tab.py | _review_tools, _trade_params |
| autoquant\gui\live_tab.py | _vnpy_broker |
| autoquant\gui\review_tab.py | _kline_store, _pick_eval, _review_tools |
| autoquant\gui\stock_tab.py | _sector_heatmap |
| autoquant\gui\trade_tab.py | _market_env, _market_support, _t_position, _trade_params |
| autoquant\gui\workbench_tab.py | _chip_dist |
| autoquant\remote_runner.py | _publish_candidates, _recent_regime, _update_cache_inc, _walk_forward |
| dist\AutoQuant-GUI\_internal\app\src\main\assets\usecases\usecase_pipeline.py | _agent_score_layer, _board_peg_report, _calendar_season, _control_identify, _crash_recovery, _daily_intel, _dead_cat, _dividend_watch, _dynamic_sell, _fund_guard, _hot_sector_pool, _index_market_chart, _industry_map, _kline_store, _main_force, _market_env, _name_filter, _nine_turn, _oversold_relax, _phase_core, _placement_gate, _pre_launch_scanner, _regime_gate, _sector_fundflow, _ssa, _streak_gate, _swing_bottom, _t_trade_usecase, _tech_signal, _vp_pipeline |
| dist\AutoQuant-GUI_old_20261107_022240\_internal\app\src\main\assets\usecases\usecase_pipeline.py | _agent_score_layer, _board_peg_report, _calendar_season, _control_identify, _crash_recovery, _daily_intel, _dead_cat, _dividend_watch, _dynamic_sell, _fund_guard, _hot_sector_pool, _index_market_chart, _industry_map, _kline_store, _main_force, _market_env, _name_filter, _nine_turn, _oversold_relax, _phase_core, _placement_gate, _pre_launch_scanner, _regime_gate, _sector_fundflow, _ssa, _streak_gate, _swing_bottom, _t_trade_usecase, _tech_signal, _vp_pipeline |
| run_gui.py | _kline_store |
| screen_smalltools.py | _event_kb, _full_cycle_backtest, _pool_filters, _profit_backtest, _trend_proto |
| selfcheck.py | _dividend_watch, _dynamic_sell, _t_range, _table_img, _unwind |
| tests\test_kline_cache.py | _kline_store |
| usecase_screen.py | _auction_leader, _full_cycle_backtest, _market_env, _multi_source, _update_cache_inc |
| walk_forward.py | _full_cycle_backtest, _kline_store, _walk_forward |
