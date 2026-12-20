# `smalltools/daemon` — 盘段守护

bridge / scan / publish / holdings_flow / responder 五个守护 + 状态机

- 脚本数：**6**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `bridge_daemon.py` | bridge 守护（2026-09-19）：把「本机 API」+「COS 中继轮询」合成**一个**守护进程。 | `python smalltools/daemon/bridge_daemon.py` |
| `daemon_ctl.py` | 四个后台守护的统一控制层（2026-09-19 用户需求）。 | `python smalltools/daemon/daemon_ctl.py` |
| `daemon_guard.py` | **看门狗（2026-12-08）**：08:55 自检 bridge/scan/publish/holdings_flow/responder，缺的自动 start；`--dry` 只报告、`--install-task/--remove-task` 管计划任务；日志 `run/daemon_guard.log`。双击入口 `daemon_guard_0855.bat`。 | `python smalltools/daemon/daemon_guard.py` |
| `daemon_health.py` | **守护健康统一模块（2026-12-16，手册 §191）**：四个事实源 —— ①存活真相源三态 `probe_alive()`（ALIVE/DEAD/**UNKNOWN**，psutil cmdline 为主 + pid 文件为辅，拿不到结论返回 UNKNOWN 而不是 False）②探针自检 `probe_self_test()`（失效时 watchdog 整轮跳过、不派生实例）③独立心跳文件 `write_heartbeat()` → `run/heartbeat/<tag>.json`（不再依赖日志 mtime）④退出码分类 `classify_exit()`（5=沙箱拦截 / 0=正常 / 其它=真崩溃）+ 失败退避表 `backoff_*`。**新代码一律走它，不要另写一套探活逻辑。** | `python smalltools/daemon/daemon_ctl.py health` |
| `holdings_flow_daemon.py` | 持仓 + 板块资金流联合监控守护（2026-09-17 用户需求）。**2026-12-08 起**每轮结束后在交易时段内插入「短T出场」快循环：`SHORT_T_EXIT_INTERVAL=600`（10 分钟）跑一次 `smalltools/live/short_t_exit.py`，`SHORT_T_EXIT_AUTO=report\|on\|off`（默认 on，真卖出仍需 `TRADE_LIVE=1`），出场模式 `T_EXIT_MODE=hold5\|partial\|off`（默认 hold5=持满5日+−6%灾难止损），ETF 由 `short_t_exit._is_etf()` 跳过（趋势持有不做短T）。 | `python smalltools/daemon/holdings_flow_daemon.py` |
| `msg_responder.py` | APK ↔ PC「登录即聊」常驻应答器（无 GUI 版，2026-09-22）。 | `python smalltools/daemon/msg_responder.py` |
| `watchdog.py` | 守护看门狗（保活核心 / 防挂死）。 | `python smalltools/daemon/watchdog.py` |
