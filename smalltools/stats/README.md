# `smalltools/stats` — 统计口径

参数、涨停、方法、战争/油价等统计口径脚本

- 脚本数：**5**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `final_method_stats.py` | 最新方法全量统计（2015至今）—— 回答用户任务5。 | `python smalltools/stats/final_method_stats.py` |
| `limit_stats.py` | 涨停 / 跌停家数统计与「变盘阈值」回测（2026-09-28 新增） | `python smalltools/stats/limit_stats.py` |
| `param_stats.py` | 选股参数 → 准确率 统计（2026-10-31）。 | `python smalltools/stats/param_stats.py` |
| `stabilize_dip_stat.py` | 「连跌后企稳低吸」回溯统计（2026-09-08 · 需求②，先出报告再决定是否接入买入） | `python smalltools/stats/stabilize_dip_stat.py` |
| `war_oil_rate_stats.py` | 战争 / 油价 / 黄金 / 美元 / 加息 对 A 股影响的实证统计（2026-09-29）。 | `python smalltools/stats/war_oil_rate_stats.py` |
