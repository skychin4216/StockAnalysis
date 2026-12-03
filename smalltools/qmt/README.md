# `smalltools/qmt` — QMT / 迅投

DAT 导入、历史补全、心跳状态、模拟持仓与成交回写

- 脚本数：**20**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `qmt_dat_import.py` | 从 QMT 本地 DAT 日线文件补全 kline_store 历史（不依赖 xtdata 服务）。 | `python smalltools/qmt/qmt_dat_import.py` |
| `qmt_data_source.py` | 数据源（2026-11-26 用户定稿简化版）：本地 kline_store 唯一数据源。 | `python smalltools/qmt/qmt_data_source.py` |
| `qmt_demo_flow.py` | QMT 完整链路演示（2026-11-20）：选股 → 挂单 → 撤单。 | `python smalltools/qmt/qmt_demo_flow.py` |
| `qmt_fills_apply.py` | QMT 成交回报 → qmt_live 持仓事实源 回写（2026-11-19）。 | `python smalltools/qmt/qmt_fills_apply.py` |
| `qmt_history_probe.py` | QMT历史K线能力探测说明 + 生成全历史导出指令（2026-11-26）。 | —（库模块） |
| `qmt_history_sync.py` | QMT 全历史 qmt_kline_store 管理（2026-11-28 全量改造）。 | `python smalltools/qmt/qmt_history_sync.py` |
| `qmt_import.py` | QMT（迅投 xtquant）分钟线导入 —— **备用通道，开户后即可用**（2026-09-20 预置）。 | `python smalltools/qmt/qmt_import.py` |
| `qmt_inner_config.py` | QMT 内置 Python 桥接配置 + 指令文件（2026-11-18）。 | `python smalltools/qmt/qmt_inner_config.py` |
| `qmt_live.py` | QMT 实盘持仓（qmt_live 账户）独立事实源 + 与 PC 持仓视图合并（2026-11-19）。 | `python smalltools/qmt/qmt_live.py` |
| `qmt_minute_sync.py` | QMT 历史分时补拉请求生成 + 严格校验后处理（2026-11-27）。 | `python smalltools/qmt/qmt_minute_sync.py` |
| `qmt_pool_export.py` | 导出股池代码列表给 QMT 内置策略（2026-11-21）。 | `python smalltools/qmt/qmt_pool_export.py` |
| `qmt_preflight.py` | QMT 模拟交易启动预检（2026-11-23）—— 明天开盘前跑一次。 | `python smalltools/qmt/qmt_preflight.py` |
| `qmt_probe.py` | 探测QMT历史日线：诊断为什么get_market_data2只返回1根。 | —（库模块） |
| `qmt_request.py` | 请求QMT立即导出指定股票的K线/分时（2026-11-26）。 | `python smalltools/qmt/qmt_request.py` |
| `qmt_sim_audit.py` | QMT 模拟盘对账可视化（2026-11-27 用户要求：PC 侧从 fills/日志重建模拟持仓台账）。 | `python smalltools/qmt/qmt_sim_audit.py` |
| `qmt_sim_positions.py` | QMT 模拟盘持仓台账（2026-11-27 用户要求：模拟盘没有持仓怎么验证？应该有）。 | `python smalltools/qmt/qmt_sim_positions.py` |
| `qmt_sim_to_view.py` | QMT 模拟持仓台账 sim_positions.json → PC 银泰账户(qmt_live)持仓视图（2026-11-27）。 | `python smalltools/qmt/qmt_sim_to_view.py` |
| `qmt_snapshot.py` | QMT 内置策略导出的实时快照读取器（2026-11-20）。 | `python smalltools/qmt/qmt_snapshot.py` |
| `qmt_status.py` | QMT 全景状态汇总（2026-11-28）：CLI + exe UI 单一事实源。 | `python smalltools/qmt/qmt_status.py` |
| `qmt_store_sync.py` | QMT 当日实时 → 本地 kline_store 单一写回（2026-11-26 用户定稿架构）。 | `python smalltools/qmt/qmt_store_sync.py` |
