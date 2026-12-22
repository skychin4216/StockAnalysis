# `smalltools/macro` — 宏观

大盘环境打分、商品链、油金比价、美联储周期

- 脚本数：**4**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `macro_env_score.py` | 大环境多因子打分（2026-09-19 用户需求②）。 | `python smalltools/macro/macro_env_score.py` |
| `macro_futures.py` | 期货与库存速览（2026-09-08 新增：开盘前大盘速览附加段「🧭 期货与库存速览」）。 | `python smalltools/macro/macro_futures.py` |
| `macro_gold_chain.py` | 宏观逻辑链验证：油价 → CPI → 加息 → 黄金（2026-09-19 用户需求）。 | `python smalltools/macro/macro_gold_chain.py` |
| `macro_oil_gold_review.py` | 油价 / 黄金 事件复盘 → A 股利好利空板块 + 趋势（2026-09-21 用户需求 · Q3） | `python smalltools/macro/macro_oil_gold_review.py` |
