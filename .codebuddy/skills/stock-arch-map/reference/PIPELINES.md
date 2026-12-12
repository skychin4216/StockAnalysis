# Pipeline 与 usecase 全景（自动生成，勿手改）

重跑：python smalltools/_arch_map.py

## usecase（入口，被 UI 调用）

| usecase | 步骤数 | 引用 pipeline |
|---|---|---|
| board_pos_gate_usecase.xml | 1 | board_pos_gate_pipeline.xml |
| common_usecase.xml | 2 | market_rotation_pipeline.xml, stock_picking_common_pipeline.xml |
| complete_closed_loop_usecase.xml | 10 | market_rotation_pipeline.xml, stock_picking_common_pipeline.xml, wbo_short_pipeline.xml, ai_filter_pipeline.xml, short_term_bullish_pipeline.xml, short_term_oscillation_pipeline.xml, short_term_bearish_pipeline.xml, mid_term_bullish_pipeline.xml, mid_term_oscillation_pipeline.xml, mid_term_bearish_pipeline.xml |
| control_identify_usecase.xml | 1 | control_identify_pipeline.xml |
| dip_buy_deep_usecase.xml | 1 | dip_buy_deep_pipeline.xml |
| dip_buy_usecase.xml | 2 | phase_a_prior_pipeline.xml, dip_buy_pipeline.xml |
| dividend_watch_usecase.xml | 2 | phase_a_prior_pipeline.xml, dividend_watch_pipeline.xml |
| etf_dip_usecase.xml | 1 | etf_dip_pipeline.xml |
| etf_five_condition_usecase.xml | 2 | phase_a_prior_pipeline.xml, etf_pure_screen_pipeline.xml |
| etf_holdings_top5_usecase.xml | 1 | etf_holdings_top5_pipeline.xml |
| etf_industry_scan_usecase.xml | 1 | etf_industry_scan_pipeline.xml |
| etf_pure_screen_usecase.xml | 2 | phase_a_prior_pipeline.xml, etf_pure_screen_pipeline.xml |
| fund_flow_usecase.xml | 1 | fund_flow_pipeline.xml |
| holdings_management_usecase.xml | 2 | t_trade_pipeline.xml, holdings_mgmt_pipeline.xml |
| inst_holding_usecase.xml | 1 | inst_holding_pipeline.xml |
| mid_term_period_usecase.xml | 3 | mid_term_bullish_pipeline.xml, mid_term_oscillation_pipeline.xml, mid_term_bearish_pipeline.xml |
| mid_term_usecase.xml | 5 | market_rotation_pipeline.xml, stock_picking_common_pipeline.xml, mid_term_bullish_pipeline.xml, mid_term_oscillation_pipeline.xml, mid_term_bearish_pipeline.xml |
| national_etf_share_usecase.xml | 1 | national_etf_share_pipeline.xml |
| phase_long_bearish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_long_pipeline.xml, phase_d_veto_long_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_long_bullish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_long_pipeline.xml, phase_d_veto_long_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_long_oscillation_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_long_pipeline.xml, phase_d_veto_long_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_mid_bearish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_mid_bullish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_mid_oscillation_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_select_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_short_bearish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_short_bullish_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| phase_short_oscillation_usecase.xml | 5 | phase_a_prior_pipeline.xml, phase_b_screen_pipeline.xml, phase_c_score_pipeline.xml, phase_d_veto_pipeline.xml, phase_e_exec_pipeline.xml |
| real_holding_usecase.xml | 3 | real_holding_pipeline.xml, real_holding_report_pipeline.xml, real_holding_ttrade_pipeline.xml |
| sector_ambush_cyclical_usecase.xml | 1 | sector_ambush_cyclical_pipeline.xml |
| sector_ambush_hot_usecase.xml | 1 | sector_ambush_hot_pipeline.xml |
| short_term_period_usecase.xml | 3 | short_term_bullish_pipeline.xml, short_term_oscillation_pipeline.xml, short_term_bearish_pipeline.xml |
| short_term_usecase.xml | 5 | market_rotation_pipeline.xml, stock_picking_common_pipeline.xml, short_term_bullish_pipeline.xml, short_term_oscillation_pipeline.xml, short_term_bearish_pipeline.xml |
| signal_ttrade_usecase.xml | 1 | signal_ttrade_pipeline.xml |
| signal_unwind_usecase.xml | 1 | signal_unwind_pipeline.xml |
| stock_deep_analysis_usecase.xml | 2 | market_rotation_pipeline.xml, stock_deep_analysis_pipeline.xml |
| swing_bottom_usecase.xml | 1 | swing_bottom_pipeline.xml |
| t_trade_usecase.xml | 1 | t_trade_pipeline.xml |
| wbo_short_usecase.xml | 1 | wbo_short_pipeline.xml |

## pipeline（DAG 本体）

| pipeline | 节点 | 边 | 被哪些 usecase 引用 |
|---|---|---|---|
| agent_score_agent_pipeline.xml | 1 | 0 | **未引用** |
| agent_score_deep_pipeline.xml | 1 | 0 | **未引用** |
| agent_score_expert_pipeline.xml | 1 | 0 | **未引用** |
| ai_filter_pipeline.xml | 2 | 1 | complete_closed_loop_usecase.xml |
| board_pos_gate_pipeline.xml | 2 | 1 | board_pos_gate_usecase.xml |
| control_identify_pipeline.xml | 2 | 1 | control_identify_usecase.xml |
| data_prep_pipeline.xml | 2 | 1 | **未引用** |
| dip_buy_deep_pipeline.xml | 4 | 3 | dip_buy_deep_usecase.xml |
| dip_buy_pipeline.xml | 5 | 3 | dip_buy_usecase.xml |
| dividend_watch_pipeline.xml | 3 | 2 | dividend_watch_usecase.xml |
| etf_dip_pipeline.xml | 7 | 5 | etf_dip_usecase.xml |
| etf_holdings_top5_pipeline.xml | 4 | 3 | etf_holdings_top5_usecase.xml |
| etf_industry_scan_pipeline.xml | 5 | 4 | etf_industry_scan_usecase.xml |
| etf_pure_screen_pipeline.xml | 4 | 3 | etf_five_condition_usecase.xml, etf_pure_screen_usecase.xml |
| fund_flow_pipeline.xml | 6 | 5 | fund_flow_usecase.xml |
| holdings_mgmt_pipeline.xml | 14 | 22 | holdings_management_usecase.xml |
| inst_holding_pipeline.xml | 7 | 6 | inst_holding_usecase.xml |
| market_rotation_pipeline.xml | 6 | 6 | common_usecase.xml, complete_closed_loop_usecase.xml, mid_term_usecase.xml, short_term_usecase.xml, stock_deep_analysis_usecase.xml |
| merge_boost_pipeline.xml | 2 | 1 | **未引用** |
| mid_term_bearish_pipeline.xml | 18 | 16 | complete_closed_loop_usecase.xml, mid_term_period_usecase.xml, mid_term_usecase.xml |
| mid_term_bullish_pipeline.xml | 18 | 16 | complete_closed_loop_usecase.xml, mid_term_period_usecase.xml, mid_term_usecase.xml |
| mid_term_oscillation_pipeline.xml | 18 | 16 | complete_closed_loop_usecase.xml, mid_term_period_usecase.xml, mid_term_usecase.xml |
| mid_term_pipeline.xml | 18 | 16 | **未引用** |
| national_etf_share_pipeline.xml | 1 | 0 | national_etf_share_usecase.xml |
| phase_a_prior_pipeline.xml | 1 | 0 | dip_buy_usecase.xml, dividend_watch_usecase.xml, etf_five_condition_usecase.xml, etf_pure_screen_usecase.xml, phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml, phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| phase_b_screen_pipeline.xml | 1 | 0 | phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml, phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| phase_c_score_long_pipeline.xml | 4 | 3 | phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml |
| phase_c_score_pipeline.xml | 21 | 20 | phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| phase_d_veto_long_pipeline.xml | 1 | 0 | phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml |
| phase_d_veto_pipeline.xml | 1 | 0 | phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| phase_e_exec_pipeline.xml | 4 | 3 | phase_long_bearish_usecase.xml, phase_long_bullish_usecase.xml, phase_long_oscillation_usecase.xml, phase_mid_bearish_usecase.xml, phase_mid_bullish_usecase.xml, phase_mid_oscillation_usecase.xml, phase_select_usecase.xml, phase_short_bearish_usecase.xml, phase_short_bullish_usecase.xml, phase_short_oscillation_usecase.xml |
| real_holding_pipeline.xml | 10 | 12 | real_holding_usecase.xml |
| sector_ambush_cyclical_pipeline.xml | 1 | 0 | sector_ambush_cyclical_usecase.xml |
| sector_ambush_hot_pipeline.xml | 1 | 0 | sector_ambush_hot_usecase.xml |
| short_term_bearish_pipeline.xml | 3 | 2 | complete_closed_loop_usecase.xml, short_term_period_usecase.xml, short_term_usecase.xml |
| short_term_bullish_pipeline.xml | 3 | 2 | complete_closed_loop_usecase.xml, short_term_period_usecase.xml, short_term_usecase.xml |
| short_term_oscillation_pipeline.xml | 3 | 2 | complete_closed_loop_usecase.xml, short_term_period_usecase.xml, short_term_usecase.xml |
| signal_ttrade_pipeline.xml | 3 | 2 | signal_ttrade_usecase.xml |
| signal_unwind_pipeline.xml | 3 | 2 | signal_unwind_usecase.xml |
| stock_deep_analysis_pipeline.xml | 1 | 0 | stock_deep_analysis_usecase.xml |
| stock_picking_common_pipeline.xml | 15 | 10 | common_usecase.xml, complete_closed_loop_usecase.xml, mid_term_usecase.xml, short_term_usecase.xml |
| strategy_screening_pipeline.xml | 0（运行时注入） | 0 | **未引用** |
| swing_bottom_pipeline.xml | 3 | 2 | swing_bottom_usecase.xml |
| t_trade_pipeline.xml | 13 | 16 | holdings_management_usecase.xml, t_trade_usecase.xml |
| wbo_short_pipeline.xml | 3 | 2 | complete_closed_loop_usecase.xml, wbo_short_usecase.xml |
