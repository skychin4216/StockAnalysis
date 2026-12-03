# `smalltools/trade` — 交易层

交易日历、交易网关、风控、参数、工作台、共振闸执行

- 脚本数：**6**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `resonance_gate_run.py` | DAG 节点 `resonance_gate`：个股买共振闸（2026-11-17 用户需求，短线链专用）。 | —（库模块） |
| `trade_calendar.py` | A 股交易日历（周末 + 节假日），守护据此实现「非交易日全天睡眠」。 | `python smalltools/trade/trade_calendar.py` |
| `trade_gateway.py` | 统一交易网关（exe 实时交易接口，2026-09-20 骨架 + 模拟盘实现）。 | `python smalltools/trade/trade_gateway.py` |
| `trade_guard.py` | 交易风控闸门（Trade Guard）—— PC 侧单一事实源（2026-09-26） | `python smalltools/trade/trade_guard.py` |
| `trade_params.py` | 做T / 解套 参数列计算（PC/exe 侧，2026-10-14）。 | `python smalltools/trade/trade_params.py` |
| `trade_workbench.py` | 《交易决策工作台》Excel —— 三系统合并（选股池 + 趋势规律 + 止损价）。 | `python smalltools/trade/trade_workbench.py` |
