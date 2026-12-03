# `smalltools/bt` — 回测与拟合大本营

一次性结论脚本（AB/网格/前向收益/特征挖掘），命名按主题，结论落 docs 手册

- 脚本数：**77**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `agent_score_backtest.py` | 回测：Agent 打分接入下单排序 是否正向 + 三档 pipeline（深度/专家/智能体）对比。 | `python smalltools/bt/agent_score_backtest.py` |
| `ambush_real_bt.py` | 用真实 _resonance_ambush.json 的埋伏信号，算 D+1~D+5 最高价相对信号日收盘收益。 | —（库模块） |
| `archetype_bt.py` | 分类专属引擎回测验证（2026-11-21 阶段4）—— 必须优于默认才采纳。 | `python smalltools/bt/archetype_bt.py` |
| `atr_stop_backtest.py` | ATR 波动率止损回溯（用户 2026-09-24 ③）： | `python smalltools/bt/atr_stop_backtest.py` |
| `backtest5d.py` | 近 N 个交易日回测：**把「主力在场」这个维度拿去验证**。 | `python smalltools/bt/backtest5d.py` |
| `bb_family_bt.py` | BB家族三信号统计验证（2026-11-21）——依据《BB指标全解手册》。 | `python smalltools/bt/bb_family_bt.py` |
| `board_pos_gate.py` | 板块位置闸（2026-11-08，用户口径「砍掉就砍掉」）。 | `python smalltools/bt/board_pos_gate.py` |
| `bt_2020.py` | 2008→今 全覆盖 walk-forward 回溯拟合（v2026-09-27；--start 可覆盖起点） | `python smalltools/bt/bt_2020.py` |
| `bt_2020_llm_hook.py` | bt_2020.py 的 (c) 真实 LLM 精选可插拔钩子。 | —（库模块） |
| `bt_failcases.py` | 失败 case 根因分析（2026-10-01）。 | `python smalltools/bt/bt_failcases.py` |
| `bt_regression_select.py` | 选股改动回溯验证（2026-11-19）：验证删除板块轮动/预备队/关注池脚本后 | —（库模块） |
| `capital_backtest.py` | 真实资金回测（2015至今）—— 生产口径 + 最多3只持仓 + 信号互斥。 | `python smalltools/bt/capital_backtest.py` |
| `channel_weave_bt.py` | 通道分桶 | `python smalltools/bt/channel_weave_bt.py` |
| `consensus_bt.py` | 共识闸门验证（① 落地效果量化）：用多个「独立规则选择器」模拟多 agent 共识。 | `python smalltools/bt/consensus_bt.py` |
| `core_pick_bt.py` | core.algorithms(quant_pick) 与 线上选股逻辑(DAG 技术闸) 历史回溯对比。 | `python smalltools/bt/core_pick_bt.py` |
| `crash_bottom_accuracy.py` | 暴跌起点 / 见底信号 准确率实测（2026-10-03，v2 加入九转与连跌+不新低） | `python smalltools/bt/crash_bottom_accuracy.py` |
| `deep_final_bt.py` | 最终配置深度回测（2026-11-23）—— 所有已验证的改进叠加后的真实表现。 | `python smalltools/bt/deep_final_bt.py` |
| `dip_crossstar_stat.py` | 十字星分歧信号 四形态回溯（2008-01-02 ~ 数据末端） | `python smalltools/bt/dip_crossstar_stat.py` |
| `distribution_risk.py` | 拉高出货风险识别（2026-11-20）——选股/做T共用节点算法单一事实源。 | `python smalltools/bt/distribution_risk.py` |
| `distribution_risk_bt.py` | 拉高出货识别判据统计（2026-11-20）：急拉后哪些特征能区分"出货"vs"主升"。 | `python smalltools/bt/distribution_risk_bt.py` |
| `exchange.py` | 成交可行性 + 交易成本模型 —— 出处：qlib `qlib/backtest/exchange.py :: Exchange` | —（库模块） |
| `exit_rules_bt.py` | 卖出规则大对比（2026-11-23）—— 回答"买入后怎么卖"。 | `python smalltools/bt/exit_rules_bt.py` |
| `factor_gate_backtest.py` | 技术因子闸门回溯验证（用户 2026-09-24 ①+②）： | `python smalltools/bt/factor_gate_backtest.py` |
| `factor_ic.py` | Alpha158 因子有效性体检（IC / RankIC / ICIR / 分层收益）——出处：Qlib | `python smalltools/bt/factor_ic.py` |
| `fail_mine_short.py` | 短线「选错票」特征挖掘 + 剔除规则验证（2026-11-03，问题2） | `python smalltools/bt/fail_mine_short.py` |
| `feature_gap.py` | 盈亏特征分离度对比：找出能区分 短线/中线 赢亏信号的候选因子。 | `python smalltools/bt/feature_gap.py` |
| `feature_mining.py` | 选股特征挖掘 —— 从历史台账反算「入选当时」的技术特征，找两类规律。 | `python smalltools/bt/feature_mining.py` |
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
| `lowvol_obv_study.py` | 低波动股票OBV特征研究（2026-11-21）—— 上海银行 vs 瑞芯微。 | `python smalltools/bt/lowvol_obv_study.py` |
| `ma_stack_bt.py` | 均线多头排列（MA5>MA10>MA20>MA60）前向收益回测 —— 回答「选股是否该全部改成多头排列」。 | `python smalltools/bt/ma_stack_bt.py` |
| `midlong_res_bt.py` | 中长线信号稀疏优化回测（2026-11-26）。 | `python smalltools/bt/midlong_res_bt.py` |
| `multi_algo_bt.py` | 多算法统一回测 + 串联组合 + 亏本票挖掘（2026-11-28 用户口径）。 | `python smalltools/bt/multi_algo_bt.py` |
| `multiday_backtest.py` | 多日回测脚本：复刻 StockCheckPipeline.analyzeSnaps， | `python smalltools/bt/multiday_backtest.py` |
| `node_impact_bt.py` | 节点边际贡献消融（2026-11-28 用户确认删节点前逐个验证）。 | `python smalltools/bt/node_impact_bt.py` |
| `obv_plus_bt.py` | OBV 前提 + 正向补充 消融（2026-11-28 用户纠正后重做）。 | `python smalltools/bt/obv_plus_bt.py` |
| `order_pos_gate_bt.py` | 订单层位置超买否决 A/B 对照（2026-12-01）。 | `python smalltools/bt/order_pos_gate_bt.py` |
| `payoff_winrate_pareto.py` | 盈亏比×胜率 帕累托前沿实验（2026-11-22）—— 回答"盈亏比4-5+胜率80%是否可能"。 | `python smalltools/bt/payoff_winrate_pareto.py` |
| `period_bt_2008.py` | 短/中/长线选股回测 2008 起（2026-11-26 用户任务3 定稿）。 | `python smalltools/bt/period_bt_2008.py` |
| `phase_attr.py` | 四相链 vs 三态链「逐节点归因」诊断（2026-11-01）。 | `python smalltools/bt/phase_attr.py` |
| `phase_winrate_bt.py` | 四相 vs 三态「正确率 / 盈亏比」测量（2026-11-03，用户新口径）。 | `python smalltools/bt/phase_winrate_bt.py` |
| `portfolio_sim.py` | AutoTradePortfolioEngine 原型验证 | `python smalltools/bt/portfolio_sim.py` |
| `profit_analyze.py` | 对 7/1-8/13 四周期回测做补充诊断： | `python smalltools/bt/profit_analyze.py` |
| `profit_backtest.py` | 四周期盈利回测：用真实缓存日K，统计 2026-06-01 ~ 今（近3个月，2026-09-09 起窗口改自此日） | `python smalltools/bt/profit_backtest.py` |
| `psy_pos_bt.py` | 群体心理「位置×状态」系数 A/B 回测（2026-11-01）。 | `python smalltools/bt/psy_pos_bt.py` |
| `psych_factor_bt.py` | 群体心理学规则 → 选股增益 A/B 回测（2026-11-01，用户需求：攻震荡市胜率 + 把 | `python smalltools/bt/psych_factor_bt.py` |
| `pullback_gate_bt.py` | PULLBACK(趋势回踩)上的大盘闸门效果（2026-11-22）—— 验证用户判断"闸门针对中长线"。 | `python smalltools/bt/pullback_gate_bt.py` |
| `resonance_timing_bt.py` | 买点共振「买入时效 + 保鲜期」回测（2026-11-17，用户需求2第一步）。 | `python smalltools/bt/resonance_timing_bt.py` |
| `reversal_signal_bt.py` | 底部反转形态信号收益回测（2026-11-20）。 | `python smalltools/bt/reversal_signal_bt.py` |
| `score_layer_bt.py` | 题材/产业链打分校准（③ 上线前定论）+ 权重敏感性扫描。 | `python smalltools/bt/score_layer_bt.py` |
| `select_t_combo_bt.py` | 共振选股 + 持仓做T 组合回测（2026-11-20 用户「大回测看效果」）。 | `python smalltools/bt/select_t_combo_bt.py` |
| `selection_paradigm_bt.py` | 选股范式A/B/C回测（2026-11-22）—— 原始思路 vs 新加权 vs 纯新思路。 | `python smalltools/bt/selection_paradigm_bt.py` |
| `short_gate_bt.py` | 回测：短线要不要 pass>=5 / L1放量确认 / L2资金净流入 闸门（2026-11-27 用户任务4）。 | `python smalltools/bt/short_gate_bt.py` |
| `slope_position_bt.py` | 「K 线走平/破位 → 该降多少仓」与「大盘按板块选基准指数」回测（2026-11-14）。 | `python smalltools/bt/slope_position_bt.py` |
| `sort_policy_bt.py` | 排序策略 A/B/C 回测（2026-11-20 用户「数据说话，哪个优先正确」）。 | `python smalltools/bt/sort_policy_bt.py` |
| `swap_gate_bt.py` | 「不做腾笼换鸟」思路的对照回测（2026-11-10 用户需求③，只评估不改生产）。 | `python smalltools/bt/swap_gate_bt.py` |
| `t_avg_pred.py` | 交易日均价(VWAP代理)预测 + 均价上下做T + 量化V/倒V 收割（2026-10-14 新增） | `python smalltools/bt/t_avg_pred.py` |
| `tail_ultra_backtest.py` | 尾盘战法 walk-forward 回溯验证 —— 2026-09-20 用户需求。 | `python smalltools/bt/tail_ultra_backtest.py` |
| `turning_point_bt.py` | 「左侧变右侧」买点验证（2026-11-24 用户核心质疑）。 | `python smalltools/bt/turning_point_bt.py` |
| `usecase_bt_accuracy.py` | 最新 XML usecase 回测（三周期 + 基金）→ 正确率归档 + 与历史对比（2026-10-25 新增） | `python smalltools/bt/usecase_bt_accuracy.py` |
| `user_timing_combo_bt.py` | 用户规律综合择时验证（2026-11-21）：清仓信号 vs 买入信号的 effectiveness。 | `python smalltools/bt/user_timing_combo_bt.py` |
| `wave_full_flow_bt.py` | 完整Wave流程回测（2026-11-22）—— 严格按用户四步口径。 | `python smalltools/bt/wave_full_flow_bt.py` |
| `wave_with_turn.py` | wave共振叠加 BB/OBV 拐头(像扫描股票池)的回测对比。 | —（库模块） |
| `wave_with_turn2.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `wbo_managed_bt.py` | 生产短线链（WBO）事件驱动回测：每日盯盘卖出 + 大盘/个股强度入场闸（2008 起）。 | `python smalltools/bt/wbo_managed_bt.py` |
| `wbo_t_bt.py` | 高息底仓 + WR/BB/OBV/ATR 综合做T 回测 v2（2026-11-27）。 | `python smalltools/bt/wbo_t_bt.py` |
| `with23_backtest.py` | 2+3 效果对比回测（PC 端）： | `python smalltools/bt/with23_backtest.py` |
| `year_backtest.py` | 一年回溯 + 参数拟合：中线 / 长线选股营收率统计（无未来函数）。 | `python smalltools/bt/year_backtest.py` |
