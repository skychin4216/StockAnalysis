# `smalltools/first_limit` — 首板与连板

首板三闸、涨停共振、连板梯队与温度计

- 脚本数：**7**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `first_limit_gate.py` | 首板三闸「二次启动」单一事实源（2026-11-10 落地，依据手册 §58.4）。 | `python smalltools/first_limit/first_limit_gate.py` |
| `limit_streak_bt.py` | 连板高度 N 之后还能不能入（2026-11-05 用户需求）。 | `python smalltools/first_limit/limit_streak_bt.py` |
| `limit_streak_hint.py` | 连板高度 N 的**单一事实源**（2026-11-05，配合手册 §37）。 | `python smalltools/first_limit/limit_streak_hint.py` |
| `auction_gap_bt.py` | 竞价高开 → 连板/后续强度回测（2026-12-05）。 | `python smalltools/first_limit/auction_gap_bt.py` |
| `benign_shakeout_bt.py` | 涨停后「良性震荡」埋伏 A/B（2026-12-04）。 | `python smalltools/first_limit/benign_shakeout_bt.py` |
| `limit_quality.py` | 首板质量打分（2026-12-04 回测落地）。 | `python smalltools/first_limit/limit_quality.py` |
| `ma_slope_limit_bt.py` | 「均线缓升 + 首次涨停」是否可预测后续趋势（2026-12-04）。 | `python smalltools/first_limit/ma_slope_limit_bt.py` |
