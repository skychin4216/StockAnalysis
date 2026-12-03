# `smalltools/fund_etf` — ETF 与基金

份额流、持仓穿透、净值、轮动与基金闸门

- 脚本数：**14**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `adj_price.py` | 长线价值链的价格口径工具（2026-11-29 重写）。 | `python smalltools/fund_etf/adj_price.py` |
| `dividend_stats.py` | 除权除息后股价走势统计（2026-09-25 新增） | `python smalltools/fund_etf/dividend_stats.py` |
| `enrich_holdings_dividend.py` | 给 _holdings.json 每条持仓补股息字段（2026-11-29 §128）。 | `python smalltools/fund_etf/enrich_holdings_dividend.py` |
| `etf_five_condition_bt.py` | 基金五条件选股 本地回溯拟合（与 APK EtfStrategyLab.kt 五条件同口径）。 | `python smalltools/fund_etf/etf_five_condition_bt.py` |
| `etf_flow.py` | 宽基ETF 实时量能 + 国家队进场识别（2026-10-09）。 | `python smalltools/fund_etf/etf_flow.py` |
| `etf_fund_stat.py` | ETF 低吸 / 基金选股 准确率统计（2026-10-27） | `python smalltools/fund_etf/etf_fund_stat.py` |
| `etf_publish.py` | ETF 低位低吸 —— XML 单一事实源发布 + 手机行情推送 | `python smalltools/fund_etf/etf_publish.py` |
| `etf_share_flow.py` | 宽基 ETF 份额（申赎）观测 —— 用「份额 + 持有人结构」跟踪国家队（汇金）的进出。 | `python smalltools/fund_etf/etf_share_flow.py` |
| `etf_strategy_lab.py` | ETF 选股思路实验室 · PC/exe 引擎（2026-09-11 新增） | `python smalltools/fund_etf/etf_strategy_lab.py` |
| `etf_walk_forward.py` | ETF 选股 walk-forward 样本外验证（2023-08-15 ~ 2026-08-15） | `python smalltools/fund_etf/etf_walk_forward.py` |
| `fund_gate_backtest.py` | 基本面闸门回溯验证（用户 2026-09-24）： | `python smalltools/fund_etf/fund_gate_backtest.py` |
| `fund_holder_top10.py` | 基金年度报告 §9.2「期末上市基金前十名持有人」抽取诊断（2026-09-13 由 `_probe_fund_holders.py` 转正）。 | `python smalltools/fund_etf/fund_holder_top10.py` |
| `fund_klines.py` | 基金/ETF 专用 K 线存储（独立于 kline_store 的 A 股个股池）。 | `python smalltools/fund_etf/fund_klines.py` |
| `fund_plan_bt.py` | 基金买卖实操方案（量化纪律版）回测拟合 | `python smalltools/fund_etf/fund_plan_bt.py` |
