# `smalltools/push` — 推送编排

推送包组装、通道、去重清洗、演练与回放

- 脚本数：**6**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `push_bundle.py` | 把「PC 推送」变成结构化 JSON（header/rows），供 APK 远程下载后直接出表格 + 图表。 | `python smalltools/push/push_bundle.py` |
| `push_channel.py` | 微信推送统一入口（方案B：企业微信机器人优先，逐步摆脱第三方公众号依赖）。 | —（库模块） |
| `push_drill.py` | 四类推送链路演练（2026-11-07 用户需求）。 | `python smalltools/push/push_drill.py` |
| `push_holdings.py` | 实仓一键推送 → APK「股票」Tab（2026-09-23 用户需求 ③）。 | `python smalltools/push/push_holdings.py` |
| `push_text_cli.py` | 文本推送命令行助手（2026-09-09，供 CodeBuddy automation/三次板块挖掘推送调用）。 | `python smalltools/push/push_text_cli.py` |
| `push_kline_years.py` | K 线按年分片导出 + USB 直推手机（2026-12-04）。 | `python smalltools/push/push_kline_years.py` |
