---
name: exe-manual-refresh
description: StockAnalysis/AutoQuant exe 页面禁止自动刷新/自动取数/自动执行；必须提供显式刷新控件，用户点击后才执行（后台自动选股、自动做T、QMT挂单监控等守护进程除外）。当你要给 exe 新加/修改页面、Tab、LazyTab 预热、QTimer 定时刷新、showEvent 自动加载，或排查「打开 exe 卡在加载中 / 切页很慢 / 网络一直请求」时使用。
---

# exe 端手动刷新纪律（2026-12-22 用户明确要求）

## 规则

1. **exe 页面打开/切页/showEvent 不得自动刷新或自动执行算法**：
   - 禁止 `QTimer` 周期刷新（`self._timer.start()` / `timeout -> refresh`）。
   - 禁止 `QTimer.singleShot(0/400/1500/2500, self.refresh)` 这类「先画页面再自动加载」的旧写法。
   - 禁止 `showEvent` 里自动 `refresh()` / `reload()` / `_compute()` / 起 QThread 取数。
   - 禁止启动后自动预热页面（`app.py` 的 `_prewarm_common_tabs` 已移除；它会在 GUI 线程同步构造页面，导致首屏停在「加载中：四周期刷新…」）。
   - 禁止构造时自动跑 `load_store()` / `quad_refresh` / 联网拉取 / 全池扫描等重操作。
2. **每个需要数据的 exe 页面必须提供显式刷新控件**（`刷新` / `重算` / `计算` / `重新加载`），数据/算法只在按钮的 click 槽里执行。
   - 页面初始态显示占位提示（如「点击右上角「刷新」加载」）或纯本地缓存文本；缓存文案不得写「后台刷新中」。
   - 刷新期间按钮置灰 + 文案反馈（`刷新中…`），完成后恢复。
3. **允许保留的自动行为（仅限静态/本地、无重计算）**：
   - 纯 UI 构建、读取极小本地配置/门控状态用于回显（如任务管理的任务列表、实盘闸门勾选状态）。
   - 用户点击后才启动的显式开关（如任务管理「⏱ 自动运行」复选框、实盘闸门勾选），这是用户主动选择，不是页面自动刷新。
   - 用户点击动作后的收尾刷新（如点了「写入订单」后刷新列表）。
4. **不受此规则约束（继续自动运行）**：
   - 后台守护进程：`publish`（自动选股/推送）、`scan`、`holdings_flow`、`bridge`、`qmt_heartbeat`、`qmt_order_monitor`（自动做T/反T监控）、`responder`、`watchdog`。
   - 退出 exe 不影响这些守护；exe 只是查看/操作前端。
5. **自动交易组页面导航（2026-12-22 定稿）**：
   - `交易与运维`：单页（无内嵌子页签），5 个场景按钮 + 右侧 `📖 README`；不再放实盘闸门。
   - `任务管理`：实盘闸门（TRADE_LIVE + 四周期）+ 任务列表 + 任务设置/执行流水/运行日志（原 `模拟盘任务管理`）。
   - `QMT` 与 `模拟盘` 同级并列：QMT=实盘账户；模拟盘=paper 账户/持仓/执行流水。
   - `QMT系统状态`：桥接文件卡片 + 日志，手动刷新，双击卡片放大。

## 改完怎么验

```bash
# 1) 扫残留：除用户显式开关/本地静态渲染外，应无自动刷新触发
grep -rn "QTimer.singleShot\|_timer.start\|auto_chk\|自动刷新" AutoQuant/ui/gui/*.py | grep -v "#"
# 2) 语法 + 离屏实例化（构造时不得卡顿/起线程/联网）
python -m py_compile AutoQuant/ui/gui/<改动文件>.py
# 3) 打包后 UIA 验证：首次切页不自动加载，点「刷新」后才有状态变化/数据出现
python smalltools/tools/exe_ui_click_probe.py "E:/Android/StockAnalysis/AutoQuant/dist/AutoQuant-GUI/AutoQuant-GUI.exe"
```

历史教训：2026-12-22 用户在 `自动交易` 页面看到一直停在「加载中：四周期刷新…」——根因是 `app.py` 启动 2.5s 后在 GUI 线程 `_prewarm_common_tabs()` 同步构造 12 个页面（含 refresh_tab/trade_ops/qmt_monitor 等），页面自身又带 2s/15s/30s 自动刷新定时器。现已全部改为手动刷新。
