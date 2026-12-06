# `smalltools/sector` — 板块

资金流、动量、生命周期、热力图、季节性与板块闸门

- 脚本数：**8**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `sector_entry.py` | 板块行情启动识别器（2026-11-22）—— 基于24科技/26银行启动特征统计。 | `python smalltools/sector/sector_entry.py` |
| `sector_extra_map.py` | 扩展板块代表股表（2026-11-22）—— 补充行业龙头映射缺失的题材板块。 | `python smalltools/sector/sector_extra_map.py` |
| `sector_flow_strength.py` | 板块资金流强度（三条腿：强度 / 持续性 / 背离），2026-11-08 新增。 | `python smalltools/sector/sector_flow_strength.py` |
| `sector_fundflow.py` | 板块资金流实时数据源（东财 push2delay，当日实时）。 | `python smalltools/sector/sector_fundflow.py` |
| `sector_gate.py` | 板块闸门（2026-09-21 用户需求 · Q3） | `python smalltools/sector/sector_gate.py` |
| `sector_heatmap.py` | 板块资金活跃度热力图（2026-09-21 用户需求 · Q5） | `python smalltools/sector/sector_heatmap.py` |
| `sector_momentum_backtest.py` | 板块「起来后」持续天数 / 盈利时点 / 后续走强次数 统计（离线）。 | —（库模块） |
| `sector_quote.py` | 板块候选行情扫描工具（2026-09-09 由 _tmp_probe_sector.py 转正，正式工具）。 | `python smalltools/sector/sector_quote.py` |
