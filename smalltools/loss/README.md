# `smalltools/loss` — 亏损归因

亏损票特征、过滤条件与共振分析

- 脚本数：**4**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `loss_detail_export.py` | 亏损标的明细导出（2026-11-22）—— 供用户逐笔复盘指标。 | `python smalltools/loss/loss_detail_export.py` |
| `loss_diagnose.py` | 亏损归因诊断：为什么选股 pipeline 会选到亏损的票？ | `python smalltools/loss/loss_diagnose.py` |
| `loss_filter_bt.py` | 在新基线 A2（OBV谷拐+峰拐卖+振幅≥3%）上测试走平类条件能否过滤亏本票。 | `python smalltools/loss/loss_filter_bt.py` |
| `loss_resonance_analysis.py` | 亏损票条件分析（2026-11-23）—— 用户问：亏损的票哪些条件没满足？共振多少？ | `python smalltools/loss/loss_resonance_analysis.py` |
