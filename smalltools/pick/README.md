# `smalltools/pick` — 选股台账与质量

命中率、评级、归档、复盘卡与候选质量闸

- 脚本数：**8**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `pick_accuracy_real.py` | 实际推送选股结果 → 合格率 / 盈亏比（2026-11-07 用户口径修正）。 | `python smalltools/pick/pick_accuracy_real.py` |
| `pick_alpha_diag.py` | 选股「眼光」诊断：绝对收益 vs 全池等权横截面 alpha vs 指数基准（2026-11-07）。 | `python smalltools/pick/pick_alpha_diag.py` |
| `pick_card.py` | 选股结果 → 子编码清单卡片 + 日K/分时并排图（2026-09-21 用户需求 · Q1） | `python smalltools/pick/pick_card.py` |
| `pick_codes.py` | 选股子编码（2026-09-21 用户需求 · Q1） | `python smalltools/pick/pick_codes.py` |
| `pick_eval.py` | 选股成败统一判定（用户 2026-10-12 指令）。 | —（库模块） |
| `pick_history.py` | 好/差票历史台账（用户 2026-09-24 ③） | `python smalltools/pick/pick_history.py` |
| `pick_quality_gate.py` | 选股质量闸门：真实推送 36 列归档表提特征 → 分桶 → 样本外验证（2026-11-07）。 | `python smalltools/pick/pick_quality_gate.py` |
| `week_pick_bt.py` | 本周（可配置窗口）选股前向收益回测：台账 + 推送包 → D+1/3/5/10。 | `python smalltools/pick/week_pick_bt.py` |
