# `smalltools/report` — 复盘报告与表格

Markdown/CSV/PNG/Excel 产出、月度与专项复盘

- 脚本数：**5**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `bt_all.py` | 本机一键：跑全量回测 + 自动回写笔记到 docs/回测笔记/。 | `python smalltools/report/bt_all.py` |
| `doc_backtest.py` | 股票功能参数实战分析 · 回溯验证（2026-10-12） | `python smalltools/report/doc_backtest.py` |
| `etf_national_report.py` | 国家队（汇金）ETF 观测报告 —— 把 `_etf_share_flow.py` 的资产合成「结论 + 简明 CSV + 推送文案」。 | `python smalltools/report/etf_national_report.py` |
| `midcore_history_report.py` | 把 2008 起全历史持续上涨段扫描结论落盘到手册 §142 + SCRIPTS.md。 | `python smalltools/report/midcore_history_report.py` |
| `midcore_report.py` | 阶段4：中军归因报告落盘（追加到 docs/量化统计与算法手册.md §141 + SCRIPTS.md）。 | `python smalltools/report/midcore_report.py` |
