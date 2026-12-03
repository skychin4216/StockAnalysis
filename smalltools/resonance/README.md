# `smalltools/resonance` — 信号共振

买卖点聚类、强度分级、共振闸门与执行、共振回测

- 脚本数：**19**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `resonance_ambush.py` | 强共振「埋伏」扫描（PC 端，与 APK ResonanceAmbushKit 同口径；2026-11-16）。 | `python smalltools/resonance/resonance_ambush.py` |
| `resonance_bt.py` | 共振→收益 回测（全市场参考统计，2026-11-15）。 | `python smalltools/resonance/resonance_bt.py` |
| `resonance_config.py` | 共振交易配置（2026-11-18）——PC exe GUI 可改的实盘参数单一事实源。 | `python smalltools/resonance/resonance_config.py` |
| `resonance_dedupe_ab.py` | 同族摆动指标去重 A/B 回测（2026-11-20，参考外部文档「多指标共振买卖点体系」）。 | `python smalltools/resonance/resonance_dedupe_ab.py` |
| `resonance_engine_bt.py` | 共振信号（忠实移植 APK TechSignalEngine）全市场回测（2026-11-15）。 | `python smalltools/resonance/resonance_engine_bt.py` |
| `resonance_executor.py` | 共振交易·真实下单执行器（2026-11-18 用户：「上面的思路应用到真实下单里」）。 | `python smalltools/resonance/resonance_executor.py` |
| `resonance_gate.py` | 个股「买点共振状态」闸（2026-11-17 用户需求，双端统一单一事实源）。 | `python smalltools/resonance/resonance_gate.py` |
| `resonance_order.py` | 共振买点·动态挂单决策（2026-11-18 用户需求）——两手准备，按实时趋势选低吸/中档。 | `python smalltools/resonance/resonance_order.py` |
| `resonance_order_bt.py` | 动态挂单策略全池回测（2026-11-18）——验证「有效性过滤 + 动态挂单 + 等卖共振」闭环。 | `python smalltools/resonance/resonance_order_bt.py` |
| `resonance_pipeline_bt.py` | 共振闸位置 x regime A/B 回测（2026-11-17 用户需求2）。 | `python smalltools/resonance/resonance_pipeline_bt.py` |
| `resonance_pnl_method.py` | 共振交易「收益口径」对比分析（2026-11-18 用户要求先分析后决定）。 | `python smalltools/resonance/resonance_pnl_method.py` |
| `resonance_pool.py` | 股池四页候选来源（2026-11-18 用户需求）——共振埋伏/交易优先从这些票里选。 | `python smalltools/resonance/resonance_pool.py` |
| `resonance_quality.py` | 共振候选「趋势 + 基本面」综合评分（2026-11-18 用户需求）——只做一只票时选最优。 | `python smalltools/resonance/resonance_quality.py` |
| `resonance_range.py` | 共振买点·次日低吸区间预测（2026-11-18 用户需求）——把「做T区间预测」思路复用到共振建仓。 | `python smalltools/resonance/resonance_range.py` |
| `resonance_recent_retro.py` | 回溯最近共振埋伏信号的 D+1~D+5 收益（2026-11-26 用户任务6）。 | —（库模块） |
| `resonance_short_bt.py` | 共振短线选股回测（2026-11-17 用户需求）——「只用共振信号买卖」能否盈利。 | `python smalltools/resonance/resonance_short_bt.py` |
| `resonance_signals.py` | 共振信号算法单一事实源（2026-11-19 从已删除的 _watch_resonance_buy.py 拆出）。 | —（库模块） |
| `resonance_trade.py` | 共振交易算法单一事实源（2026-11-18 用户纠正后重写）——解决 4 个根本问题。 | `python smalltools/resonance/resonance_trade.py` |
| `resonance_trend_filter_ab.py` | 共振买点「下跌趋势过滤」A/B 回测（2026-11-20）。 | `python smalltools/resonance/resonance_trend_filter_ab.py` |
