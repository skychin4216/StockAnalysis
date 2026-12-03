# `smalltools/unwind` — 解套

解套算法、回测与模拟

- 脚本数：**3**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `unwind.py` | 持仓解套分析器（Position Unwind Analyzer）—— Python 端口，供 exe / 守护 / 回溯拟合共用。 | `python smalltools/unwind/unwind.py` |
| `unwind_bt.py` | 解套算法回溯拟合（2026-10-10）。 | `python smalltools/unwind/unwind_bt.py` |
| `unwind_sim_bt.py` | 持仓解套回测（2026-10-14 新增）。 | `python smalltools/unwind/unwind_sim_bt.py` |
