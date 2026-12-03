# `smalltools/crash` — 暴跌熔断

大盘暴跌的熔断清仓 / 恢复买入 / 看板 / 回测

- 脚本数：**6**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `crash_auto_exit.py` | PC 侧熔断自动清仓（2026-11-20）——受开关控制，默认关闭。 | —（库模块） |
| `crash_circuit.py` | 暴跌熔断清仓 + 恢复买入（2026-11-20）——算法单一事实源。 | `python smalltools/crash/crash_circuit.py` |
| `crash_circuit_bt.py` | 暴跌熔断清仓 + ABC浪识别回测（2026-11-20 用户需求）。 | `python smalltools/crash/crash_circuit_bt.py` |
| `crash_dashboard.py` | 大跌后的「市场观点」四联图 + 抄底纪律判定（2026-11-01）。 | `python smalltools/crash/crash_dashboard.py` |
| `crash_guard.py` | 突发大跌 / 黑天鹅 自动买卖风控闸（点2 2026-10-08）。 | `python smalltools/crash/crash_guard.py` |
| `crash_recovery.py` | （无 docstring） | `python smalltools/crash/crash_recovery.py` |
