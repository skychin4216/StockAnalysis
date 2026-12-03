# `smalltools/holding` — 持仓管理

组合镜像、持仓同步、风险与信号、持仓日报

- 脚本数：**9**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `holder_signals.py` | 社保 / 国家队 / 外资(北向) 信号采集（ETF 前五重仓口径）。 | `python smalltools/holding/holder_signals.py` |
| `holdings_daily_mail.py` | 持仓综合日报：单一邮件出口（2026-11-06 用户口径）。 | `python smalltools/holding/holdings_daily_mail.py` |
| `holdings_mgmt.py` | 持仓管理最大闭环（holdings_management usecase）PC 侧引擎。 | `python smalltools/holding/holdings_mgmt.py` |
| `holdings_mirror_apply.py` | 轻量「手机镜像 → PC 持仓」重建（供 `cloud_download.sync_holdings_if_changed` 每轮调用）。 | `python smalltools/holding/holdings_mirror_apply.py` |
| `holdings_sync.py` | 实仓同步：APK 云端镜像 real_positions → data/_holdings.json（2026-09-25） | `python smalltools/holding/holdings_sync.py` |
| `position_diag.py` | 持仓诊断 + 解套方案（2026-11-04） | `python smalltools/holding/position_diag.py` |
| `position_risk.py` | 持仓动态风控：不等 -12% 才止损，持续盯 BB/OBV/WR/KDJ/量能及时减仓与做T（2026-11-29 §135）。 | `python smalltools/holding/position_risk.py` |
| `position_signal_bt.py` | 五维分档 vs 三轨止盈 中长线回测验证 (2026-11-29, task signal-bt). | `python smalltools/holding/position_signal_bt.py` |
| `watchlist.py` | 观察池（2026-11-14 用户需求）——「看好但还没买，等时机」的票单独放一处。 | `python smalltools/holding/watchlist.py` |
