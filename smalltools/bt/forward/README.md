# `smalltools/forward` — 前向收益与事件研究

fwd5/fwd10 前向收益、反弹/回踩事件窗口

- 脚本数：**7**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `ambush_leader_fwd5_bt.py` | 短线龙头埋伏样本回放（用户点名 7 只，fwd5 only，2026-12-01）。 | `python smalltools/forward/ambush_leader_fwd5_bt.py` |
| `bt_d5.py` | D+5 短线体系回测（含「数据修正版」买点）—— 一次载入、可扫参数网格。 | `python smalltools/forward/bt_d5.py` |
| `d5_system.py` | D+5 正增长短线交易体系 —— 强势股缩量回调低吸。 | —（库模块） |
| `streak_rebound_bt.py` | 连跌8天+缩量 / 连跌9天 之后若出现「弱反弹」（首根阳线涨幅<=1.5%）的后续走势统计。 | `python smalltools/forward/streak_rebound_bt.py` |
| `super_holder_backtest.py` | ★超级权限（level=0）两档口径对比回测（2026-09-19 用户需求）。 | `python smalltools/forward/super_holder_backtest.py` |
| `ttrade_walk_forward.py` | 做T/反T 信号参数 walk-forward 拟合（2023-08-15 ~ 2026-08-15） | `python smalltools/forward/ttrade_walk_forward.py` |
| `walk_forward.py` | 三年期 walk-forward 月度滚动回溯 + 拟合（2023-08-15 ~ 2026-08-15） | `python smalltools/forward/walk_forward.py` |
