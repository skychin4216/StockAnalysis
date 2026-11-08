# Pipeline 与 usecase 全景（自动生成，勿手改）

重跑：python smalltools/_arch_map.py

## usecase（入口，被 UI 调用）

| usecase | 步骤数 | 引用 pipeline |
|---|---|---|
| common_usecase.xml | 2 | market_rotation_pipeline.xml, stock_picking_common_pipeline.xml |
| complete_closed_loop_usecase.xml | 10 | market_rotation_pipeline.xml, stock_picking_common_pipeline.xml, screening_pipeline.xml, ai_filter_pipeline.xml, short_term_bullish_pipeline.xml, short_term_oscillation_pipeline.xml, short_term_bearish_pipeline.xml, mid_term_bullish_pipeline.xml, mid_term_oscillation_pipeline.xml, mid_term_bearish_pipeline.xml |
| control_identify_usecase.xml | 1 | control_identify_pipeline.xml |
| crash_recovery_usecase.xml | 1 | crash_recovery_pipeline.xml |
| dip_buy_deep_usecase.xml | 1 | dip_buy_deep_pipeline.xml |
| dip_buy_usecase.xml | 2 | phase_a_prior_pipeline.xml, dip_buy_pipeline.xml |
| direction_usecase.xml | 1 | mid_term_pipeline.xml |
| dividend_watch_usecase.xml | 2 | phase_a_prior_pipeline.xml, dividend_watch_pipeline.xml |
| etf_dip_usecase.xml | 1 | etf_dip_pipeline.xml |
| etf_five_condition_usecase.xml | 2 | phase_a_prior_pipeline.xml, etf_pure_screen_pipeline.xml |
| etf_holdings_top5_usecase.xml | 1 | etf_holdings_top5_pipeline.xml |
| etf_industry_scan_usecase.xml | 1 | etf_industry_scan_pipeline.xml |
| etf_pure_screen_usecase.xml | 2 | phase_a_prior_pipeline.xml, etf_pure_screen_pipeline.xml |
| fund_flow_usecase.xml | 1 | fund_flow_pipeline.xml |
| green_strong_usecase.xml | 1 | green_strong_pipeline.xml |
| holdings_management_usecase.xml | 2 | t_trade_pipeline.xml, holdings_mgmt_pipeline.xml |
| inst_holding_usecase.xml | 1 | inst_holding_pipeline.xml |
| main_force_focus_usecase.xml | 1 | main_force_focus_pipeline.xml |
| mid_term_period_usecase.xml | 3 | mid_term_bullish_pipeline.xml, mid_term_oscillation_pipeline.xml, mid_term_bearish_pipeline.xml |
| mid_term_usecase.xml | 5 | market_rotation_pipeline.xml, stock_picking_common_pipeline.xml, mid_term_bullish_pipeline.xml, mid_term_oscillation_pipeline.xml, mid_term_bearish_pipeline.xml |
| national_etf_share_usecase.xml | 1 | national_etf_share_pipeline.xml |
| nine_turn_usecase.xml | 1 | nine_turn_pipeline.xml |
| phase_long_bearish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_long_bullish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_long_oscillation_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_mid_bearish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_mid_bullish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_mid_oscillation_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_select_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_short_bearish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_short_bullish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_short_oscillation_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| pre_launch_usecase.xml | 1 | pre_launch_pipeline.xml |
| quant_pick_usecase.xml | 1 | quant_pick_pipeline.xml |
| real_holding_usecase.xml | 3 | real_holding_pipeline.xml, real_holding_report_pipeline.xml, real_holding_ttrade_pipeline.xml |
| screening_usecase.xml | 3 | data_prep_pipeline.xml, strategy_screening_pipeline.xml, merge_boost_pipeline.xml |
| sector_ambush_cyclical_usecase.xml | 1 | sector_ambush_cyclical_pipeline.xml |
| sector_ambush_hot_usecase.xml | 1 | sector_ambush_hot_pipeline.xml |
| short_term_period_usecase.xml | 3 | short_term_bullish_pipeline.xml, short_term_oscillation_pipeline.xml, short_term_bearish_pipeline.xml |
| short_term_usecase.xml | 5 | market_rotation_pipeline.xml, stock_picking_common_pipeline.xml, short_term_bullish_pipeline.xml, short_term_oscillation_pipeline.xml, short_term_bearish_pipeline.xml |
| signal_selection_usecase.xml | 1 | signal_selection_pipeline.xml |
| signal_ttrade_usecase.xml | 1 | signal_ttrade_pipeline.xml |
| signal_unwind_usecase.xml | 1 | signal_unwind_pipeline.xml |
| stock_deep_analysis_usecase.xml | 2 | market_rotation_pipeline.xml, stock_deep_analysis_pipeline.xml |
| swing_bottom_usecase.xml | 1 | swing_bottom_pipeline.xml |
| t_trade_usecase.xml | 1 | t_trade_pipeline.xml |
| tech_signal_usecase.xml | 1 | tech_signal_pipeline.xml |
| tt_gap_usecase.xml | 1 | tt_gap_pipeline.xml |

## pipeline（DAG 本体）

| pipeline | 节点 | 边 | 被哪些 usecase 引用 |
|---|---|---|---|
| agent_score_agent_pipeline.xml | 1 | 0 | **未引用** |
| agent_score_deep_pipeline.xml | 1 | 0 | **未引用** |
| agent_score_expert_pipeline.xml | 1 | 0 | **未引用** |
| ai_filter_pipeline.xml | 2 | 1 | complete_closed_loop_usecase.xml |
| control_identify_pipeline.xml | 2 | 1 | control_identify_usecase.xml |
| crash_recovery_pipeline.xml | 3 | 2 | crash_recovery_usecase.xml |
| data_prep_pipeline.xml | 2 | 1 | screening_usecase.xml |
| dip_buy_deep_pipeline.xml | 4 | 3 | dip_buy_deep_usecase.xml |
| dip_buy_pipeline.xml | 5 | 3 | dip_buy_usecase.xml |
| dividend_watch_pipeline.xml | 3 | 2 | dividend_watch_usecase.xml |
| etf_dip_pipeline.xml | 7 | 5 | etf_dip_usecase.xml |
| etf_holdings_top5_pipeline.xml | 4 | 3 | etf_holdings_top5_usecase.xml |
| etf_industry_scan_pipeline.xml | 5 | 4 | etf_industry_scan_usecase.xml |
| etf_pure_screen_pipeline.xml | 4 | 3 | etf_five_condition_usecase.xml, etf_pure_screen_usecase.xml |
| fund_flow_pipeline.xml | 6 | 5 | fund_flow_usecase.xml |
| green_strong_pipeline.xml | 3 | 2 | green_strong_usecase.xml |
| holdings_mgmt_pipeline.xml | 14 | 22 | holdings_management_usecase.xml |
| inst_holding_pipeline.xml | 7 | 6 | inst_holding_usecase.xml |
| main_force_focus_pipeline.xml | 8 | 7 | main_force_focus_usecase.xml |
| market_rotation_pipeline.xml | 6 | 6 | common_usecase.xml, complete_closed_loop_usecase.xml, mid_term_usecase.xml, short_term_usecase.xml, stock_deep_analysis_usecase.xml |
| merge_boost_pipeline.xml | 2 | 1 | screening_usecase.xml |
| mid_term_bearish_pipeline.xml | 32 | 32 | complete_closed_loop_usecase.xml, mid_term_period_usecase.xml, mid_term_usecase.xml |
| mid_term_bullish_pipeline.xml | 32 | 32 | complete_closed_loop_usecase.xml, mid_term_period_usecase.xml, mid_term_usecase.xml |
| mid_term_oscillation_pipeline.xml | 32 | 32 | complete_closed_loop_usecase.xml, mid_term_period_usecase.xml, mid_term_usecase.xml |
| mid_term_pipeline.xml | 29 | 29 | direction_usecase.xml |
| national_etf_share_pipeline.xml | 1 | 0 | national_etf_share_usecase.xml |
| nine_turn_pipeline.xml | 2 | 1 | nine_turn_usecase.xml |
| phase_a_prior_pipeline.xml | 1 | 0 | dip_buy_usecase.xml, dividend_watch_usecase.xml, etf_five_condition_usecase.xml, etf_pure_screen_usecase.xml, phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml, phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| phase_b_screen_pipeline.xml | 1 | 0 | phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml, phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| phase_c_score_pipeline.xml | 21 | 20 | phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml, phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| phase_d_veto_pipeline.xml | 1 | 0 | phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml, phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| phase_e_exec_pipeline.xml | 4 | 3 | phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml, phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| pre_launch_pipeline.xml | 3 | 2 | pre_launch_usecase.xml |
| quant_pick_pipeline.xml | 6 | 5 | quant_pick_usecase.xml |
| real_holding_pipeline.xml | 10 | 12 | real_holding_usecase.xml |
| screening_pipeline.xml | 4 | 2 | complete_closed_loop_usecase.xml |
| sector_ambush_cyclical_pipeline.xml | 1 | 0 | sector_ambush_cyclical_usecase.xml |
| sector_ambush_hot_pipeline.xml | 1 | 0 | sector_ambush_hot_usecase.xml |
| short_term_bearish_pipeline.xml | 29 | 30 | complete_closed_loop_usecase.xml, short_term_period_usecase.xml, short_term_usecase.xml |
| short_term_bullish_pipeline.xml | 31 | 32 | complete_closed_loop_usecase.xml, short_term_period_usecase.xml, short_term_usecase.xml |
| short_term_oscillation_pipeline.xml | 29 | 30 | complete_closed_loop_usecase.xml, short_term_period_usecase.xml, short_term_usecase.xml |
| short_term_pipeline.xml | 24 | 25 | **未引用** |
| signal_selection_pipeline.xml | 3 | 2 | signal_selection_usecase.xml |
| signal_ttrade_pipeline.xml | 3 | 2 | signal_ttrade_usecase.xml |
| signal_unwind_pipeline.xml | 3 | 2 | signal_unwind_usecase.xml |
| stock_deep_analysis_pipeline.xml | 1 | 0 | stock_deep_analysis_usecase.xml |
| stock_picking_common_pipeline.xml | 15 | 10 | common_usecase.xml, complete_closed_loop_usecase.xml, mid_term_usecase.xml, short_term_usecase.xml |
| strategy_screening_pipeline.xml | 0（运行时注入） | 0 | screening_usecase.xml |
| swing_bottom_pipeline.xml | 3 | 2 | swing_bottom_usecase.xml |
| t_trade_pipeline.xml | 13 | 16 | holdings_management_usecase.xml, t_trade_usecase.xml |
| tech_signal_pipeline.xml | 2 | 1 | tech_signal_usecase.xml |
| tt_gap_pipeline.xml | 3 | 2 | tt_gap_usecase.xml |
