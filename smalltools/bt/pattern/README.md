# `smalltools/pattern` — 形态与打板回测

首板/连板/形态/龙头情绪的历史验证

- 脚本数：**4**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `auction_leader_bt.py` | 集合竞价龙头 · 短线回测（2026-11-05） | `python smalltools/pattern/auction_leader_bt.py` |
| `first_limit_bt.py` | 首板（第一次涨停）后 D+1~D+5 实绩统计（2026-11-09 用户需求）。 | `python smalltools/pattern/first_limit_bt.py` |
| `strong_pattern.py` | 强势票启动特征扫描（PC 单一事实源，与 APK `LimitLeaderRank.patternScore` 同式） | `python smalltools/pattern/strong_pattern.py` |
| `auction_strict_ab.py` | 集合竞价「严格口径」A/B（2026-12-06）。 | `python smalltools/bt/pattern/auction_strict_ab.py` |
