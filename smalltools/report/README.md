# `smalltools/report` — 复盘报告与表格

Markdown/CSV/PNG/Excel 产出、月度与专项复盘

- 脚本数：**21**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `calib_yankuang.py` | 兖矿能源六维波谷校准（2026-11-23）—— 用户点名样本。 | `python smalltools/report/calib_yankuang.py` |
| `case_study.py` | Case 研究：控盘主体 x 相位 切片，逐 case 优化买卖点（Task 2, 2026-10-02） | `python smalltools/report/case_study.py` |
| `d5_isolation.py` | D5 闸门干净隔离回测（2026-09-29，软/硬模式对照）。 | `python smalltools/report/d5_isolation.py` |
| `dd_analysis.py` | 回撤清仓阈值分析（临时，用完即删）。 | `python smalltools/report/dd_analysis.py` |
| `hindsight_report.py` | 事后诸葛亮分析（hindsight）—— 中/长线每满 3 个月一次 | `python smalltools/report/hindsight_report.py` |
| `huabao_bb.py` | BB乖离率(BIAS6) = 乖离率BIAS(6) 拐头信号（2026-11-21 最终定案，算法单一事实源）。 | `python smalltools/report/huabao_bb.py` |
| `huagong_2026.py` | 华工科技 sz000988 2026年7~11月 买点/卖点（用户任务3）。 | —（库模块） |
| `huagong_check.py` | 验证：用最新六维+wave方法，2025年10-11月能否选到华工科技(sz000988)。 | —（库模块） |
| `ledger_bucket_calib.py` | 四页台账 → 分桶权重校准（2026-10-31）。 | `python smalltools/report/ledger_bucket_calib.py` |
| `low_win_recon.py` | 低胜率高盈亏比重构验证（用户 2026-09-24 ②）： | `python smalltools/report/low_win_recon.py` |
| `nodes_exec_report.py` | 节点执行核对 / bypass 审计（XML DAG 主线，双端同源 usecase_pipeline.py） | `python smalltools/report/nodes_exec_report.py` |
| `qingshan_case.py` | 青山纸业(sh600103)案例：按用户口径逐日扫描，回答「六维波谷会在哪天买」。 | `python smalltools/report/qingshan_case.py` |
| `refit_experiment.py` | 拟合窗口对比实验（不重跑回溯扫描，直接复用 _records 已持久化信号） | `python smalltools/report/refit_experiment.py` |
| `short_bt2008_report.py` | 把 WBO 短线主战场链 2008 起完整回测结果落盘到手册 §143 + SCRIPTS.md。 | `python smalltools/report/short_bt2008_report.py` |
| `six_month_review.py` | 四周期任意区间回溯（买什么股+收益）+ 指定周选股 —— 可复用工具。 | `python smalltools/report/six_month_review.py` |
| `table_csv.py` | 表格分段 → 单文件 CSV → 统一长截图（2026-09-12 用户方案）。 | `python smalltools/report/table_csv.py` |
| `table_img.py` | 选股候选表格 → PNG 图片（企微 image 消息专用，2026-09-08）。 | `python smalltools/report/table_img.py` |
| `table_xlsx.py` | 分段文本表 → XLSX（2026-09-12 新增，与 CSV / 长图同一份 `_table_csv.normalize` 口径）。 | `python smalltools/report/table_xlsx.py` |
| `weekly_refit.py` | 每周参数保鲜：增量回溯 → 导出参数 → 上传 COS → 推送简报（2026-09-20）。 | `python smalltools/report/weekly_refit.py` |
| `wf_2008_report.py` | 2008 起 walk-forward 回溯拟合 → xlsx + 截图 + 推送微信群（2026-09-19 用户需求）。 | `python smalltools/report/wf_2008_report.py` |
| `yankuang_points.py` | 兖矿能源 wave 买卖点实查（2026-11-23）—— 回答用户"有没有找到买点卖点"。 | `python smalltools/report/yankuang_points.py` |
