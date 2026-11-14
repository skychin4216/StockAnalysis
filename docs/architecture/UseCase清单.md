# Usecase / Pipeline 架构清单（单一事实源 = usecases/*.xml）

> 生成 2026-10-11，由 usecases/ 下 XML 自动解析。DAG 是选股主线，APK UseCaseLoader 与 PC usecase_pipeline.UseCaseRunner 共用同一份 XML；改 XML 三端都生效（须各自实现 module）。

## 一、Usecase 清单

| usecase | 名称 | 分类 | pipeline |
|---|---|---|---|
| common | 一键建仓公共研判 | 分析类 | usecases/market_rotation_pipeline.xml, usecases/stock_picking_common_pipeline.xml |
| complete_closed_loop | 完整闭环交易系统（豆包体系） | 选股类 | usecases/market_rotation_pipeline.xml, usecases/stock_picking_common_pipeline.xml, usecases/screening_pipeline.xml, usecases/ai_filter_pipeline.xml, usecases/short_term_bullish_pipeline.xml, usecases/short_term_oscillation_pipeline.xml, usecases/short_term_bearish_pipeline.xml, usecases/mid_term_bullish_pipeline.xml, usecases/mid_term_oscillation_pipeline.xml, usecases/mid_term_bearish_pipeline.xml, usecases/long_term_bullish_pipeline.xml, usecases/long_term_oscillation_pipeline.xml, usecases/long_term_bearish_pipeline.xml |
| control_identify | 控盘识别(四周期+ETF全行业+ETFtop5并集) | 分析类 | usecases/control_identify_pipeline.xml |
| dip_buy | 恐慌日抄底(热门跌透龙头) | 埋伏类 | usecases/dip_buy_pipeline.xml |
| direction | 先判方向再定周期 | 分析类 | usecases/mid_term_pipeline.xml, usecases/long_term_pipeline.xml |
| etf_dip | ETF低位低吸 | 选股类 | usecases/etf_dip_pipeline.xml |
| etf_holdings_top5 | ETF持股Top5 | 选股类 | usecases/etf_holdings_top5_pipeline.xml |
| etf_industry_scan | ETF全行业扫描 | 选股类 | usecases/etf_industry_scan_pipeline.xml |
| etf_pure_screen | 纯ETF筛选 | 选股类 | usecases/etf_pure_screen_pipeline.xml |
| fund_flow | 资金流选股 | 选股类 | usecases/fund_flow_pipeline.xml |
| holdings_management | 持仓管理 | 风控类 | usecases/t_trade_pipeline.xml, usecases/holdings_mgmt_pipeline.xml |
| inst_holding | 机构持仓判定 | 分析类 | usecases/inst_holding_pipeline.xml |
| long_term_period | 长线周期专属（并行） | 周期类 | usecases/long_term_bullish_pipeline.xml, usecases/long_term_oscillation_pipeline.xml, usecases/long_term_bearish_pipeline.xml |
| long_term | 长线量化 | 周期类 | usecases/market_rotation_pipeline.xml, usecases/stock_picking_common_pipeline.xml, usecases/long_term_bullish_pipeline.xml, usecases/long_term_oscillation_pipeline.xml, usecases/long_term_bearish_pipeline.xml |
| main_force_focus | 主力建仓+机构资金精选 | 选股类 | usecases/main_force_focus_pipeline.xml |
| mid_term_period | 中线周期专属（并行） | 周期类 | usecases/mid_term_bullish_pipeline.xml, usecases/mid_term_oscillation_pipeline.xml, usecases/mid_term_bearish_pipeline.xml |
| mid_term | 中线量化 | 周期类 | usecases/market_rotation_pipeline.xml, usecases/stock_picking_common_pipeline.xml, usecases/mid_term_bullish_pipeline.xml, usecases/mid_term_oscillation_pipeline.xml, usecases/mid_term_bearish_pipeline.xml |
| national_etf_share | 国家队ETF份额动向 | 分析类 | usecases/national_etf_share_pipeline.xml |
| quant_pick | 量化精选(六层闸门) | 选股类 | usecases/quant_pick_pipeline.xml |
| real_holding | 实仓分析 | 风控类 | usecases/real_holding_pipeline.xml |
| screening | 量化选股 | 选股类 | usecases/data_prep_pipeline.xml, usecases/strategy_screening_pipeline.xml, usecases/merge_boost_pipeline.xml |
| short_term_period | 短线周期专属（并行） | 周期类 | usecases/short_term_bullish_pipeline.xml, usecases/short_term_oscillation_pipeline.xml, usecases/short_term_bearish_pipeline.xml |
| short_term | 短线量化 | 周期类 | usecases/market_rotation_pipeline.xml, usecases/stock_picking_common_pipeline.xml, usecases/short_term_bullish_pipeline.xml, usecases/short_term_oscillation_pipeline.xml, usecases/short_term_bearish_pipeline.xml |
| signal_selection | signal-selection | signal | usecases/signal_selection_pipeline.xml |
| signal_ttrade | signal-ttrade | signal | usecases/signal_ttrade_pipeline.xml |
| signal_unwind | signal-unwind | signal | usecases/signal_unwind_pipeline.xml |
| stock_deep_analysis | 个股豆包深度分析 | 分析类 | usecases/market_rotation_pipeline.xml, usecases/stock_deep_analysis_pipeline.xml |
| t_trade | 做T决策 | 风控类 | usecases/t_trade_pipeline.xml |

## 二、各 Pipeline 节点

### ai_filter_pipeline.xml

| node id | module |
|---|---|

### control_identify_pipeline.xml

| node id | module |
|---|---|
| n_pool | stock_pool |
| n_control_identify | control_identify |

### data_prep_pipeline.xml

| node id | module |
|---|---|

### dip_buy_pipeline.xml

| node id | module |
|---|---|
| n_dip_gate | dip_market_gate |
| n_dip_signal | dip_stock_signal |
| n_dip_exit | dip_exit_policy |

### etf_dip_pipeline.xml

| node id | module |
|---|---|
| n_etf_gate | etf_gate |
| n_sector_ambush | sector_ambush_signal |
| n_etf_ambush | sector_ambush_signal |
| n_cyclical_ambush | sector_ambush_signal |
| n_etf_signal | etf_dip_signal |
| n_etf_exit | etf_exit_policy |
| n_etf_stop | stop_loss_vote |

### etf_holdings_top5_pipeline.xml

| node id | module |
|---|---|
| n_holdings_top5 | etf_holdings_rank |
| n_nat_etf | national_etf_share |
| n_national_flow | national_flow |
| n_holdings_stop | stop_loss_vote |

### etf_industry_scan_pipeline.xml

| node id | module |
|---|---|
| n_etf_gate | etf_gate |
| n_industry_scan | etf_industry_scan |
| n_nat_etf | national_etf_share |
| n_national_flow | national_flow |
| n_scan_stop | stop_loss_vote |

### etf_pure_screen_pipeline.xml

| node id | module |
|---|---|
| n_etf_gate | etf_gate |
| n_pure_screen | etf_pure_screen |
| n_etf_stop | stop_loss_vote |

### fund_flow_pipeline.xml

| node id | module |
|---|---|
| n_ff_import | data_import |
| n_ff_sector | fund_flow_sector |
| n_ff_screen | fund_flow_screen |
| n_ff_mf | main_force_stage |
| n_ff_level | fund_flow_level |
| n_ff_orders | generate_orders |

### holdings_mgmt_pipeline.xml

| node id | module |
|---|---|
| hm_load | hm_load_holdings |
| hm_market | market_context |
| hm_holding | hm_holding_check |
| hm_mainforce | hm_mainforce_check |
| hm_trim | hm_trim_check |
| hm_unwind | hm_unwind_check |
| hm_add | hm_add_signal |
| hm_sector | hm_sector_check |
| hm_fedhike | hm_fedhike_gate |
| hm_regime | hm_regime_gate |
| hm_export | hm_export_gate |
| hm_clear | hm_force_clear |
| hm_sync | hm_sync |
| hm_publish | hm_publish |

### inst_holding_pipeline.xml

| node id | module |
|---|---|
| n_inst_pool | inst_pool_build |
| n_inst_judge | inst_holding_judge |
| n_national_flow | national_flow |
| n_inst_stop | stop_loss_vote |
| n_inst_buy | inst_buy_recent |
| n_super | super_holder_gate |
| n_orders | generate_orders |

### long_term_bearish_pipeline.xml

| node id | module |
|---|---|
| n_sector_pool | sector_stock_pool |
| n_cand | candidate_pool |
| n_merge | signal_merge |
| n_vp | volume_price_factor |
| n_heat | heat_score |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_strict | strict_selection |
| n_base_guard | base_position_guard |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_season | seasonality_boost |
| n_leader | leader_track |
| n_pe_peer | sector_relative_pe |
| n_defensive | defensive_dividend |
| n_finance | financial_health |
| n_ai | ai_predict |
| n_event | macro_event_bias |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_channel_weave | channel_weave_filter |

### long_term_bullish_pipeline.xml

| node id | module |
|---|---|
| n_sector_pool | sector_stock_pool |
| n_cand | candidate_pool |
| n_merge | signal_merge |
| n_vp | volume_price_factor |
| n_heat | heat_score |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_strict | strict_selection |
| n_base_guard | base_position_guard |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_season | seasonality_boost |
| n_leader | leader_track |
| n_pe_peer | sector_relative_pe |
| n_defensive | defensive_dividend |
| n_finance | financial_health |
| n_ai | ai_predict |
| n_event | macro_event_bias |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_channel_weave | channel_weave_filter |

### long_term_oscillation_pipeline.xml

| node id | module |
|---|---|
| n_sector_pool | sector_stock_pool |
| n_cand | candidate_pool |
| n_merge | signal_merge |
| n_vp | volume_price_factor |
| n_heat | heat_score |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_strict | strict_selection |
| n_base_guard | base_position_guard |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_season | seasonality_boost |
| n_leader | leader_track |
| n_pe_peer | sector_relative_pe |
| n_defensive | defensive_dividend |
| n_finance | financial_health |
| n_ai | ai_predict |
| n_event | macro_event_bias |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_channel_weave | channel_weave_filter |

### long_term_pipeline.xml

| node id | module |
|---|---|
| n_sector_pool | sector_stock_pool |
| n_cand | candidate_pool |
| n_merge | signal_merge |
| n_heat | heat_score |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_strict | strict_selection |
| n_base_guard | base_position_guard |
| n_ancestral | ancestral_rules |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_season | seasonality_boost |
| n_leader | leader_track |
| n_pe_peer | sector_relative_pe |
| n_defensive | defensive_dividend |
| n_ai | ai_predict |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_mf_consol | mf_focus_consolidate |
| n_channel_weave | channel_weave_filter |

### main_force_focus_pipeline.xml

| node id | module |
|---|---|
| n_mf_pool | stock_pool |
| n_inst_buy | inst_buy_recent |
| n_super | super_holder_gate |
| n_etf_flow | etf_flow_leader |
| n_ff_sector | fund_flow_sector |
| n_ff_screen | fund_flow_screen |
| n_ff_level | fund_flow_level |
| n_mf_consol | mf_focus_consolidate |

### market_rotation_pipeline.xml

| node id | module |
|---|---|
| n_import | data_import |
| n_a_market | a_market_analysis |
| n_sector_strength | sector_strength |
| n_market_direction | market_direction |
| n_style_rotation | style_rotation |
| n_idx_dev | index_deviation |

### merge_boost_pipeline.xml

| node id | module |
|---|---|

### mid_term_bearish_pipeline.xml

| node id | module |
|---|---|
| n_multihot | multi_period_hot |
| n_sector_pool | sector_stock_pool |
| n_cand | candidate_pool |
| n_heat | heat_score |
| n_crossday | cross_day_aggregation |
| n_merge | signal_merge |
| n_vp | volume_price_factor |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_strict | strict_selection |
| n_base_guard | base_position_guard |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_season | seasonality_boost |
| n_leader | leader_track |
| n_pe_peer | sector_relative_pe |
| n_news_str | news_strength |
| n_rot_pen | rotation_penalty |
| n_defensive | defensive_dividend |
| n_finance | financial_health |
| n_ai | ai_predict |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_crosstab | crosstab_publish |
| n_swap | swap_weak |
| n_channel_weave | channel_weave_filter |

### mid_term_bullish_pipeline.xml

| node id | module |
|---|---|
| n_multihot | multi_period_hot |
| n_sector_pool | sector_stock_pool |
| n_cand | candidate_pool |
| n_heat | heat_score |
| n_crossday | cross_day_aggregation |
| n_merge | signal_merge |
| n_vp | volume_price_factor |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_strict | strict_selection |
| n_base_guard | base_position_guard |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_season | seasonality_boost |
| n_leader | leader_track |
| n_pe_peer | sector_relative_pe |
| n_news_str | news_strength |
| n_rot_pen | rotation_penalty |
| n_defensive | defensive_dividend |
| n_finance | financial_health |
| n_ai | ai_predict |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_crosstab | crosstab_publish |
| n_swap | swap_weak |
| n_channel_weave | channel_weave_filter |

### mid_term_oscillation_pipeline.xml

| node id | module |
|---|---|
| n_multihot | multi_period_hot |
| n_sector_pool | sector_stock_pool |
| n_cand | candidate_pool |
| n_heat | heat_score |
| n_crossday | cross_day_aggregation |
| n_merge | signal_merge |
| n_vp | volume_price_factor |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_strict | strict_selection |
| n_base_guard | base_position_guard |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_season | seasonality_boost |
| n_leader | leader_track |
| n_pe_peer | sector_relative_pe |
| n_news_str | news_strength |
| n_rot_pen | rotation_penalty |
| n_defensive | defensive_dividend |
| n_finance | financial_health |
| n_ai | ai_predict |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_crosstab | crosstab_publish |
| n_swap | swap_weak |
| n_channel_weave | channel_weave_filter |

### mid_term_pipeline.xml

| node id | module |
|---|---|
| n_multihot | multi_period_hot |
| n_sector_pool | sector_stock_pool |
| n_cand | candidate_pool |
| n_heat | heat_score |
| n_crossday | cross_day_aggregation |
| n_merge | signal_merge |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_strict | strict_selection |
| n_base_guard | base_position_guard |
| n_ancestral | ancestral_rules |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_season | seasonality_boost |
| n_leader | leader_track |
| n_pe_peer | sector_relative_pe |
| n_news_str | news_strength |
| n_rot_pen | rotation_penalty |
| n_defensive | defensive_dividend |
| n_ai | ai_predict |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_crosstab | crosstab_publish |
| n_swap | swap_weak |
| n_mf_consol | mf_focus_consolidate |
| n_channel_weave | channel_weave_filter |

### national_etf_share_pipeline.xml

| node id | module |
|---|---|
| n_nat_etf | national_etf_share |

### quant_pick_pipeline.xml

| node id | module |
|---|---|
| n_pool | stock_pool |
| n_qp_vol | quant_volume |
| n_qp_flow | quant_flow |
| n_qp_herd | quant_herding |
| n_qp_score | quant_score |
| n_qp_orders | generate_orders |

### real_holding_pipeline.xml

| node id | module |
|---|---|
| n_import | data_import |
| n_bg | bg_manager |
| n_a_market | a_market_analysis |
| n_news | news_strength |
| n_leader_analysis | sector_leader_analysis |
| n_rh_eval | real_holding_eval |
| n_holding_diag | holding_diagnostic |
| n_holding_predict | holding_prediction |
| n_t_trade | t_trade_eval |
| n_rh_stop | stop_loss_vote |

### screening_pipeline.xml

| node id | module |
|---|---|

### short_term_bearish_pipeline.xml

| node id | module |
|---|---|
| n_multihot | multi_period_hot |
| n_cand | candidate_pool |
| n_zipline | zipline_factor |
| n_intraday | intraday_analysis |
| n_merge | signal_merge |
| n_heat | heat_score |
| n_vp | volume_price_factor |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_reversal | reversal_pick |
| n_strict | strict_selection |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_news_str | news_strength |
| n_rot_pen | rotation_penalty |
| n_finance | financial_health |
| n_d5gate | d5_gate |
| n_ai | ai_predict |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_crosstab | crosstab_publish |
| n_swap | swap_weak |
| n_channel_weave | channel_weave_filter |

### short_term_bullish_pipeline.xml

| node id | module |
|---|---|
| n_multihot | multi_period_hot |
| n_cand | candidate_pool |
| n_zipline | zipline_factor |
| n_intraday | intraday_analysis |
| n_merge | signal_merge |
| n_heat | heat_score |
| n_vp | volume_price_factor |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_reversal | reversal_pick |
| n_strict | strict_selection |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_news_str | news_strength |
| n_rot_pen | rotation_penalty |
| n_finance | financial_health |
| n_d5gate | d5_gate |
| n_ai | ai_predict |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_cyc_tag | cyclical_tag |
| n_mf_score | main_force_score |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_crosstab | crosstab_publish |
| n_swap | swap_weak |
| n_channel_weave | channel_weave_filter |

### short_term_oscillation_pipeline.xml

| node id | module |
|---|---|
| n_multihot | multi_period_hot |
| n_cand | candidate_pool |
| n_zipline | zipline_factor |
| n_intraday | intraday_analysis |
| n_merge | signal_merge |
| n_heat | heat_score |
| n_vp | volume_price_factor |
| n_boost | sector_boost |
| n_bounce | bounce_reversal |
| n_reversal | reversal_pick |
| n_strict | strict_selection |
| n_ancestral | ancestral_rules |
| n_idiom | kline_idiom |
| n_inst_tips | inst_tips |
| n_direction | direction_label |
| n_news_str | news_strength |
| n_rot_pen | rotation_penalty |
| n_finance | financial_health |
| n_d5gate | d5_gate |
| n_ai | ai_predict |
| n_smart | smart_money_filter |
| n_candle | candle_pattern |
| n_newsguard | news_guard |
| n_orders | generate_orders |
| n_merge_pos | position_merge |
| n_crosstab | crosstab_publish |
| n_swap | swap_weak |
| n_channel_weave | channel_weave_filter |

### signal_selection_pipeline.xml

| node id | module |
|---|---|
| signal_load | signal_load |
| signal_sel_compute | signal_sel_compute |
| signal_sel_output | signal_sel_output |

### signal_ttrade_pipeline.xml

| node id | module |
|---|---|
| signal_load | signal_load |
| signal_tt_compute | signal_tt_compute |
| signal_tt_output | signal_tt_output |

### signal_unwind_pipeline.xml

| node id | module |
|---|---|
| signal_load | signal_load |
| signal_un_compute | signal_un_compute |
| signal_un_output | signal_un_output |

### stock_deep_analysis_pipeline.xml

| node id | module |
|---|---|
| n_periods | stock_deep_analysis |

### stock_picking_common_pipeline.xml

| node id | module |
|---|---|
| n_import | data_import |
| n_ctx | market_context |
| n_bg | bg_manager |
| n_adaptive | adaptive_params |
| n_pool | stock_pool |
| n_sector_leaders | market_sector_leaders |
| n_pool_filter | pool_filter |
| n_guard | holding_guard |
| n_inst_buy | inst_buy_recent |
| n_super | super_holder_gate |
| n_ff_sector | fund_flow_sector |
| n_ff_screen | fund_flow_screen |
| n_ff_level | fund_flow_level |
| n_etf_flow | etf_flow_leader |
| n_ma_unified | market_ma_unified |

### strategy_screening_pipeline.xml

| node id | module |
|---|---|

### t_trade_pipeline.xml

| node id | module |
|---|---|
| t_bg | bg_manager |
| t_adaptive | adaptive_params |
| t_import | t_trade_import |
| t_hold | t_holdings_load |
| t_mctx | market_context |
| t_zf | zipline_factor |
| t_leader | sector_leader_analysis |
| t_inst | t_inst_intent |
| t_kline | candle_pattern |
| t_news | news_strength |
| t_nguard | news_guard |
| t_synth | t_signal_synthesize |
| t_save | t_recommend_save |

## 三、持仓信号三合一（2026-10-11 新增）

signal_selection / signal_ttrade / signal_unwind 三个 usecase 针对持仓(quantity>0)聚合 选股(日线多因子低吸) / 做T(分时+VWAP+BOLL+MACD+KDJ) / 解套(日线+周线+成本筹码) 信号。
PC(exe) 与 APK 共用 usecases/signal_*_pipeline.xml 与同一参数口径（smalltools/_signal_lib.py <-> SignalNodes.kt）。

## 四、双端 parity

- PC/exe：usecase_pipeline.UseCaseRunner 读 XML，节点在 usecase_pipeline.NODE_IMPLS（_signal_lib.register_signal_modules 注册）。
- APK：UseCaseLoader.run 读同一 XML，节点在 NodeRegistry（SignalNodes 7 个信号节点已注册）。
- exe 打包：build_exe.bat 须 --add-data 打包 usecases 目录，否则 frozen 态读不到 XML。

## 五、短线持有期（2026-10-11 调整）

短线 sell_rules.maxHold 由约 10 交易日统一改为 5 交易日（backtest_params.json 两份副本 + _full_cycle_backtest/_consensus_bt 的 SELL_RULES 已对齐）。