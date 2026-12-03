# `smalltools/forward` — 前向收益与事件研究

fwd5/fwd10 前向收益、反弹/回踩事件窗口

- 脚本数：**17**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `ambush_forward_bt.py` | 雷达四路「共振」历史前向收益（2026-11-05，用户 #4）。 | `python smalltools/forward/ambush_forward_bt.py` |
| `ambush_forward_bt2.py` | 重放埋伏共振算法，回溯最近交易日信号，算 D+1~D+5 最高价相对信号日收盘的收益。 | —（库模块） |
| `ambush_leader_fwd5_bt.py` | 短线龙头埋伏样本回放（用户点名 7 只，fwd5 only，2026-12-01）。 | `python smalltools/forward/ambush_leader_fwd5_bt.py` |
| `bear_rebound_bt.py` | 熊市超跌 β反弹成功率统计（2026-11-03，用户需求：熊市不能完全空仓）。 | `python smalltools/forward/bear_rebound_bt.py` |
| `bt_2015_rebound.py` | 2015 股灾反弹板块复盘 + 主力启动前兆检验（离线，复用 kline_store + board_index）。 | —（库模块） |
| `bt_d5.py` | D+5 短线体系回测（含「数据修正版」买点）—— 一次载入、可扫参数网格。 | `python smalltools/forward/bt_d5.py` |
| `d5_system.py` | D+5 正增长短线交易体系 —— 强势股缩量回调低吸。 | —（库模块） |
| `dip_rebound_pick.py` | 跌透反弹候选（1~3 日超短）—— 2026-10-29 | `python smalltools/forward/dip_rebound_pick.py` |
| `find_flat_friday_bounce.py` | 找趋势平缓+缩量+周五(11-27)先反弹的票（2026-11-28 用户任务2）。 | `python smalltools/forward/find_flat_friday_bounce.py` |
| `push_bt_d5.py` | 把「D+5 数据修正版」短线回溯结论推送到 push+ 与 APK。 | `python smalltools/forward/push_bt_d5.py` |
| `rebound_chase_bt.py` | 普涨大反弹的「次日追高开」代价（2026-11-05，配合 §37 连板统计）。 | `python smalltools/forward/rebound_chase_bt.py` |
| `rebound_since2008.py` | 2008起全池反弹段统计 + 中军技术特征（2026-11-29 任务1）。 | `python smalltools/forward/rebound_since2008.py` |
| `streak_rebound_bt.py` | 连跌8天+缩量 / 连跌9天 之后若出现「弱反弹」（首根阳线涨幅<=1.5%）的后续走势统计。 | `python smalltools/forward/streak_rebound_bt.py` |
| `super_holder_backtest.py` | ★超级权限（level=0）两档口径对比回测（2026-09-19 用户需求）。 | `python smalltools/forward/super_holder_backtest.py` |
| `ttrade_walk_forward.py` | 做T/反T 信号参数 walk-forward 拟合（2023-08-15 ~ 2026-08-15） | `python smalltools/forward/ttrade_walk_forward.py` |
| `walk_forward.py` | 三年期 walk-forward 月度滚动回溯 + 拟合（2023-08-15 ~ 2026-08-15） | `python smalltools/forward/walk_forward.py` |
| `walk_forward_2020.py` | 2020 起点全量 walk-forward 回溯拟合（离线，无未来函数）。 | `python smalltools/forward/walk_forward_2020.py` |
