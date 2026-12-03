# `smalltools/wbo` — WBO 短线

突破/回踩、退出与做T 优化、WBO 回测

- 脚本数：**9**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `leaders_wbo_bt.py` | 短线龙头选股回测 + 中长线WBO优化（2026-11-26 用户待办2/3）。 | `python smalltools/wbo/leaders_wbo_bt.py` |
| `leaders_wbo_bt2.py` | 龙头WBO回测 v2：现实口径（收盘卖 vs 最高价理论上限）2026-11-26。 | `python smalltools/wbo/leaders_wbo_bt2.py` |
| `wbo_ddgate_grid.py` | 短线链「卖点逐条消融 + D 组总仓位回撤闸」网格（2026-11-30）。 | `python smalltools/wbo/wbo_ddgate_grid.py` |
| `wbo_exit_opt.py` | 选股出场优化（2026-11-27）：找最大盈亏比。 | `python smalltools/wbo/wbo_exit_opt.py` |
| `wbo_managed_report.py` | 事件驱动回测（每日盯盘卖出 + 大盘/个股强度闸）结果落盘到手册 §145 + SCRIPTS.md。 | `python smalltools/wbo/wbo_managed_report.py` |
| `wbo_pick_opt.py` | 今晚选股回测优化（2026-11-27）：找能提升盈亏比的组合。 | `python smalltools/wbo/wbo_pick_opt.py` |
| `wbo_short.py` | WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26 用户定稿）。 | `python smalltools/wbo/wbo_short.py` |
| `wbo_short_bt2008.py` | 当前生产短线链（WBO 主战场）2008 起完整回测。 | `python smalltools/wbo/wbo_short_bt2008.py` |
| `wbo_t_opt.py` | 做T参数寻优（2026-11-27）：找正期望组合。 | `python smalltools/wbo/wbo_t_opt.py` |
