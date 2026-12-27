# `smalltools/tools` — 工具与运维

数据修补、架构图、参数导出、E2E、密钥与自检

- 脚本数：**30**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `bb_family.py` | BB 家族三信号（2026-11-21）—— 依据《BB指标全解手册》，通用指标，非券商特有。 | `python smalltools/tools/bb_family.py` |
| `cli_smoke.py` | 核心功能 CLI 冒烟（2026-12-03 目录重构后验证）：逐个跑真实入口，记录耗时/退出码/首行输出。 | `python smalltools/tools/cli_smoke.py` |
| `cost_floor.py` | 主力成本算法（第三法）：「被守护的底线」法（阶梯式）。 | `python smalltools/tools/cost_floor.py` |
| `dead_cat.py` | 死猫跳（下跌中继）实时检测器。 | `python smalltools/tools/dead_cat.py` |
| `fix_cache_names.py` | 用腾讯实时接口批量解析股票名称，更新 data/kline_store.json 中的 name 字段 | `python smalltools/tools/fix_cache_names.py` |
| `gui_tab_smoke.py` | exe/源码 GUI 全 Tab 功能冒烟（离屏，2026-12-03 目录重构后建立）。 | `python smalltools/tools/gui_tab_smoke.py` |
| `exe_perf_probe.py` | exe 页面切换性能自动巡检（2026-12-18）：启动真实 exe + `AQ_DEBUG_PORT` 逐页 `goto` / QMT 分段 `click` 计时，输出 `output/exe_perf_report.json`；区分首次构造与常态卡顿。 | `python smalltools/tools/exe_perf_probe.py` |
| `exe_smoke_full.py` | exe 全 UI 冒烟（2026-12-17 APK UI 同步后）：导航结构 + 策略信号统计 6 子页（含信号效率重算）+ 工作台/行情/股池雷达五路/持仓四页/自动交易/远程/命令表/我的，15 组检查，输出 `output/exe_smoke_report.json`。 | `python smalltools/tools/exe_smoke_full.py` |
| `idea_scan.py` | 《选股思路》文档策略综合验证（短线/中线，仅用现有日K+量数据）。 | `python smalltools/tools/idea_scan.py` |
| `market_regime_boost.py` | 市场分档补充信号（2026-11-29 §126 用户任务3）。 | —（库模块） |
| `mcp_stock_server.py` | 股票数据 MCP server（stdio，纯 JSON-RPC，不依赖 mcp 第三方包，任何 python 环境可跑）。 | `python smalltools/tools/mcp_stock_server.py` |
| `exe_startup_mem.py` | **exe 启动内存/耗时基线测量（2026-12-12 转正）**：启动 exe 并按秒采样工作集（tasklist CSV），输出峰值 + `alive 3s→10s` 间隔（事件循环阻塞时长），落 `output/exe_startup_mem_<ts>.json`。用它定位/验证过「合并持仓页回退全量 413MB 行情库」（1.1GB→26.8MB，间隔 33s→7s）。 | `python smalltools/tools/exe_startup_mem.py <exe> [秒]` |
| `exe_ui_click_probe.py` | **exe 界面实机点击探针（2026-12-12 转正）**：pywinauto UIA 实机点一遍 exe 界面，验证按钮存在/点击生效/状态文案变化（承接手册 §165.5「exe 的 UI 改动必须实机点一遍」纪律）。 | `python smalltools/tools/exe_ui_click_probe.py <exe> [reuse]` |
| `exe_ui_memory.py` | **exe UI 逐页内存 profiling（2026-12-13 转正）**：逐页点击 + 采工作集，定位「只有点开某页才触发的全量 load_store」（启动 profiling 抓不到，因 LazyTab 不点不加载）。抓出过「巡诊」+807MB /「技术扫描」+707MB 两处残留，均已改分片。 | `python smalltools/tools/exe_ui_memory.py <exe>` |
| `exe_ui_smoke_sweep.py` | **exe 实机 UIA 全控件冒烟（2026-12-27）**：自动启动/复用 exe、按 UIA 控件树点遍所有可见 TabItem 与安全按钮、同 PID 模态弹窗自动点 OK（复用 `exe_ui_click_probe.start_dialog_watcher`），检查崩溃/错误弹窗/stderr 与内存，输出 `output/exe_ui_smoke_sweep.json`。 | `python smalltools/tools/exe_ui_smoke_sweep.py` |
| `name_filter.py` | 名称级排除（2026-09-19 用户需求：所有 ST / *ST / 退市整理票一律剔除）。 | —（库模块） |
| `params_by_stake.py` | 三态参数视图：`{stake}/{period}/{param}`（2026-11-01）。 | `python smalltools/tools/params_by_stake.py` |
| `phase_migration_map.py` | 旧 DAG → 四相（5 层）DAG 映射表生成器（2026-11-01）。 | `python smalltools/tools/phase_migration_map.py` |
| `pick_attribution.py` | 选股归因：最近 N 个交易日的「选到的股票」表现 + 「漏选的热涨股」对比。 | `python smalltools/tools/pick_attribution.py` |
| `proc_lock.py` | 跨进程文件锁（单一事实源）。 | —（库模块） |
| `publish_close_round.py` | 收盘选股整轮补推（表格正文版，2026-11-06）。 | `python smalltools/tools/publish_close_round.py` |
| `push_bigfile.py` | 命名 push：USB 直连把 >1MB 大文件 adb push 到 APK 固定目录，免走 COS 流量。 | `python smalltools/tools/push_bigfile.py` |
| `recent_regime.py` | 近期市场状态与选股赢率下滑归因（可作为模块导入，供远程控制 backtest.quarter 复用） | `python smalltools/tools/recent_regime.py` |
| `refer_docs_watch.py` | refer_docs 新文档扫描与台账（2026-11-09 用户需求 #4）。 | `python smalltools/tools/refer_docs_watch.py` |
| `refine_picks.py` | refine_picks.py —— PC 端「模拟精选」精炼器（2026-09-26 用户需求 #3） | `python smalltools/tools/refine_picks.py` |
| `sector_launch.py` | 板块「龙头启动」判定 —— 板块层（β 层）的单一事实源（2026-11-01）。 | —（库模块） |
| `ssa.py` | 奇异谱分析（SSA）原型（2026-10-11）。 | —（库模块） |
| `streak_gate.py` | DAG 节点 `streak_gate`：按手册 §37.4 的连板规则过滤短线候选池（2026-11-05）。 | —（库模块） |
| `tdx_import.py` | 通达信分钟线导入（.lc5/.lc1 → 项目统一 JSON，2026-09-19 新增）。 | `python smalltools/tools/tdx_import.py` |
| `turning_d.py` | 转折+次日确认买点（D型）—— 2026-11-24 用户确认接入生产。 | `python smalltools/tools/turning_d.py` |
| `vpaper.py` | 实时虚拟交易 CLI（securities 框架的入口脚本）。 | `python smalltools/tools/vpaper.py` |
| `wave_decay.py` | Wave退潮检测（2026-11-22）—— 判断一只历史wave票是否"波峰消失、进入稳定期"。 | `python smalltools/tools/wave_decay.py` |
| `wave_direction.py` | Wave 双向波段判定（PC 单一事实源，2026-11-25）。 | —（库模块） |
| `xml_node_doc.py` | 生成「Node / Pipeline 用途与效果」手册（2026-11-01）。 | `python smalltools/tools/xml_node_doc.py` |
