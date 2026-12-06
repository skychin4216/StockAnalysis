# `smalltools/regime` — 大盘与周期

牛熊/周期/风格/板块轮动的分档回测

- 脚本数：**3**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `cycle_stats.py` | 周期股实证统计（2026-09-25 新增） | `python smalltools/regime/cycle_stats.py` |
| `full_cycle_backtest.py` | 多周期完整回溯 + 大盘状态矩阵拟合（无未来函数）。 | `python smalltools/regime/full_cycle_backtest.py` |
| `sector_rotation_gate_bt.py` | 板块轮动闸门（2026-11-22）—— 验证用户"大盘>板块>个股"。 | `python smalltools/regime/sector_rotation_gate_bt.py` |
