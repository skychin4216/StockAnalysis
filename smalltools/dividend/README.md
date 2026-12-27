# `smalltools/dividend` — 高股息

股息率扫描、填权/贴权、防御组合、长持与趋势择时

- 脚本数：**4**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `dividend_cycle_bt.py` | 高股息周期股「低位埋伏 + 做T」回测（2026-10-26） | `python smalltools/dividend/dividend_cycle_bt.py` |
| `dividend_drift.py` | 分红(除权除息)后 填权/贴权 实证 + 做T 集成（2026-09-29）。 | `python smalltools/dividend/dividend_drift.py` |
| `dividend_hold.py` | 持仓分红操盘（2026-10-28） | `python smalltools/dividend/dividend_hold.py` |
| `dividend_watch.py` | 高息 + 周期股「低位埋伏」每日扫描（2026-10-27；2026-10-29 更名「高股息」→「高息」） | `python smalltools/dividend/dividend_watch.py` |

| `dividend_entry_bt.py` | 红利/低波 ETF + 高息周期股 入场位置统计（上证位置×自身位置分桶，2026-12-26）→ `data/stats_archive/dividend_lowvol_etf_entry.json` / `dividend_cyclical_stock_entry.json` | `python smalltools/dividend/dividend_entry_bt.py`（首次/更新加 `--refresh-etf`） |
| `dividend_minute_fetch.py` | 12 只红利 ETF + 94 只高息池股 1m 分时下载（腾讯最新交易日 + QMT 本地 60s DAT 合并）→ `data/minute_history/dividend_t/`，供做T模拟 | `python smalltools/dividend/dividend_minute_fetch.py` |
