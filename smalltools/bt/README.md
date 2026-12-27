# `smalltools/bt` — 回测与拟合大本营

一次性结论脚本（AB/网格/前向收益/特征挖掘），命名按主题，结论落 docs 手册

- 脚本数：**36**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `breadth_t_direction_ab.py` | 市场宽度×做T方向 A/B（2010-2026，841只，日线近似；冰点/偏冷正T超额为正，沸点无优势）→ `data/stats_archive/breadth_t_direction_ab.json` | `python smalltools/bt/breadth_t_direction_ab.py` |
| `agent_score_backtest.py` | 回测：Agent 打分接入下单排序 是否正向 + 三档 pipeline（深度/专家/智能体）对比。 | `python smalltools/bt/agent_score_backtest.py` |
| `backtest5d.py` | 近 N 个交易日回测：**把「主力在场」这个维度拿去验证**。 | `python smalltools/bt/backtest5d.py` |
| `board_pos_gate.py` | 板块位置闸（2026-11-08，用户口径「砍掉就砍掉」）。 | `python smalltools/bt/board_pos_gate.py` |
| `bt_2020.py` | 2008→今 全覆盖 walk-forward 回溯拟合（v2026-09-27；--start 可覆盖起点） | `python smalltools/bt/bt_2020.py` |
| `bt_2020_llm_hook.py` | bt_2020.py 的 (c) 真实 LLM 精选可插拔钩子。 | —（库模块） |
| `channel_weave_bt.py` | 通道分桶 | `python smalltools/bt/channel_weave_bt.py` |
| `consensus_bt.py` | 共识闸门验证（① 落地效果量化）：用多个「独立规则选择器」模拟多 agent 共识。 | `python smalltools/bt/consensus_bt.py` |
| `dip_crossstar_stat.py` | 十字星分歧信号 四形态回溯（2008-01-02 ~ 数据末端） | `python smalltools/bt/dip_crossstar_stat.py` |
| `distribution_risk.py` | 拉高出货风险识别（2026-11-20）——选股/做T共用节点算法单一事实源。 | `python smalltools/bt/distribution_risk.py` |
| `exchange.py` | 成交可行性 + 交易成本模型 —— 出处：qlib `qlib/backtest/exchange.py :: Exchange` | —（库模块） |
| `factor_ic.py` | Alpha158 因子有效性体检（IC / RankIC / ICIR / 分层收益）——出处：Qlib | `python smalltools/bt/factor_ic.py` |
| `feature_mining.py` | 选股特征挖掘 —— 从历史台账反算「入选当时」的技术特征，找两类规律。 | `python smalltools/bt/feature_mining.py` |
| `four_index_stat.py` | 短线正确率 × 四大指数（上证/科创50/创业板/深证成指）状态分桶，2026-12-13 定 `four_index_gate` 阈值的依据。 | `python smalltools/bt/four_index_stat.py` |
| `gap_t_study.py` | 开盘缺口 × 做T方向 实证（2026-09-25 新增，正式工具） | `python smalltools/bt/gap_t_study.py` |
| `gate_isolation_intraday.py` | 闸门隔离回测：generate_orders 的「趋势=下跌直接拦截」是否误杀日内形态票？（2026-10-25） | `python smalltools/bt/gate_isolation_intraday.py` |
| `intraday_pull_backtest.py` | 日内「低点被拉高 vs 一路拉低」超跌反弹概率回溯（2026-10-25） | `python smalltools/bt/intraday_pull_backtest.py` |
| `loss_attribution.py` | **「选到跌的票」归因**：逐笔归因（大盘三态/上证20日/四大指数方向/板块20日/个股pos60），分周期 + 交叉表 + 变量区分度排行（2026-12-15，手册 §189.1）。 | `python smalltools/bt/loss_attribution.py --partial data/backtest/accuracy/_partial_2026-12-15_merged_all_2008.jsonl` |
| `wbo_pos60_gate_bt.py` | 短线「信号日贴顶闸」**信号级** A/B（阈值网格 65/70/75/85，2026-12-15，手册 §189.2）。 | `python smalltools/bt/wbo_pos60_gate_bt.py --limit 400 --thr 75` |
| `keep_nodes_bt.py` | 不仓促删节点 回测（2026-11-28，任务3只读独立脚本）。 | `python smalltools/bt/keep_nodes_bt.py` |
| `left_low_bt.py` | 左侧「低点买入」短期利差概率统计（2026-10-29） | `python smalltools/bt/left_low_bt.py` |
| `long_full_bt.py` | 长线选股完整回测（2008-01 起，2026-11-30 新增）。 | `python smalltools/bt/long_full_bt.py` |
| `ma_stack_bt.py` | 均线多头排列（MA5>MA10>MA20>MA60）前向收益回测 —— 回答「选股是否该全部改成多头排列」。 | `python smalltools/bt/ma_stack_bt.py` |
| `multi_algo_bt.py` | 多算法统一回测 + 串联组合 + 亏本票挖掘（2026-11-28 用户口径）。 | `python smalltools/bt/multi_algo_bt.py` |
| `obv_plus_bt.py` | OBV 前提 + 正向补充 消融（2026-11-28 用户纠正后重做）。 | `python smalltools/bt/obv_plus_bt.py` |
| `order_pos_gate_bt.py` | 订单层位置超买否决 A/B 对照（2026-12-01）。 | `python smalltools/bt/order_pos_gate_bt.py` |
| `phase_attr.py` | 四相链 vs 三态链「逐节点归因」诊断（2026-11-01）。 | `python smalltools/bt/phase_attr.py` |
| `profit_backtest.py` | 四周期盈利回测：用真实缓存日K，统计 2026-06-01 ~ 今（近3个月，2026-09-09 起窗口改自此日） | `python smalltools/bt/profit_backtest.py` |
| `psy_pos_bt.py` | 群体心理「位置×状态」系数 A/B 回测（2026-11-01）。 | `python smalltools/bt/psy_pos_bt.py` |
| `resonance_timing_bt.py` | 买点共振「买入时效 + 保鲜期」回测（2026-11-17，用户需求2第一步）。 | `python smalltools/bt/resonance_timing_bt.py` |
| `self_optimizer.py` | **回测自分析 + 自动寻优引擎（2026-12-16，手册 §190）**：诊断 → 假设生成 → **组合级**网格搜索 → 贪心迭代 → 落盘。三条硬纪律：组合级（生产同款 scan_short + top5 重排，防选择效应）/ 双口径同向（收盘 fwd5 与峰值 peak5 同时改善）/ 不删票不加负增量；另加**分段稳健 + 年度一致性 + 单年主导**三道防过拟合门槛。**只输出建议，不改生产**。 | `python smalltools/bt/self_optimizer.py --start 2008-01-01 --step 10` / `--from-json data/stats/self_optimizer.json`（复用已采集 rows 离线重搜） |
| `slope_position_bt.py` | 「K 线走平/破位 → 该降多少仓」与「大盘按板块选基准指数」回测（2026-11-14）。 | `python smalltools/bt/slope_position_bt.py` |
| `t_avg_pred.py` | 交易日均价(VWAP代理)预测 + 均价上下做T + 量化V/倒V 收割（2026-10-14 新增） | `python smalltools/bt/t_avg_pred.py` |
| `t_buy_point_ab.py` | 做T × 三类买点 A/B（2026-12-26，手册 §257）：满仓滚动(有卖必买回) vs 分仓滚动、预检准入对照、三类买点分桶，落 `data/stats_archive/t_buy_point_ab.json`。 | `python smalltools/bt/t_buy_point_ab.py` |
| `t_full_roll_defer_bt.py` | 满仓滚动「尾盘放弃买回 + 次日/后续低点补回」阈值网格回测（2026-12-26，手册 §257.5）：认错买回 vs 尾盘放弃 vs 日内放弃，落 `data/stats_archive/t_full_roll_defer_bt.json`。 | `python smalltools/bt/t_full_roll_defer_bt.py` |
| `limit_trend_d1_d5_bt.py` | 涨停强趋势 D+1~D+5 盈利概率专项回测（2026-12-26，手册 §257.6）：信号日收盘 / 次日开盘两种入场，逐日胜率与「任一 D 盈利」概率，落 `data/stats_archive/limit_trend_d1_d5_bt.json`。 | `python smalltools/bt/limit_trend_d1_d5_bt.py --start 2023-01-01` |
| `gate_isolation_ab.py` | 短中线回落的闸门隔离归因（2026-12-26，手册 §257.7）：`PICK_QUALITY_GATE` / `WBO_RES_REQUIRE` / `SHORT_IDX_GATE` / 三类买点逐项开关 A/B，落 `data/stats_archive/gate_isolation_ab.json`。 | `python smalltools/bt/gate_isolation_ab.py` |
| `right_confirm_bt.py` | 三类买点右侧入场确认 A/B 形态回测 + 满仓滚动自适应放弃阈值分档表（2026-12-27，手册 §257.8），落 `data/stats_archive/right_confirm_bt.json`。 | `python smalltools/bt/right_confirm_bt.py` |
| `t_exit_guard_bt.py` | 短T出场「防误卖」A/B：BASELINE(+1%/3% 分档+1.5% 回撤) vs 龙头/强趋势/wave 刚启动豁免（2026-12-08） | `python smalltools/bt/t_exit_guard_bt.py [--days 500 --offset 0]` |
| `t_exit_portfolio_bt.py` | 短T出场「四层递进」第2/3层：**组合级 A/B**（真实资金/仓位/流动性约束 + 一字板卖不掉，逐日盯市净值曲线）+ **分层选参**（大盘三态×β档×龙头强趋势，样本内选参→样本外检验）。双口径输出：受约束（真实组合）/ 无约束（所有信号都成交，臂之间可比）。手册 §193。 | `python smalltools/bt/t_exit_portfolio_bt.py [--days 500 --offset 0]` |
| `usecase_bt_accuracy.py` | 最新 XML usecase 回测（三周期 + 基金）→ 正确率归档 + 与历史对比（2026-10-25 新增） | `python smalltools/bt/usecase_bt_accuracy.py` |
| `t_588170_dynamic_switch.py` | 588170 做T动态切换（2026-12-27，手册 §258）：按 T-1+缺口每日一档，复算 5 个候选档位 + 反T高胜率负净利归因 + 动态A/B/C 组合，落 `data/stats_archive/t_588170_dynamic_switch.json`。 | `python smalltools/bt/t_588170_dynamic_switch.py` |
| `t_588170_expired_audit.py` | 588170 反T 73 笔超时/卖飞逐笔归因（2026-12-27，手册 §259）：卖点是否当日高点、高点后回落幅度/时点、大盘齐涨/科创强占比、现行 +0.5% 认错买回对照，落 `data/stats_archive/t_588170_expired_audit.json`。 | `python smalltools/bt/t_588170_expired_audit.py` |
