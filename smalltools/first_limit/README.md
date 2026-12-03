# `smalltools/first_limit` — 首板与连板

首板三闸、涨停共振、连板梯队与温度计

- 脚本数：**8**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `first_limit_bins.py` | 首板/大涨 触发后 5 日实绩 · 按触发时间分桶（2026-11-09 用户需求 #2）。 | `python smalltools/first_limit/first_limit_bins.py` |
| `first_limit_combo_bt.py` | 首板 × 新龙头(技/情/板) × 连板温度计 × 龙头扩散 → 短线效益对照回测（2026-11-10 用户需求②）。 | `python smalltools/first_limit/first_limit_combo_bt.py` |
| `first_limit_gate.py` | 首板三闸「二次启动」单一事实源（2026-11-10 落地，依据手册 §58.4）。 | `python smalltools/first_limit/first_limit_gate.py` |
| `first_limit_gate_bt.py` | 首板三闸接到「短线」的可观察性回测（2026-11-10，手册 §58.5）。 | `python smalltools/first_limit/first_limit_gate_bt.py` |
| `first_limit_open_bt.py` | 开盘立刻封板 →「全天没炸板」vs「当天炸板」两组，合格/盈利率对照（2026-11-10 用户需求）。 | `python smalltools/first_limit/first_limit_open_bt.py` |
| `limit_streak_bt.py` | 连板高度 N 之后还能不能入（2026-11-05 用户需求）。 | `python smalltools/first_limit/limit_streak_bt.py` |
| `limit_streak_hint.py` | 连板高度 N 的**单一事实源**（2026-11-05，配合手册 §37）。 | `python smalltools/first_limit/limit_streak_hint.py` |
| `limit_up_resonance_bt.py` | 涨停日共振选票 + 次日低吸挂单回测（2026-11-20 用户问「会不会挂树上」）。 | `python smalltools/first_limit/limit_up_resonance_bt.py` |
