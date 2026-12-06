# `smalltools/fit` — 拟合与寻优

参数拟合、网格搜索、系数校准（结论落手册）

- 脚本数：**2**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `phase_gate_grid.py` | 四相闸门参数网格搜索（2026-11-01）。 | `python smalltools/fit/phase_gate_grid.py` |
| `tech_signal_weight_fit.py` | tech_signal_weight_fit.py —— 「指标」页 7 信号权重拟合（2026-11-06） | `python smalltools/fit/tech_signal_weight_fit.py` |
