# `smalltools/trace` — 链路追踪

选股链路逐节点定位与 7 月案例回溯

- 脚本数：**2**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `find_july_aretrace.py` | 找7月下跌 → A反弹高点 → 再回撤30%左右的票（2026-11-28 用户任务1）。 | `python smalltools/trace/find_july_aretrace.py` |
| `phase_trace.py` | 战役相位 + 机构锁仓/死扛 判别（Task C, 2026-10-02） | `python smalltools/trace/phase_trace.py` |
