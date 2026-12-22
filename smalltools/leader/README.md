# `smalltools/leader` — 龙头与题材扩散

龙头打分、起点特征、题材扩散回测

- 脚本数：**11**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `leader_diffusion_bt.py` | 龙头扩散 → 板块内选股 验证脚本（2026-11-01） | `python smalltools/leader/leader_diffusion_bt.py` |
| `leader_pattern_bt.py` | 妖股分型选股回测（2026-11-26 用户任务2）。 | `python smalltools/leader/leader_pattern_bt.py` |
| `leader_score.py` | 通用龙头识别 v2.4 的日线代理实现（PC 单一事实源，APK 同式镜像）。 | `python smalltools/leader/leader_score.py` |
| `leader_start_features.py` | 妖股启动前特征分析（2026-11-26 用户任务3）。 | `python smalltools/leader/leader_start_features.py` |
| `theme_leader_tag.py` | 题材龙头评分与标记（2026-11-26 用户任务2）。 | `python smalltools/leader/theme_leader_tag.py` |
| `leader_age.py` | 龙头识别 v2.5 增量：题材周期年龄 AGE + 中/大周期升级判定（2026-12-03 接入）。 | `python smalltools/leader/leader_age.py` |
| `leader_age_bt.py` | v2.5 AGE 分档真实回测（本仓 kline_store，2008~2026）。 | `python smalltools/leader/leader_age_bt.py` |
| `leader_feature_ic.py` | 龙头特征有效性检验（IC + 分层，2026-12-04）。 | `python smalltools/leader/leader_feature_ic.py` |
| `leader_realness_bt.py` | 「我们选到的是不是真龙头」回测（v3.0 口径，2026-12-04）。 | `python smalltools/leader/leader_realness_bt.py` |
| `reg_gate.py` | REG 监管距离闸（v3.0 规则约束，2026-12-04）。 | `python smalltools/leader/reg_gate.py` |
| `reg_gate_bt.py` | REG 监管闸 + 首板质量分的有效性回测（2026-12-04）。 | `python smalltools/leader/reg_gate_bt.py` |
