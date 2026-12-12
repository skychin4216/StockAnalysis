# `smalltools/wbo` — WBO 短线

突破/回踩、退出与做T 优化、WBO 回测

- 脚本数：**3**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `wbo_short.py` | WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26 用户定稿）。 | `python smalltools/wbo/wbo_short.py` |
| `breakout_launch_bt.py` | 放量突破前高 → 主升浪：前置信号事件研究（2026-12-06，手册 §150）。 | `python smalltools/wbo/breakout_launch_bt.py` |
| `wbo_sell_cooldown_bt.py` | WBO 短线「卖出信号冷却 / 连涨追高」闸门 A/B（2026-12-06）。 | `python smalltools/wbo/wbo_sell_cooldown_bt.py` |
