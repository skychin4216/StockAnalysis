# `smalltools/wbo` — WBO 短线

突破/回踩、退出与做T 优化、WBO 回测

- 脚本数：**6**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `wbo_short.py` | WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26 用户定稿）。**短线唯一入口**，PC 单一事实源。 | `python smalltools/wbo/wbo_short.py` |
| `wbo_rebound.py` | E 档反弹形态（左侧低吸 + 右侧确认，2026-12-15，手册 §188）。 | `python smalltools/wbo/wbo_rebound.py` |
| `breakout_launch_bt.py` | 放量突破前高 → 主升浪：前置信号事件研究（2026-12-06，手册 §150）。 | `python smalltools/wbo/breakout_launch_bt.py` |
| `wbo_sell_cooldown_bt.py` | WBO 短线「卖出信号冷却 / 连涨追高」闸门 A/B（2026-12-06）。 | `python smalltools/wbo/wbo_sell_cooldown_bt.py` |
| `wbo_pos60_gate_prod_bt.py` | 信号日「贴顶闸」**组合级** A/B（生产同款 scan_short + top5 重排，921 锚点/2008-2026，手册 §189.3）→ 结论：硬否决负增量，生产默认 off。 | `python smalltools/wbo/wbo_pos60_gate_prod_bt.py --start 2008-01-01 --step 5 --keep 800` |
| `wbo_market_board_gate_bt.py` | 大盘/板块「环境闸」组合级 A/B（空仓轮计 0 收益 + 5 种收益口径，手册 §189.4）→ 结论：空仓/筛除均负增量。 | `python smalltools/wbo/wbo_market_board_gate_bt.py` |
