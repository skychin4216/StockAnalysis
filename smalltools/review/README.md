# `smalltools/review` — 复盘与巡检

历史巡检、节点复盘、复盘包、复盘工具

- 脚本数：**6**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `patrol_history_bt.py` | 2008 年起全历史「信号巡诊」回溯：量化腾笼换鸟漏掉的好票（2026-11-10 用户需求①）。 | `python smalltools/review/patrol_history_bt.py` |
| `patrol_recent.py` | 最近选股巡诊（口径B：T+5 内 ≥买入价×1.05 且维持 30 分钟）—— 2026-09-20 用户需求。 | `python smalltools/review/patrol_recent.py` |
| `review_backtest.py` | A/B/C/D 节点的因子有效性回测（2026-09-25 新增） | `python smalltools/review/review_backtest.py` |
| `review_bundle.py` | 复盘结果打包（PC → APK，2026-10-27） | `python smalltools/review/review_bundle.py` |
| `review_nodes.py` | 复盘沉淀节点 A/B/C/D 的 Python 侧实现（2026-09-25 新增） | —（库模块） |
| `review_tools.py` | 复盘工具台 CLI（2026-09-18 转正；AutoQuant GUI「📝 复盘」页与命令行同一入口）。 | `python smalltools/review/review_tools.py` |
