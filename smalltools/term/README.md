# `smalltools/term` — 中长线

中线选股/锚点/龙头，长线价值与周期位置

- 脚本数：**10**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `long_chain_ab.py` | 长线价值链 A/B 重跑（新链 vs 旧链基线，2026-11-29）。 | `python smalltools/term/long_chain_ab.py` |
| `long_cycle_pos_bt.py` | 长线「周期位置闸」实证（2026-12-01）。 | `python smalltools/term/long_cycle_pos_bt.py` |
| `long_param_exp.py` | 长线参数敏感性实验：找出「信号稀少」根因并验证放宽方案。 | `python smalltools/term/long_param_exp.py` |
| `long_value_gate.py` | 长线价值闸（2026-11-29）：高股息 × 周期性 × 分红融资比>1 × 不ST。 | —（库模块） |
| `long_value_table.py` | 长线价值宇宙表（2026-11-29）：PC 算好 → push_latest 下发 → APK 查表。 | `python smalltools/term/long_value_table.py` |
| `mid_anchor_abc.py` | 补：历史反弹段(A/B/C反)中军领涨验证（任务1缺口，修正版）。 | `python smalltools/term/mid_anchor_abc.py` |
| `mid_anchor_bt.py` | 中军=板块锚识别与验证（2026-11-28 任务1，独立只读脚本）。 | `python smalltools/term/mid_anchor_bt.py` |
| `mid_leader_bt.py` | 中军（连续大涨龙头）识别 + 卖点优化回测（2026-11-28 用户口径）。 | `python smalltools/term/mid_leader_bt.py` |
| `mid_select_bt.py` | 中线选股回测：按大盘行情（牛/熊/震荡）对比五种选股思路（2026-12-01 改名）。 | `python smalltools/term/mid_select_bt.py` |
| `mid_six_screen_bt.py` | 中线「六项严选」参数集 A/B：中线参数 vs 长线参数（2026-11-30） | `python smalltools/term/mid_six_screen_bt.py` |
