# `smalltools/backtest` — 选股回测引擎

抄底/主力/广莫等 DAG 回测的可复用引擎与专项入口

- 脚本数：**3**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `backtest_bottom_reversal.py` | 候选策略回测：**底部反转形态 × 主力状态**（2020 起）。 | `python smalltools/backtest/backtest_bottom_reversal.py` |
| `backtest_dip_v3.py` | 双创超跌反抽回测 v3（2026-09-16 用户四点反馈的完整实现）。 | `python smalltools/backtest/backtest_dip_v3.py` |
| `backtest_guangmo.py` | 复刻 StockCheckPipeline.analyzeSnaps 的均线多头粘合选股逻辑， | `python smalltools/backtest/backtest_guangmo.py` |
