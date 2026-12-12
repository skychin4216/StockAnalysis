# `smalltools/daemon` — 盘段守护

bridge / scan / publish / holdings_flow / responder 五个守护 + 状态机

- 脚本数：**5**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `bridge_daemon.py` | bridge 守护（2026-09-19）：把「本机 API」+「COS 中继轮询」合成**一个**守护进程。 | `python smalltools/daemon/bridge_daemon.py` |
| `daemon_ctl.py` | 四个后台守护的统一控制层（2026-09-19 用户需求）。 | `python smalltools/daemon/daemon_ctl.py` |
| `holdings_flow_daemon.py` | 持仓 + 板块资金流联合监控守护（2026-09-17 用户需求）。 | `python smalltools/daemon/holdings_flow_daemon.py` |
| `msg_responder.py` | APK ↔ PC「登录即聊」常驻应答器（无 GUI 版，2026-09-22）。 | `python smalltools/daemon/msg_responder.py` |
| `watchdog.py` | 守护看门狗（保活核心 / 防挂死）。 | `python smalltools/daemon/watchdog.py` |
