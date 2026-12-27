# `smalltools/qmt` — QMT / 迅投

DAT 导入、历史补全、心跳状态、模拟持仓与成交回写

- 脚本数：**30**（2026-12-19 新登记 `qmt_period_history.py`：QMT 60m/120m/30m/日K 周期历史 + 1h 合成 120m；2026-12-18 登记 `qmt_signal_eval.py`；含 `qmt_meta_sim.py`、`qmt_order_keepalive.py`、`qmt_order_watch.py`、`qmt_instance_ctl.py`）
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `qmt_dat_import.py` | 从 QMT 本地 DAT 日线文件补全 kline_store 历史（不依赖 xtdata 服务）。**`--check` = QMT 日线新鲜度体检**（只读，报每只票最后一根 K 线日期分布，用来判断 QMT 客户端有没有自动下载；实测 2026-12-16：SH 2587 只里 2578 只停在 12-11、SZ 542 只里 478 只停在 12-09 → **没自动跟上**，需在 QMT 客户端「数据管理 → 历史数据下载」手动补）。⚠ 方向别搞反：这是把 **QMT 的数据补进 PC 的 kline_store**，PC 自己的 kline_store 由守护每天自动补（腾讯源），与 QMT 本地 DAT 是两套数据。 | `python smalltools/qmt/qmt_dat_import.py --check`（体检，只读）/ `--all --apply`（补历史） |
| `qmt_data_source.py` | 数据源（2026-11-26 用户定稿简化版）：本地 kline_store 唯一数据源。 | `python smalltools/qmt/qmt_data_source.py` |
| `qmt_demo_flow.py` | QMT 完整链路演示（2026-11-20）：选股 → 挂单 → 撤单。 | `python smalltools/qmt/qmt_demo_flow.py` |
| `qmt_force_select.py` | QMT「强制选择」+ 模拟盘链路自检（2026-12-06）：数据源档位落盘、集合竞价龙头、绕开非交易时段闸把候选写进模拟单、心跳/订单/成交/持仓一屏诊断。exe 运维页「QMT 强制选择」的单一事实源。 | `python smalltools/qmt/qmt_force_select.py` |
| `qmt_fills_apply.py` | QMT 成交回报 → qmt_live 持仓事实源 回写（2026-11-19）。 | `python smalltools/qmt/qmt_fills_apply.py` |
| `qmt_history_probe.py` | QMT历史K线能力探测说明 + 生成全历史导出指令（2026-11-26）。 | —（库模块） |
| `qmt_period_history.py` | QMT 高周期历史（60m=1h / 30m / 5m / 日K）+ 120m 合成（2026-12-19）：QMT `get_market_data2` 原生无 120m，用 1h 每 2 根合成 1 根 120m（上午10:30+11:30 / 下午14:00+15:00）。请求 `period_history_request.json` → WBO `_fetch_period_history` 导出 `period_history_export.json` → `--build` 落 `data/period_history/{period}.json` + `120m.json`。 | `python smalltools/qmt/qmt_period_history.py --request --from-holdings --period 1h` / `--build` / `--status` / `--selftest` |
| `qmt_history_sync.py` | QMT 全历史 qmt_kline_store 管理（2026-11-28 全量改造）。2026-12-19：`--request-etf` 把 27 只主题 ETF 并入全历史请求队列（WBO `get_market_data2` 拉 ETF 日线，断点续传）；PC `etf_sector_trend.py` 每日自动排队并优先消费 QMT 数据。 | `python smalltools/qmt/qmt_history_sync.py --request-etf` / `--status` |
| `qmt_import.py` | QMT（迅投 xtquant）分钟线导入 —— **备用通道，开户后即可用**（2026-09-20 预置）。 | `python smalltools/qmt/qmt_import.py` |
| `qmt_inner_config.py` | QMT 内置 Python 桥接配置 + 指令文件（2026-11-18）。 | `python smalltools/qmt/qmt_inner_config.py` |
| `qmt_live.py` | QMT 实盘持仓（qmt_live 账户）独立事实源 + 与 PC 持仓视图合并（2026-11-19）。 | `python smalltools/qmt/qmt_live.py` |
| `qmt_minute_history.py` | QMT 分钟级历史请求（2026-12-05）：生成 `minute_history_request.json`，QMT 内置策略回补到 `minute_export_history.json`；`--from-picks` 从今日候选生成，`--status` 看回补情况。 | `python smalltools/qmt/qmt_minute_history.py --status` |
| `qmt_minute_sync.py` | QMT 历史分时补拉请求生成 + 严格校验后处理（2026-11-27）。 | `python smalltools/qmt/qmt_minute_sync.py` |
| `qmt_pool_export.py` | 导出股池代码列表给 QMT 内置策略（2026-11-21）。 | `python smalltools/qmt/qmt_pool_export.py` |
| `qmt_preflight.py` | QMT 模拟交易启动预检（2026-11-23）—— 明天开盘前跑一次。 | `python smalltools/qmt/qmt_preflight.py` |
| `qmt_probe.py` | 探测QMT历史日线：诊断为什么get_market_data2只返回1根。 | —（库模块） |
| `qmt_request.py` | 请求QMT立即导出指定股票的K线/分时（2026-11-26）。 | `python smalltools/qmt/qmt_request.py` |
| `qmt_sim_audit.py` | QMT 模拟盘对账可视化（2026-11-27 用户要求：PC 侧从 fills/日志重建模拟持仓台账）。 | `python smalltools/qmt/qmt_sim_audit.py` |
| `qmt_sim_positions.py` | QMT 模拟盘持仓台账（2026-11-27 用户要求：模拟盘没有持仓怎么验证？应该有）。 | `python smalltools/qmt/qmt_sim_positions.py` |
| `qmt_sim_to_view.py` | QMT 模拟持仓台账 sim_positions.json → PC 银泰账户(qmt_live)持仓视图（2026-11-27）。 | `python smalltools/qmt/qmt_sim_to_view.py` |
| `qmt_snapshot.py` | QMT 内置策略导出的实时快照读取器（2026-11-20）。 | `python smalltools/qmt/qmt_snapshot.py` |
| `qmt_signal_eval.py` | QMT 委托（=策略信号）生成后涨跌效果统计（2026-12-18）：买入看涨/卖出看跌方向收益，D+1/3/5/10 收盘、D+1~5 有利/不利区间；中性区间 ±1% 忽略（平不计胜负）；有效胜率/盈亏比/期望/分桶（大涨≥5%~大跌≤-5%）与按方向/执行主体拆分。写 `data/stats/qmt_signal_eval.json`，exe QMT 页「📊 策略效果」同源。 | `python smalltools/qmt/qmt_signal_eval.py`（`--json` / `--neutral 2.0`） |
| `qmt_status.py` | QMT 全景状态汇总（2026-11-28）：CLI + exe UI 单一事实源；2026-12-07 增 `meta_export` 60 分钟新鲜度闸（`meta_full_export.json` / `cb_export.json`）。 | `python smalltools/qmt/qmt_status.py` / `--json` |
| `qmt_meta_sim.py` | PC 侧 mock `ContextInfo` 强制运行 `WBO_Meta.py`（2026-12-07）：验证 v20261207a 中文日志、init 首导出、600s 节流续跑与 `run_time` 注册；导出固定写 `output/qmt_meta_sim/`，绝不碰 `data/qmt_bridge/`。 | `python smalltools/qmt/qmt_meta_sim.py --runs 2 --cb-codes 113050.SH 123138.SZ` |
| `qmt_order_keepalive.py` | 订单心跳续期公共单一事实源（2026-12-07）：每 8s 重签 token + 刷 live_heartbeat，最长 300s，订单消费即停；`qmt_force_select.py --push/--keepalive` 与 `live.auto_orders` 共用，`start_keepalive_bg()` 供守护进程后台拉起。安全闸不放宽、不改 orders/consumed。 | `python smalltools/qmt/qmt_force_select.py --keepalive 300` |
| `qmt_order_watch.py` | 订单生成链路监控（2026-12-07）：轮询 orders.json/fills.json/心跳 + QMT 两类日志的 POLL_ORDERS→SUBMIT→PASSORDER→DEAL，变化即输出，日志落 `output/qmt_order_watch_YYYYMMDD.log`。 | `python smalltools/qmt/qmt_order_watch.py --minutes 80 --interval 20` |
| `qmt_store_sync.py` | QMT 当日实时 → 本地 kline_store 单一写回（2026-11-26 用户定稿架构）。 | `python smalltools/qmt/qmt_store_sync.py` |
| `qmt_instance_ctl.py` | QMT 客户端 / 策略实例运维（2026-12-06）：盘点活跃/僵死 reqid、开机自启、模型周期与历史起始；清僵死实例只能重启客户端（无 PC 侧停止运行中策略的 SDK 接口）。`--show-period` / `--set-period WBO_Meta 1d` 默认只读，加 `--apply` 才走「停→备份→写 peroid→启→核对 doRun m_period」。进程控制在 IDE 沙箱会被拦，须系统终端执行；exe「QMT 强制选择 → ⑦ 实例运维与周期」。 | `python smalltools/qmt/qmt_instance_ctl.py --status` |
| `qmt_contract_meta.py` | QMT 合约/状态元数据 + WBO_Meta 全量 API 探测 + 可转债 T+0 数据的 PC 唯一消费端（2026-12-06）。 | `python smalltools/qmt/qmt_contract_meta.py --check` / `--full` / `--cb` |
| `order_lifecycle_sim.py` | 交易挂单全生命周期离线模拟 + 日志核查（2026-12-27）：下单/撤单/未成交斜率涨跌/破位/超时/收盘/反T截止/重挂上限/冷却/桥接调用，隔离日志 `output/order_lifecycle_sim.jsonl`，绝不碰真实 QMT 队列。 | `python smalltools/qmt/order_lifecycle_sim.py` |
