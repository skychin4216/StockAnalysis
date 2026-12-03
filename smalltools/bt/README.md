# `smalltools/bt` — 回测与拟合大本营

一次性结论脚本（AB/网格/前向收益/特征挖掘），命名按主题，结论落 docs 手册

- 脚本数：**141**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `ab_fit_vs_default.py` | （无 docstring） | —（库模块） |
| `ab_fit_vs_default_select.py` | 选股层面 A/B：select_params 拟合 vs 代码默认 backtest_guangmo.PARAMS | —（库模块） |
| `agent_score_backtest.py` | 回测：Agent 打分接入下单排序 是否正向 + 三档 pipeline（深度/专家/智能体）对比。 | `python smalltools/bt/agent_score_backtest.py` |
| `algo_ab_bt.py` | 算法级 A/B：同一批走势样本，分别跑 持有 / 趋势跟随 / 倒金字塔减仓 / 只做T / 恐慌反弹 / 路由 / 空仓（2026-11-14）。 | `python smalltools/bt/algo_ab_bt.py` |
| `ambush_forward_bt.py` | 雷达四路「共振」历史前向收益（2026-11-05，用户 #4）。 | `python smalltools/bt/ambush_forward_bt.py` |
| `ambush_forward_bt2.py` | 重放埋伏共振算法，回溯最近交易日信号，算 D+1~D+5 最高价相对信号日收盘的收益。 | —（库模块） |
| `ambush_leader_fwd5_bt.py` | 短线龙头埋伏样本回放（用户点名 7 只，fwd5 only，2026-12-01）。 | `python smalltools/bt/ambush_leader_fwd5_bt.py` |
| `ambush_real_bt.py` | 用真实 _resonance_ambush.json 的埋伏信号，算 D+1~D+5 最高价相对信号日收盘收益。 | —（库模块） |
| `amp_regime_env_bt.py` | 大盘环境分桶：用上证/沪深300/深成指 t..t+20 收益 分 牛(>5%)/震/熊(<-5%) | `python smalltools/bt/amp_regime_env_bt.py` |
| `amp_regime_wf_bt.py` | （无 docstring） | `python smalltools/bt/amp_regime_wf_bt.py` |
| `apply_fit_results.py` | 将 2026-08-26 四周期回溯的「按大盘状态拟合」结果写回 backtest_params.json sell_rules。 | —（库模块） |
| `archetype_bt.py` | 分类专属引擎回测验证（2026-11-21 阶段4）—— 必须优于默认才采纳。 | `python smalltools/bt/archetype_bt.py` |
| `atr_stop_backtest.py` | ATR 波动率止损回溯（用户 2026-09-24 ③）： | `python smalltools/bt/atr_stop_backtest.py` |
| `auction_leader_bt.py` | 集合竞价龙头 · 短线回测（2026-11-05） | `python smalltools/bt/auction_leader_bt.py` |
| `backtest5d.py` | 近 N 个交易日回测：**把「主力在场」这个维度拿去验证**。 | `python smalltools/bt/backtest5d.py` |
| `bb_family_bt.py` | BB家族三信号统计验证（2026-11-21）——依据《BB指标全解手册》。 | `python smalltools/bt/bb_family_bt.py` |
| `bear_rebound_bt.py` | 熊市超跌 β反弹成功率统计（2026-11-03，用户需求：熊市不能完全空仓）。 | `python smalltools/bt/bear_rebound_bt.py` |
| `bear_sector_bt.py` | 熊市超跌反弹「板块 + 形态 + 深度」统计（2026-11-03，用户需求：数据驱动，不拍脑袋）。 | `python smalltools/bt/bear_sector_bt.py` |
| `board_pos_gate.py` | 板块位置闸（2026-11-08，用户口径「砍掉就砍掉」）。 | `python smalltools/bt/board_pos_gate.py` |
| `bt_2015_rebound.py` | 2015 股灾反弹板块复盘 + 主力启动前兆检验（离线，复用 kline_store + board_index）。 | —（库模块） |
| `bt_2020.py` | 2008→今 全覆盖 walk-forward 回溯拟合（v2026-09-27；--start 可覆盖起点） | `python smalltools/bt/bt_2020.py` |
| `bt_2020_llm_hook.py` | bt_2020.py 的 (c) 真实 LLM 精选可插拔钩子。 | —（库模块） |
| `bt_all.py` | 本机一键：跑全量回测 + 自动回写笔记到 docs/回测笔记/。 | `python smalltools/bt/bt_all.py` |
| `bt_d5.py` | D+5 短线体系回测（含「数据修正版」买点）—— 一次载入、可扫参数网格。 | `python smalltools/bt/bt_d5.py` |
| `bt_failcases.py` | 失败 case 根因分析（2026-10-01）。 | `python smalltools/bt/bt_failcases.py` |
| `bt_regression_select.py` | 选股改动回溯验证（2026-11-19）：验证删除板块轮动/预备队/关注池脚本后 | —（库模块） |
| `bugfix_ab_bt.py` | Bug 修复收益 A/B 对照回测（2026-11-20）。 | `python smalltools/bt/bugfix_ab_bt.py` |
| `capital_backtest.py` | 真实资金回测（2015至今）—— 生产口径 + 最多3只持仓 + 信号互斥。 | `python smalltools/bt/capital_backtest.py` |
| `channel_weave_bt.py` | 通道分桶 | `python smalltools/bt/channel_weave_bt.py` |
| `compare_fit_export.py` | 对比「PC 端 K线拟合参数」与「APK 导出合并参数」→ 判定两者是否收敛 | `python smalltools/bt/compare_fit_export.py` |
| `consensus_bt.py` | 共识闸门验证（① 落地效果量化）：用多个「独立规则选择器」模拟多 agent 共识。 | `python smalltools/bt/consensus_bt.py` |
| `core_pick_bt.py` | core.algorithms(quant_pick) 与 线上选股逻辑(DAG 技术闸) 历史回溯对比。 | `python smalltools/bt/core_pick_bt.py` |
| `crash_bottom_accuracy.py` | 暴跌起点 / 见底信号 准确率实测（2026-10-03，v2 加入九转与连跌+不新低） | `python smalltools/bt/crash_bottom_accuracy.py` |
| `cycle_regime_bt.py` | 周期性 × 指数 regime 叠加回测（2026-10-31，回答用户两个问题）。 | `python smalltools/bt/cycle_regime_bt.py` |
| `cycle_stats.py` | 周期股实证统计（2026-09-25 新增） | `python smalltools/bt/cycle_stats.py` |
| `d5_system.py` | D+5 正增长短线交易体系 —— 强势股缩量回调低吸。 | —（库模块） |
| `deep_final_bt.py` | 最终配置深度回测（2026-11-23）—— 所有已验证的改进叠加后的真实表现。 | `python smalltools/bt/deep_final_bt.py` |
| `dip_crossstar_stat.py` | 十字星分歧信号 四形态回溯（2008-01-02 ~ 数据末端） | `python smalltools/bt/dip_crossstar_stat.py` |
| `dip_rebound_pick.py` | 跌透反弹候选（1~3 日超短）—— 2026-10-29 | `python smalltools/bt/dip_rebound_pick.py` |
| `distribution_risk.py` | 拉高出货风险识别（2026-11-20）——选股/做T共用节点算法单一事实源。 | `python smalltools/bt/distribution_risk.py` |
| `distribution_risk_bt.py` | 拉高出货识别判据统计（2026-11-20）：急拉后哪些特征能区分"出货"vs"主升"。 | `python smalltools/bt/distribution_risk_bt.py` |
| `doc_backtest.py` | 股票功能参数实战分析 · 回溯验证（2026-10-12） | `python smalltools/bt/doc_backtest.py` |
| `drawdown_fit.py` | 兖矿能源 sh600188 回撤拟合（2020 起） | `python smalltools/bt/drawdown_fit.py` |
| `emotion_leader_bt.py` | 情绪龙头(中军)短线识别算法 + 2008 起分市场验证（2026-11-28）。 | `python smalltools/bt/emotion_leader_bt.py` |
| `etf_national_report.py` | 国家队（汇金）ETF 观测报告 —— 把 `_etf_share_flow.py` 的资产合成「结论 + 简明 CSV + 推送文案」。 | `python smalltools/bt/etf_national_report.py` |
| `exchange.py` | 成交可行性 + 交易成本模型 —— 出处：qlib `qlib/backtest/exchange.py :: Exchange` | —（库模块） |
| `exit_rules_bt.py` | 卖出规则大对比（2026-11-23）—— 回答"买入后怎么卖"。 | `python smalltools/bt/exit_rules_bt.py` |
| `factor_gate_backtest.py` | 技术因子闸门回溯验证（用户 2026-09-24 ①+②）： | `python smalltools/bt/factor_gate_backtest.py` |
| `factor_ic.py` | Alpha158 因子有效性体检（IC / RankIC / ICIR / 分层收益）——出处：Qlib | `python smalltools/bt/factor_ic.py` |
| `fail_mine_short.py` | 短线「选错票」特征挖掘 + 剔除规则验证（2026-11-03，问题2） | `python smalltools/bt/fail_mine_short.py` |
| `feature_gap.py` | 盈亏特征分离度对比：找出能区分 短线/中线 赢亏信号的候选因子。 | `python smalltools/bt/feature_gap.py` |
| `feature_mining.py` | 选股特征挖掘 —— 从历史台账反算「入选当时」的技术特征，找两类规律。 | `python smalltools/bt/feature_mining.py` |
| `fed_cycle_bt.py` | 美元加息周期 → 美股 / A 股 分阶段统计 + 绘图（2026-11-04） | `python smalltools/bt/fed_cycle_bt.py` |
| `find_flat_friday_bounce.py` | 找趋势平缓+缩量+周五(11-27)先反弹的票（2026-11-28 用户任务2）。 | `python smalltools/bt/find_flat_friday_bounce.py` |
| `first_limit_bt.py` | 首板（第一次涨停）后 D+1~D+5 实绩统计（2026-11-09 用户需求）。 | `python smalltools/bt/first_limit_bt.py` |
| `first_limit_gap_bt.py` | 首板/涨停「间隔多少个交易日」后连板概率最高？（2026-11-10 用户需求①） | `python smalltools/bt/first_limit_gap_bt.py` |
| `fit_driver.py` | 全量回溯拟合驱动（后台 detached 运行，小时级）： | —（库模块） |
| `fit_select_v2.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `fourier_cycle.py` | 傅里叶（谱分析 + 谐波外推）能不能预测趋势？—— 实证检验（2026-10-30）。 | `python smalltools/bt/fourier_cycle.py` |
| `full_cycle_backtest.py` | 多周期完整回溯 + 大盘状态矩阵拟合（无未来函数）。 | `python smalltools/bt/full_cycle_backtest.py` |
| `gap_t_study.py` | 开盘缺口 × 做T方向 实证（2026-09-25 新增，正式工具） | `python smalltools/bt/gap_t_study.py` |
| `gate_isolation_intraday.py` | 闸门隔离回测：generate_orders 的「趋势=下跌直接拦截」是否误杀日内形态票？（2026-10-25） | `python smalltools/bt/gate_isolation_intraday.py` |
| `huabao_bb_bt.py` | BB乖离率(BIAS6) = 乖离率BIAS(6) 规律验证（2026-11-21 最终定案）。 | `python smalltools/bt/huabao_bb_bt.py` |
| `index_bottom_study.py` | 指数见底信号实测扩展（2026-10-03）。 | `python smalltools/bt/index_bottom_study.py` |
| `inst_buy_backtest.py` | 临时回测（2026-09-17 用户质疑验证）： | —（库模块） |
| `intraday_pull_backtest.py` | 日内「低点被拉高 vs 一路拉低」超跌反弹概率回溯（2026-10-25） | `python smalltools/bt/intraday_pull_backtest.py` |
| `intraday_segment_stats.py` | 日内分时时段统计 | `python smalltools/bt/intraday_segment_stats.py` |
| `july2026_abc_bt.py` | 2026年7月暴跌 ABC 浪闸门回测（2026-11-20 用户问「有没有ABC买点/还是挂树上」）。 | `python smalltools/bt/july2026_abc_bt.py` |
| `keep_nodes_bt.py` | 不仓促删节点 回测（2026-11-28，任务3只读独立脚本）。 | `python smalltools/bt/keep_nodes_bt.py` |
| `left_low_bt.py` | 左侧「低点买入」短期利差概率统计（2026-10-29） | `python smalltools/bt/left_low_bt.py` |
| `long_full_bt.py` | 长线选股完整回测（2008-01 起，2026-11-30 新增）。 | `python smalltools/bt/long_full_bt.py` |
| `long_node_ablation.py` | 长线四相链 · 节点消融递归回测（2026-11-29 用户口径）。 | `python smalltools/bt/long_node_ablation.py` |
| `loss_vs_quality_bt.py` | 亏损 vs 绩优 超跌反弹差异统计（2026-11-03，问题1 方案②） | `python smalltools/bt/loss_vs_quality_bt.py` |
| `lowvol_obv_study.py` | 低波动股票OBV特征研究（2026-11-21）—— 上海银行 vs 瑞芯微。 | `python smalltools/bt/lowvol_obv_study.py` |
| `ma_stack_bt.py` | 均线多头排列（MA5>MA10>MA20>MA60）前向收益回测 —— 回答「选股是否该全部改成多头排列」。 | `python smalltools/bt/ma_stack_bt.py` |
| `merge_fit_export.py` | 自动合并 APK「📤 导出拟合」JSON 与现有 backtest_params.json → 合并版参数文件 | `python smalltools/bt/merge_fit_export.py` |
| `mid_node_ablation.py` | 中线三态链 · 节点消融递归回测（2026-11-29 用户口径）。 | `python smalltools/bt/mid_node_ablation.py` |
| `midcore_history_report.py` | 把 2008 起全历史持续上涨段扫描结论落盘到手册 §142 + SCRIPTS.md。 | `python smalltools/bt/midcore_history_report.py` |
| `midcore_report.py` | 阶段4：中军归因报告落盘（追加到 docs/量化统计与算法手册.md §141 + SCRIPTS.md）。 | `python smalltools/bt/midcore_report.py` |
| `midlong_res_bt.py` | 中长线信号稀疏优化回测（2026-11-26）。 | `python smalltools/bt/midlong_res_bt.py` |
| `multi_algo_bt.py` | 多算法统一回测 + 串联组合 + 亏本票挖掘（2026-11-28 用户口径）。 | `python smalltools/bt/multi_algo_bt.py` |
| `multiday_backtest.py` | 多日回测脚本：复刻 StockCheckPipeline.analyzeSnaps， | `python smalltools/bt/multiday_backtest.py` |
| `national_flow_fit.py` | 国家队/大基金持有进出 —— 回溯拟合（回答「按这个思路选到的股票，后期起飞的概率是多少」）。 | `python smalltools/bt/national_flow_fit.py` |
| `node_impact_bt.py` | 节点边际贡献消融（2026-11-28 用户确认删节点前逐个验证）。 | `python smalltools/bt/node_impact_bt.py` |
| `obv_plus_bt.py` | OBV 前提 + 正向补充 消融（2026-11-28 用户纠正后重做）。 | `python smalltools/bt/obv_plus_bt.py` |
| `obv_sector_bt.py` | 真实 OBV 谷拐买/峰拐卖 按板块分类回测（2026-11-28 用户质疑后）。 | `python smalltools/bt/obv_sector_bt.py` |
| `order_pos_gate_bt.py` | 订单层位置超买否决 A/B 对照（2026-12-01）。 | `python smalltools/bt/order_pos_gate_bt.py` |
| `payoff_winrate_pareto.py` | 盈亏比×胜率 帕累托前沿实验（2026-11-22）—— 回答"盈亏比4-5+胜率80%是否可能"。 | `python smalltools/bt/payoff_winrate_pareto.py` |
| `period_bt_2008.py` | 短/中/长线选股回测 2008 起（2026-11-26 用户任务3 定稿）。 | `python smalltools/bt/period_bt_2008.py` |
| `phase_ablation.py` | 四相链节点消融（2026-11-01）。 | `python smalltools/bt/phase_ablation.py` |
| `phase_attr.py` | 四相链 vs 三态链「逐节点归因」诊断（2026-11-01）。 | `python smalltools/bt/phase_attr.py` |
| `phase_gate_grid.py` | 四相闸门参数网格搜索（2026-11-01）。 | `python smalltools/bt/phase_gate_grid.py` |
| `phase_winrate_bt.py` | 四相 vs 三态「正确率 / 盈亏比」测量（2026-11-03，用户新口径）。 | `python smalltools/bt/phase_winrate_bt.py` |
| `portfolio_sim.py` | AutoTradePortfolioEngine 原型验证 | `python smalltools/bt/portfolio_sim.py` |
| `profit_analyze.py` | 对 7/1-8/13 四周期回测做补充诊断： | `python smalltools/bt/profit_analyze.py` |
| `profit_backtest.py` | 四周期盈利回测：用真实缓存日K，统计 2026-06-01 ~ 今（近3个月，2026-09-09 起窗口改自此日） | `python smalltools/bt/profit_backtest.py` |
| `psy_pos_bt.py` | 群体心理「位置×状态」系数 A/B 回测（2026-11-01）。 | `python smalltools/bt/psy_pos_bt.py` |
| `psych_factor_bt.py` | 群体心理学规则 → 选股增益 A/B 回测（2026-11-01，用户需求：攻震荡市胜率 + 把 | `python smalltools/bt/psych_factor_bt.py` |
| `pullback_gate_bt.py` | PULLBACK(趋势回踩)上的大盘闸门效果（2026-11-22）—— 验证用户判断"闸门针对中长线"。 | `python smalltools/bt/pullback_gate_bt.py` |
| `push_bt_d5.py` | 把「D+5 数据修正版」短线回溯结论推送到 push+ 与 APK。 | `python smalltools/bt/push_bt_d5.py` |
| `rebound_chase_bt.py` | 普涨大反弹的「次日追高开」代价（2026-11-05，配合 §37 连板统计）。 | `python smalltools/bt/rebound_chase_bt.py` |
| `rebound_since2008.py` | 2008起全池反弹段统计 + 中军技术特征（2026-11-29 任务1）。 | `python smalltools/bt/rebound_since2008.py` |
| `recent3_fit.py` | 最近 3 个月选股回测 + 拟合（2026-11-07）。 | `python smalltools/bt/recent3_fit.py` |
| `resonance_hold_vs_t.py` | 指标共振「做T vs 持有」回测（2026-11-16 用户需求）。 | `python smalltools/bt/resonance_hold_vs_t.py` |
| `resonance_timing_bt.py` | 买点共振「买入时效 + 保鲜期」回测（2026-11-17，用户需求2第一步）。 | `python smalltools/bt/resonance_timing_bt.py` |
| `response_fit.py` | 盘面应对 & 放量企稳二次确认 —— 1年/3年回溯拟合（2026-09-06）。 | `python smalltools/bt/response_fit.py` |
| `reversal_signal_bt.py` | 底部反转形态信号收益回测（2026-11-20）。 | `python smalltools/bt/reversal_signal_bt.py` |
| `score_layer_bt.py` | 题材/产业链打分校准（③ 上线前定论）+ 权重敏感性扫描。 | `python smalltools/bt/score_layer_bt.py` |
| `sector_flow_bt.py` | 板块资金流强度 → 未来收益 横截面回测（2026-11-08 新增）。 | `python smalltools/bt/sector_flow_bt.py` |
| `sector_forecast.py` | 主题板块位置回溯 + 未来收益预测（2026-11-04） | `python smalltools/bt/sector_forecast.py` |
| `sector_rotation_bt.py` | 板块轮动分析：周五(11-27)强势板块 + 低位板块（2026-11-28 用户任务2）。 | `python smalltools/bt/sector_rotation_bt.py` |
| `sector_rotation_gate_bt.py` | 板块轮动闸门（2026-11-22）—— 验证用户"大盘>板块>个股"。 | `python smalltools/bt/sector_rotation_gate_bt.py` |
| `select_t_combo_bt.py` | 共振选股 + 持仓做T 组合回测（2026-11-20 用户「大回测看效果」）。 | `python smalltools/bt/select_t_combo_bt.py` |
| `selection_paradigm_bt.py` | 选股范式A/B/C回测（2026-11-22）—— 原始思路 vs 新加权 vs 纯新思路。 | `python smalltools/bt/selection_paradigm_bt.py` |
| `short_gate_bt.py` | 回测：短线要不要 pass>=5 / L1放量确认 / L2资金净流入 闸门（2026-11-27 用户任务4）。 | `python smalltools/bt/short_gate_bt.py` |
| `slope_position_bt.py` | 「K 线走平/破位 → 该降多少仓」与「大盘按板块选基准指数」回测（2026-11-14）。 | `python smalltools/bt/slope_position_bt.py` |
| `sort_policy_bt.py` | 排序策略 A/B/C 回测（2026-11-20 用户「数据说话，哪个优先正确」）。 | `python smalltools/bt/sort_policy_bt.py` |
| `ssa_regime_bt.py` | SSA(trend+cycle) 判 regime：趋势段持股 vs 震荡段做T —— 实证（2026-10-30）。 | `python smalltools/bt/ssa_regime_bt.py` |
| `streak_board_bt.py` | 连板 1/2/3/4+ 板细分回测（2026-11-07 用户口径）。 | `python smalltools/bt/streak_board_bt.py` |
| `streak_rebound_bt.py` | 连跌8天+缩量 / 连跌9天 之后若出现「弱反弹」（首根阳线涨幅<=1.5%）的后续走势统计。 | `python smalltools/bt/streak_rebound_bt.py` |
| `strong_pattern.py` | 强势票启动特征扫描（PC 单一事实源，与 APK `LimitLeaderRank.patternScore` 同式） | `python smalltools/bt/strong_pattern.py` |
| `super_holder_backtest.py` | ★超级权限（level=0）两档口径对比回测（2026-09-19 用户需求）。 | `python smalltools/bt/super_holder_backtest.py` |
| `swap_gate_bt.py` | 「不做腾笼换鸟」思路的对照回测（2026-11-10 用户需求③，只评估不改生产）。 | `python smalltools/bt/swap_gate_bt.py` |
| `t_avg_pred.py` | 交易日均价(VWAP代理)预测 + 均价上下做T + 量化V/倒V 收割（2026-10-14 新增） | `python smalltools/bt/t_avg_pred.py` |
| `tail_ultra_backtest.py` | 尾盘战法 walk-forward 回溯验证 —— 2026-09-20 用户需求。 | `python smalltools/bt/tail_ultra_backtest.py` |
| `tech_signal_weight_fit.py` | tech_signal_weight_fit.py —— 「指标」页 7 信号权重拟合（2026-11-06） | `python smalltools/bt/tech_signal_weight_fit.py` |
| `ttrade_walk_forward.py` | 做T/反T 信号参数 walk-forward 拟合（2023-08-15 ~ 2026-08-15） | `python smalltools/bt/ttrade_walk_forward.py` |
| `turning_point_bt.py` | 「左侧变右侧」买点验证（2026-11-24 用户核心质疑）。 | `python smalltools/bt/turning_point_bt.py` |
| `usecase_bt_accuracy.py` | 最新 XML usecase 回测（三周期 + 基金）→ 正确率归档 + 与历史对比（2026-10-25 新增） | `python smalltools/bt/usecase_bt_accuracy.py` |
| `user_timing_combo_bt.py` | 用户规律综合择时验证（2026-11-21）：清仓信号 vs 买入信号的 effectiveness。 | `python smalltools/bt/user_timing_combo_bt.py` |
| `walk_forward.py` | 三年期 walk-forward 月度滚动回溯 + 拟合（2023-08-15 ~ 2026-08-15） | `python smalltools/bt/walk_forward.py` |
| `walk_forward_2020.py` | 2020 起点全量 walk-forward 回溯拟合（离线，无未来函数）。 | `python smalltools/bt/walk_forward_2020.py` |
| `wave_full_flow_bt.py` | 完整Wave流程回测（2026-11-22）—— 严格按用户四步口径。 | `python smalltools/bt/wave_full_flow_bt.py` |
| `wave_group_fit.py` | Wave分组参数拟合（2026-11-22）—— 每个走势组/板块组拟合专属最佳参数。 | `python smalltools/bt/wave_group_fit.py` |
| `wave_turn_compare.py` | wave共振 × BB/OBV拐头 三方对比（2026-11-25 用户要求）。 | —（库模块） |
| `wave_with_turn.py` | wave共振叠加 BB/OBV 拐头(像扫描股票池)的回测对比。 | —（库模块） |
| `wave_with_turn2.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `wbo_managed_bt.py` | 生产短线链（WBO）事件驱动回测：每日盯盘卖出 + 大盘/个股强度入场闸（2008 起）。 | `python smalltools/bt/wbo_managed_bt.py` |
| `wbo_t_bt.py` | 高息底仓 + WR/BB/OBV/ATR 综合做T 回测 v2（2026-11-27）。 | `python smalltools/bt/wbo_t_bt.py` |
| `with23_backtest.py` | 2+3 效果对比回测（PC 端）： | `python smalltools/bt/with23_backtest.py` |
| `year_backtest.py` | 一年回溯 + 参数拟合：中线 / 长线选股营收率统计（无未来函数）。 | `python smalltools/bt/year_backtest.py` |
