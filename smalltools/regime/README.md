# `smalltools/regime` — 市场状态系数

regime 系数的拟合与退出策略实验

- 脚本数：**3**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `regime_coef_bt.py` | regime 系数闸门的**排序有效性**回测（2026-10-31）。 | `python smalltools/regime/regime_coef_bt.py` |
| `regime_exit_board_exp.py` | 实验：主板科技跟科技变盘（行业/名称路由 vs 代码前缀路由）效果对比（2026-10-03）。 | `python smalltools/regime/regime_exit_board_exp.py` |
| `regime_exit_bt.py` | 大盘环境感知出场回测（2026-09-29）。 | `python smalltools/regime/regime_exit_bt.py` |
