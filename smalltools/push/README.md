# `smalltools/push` — 推送编排

推送包组装、通道、去重清洗、演练与回放

- 脚本数：**9**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `push_bt_result.py` | 把统一 Pipeline 的完整回测结论推送到 APK「股票」Tab（kind=candidates）。 | `python smalltools/push/push_bt_result.py` |
| `push_bundle.py` | 把「PC 推送」变成结构化 JSON（header/rows），供 APK 远程下载后直接出表格 + 图表。 | `python smalltools/push/push_bundle.py` |
| `push_channel.py` | 微信推送统一入口（方案B：企业微信机器人优先，逐步摆脱第三方公众号依赖）。 | —（库模块） |
| `push_clean.py` | 重建清洁的 push_latest.json（2026-11-26）：去占位符/乱码，更新wave_alerts。 | `python smalltools/push/push_clean.py` |
| `push_drill.py` | 四类推送链路演练（2026-11-07 用户需求）。 | `python smalltools/push/push_drill.py` |
| `push_holdings.py` | 实仓一键推送 → APK「股票」Tab（2026-09-23 用户需求 ③）。 | `python smalltools/push/push_holdings.py` |
| `push_qq.py` | 把内容**直达**推送到 QQ（QQ邮箱 SMTP）。 | `python smalltools/push/push_qq.py` |
| `push_replay.py` | 盘外选股逐日回放 + ETF持仓前五低吸 回溯拟合（2026-09-06）。 | `python smalltools/push/push_replay.py` |
| `push_text_cli.py` | 文本推送命令行助手（2026-09-09，供 CodeBuddy automation/三次板块挖掘推送调用）。 | `python smalltools/push/push_text_cli.py` |
