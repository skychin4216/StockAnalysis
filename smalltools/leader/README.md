# `smalltools/leader` — 龙头与题材扩散

龙头打分、起点特征、题材扩散回测

- 脚本数：**7**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `leader_diffusion_bt.py` | 龙头扩散 → 板块内选股 验证脚本（2026-11-01） | `python smalltools/leader/leader_diffusion_bt.py` |
| `leader_obv_bt.py` | 龙头中军 + OBV 选股优化回测（2026-11-28 用户口径）。 | `python smalltools/leader/leader_obv_bt.py` |
| `leader_pattern_bt.py` | 妖股分型选股回测（2026-11-26 用户任务2）。 | `python smalltools/leader/leader_pattern_bt.py` |
| `leader_priority_bt.py` | 短线「优先龙头/行业/概念」加分 A/B 回测（2026-11-11）。 | `python smalltools/leader/leader_priority_bt.py` |
| `leader_score.py` | 通用龙头识别 v2.4 的日线代理实现（PC 单一事实源，APK 同式镜像）。 | `python smalltools/leader/leader_score.py` |
| `leader_start_features.py` | 妖股启动前特征分析（2026-11-26 用户任务3）。 | `python smalltools/leader/leader_start_features.py` |
| `theme_leader_tag.py` | 题材龙头评分与标记（2026-11-26 用户任务2）。 | `python smalltools/leader/theme_leader_tag.py` |
