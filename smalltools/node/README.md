# `smalltools/node` — DAG 节点级实验

节点消融、权重拟合、全链回测、控盘识别

- 脚本数：**6**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `control_backtest.py` | 控盘情形前向收益回溯（2026-10-01） | `python smalltools/node/control_backtest.py` |
| `control_chart.py` | 高控盘态图表（2026-09-30） | `python smalltools/node/control_chart.py` |
| `control_identify.py` | 控盘识别（2026-09-30） | `python smalltools/node/control_identify.py` |
| `node_ablation_bt.py` | 节点消融递归回测（2026-11-28 用户口径）。 | `python smalltools/node/node_ablation_bt.py` |
| `node_full_bt.py` | 全池节点消融回测（2026-11-28 用户要求）：839只 × 2008起 × 逐node增删。 | `python smalltools/node/node_full_bt.py` |
| `node_score_weights.py` | 按节点消融的胜率/收益增幅生成打分权重（2026-11-28 用户要求）。 | `python smalltools/node/node_score_weights.py` |
