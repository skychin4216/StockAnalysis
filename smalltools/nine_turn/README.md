# `smalltools/nine_turn` — 九转序列

TD 九转计数与指数级验证

- 脚本数：**2**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `nine_turn.py` | 九转（TD Buy Setup）+ **大盘闸** 抄底信号库（2026-10-25）。 | `python smalltools/nine_turn/nine_turn.py` |
| `nine_turn_market_bt.py` | 九转 / 连跌 + **大盘条件** → 个股短线正确率（2026-10-25 用户需求）。 | `python smalltools/nine_turn/nine_turn_market_bt.py` |
