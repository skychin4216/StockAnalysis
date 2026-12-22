---
name: exe-manual-refresh
description: StockAnalysis/AutoQuant exe 页面刷新纪律（2026-12-22 修订）：只有需要算法计算/联网扫描的页面才等用户点刷新；纯本地 JSON/本地状态/实时行情读取的页面进入或切换即显示，同时保留右上角「🔄 刷新」强制刷新（后台自动选股、自动做T、QMT挂单监控等守护进程除外）。当你要给 exe 新加/修改页面、Tab、LazyTab、showEvent 自动加载、QTimer 定时刷新、刷新按钮位置或排查「打开 exe 卡在加载中 / 切页很慢 / 页面空白」时使用。
---

# exe 端刷新纪律（2026-12-22 用户最终口径）

## 核心规则

1. **只有需要算法/重计算的页面才手动刷新**（不自动跑）：
   - 做T / 波段 / 解套（`trade_params` + `t_position.advice` 算法）
   - 抄底扫描（`dip_scan.scan` 联网+全池计算；但进入先显示上次扫描缓存）
   - 因子体检 / LGBM 回测（`factor_tab` 按钮）
   - 选股刷新（`refresh_tab` 四周期）、池扫描（`stock_tab` scan）、回测/拟合
   - 这些页面禁止在构造/`showEvent`/QTimer 里自动执行算法；必须有显式刷新按钮。
2. **纯本地读取/本地状态/实时报价的页面进入或切换即显示**（允许构造或 `showEvent` 自动刷新，同时保留右上角「🔄 刷新」强制刷新）：
   - 备选池、雷达 top10、ETF（本地 `etf_live_picks.json`）、高息（缓存）、抄底（仅上次缓存）
   - 股池 行业/概念（`market_hot_tab`：先读磁盘缓存，再后台线程刷新；不阻塞显示）
   - 行情（`market_overview_tab`）、持仓账户/通知/做T巡诊、QMT（先显示缓存再后台刷新）、QMT系统状态、模拟盘、任务管理、守护状态
   - 命令表、经验笔记、热点新闻、策略清单、Pipeline 列表、设置、统计与信号（本地 JSON/目录读取）
   - 判断标准：不跑算法、不扫全池、不阻塞主线程；耗时读取放 QThread/后台线程，不阻塞页面切换。
3. **禁止**：
   - 禁止 `QTimer` 周期刷新（除非用户显式勾选的「自动运行」开关）。
   - 禁止启动时同步预热页面（`_prewarm_common_tabs` 已删除）；禁止在 GUI 线程同步 `load_store()` / 全池扫描 / 4s 网络请求（如 `rt_quote` 必须放后台线程）。
   - 缓存文案不得写「后台刷新中」；可以显示「缓存时间 + 右上角可刷新」。
4. **刷新控件位置**：所有页面的刷新控件放**页面右上角**（顶行最右）；若是子页签（如 持仓 → 账户/做T/波段/解套/通知/做T巡诊），用 `QTabWidget.setCornerWidget(btn, Qt.TopRightCorner)` 与页签同一水平线，不要另起一行放在左上。
5. **字体可读性**：深色页按钮/表格文字避免 10px 暗灰（如 `#5F6B7A/#555/#666`）；QMT 工具栏按钮 12px/600/白字、分组标签 `#C5D0DC`；表格显式高对比样式。
6. **不受此规则约束（继续自动运行）**：
   - 后台守护进程：`publish`、`scan`、`holdings_flow`、`bridge`、`qmt_heartbeat`、`qmt_order_monitor`、`responder`、`watchdog`。
7. **自动交易组页面导航（2026-12-22 定稿）**：
   - `交易与运维`：单页，5 场景 + `📖 README`，无实盘闸门。
   - `任务管理`：实盘闸门 + 任务列表/设置/流水/日志 + 选股自动单参数。
   - `QMT`（实盘账户）与 `模拟盘`（paper 账户）同级；`QMT系统状态` 独立页。

## 改完怎么验

```bash
python -m py_compile AutoQuant/ui/gui/<改动文件>.py
# 离屏实例化：纯本地页面应立即有数据，算法页面不得自动起线程/扫描
QT_QPA_PLATFORM=offscreen python -c "import sys; sys.path.insert(0,'AutoQuant'); from PyQt5.QtWidgets import QApplication; app=QApplication([]); from ui.gui.<tab> import <Cls>; w=<Cls>()"
# 打包后 UIA：切页即显示本地数据；算法页初始不计算；右上角刷新按钮存在
python AutoQuant/build.py --mode 1 --no-pause --kill
```

历史教训：2026-12-22 早先一刀切禁止所有自动刷新，导致备选池/行业概念/持仓/系统状态等纯读取页进入空白，用户明确纠正「不需要算法就能显示的立即显示，只有算法页才点刷新」；另 `ambush_tab` 曾因 `_data_dir()` frozen 路径指向 exe/data 而读不到 `picks/ambush_top5.json`，`rt_quote` 同步调用阻塞 4s —— 均已修复（后台线程 + 仓库 data 优先）。
