# `smalltools/fund_etf` — ETF 与基金

份额流、持仓穿透、净值、轮动与基金闸门

- 脚本数：**4**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `adj_price.py` | 长线价值链的价格口径工具（2026-11-29 重写）。 | `python smalltools/fund_etf/adj_price.py` |
| `etf_publish.py` | ETF 低位低吸 —— XML 单一事实源发布 + 手机行情推送 | `python smalltools/fund_etf/etf_publish.py` |
| `etf_share_flow.py` | 宽基 ETF 份额（申赎）观测 —— 用「份额 + 持有人结构」跟踪国家队（汇金）的进出。 | `python smalltools/fund_etf/etf_share_flow.py` |
| `etf_strategy_lab.py` | ETF 选股思路实验室 · PC/exe 引擎（2026-09-11 新增） | `python smalltools/fund_etf/etf_strategy_lab.py` |
