# `smalltools/august` — 2026-08 历史专项

单月窗口的拟合/诊断/复盘脚本，只读历史结论，不再进主链

- 脚本数：**5**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `august_diag.py` | 8月拟合诊断:农业/创新药/煤炭 走势形态 + 信号失败原因分析。 | `python smalltools/august/august_diag.py` |
| `august_fit.py` | 8月拟合:验证「扩池 + 策略」能否在暴涨前选出农业种植/创新药。 | `python smalltools/august/august_fit.py` |
| `august_report.py` | 临时脚本：收集 2026 年 8 月全部选股信号（含板块/市值信息待补充）。用完即删。 | —（库模块） |
| `august_rotation_fit.py` | 8月板块轮动拟合：验证「板块20日动量转正 → 板块内选20日动量最强个股」能否吃到农业/创新药。 | `python smalltools/august/august_rotation_fit.py` |
| `august_selection.py` | 8 月选股综合报告（临时脚本，用完即删）。 | —（库模块） |
