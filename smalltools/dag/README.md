# `smalltools/dag` — XML DAG 直跑

不经守护、直接跑 usecase 链或对链做历史回测

- 脚本数：**2**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `dag_backtest.py` | AutoQuant 1:1 同步 · 第③步 DAG 选股 + 四周期回测 | `python smalltools/dag/dag_backtest.py` |
| `dag_selection.py` | AutoQuant 1:1 同步 · 第②步 DAG 选股引擎（smalltools 侧复刻） | `python smalltools/dag/dag_selection.py` |
