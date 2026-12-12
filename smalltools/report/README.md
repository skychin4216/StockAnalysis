# `smalltools/report` — 复盘报告与表格

Markdown/CSV/PNG/Excel 产出、月度与专项复盘

- 脚本数：**9**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `hindsight_report.py` | 事后诸葛亮分析（hindsight）—— 中/长线每满 3 个月一次 | `python smalltools/report/hindsight_report.py` |
| `huabao_bb.py` | BB乖离率(BIAS6) = 乖离率BIAS(6) 拐头信号（2026-11-21 最终定案，算法单一事实源）。 | `python smalltools/report/huabao_bb.py` |
| `nodes_exec_report.py` | 节点执行核对 / bypass 审计（XML DAG 主线，双端同源 usecase_pipeline.py） | `python smalltools/report/nodes_exec_report.py` |
| `refit_experiment.py` | 拟合窗口对比实验（不重跑回溯扫描，直接复用 _records 已持久化信号） | `python smalltools/report/refit_experiment.py` |
| `six_month_review.py` | 四周期任意区间回溯（买什么股+收益）+ 指定周选股 —— 可复用工具。 | `python smalltools/report/six_month_review.py` |
| `table_csv.py` | 表格分段 → 单文件 CSV → 统一长截图（2026-09-12 用户方案）。 | `python smalltools/report/table_csv.py` |
| `table_img.py` | 选股候选表格 → PNG 图片（企微 image 消息专用，2026-09-08）。 | `python smalltools/report/table_img.py` |
| `table_xlsx.py` | 分段文本表 → XLSX（2026-09-12 新增，与 CSV / 长图同一份 `_table_csv.normalize` 口径）。 | `python smalltools/report/table_xlsx.py` |
| `weekly_refit.py` | 每周参数保鲜：增量回溯 → 导出参数 → 上传 COS → 推送简报（2026-09-20）。 | `python smalltools/report/weekly_refit.py` |
