# `smalltools/dividend` — 高股息

股息率扫描、填权/贴权、防御组合、长持与趋势择时

- 脚本数：**7**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `dividend_cycle_bt.py` | 高股息周期股「低位埋伏 + 做T」回测（2026-10-26） | `python smalltools/dividend/dividend_cycle_bt.py` |
| `dividend_defense_bt.py` | 银行 / 高股息（红利）到底是不是「避险仓」？—— 按大盘当日涨跌分桶实证（2026-10-30）。 | `python smalltools/dividend/dividend_defense_bt.py` |
| `dividend_drift.py` | 分红(除权除息)后 填权/贴权 实证 + 做T 集成（2026-09-29）。 | `python smalltools/dividend/dividend_drift.py` |
| `dividend_hold.py` | 持仓分红操盘（2026-10-28） | `python smalltools/dividend/dividend_hold.py` |
| `dividend_long_bt.py` | 高股息「长久布局」回测：持有 1 年（及 3 月/半年/2 年）能不能盈利（2026-11-07）。 | `python smalltools/dividend/dividend_long_bt.py` |
| `dividend_trend_timing.py` | 「下跌趋势确认后切红利/银行」到底对不对？—— 趋势级实证（2026-10-30）。 | `python smalltools/dividend/dividend_trend_timing.py` |
| `dividend_watch.py` | 高息 + 周期股「低位埋伏」每日扫描（2026-10-27；2026-10-29 更名「高股息」→「高息」） | `python smalltools/dividend/dividend_watch.py` |
