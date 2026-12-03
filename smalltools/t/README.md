# `smalltools/t` — 做T

区间、决策、仓位建议、计划文本、台账与做T 回测

- 脚本数：**26**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `cmd_tplan_trim.py` | 「生成做T计划」远程命令的封装：先做T计划，再顺带跑减仓/加仓决策。 | `python smalltools/t/cmd_tplan_trim.py` |
| `dynamic_sell.py` | 动态卖出价引擎（用户 2026-09-24 ②） | `python smalltools/t/dynamic_sell.py` |
| `t_batch_bt.py` | 中长线底仓 + 每日分批做T 回测（2026-11-26 用户定稿）。 | `python smalltools/t/t_batch_bt.py` |
| `t_decision.py` | 做T（T+0 日内回转）开盘决策引擎 —— 实证驱动版（2026-09-25 新增） | `python smalltools/t/t_decision.py` |
| `t_direction_gate.py` | 做T方向闸门（2026-11-27 用户定稿，参考三份手册 + 持仓管理/日内做T策略_BB_OBV_WR_KDJ.md）。 | `python smalltools/t/t_direction_gate.py` |
| `t_fuse_bt.py` | 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。 | `python smalltools/t/t_fuse_bt.py` |
| `t_intraday_bt.py` | 日内回归带做T 回测（分钟/tick 级）—— 算法单一事实源在 PC(smalltools)。 | `python smalltools/t/t_intraday_bt.py` |
| `t_intraday_stats.py` | 做T 日内时间分布统计：某票「大概什么时间被拉低 / 多久被拉高 / 高点和低点在哪个时间区域」。 | `python smalltools/t/t_intraday_stats.py` |
| `t_ledger.py` | 做T 买卖点台账 + XY 点状态图（2026-09-25 新增） | `python smalltools/t/t_ledger.py` |
| `t_manual_gate.py` | 做T作战手册口径闸（2026-11-21）—— 依据《做T作战手册》§四~§五。 | `python smalltools/t/t_manual_gate.py` |
| `t_overlay_bt.py` | 做T方向叠加层回测（2026-10-07 ③）。 | `python smalltools/t/t_overlay_bt.py` |
| `t_plan_signal.py` | 盘前做T挂单计划（2026-11-27 回测定稿，正期望组合）。 | `python smalltools/t/t_plan_signal.py` |
| `t_plan_text.py` | 持仓做T计划正文渲染（2026-10-31 新建）。 | `python smalltools/t/t_plan_text.py` |
| `t_position.py` | 做T「仓位建议」层（2026-11-02 新建，用户需求①②）。 | `python smalltools/t/t_position.py` |
| `t_position_gate.py` | 做T 低吸「位置拐点闸」（2026-12-01，PC 单一事实源；APK Kotlin 镜像同式）。 | —（库模块） |
| `t_position_gate_bt.py` | 位置拐点闸 A/B 对照回测（2026-12-01）。 | `python smalltools/t/t_position_gate_bt.py` |
| `t_range.py` | 做T 次日交易范围预测 + 早盘情绪修正（2026-09-25 新增） | `python smalltools/t/t_range.py` |
| `t_range_audit.py` | 做T 区间预测口径审计（2026-10-18） | `python smalltools/t/t_range_audit.py` |
| `t_replay_bt.py` | 做T 决策历史重放回测（2026-11-15）—— 验证 decide 闸 + _t_position 减仓加仓 的精准/盈亏比。 | `python smalltools/t/t_replay_bt.py` |
| `t_research_bt.py` | 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。 | `python smalltools/t/t_research_bt.py` |
| `t_resonance.py` | 做T 强共振闸（区分 买共振 / 卖共振）—— 回答用户「强共振才触发做T」需求（2026-11-15）。 | `python smalltools/t/t_resonance.py` |
| `t_scale_grid.py` | 做T合成 INST_SCALE 网格搜索（2026-10-07 新增）。 | `python smalltools/t/t_scale_grid.py` |
| `t_sim_bt.py` | 持仓做T成本下降回测（2026-10-14 新增）。 | `python smalltools/t/t_sim_bt.py` |
| `t_trade_backtest.py` | 做T定性引擎（_t_trade_usecase）历史回测（2026-10-07 新增）。 | `python smalltools/t/t_trade_backtest.py` |
| `t_trade_usecase.py` | PC 端做T定性引擎（2026-10-07 移植自 APK TTradePipelineNodes.kt / TInstIntentNode / TSign | `python smalltools/t/t_trade_usecase.py` |
| `tt_gap.py` | 开盘跳空缺口做T信号算法(tt_gap)（2026-10-21 整合）。 | `python smalltools/t/tt_gap.py` |
