# `smalltools/workbench` — 工作台与可视化

GUI 动作、入库扫描、管线图、自评与调参

- 脚本数：**18**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `bypass_lab.py` | 选股胜率归因实验（2026-09-19 用户需求：成功率仅 ~32%，立刻优化）。 | `python smalltools/workbench/bypass_lab.py` |
| `docsec.py` | 手册/文档章节幂等写入工具（2026-11-29）。 | `python smalltools/workbench/docsec.py` |
| `eod_reflect.py` | 收盘自我反思 agent（2026-11-12） | `python smalltools/workbench/eod_reflect.py` |
| `history_dag_run.py` | 全史逐日真实 XML DAG 跑单 + T-1 单调判死预筛覆盖验证（2026-09-10） | `python smalltools/workbench/history_dag_run.py` |
| `inbox_analyze.py` | Inbox 自动分析（2026-09-15 新增：CS 网页 ↔ PC 后台进程互通的「上传素材」入口）。 | `python smalltools/workbench/inbox_analyze.py` |
| `kotlin_feats.py` | Kotlin 端口径特征库（StockCheckPipeline + DirectionAnalyzer 双端同口径） | —（库模块） |
| `morph_chart.py` | 形态趋势分析 + 画线（Task A, 2026-10-01） | `python smalltools/workbench/morph_chart.py` |
| `optimize_short.py` | 对「短线」趋势跟随策略做参数拟合： | `python smalltools/workbench/optimize_short.py` |
| `pipeline_visualizer.py` | pipeline_visualizer.py | `python smalltools/workbench/pipeline_visualizer.py` |
| `quad_refresh.py` | 四周期刷新（exe 为主 · 2026-10-26 新增） | `python smalltools/workbench/quad_refresh.py` |
| `self_review.py` | 每日选股「记忆 + 自检」闭环 v1（2026-09-06 用户需求 #1 落地） | `python smalltools/workbench/self_review.py` |
| `sl_tune.py` | 中/长线 止损线 sl 扫描调优（真实候选，2026-09-06）。 | `python smalltools/workbench/sl_tune.py` |
| `stats_workbench.py` | 工作台 短线/中线/长线 胜率&盈亏比 + 各账户 + ETF/板块埋伏 统计。 | `python smalltools/workbench/stats_workbench.py` |
| `tune2.py` | 因子阈值网格扫描（基于 _feature_gap 收集的特征）。 | `python smalltools/workbench/tune2.py` |
| `tune_filters.py` | 胜率达标扫描：为 短线/中线 寻找胜率 90%~98% 的过滤组合。 | `python smalltools/workbench/tune_filters.py` |
| `usecase_scan.py` | 周期×环境 Usecase 矩阵扫描 —— 为 Kotlin 端「周期×环境=独立 Usecase」架构提供调参证据。 | `python smalltools/workbench/usecase_scan.py` |
| `workbench.py` | PC 端「我的工作台」统一回测台（mirror APK 我的工作台 回测能力）。 | `python smalltools/workbench/workbench.py` |
| `workbench_actions.py` | 我的工作台 · 动作执行（灵魂在 smalltools）。 | `python smalltools/workbench/workbench_actions.py` |
