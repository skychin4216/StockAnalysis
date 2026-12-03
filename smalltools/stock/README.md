# `smalltools/stock` — 个股卡

个股档案、简评、图表、诊断、资金流

- 脚本数：**5**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `stock_archetype.py` | 股票原型分类 + 主力操盘足迹挖掘（2026-11-21 大任务阶段1/2）。 | `python smalltools/stock/stock_archetype.py` |
| `stock_brief.py` | 个股快照表（批量）：实时价 / 位置 / 趋势 / 量能 / 基本面 / 主力阶段 | `python smalltools/stock/stock_brief.py` |
| `stock_chart.py` | 个股「日K + 当天分时」并排图（2026-09-21 用户需求 · Q1） | `python smalltools/stock/stock_chart.py` |
| `stock_diag.py` | 个股推送诊断（2026-10-09）：量比 + K线形态(长下影/锤子) + 承接强度，供推送逐只附带。 | `python smalltools/stock/stock_diag.py` |
| `stock_fundflow.py` | 个股资金流数据源 + v2.1 双层评分（2026-09-18 用户需求）。 | `python smalltools/stock/stock_fundflow.py` |
