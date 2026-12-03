# `smalltools/dip` — 抄底信号

超跌、连跌、右侧确认、反弹统计与回测

- 脚本数：**5**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `dip_confirm.py` | 抄底确认：指数定档(SSA) + 情绪分大盘化（2026-10-14）。 | `python smalltools/dip/dip_confirm.py` |
| `dip_rebound_stat.py` | 大盘抄底信号回溯统计（2015-01 ~ 2026-09-07） | `python smalltools/dip/dip_rebound_stat.py` |
| `dip_right_side_bt.py` | 抄底「右侧确认」对照回测（任务10 第2条，2026-11-14）。 | `python smalltools/dip/dip_right_side_bt.py` |
| `dip_scan.py` | 抄底扫描（PC/exe 侧，2026-10-14）—— 与 APK 抄底 tab 同口径。 | `python smalltools/dip/dip_scan.py` |
| `dip_streak_bt.py` | 连跌反弹策略回测（2026-10-24 v2）。 | `python smalltools/dip/dip_streak_bt.py` |
