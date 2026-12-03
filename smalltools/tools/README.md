# `smalltools/tools` — 工具与运维

数据修补、架构图、参数导出、E2E、密钥与自检

- 脚本数：**118**
- 索引：上级 [`../README.md`](../README.md)、架构 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)
- 约定：一次性/试验脚本请放 [`../tmp/`](../tmp/README.md)，不要放本目录

## 文件

| 脚本 | 说明 | 可直接运行 |
|---|---|---|
| `add_gold_pharma.py` | 临时脚本：把黄金/医药龙头补入 data/kline_store.json（腾讯日K，两段拼接 2022-08 起）。用完即删。 | `python smalltools/tools/add_gold_pharma.py` |
| `add_kline_codes.py` | 把指定个股/指数的日线补进 data/kline_store.json（2026-11-16）。 | `python smalltools/tools/add_kline_codes.py` |
| `add_leaders.py` | 将 exe 龙头池（AutoQuant/ui/hot_sector_config）缺失的标的补入 | `python smalltools/tools/add_leaders.py` |
| `add_mlcc.py` | 将 MLCC 产业链标的补入 data/kline_store.json + 公共数据库（四年 K 线）。 | `python smalltools/tools/add_mlcc.py` |
| `add_rotation_sectors.py` | 补齐「轮动板块成分股」到 data/kline_store.json + 公共数据库。 | `python smalltools/tools/add_rotation_sectors.py` |
| `add_sector_cores.py` | 将 27 个行业/主题 ETF 的前五重仓股（板块核心股）补入 K 线池。 | `python smalltools/tools/add_sector_cores.py` |
| `agent_score_validate.py` | Agent 2 主题感知打分 —— 线上前向收益验证（② 验证"主题感知打分是否真转正 alpha"）。 | `python smalltools/tools/agent_score_validate.py` |
| `amp_regime_stats.py` | 振幅体制（Amplitude Regime）前向收益统计（2026-10-16） | `python smalltools/tools/amp_regime_stats.py` |
| `analysis_today.py` | 今日(2026-08-13)大盘/微盘跳水诊断 + 回测验证 | —（库模块） |
| `arch_map.py` | 架构地图生成器（2026-10-25） | `python smalltools/tools/arch_map.py` |
| `archetype_fetch.py` | 专题样本库：批量拉取高股息/主板票历史K线（2026-11-21）。 | `python smalltools/tools/archetype_fetch.py` |
| `audit_leaders.py` | 审计龙头池：剔除 ST/退市/亏损 标的。 | `python smalltools/tools/audit_leaders.py` |
| `audit_usecase_refs.py` | 静态审计：Kotlin 里引用的 usecase 是否都在 assets/usecases 中存在。 | `python smalltools/tools/audit_usecase_refs.py` |
| `automations_ctl.py` | 一次性脚本：暂停全部自动化（解决自动化层 0/200 空烧 90 分钟的问题）。 | `python smalltools/tools/automations_ctl.py` |
| `bb_family.py` | BB 家族三信号（2026-11-21）—— 依据《BB指标全解手册》，通用指标，非券商特有。 | `python smalltools/tools/bb_family.py` |
| `cli_smoke.py` | 核心功能 CLI 冒烟（2026-12-03 目录重构后验证）：逐个跑真实入口，记录耗时/退出码/首行输出。 | `python smalltools/tools/cli_smoke.py` |
| `cost_floor.py` | 主力成本算法（第三法）：「被守护的底线」法（阶梯式）。 | `python smalltools/tools/cost_floor.py` |
| `crash_playbook_check.py` | 大跌复盘纪录片《2026.10.18 历次大跌复盘与后续展望》结论验证（2026-10-18） | `python smalltools/tools/crash_playbook_check.py` |
| `dag_node_params.py` | AutoQuant 1:1 同步 · 第①步 参数对齐 | —（库模块） |
| `dag_vs_phase_stats.py` | DAG（三态链）vs 四相链 —— 2008-2026 成功率 / 盈亏比 回溯（2026-11-04） | `python smalltools/tools/dag_vs_phase_stats.py` |
| `dead_cat.py` | 死猫跳（下跌中继）实时检测器。 | `python smalltools/tools/dead_cat.py` |
| `debug_verify.py` | 调试：打印光模块个股 8/12 前后 K 线明细与 MA，验证复刻逻辑 | —（库模块） |
| `defensive_nav_batch.py` | 防御式 nav 分批回测（2026-10-03）。 | `python smalltools/tools/defensive_nav_batch.py` |
| `diag_long.py` | 临时诊断：长线有/无2+3 买入明细差异 | —（库模块） |
| `diag_main_buy.py` | 诊断主战场买点票在 candidates() 的哪一步被过滤。 | `python smalltools/tools/diag_main_buy.py` |
| `diag_no_pick.py` | 诊断为什么最近选不到股票：逐层统计过滤点。 | `python smalltools/tools/diag_no_pick.py` |
| `dilution_feed.py` | dilution_feed.py - 拉取东财「全部增发(定向增发)」历史，筛出频繁定增的非银行票。 | `python smalltools/tools/dilution_feed.py` |
| `div_market.py` | 全市场分红 / 股权融资明细抓取（2026-11-29，长线价值链的单一事实源）。 | `python smalltools/tools/div_market.py` |
| `e2e_click_test.py` | exe 真实交互测试（2026-11-29）：非离屏启动 → 真实点击控件 → 截图存 PNG。 | —（库模块） |
| `e2e_profile.py` | exe 启动慢定位（2026-11-29）：monkey-patch 关键函数，逐阶段计时。 | —（库模块） |
| `encrypt_secrets.py` | 从本地明文密钥生成加密密文（可提交 git）。 | `python smalltools/tools/encrypt_secrets.py` |
| `exe_monkey.py` | （无 docstring） | `python smalltools/tools/exe_monkey.py` |
| `export_dag_params.py` | AutoQuant 1:1 同步 · 第①步 参数对齐 | `python smalltools/tools/export_dag_params.py` |
| `factor_guard.py` | 技术因子闸门（用户 2026-09-24 ①+②，阈值来自 _factor_gate_backtest 实证，非通用文档拍脑袋）： | —（库模块） |
| `failure_mine.py` | 失败情形挖掘 + 剔除规则验证（Task B, 2026-10-01） | `python smalltools/tools/failure_mine.py` |
| `fix_cache_names.py` | 用腾讯实时接口批量解析股票名称，更新 data/kline_store.json 中的 name 字段 | `python smalltools/tools/fix_cache_names.py` |
| `gen_candidate_universe.py` | 生成统一备选项池 candidate_universe.json（对齐 PC 口径，供 APK 备选池消费）。 | `python smalltools/tools/gen_candidate_universe.py` |
| `gen_dir_readmes.py` | 为 smalltools 每个子目录生成 README.md（2026-12-03 建立目录规范时新增）。 | `python smalltools/tools/gen_dir_readmes.py` |
| `gen_env_pipelines.py` | 从 3 个基准周期 pipeline 生成 9 个「周期×环境」专属 pipeline（smalltool usecase_matrix 落地）。 | `python smalltools/tools/gen_env_pipelines.py` |
| `generate_cs_architecture.py` | 生成 C/S 远程控制架构图（APK 客户端 → PC 服务端 → 执行器）SVG+PNG。 | `python smalltools/tools/generate_cs_architecture.py` |
| `generate_diagrams.py` | StockAnalysis 項目流程圖生成腳本 | `python smalltools/tools/generate_diagrams.py` |
| `generate_full_architecture.py` | 生成 exe / smalltool / apk 全链路架构图（SVG + Mermaid）。 | `python smalltools/tools/generate_full_architecture.py` |
| `golden_pit_trigger.py` | 黄金坑实盘触发器（2026-10-03） | `python smalltools/tools/golden_pit_trigger.py` |
| `gui_tab_smoke.py` | exe/源码 GUI 全 Tab 功能冒烟（离屏，2026-12-03 目录重构后建立）。 | `python smalltools/tools/gui_tab_smoke.py` |
| `hot_sector_pool.py` | 抄底扫描池：ETF持仓池 + 近一年热门板块成分（2026-10-14）。 | `python smalltools/tools/hot_sector_pool.py` |
| `hot_universe.py` | 近 N 天热门股票宇宙（2026-11-11 新建，替代静态 midcap 2617 池）。 | `python smalltools/tools/hot_universe.py` |
| `idea_scan.py` | 《选股思路》文档策略综合验证（短线/中线，仅用现有日K+量数据）。 | `python smalltools/tools/idea_scan.py` |
| `idx_trend.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `industry_leader_map.py` | 行业龙头图谱生成器 —— 「活跃行业赛道 → 核心龙头股(代码+名称)」结构化图谱。 | `python smalltools/tools/industry_leader_map.py` |
| `init_pool_sectors.py` | 临时脚本：把 hot_sector_config 新增板块龙头加入 data/kline_store.json + 公共库 market_data.db。 | `python smalltools/tools/init_pool_sectors.py` |
| `inject_channel_weave.py` | 批量把 channel_weave_filter 节点接入 live 选股 pipeline（短/中/长 × bullish/oscillation/bea | `python smalltools/tools/inject_channel_weave.py` |
| `inspect_market_db.py` | 市场库结构检查工具（由 _tmp_dbschema.py 转正） | `python smalltools/tools/inspect_market_db.py` |
| `intraday_tencent.py` | 腾讯分时数据确认今日下午跳水时点 | —（库模块） |
| `intraday_today.py` | 获取今日分时(5分钟)K线，确认下午跳水时点 | —（库模块） |
| `kline_sanitize.py` | K 线数据体检 + 修复（2026-11-04） | `python smalltools/tools/kline_sanitize.py` |
| `kline_universe.py` | 从 data/kline_store.json 导出全样本代码清单（裸6位），供 APK 抄底扫描池直接读 kline_store 714 只全样本。 | `python smalltools/tools/kline_universe.py` |
| `limit_streak_coverage.py` | §37 连板规则在**真实生产选股账本**上的覆盖率与边际收益（2026-11-05）。 | `python smalltools/tools/limit_streak_coverage.py` |
| `limit_up_followup.py` | 涨停后 5 个工作日还有没有更高价？附带最大回撤/T+5 实际收益（2026-10-25 用户需求） | `python smalltools/tools/limit_up_followup.py` |
| `longterm_universe.py` | A股长期存续标的池（2026-11-22）—— 从 refer_docs 手册解析，供长线(四相)链使用。 | `python smalltools/tools/longterm_universe.py` |
| `mainforce_defense.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `market_regime_boost.py` | 市场分档补充信号（2026-11-29 §126 用户任务3）。 | —（库模块） |
| `market_regime_stats.py` | 大盘「节日窗口」与「顶/底背离」统计（2026-09-29）。 | `python smalltools/tools/market_regime_stats.py` |
| `mcp_stock_server.py` | 股票数据 MCP server（stdio，纯 JSON-RPC，不依赖 mcp 第三方包，任何 python 环境可跑）。 | `python smalltools/tools/mcp_stock_server.py` |
| `merge_id1.py` | 从云端实时持仓(phone_20261006_125042)重建 PC 实仓 data/_holdings.json， | —（库模块） |
| `microcap_today.py` | 获取微盘相关指数 + 今日涨跌家数，确认微盘跳水 | —（库模块） |
| `midcore_detect.py` | 阶段2：检测板块启动段 + 段内持续领涨票（中军）。 | `python smalltools/tools/midcore_detect.py` |
| `midcore_history_scan.py` | 2008 起全历史扫描"某一个时期一直在增长的票"（不依赖板块成分）。 | `python smalltools/tools/midcore_history_scan.py` |
| `midcore_index.py` | 阶段1：合成板块指数（2024 起），用于回溯"板块启动段"。 | `python smalltools/tools/midcore_index.py` |
| `midcore_profile.py` | 阶段3：中军特征归因——"先找到连涨的票，再看它们有哪些信号特征"。 | `python smalltools/tools/midcore_profile.py` |
| `midlong_ceiling.py` | 中长线准确率天花板分析（2026-11-26）。 | `python smalltools/tools/midlong_ceiling.py` |
| `name_filter.py` | 名称级排除（2026-09-19 用户需求：所有 ST / *ST / 退市整理票一律剔除）。 | —（库模块） |
| `national_flow_event.py` | 国家队/大基金信号 —— **去重后的真实期望**统计（回答「不被 3 只股票绑架的胜率」）。 | `python smalltools/tools/national_flow_event.py` |
| `national_team_cost.py` | 国家队（汇金）宽基 ETF 成本 · cohort 拆分计算链。 | `python smalltools/tools/national_team_cost.py` |
| `open_lock_leader.py` | 「9:30 就封板」龙头 → 板块真龙头确认 → 跟踪清单（2026-11-16 用户口径）。 | `python smalltools/tools/open_lock_leader.py` |
| `params_by_stake.py` | 三态参数视图：`{stake}/{period}/{param}`（2026-11-01）。 | `python smalltools/tools/params_by_stake.py` |
| `patch_sell_rules.py` | 将 backtest_params.json 的 sell_rules 对齐为 smalltool usecase_matrix 9 格卖出参数。 | —（库模块） |
| `phase_migration_map.py` | 旧 DAG → 四相（5 层）DAG 映射表生成器（2026-11-01）。 | `python smalltools/tools/phase_migration_map.py` |
| `pick_attribution.py` | 选股归因：最近 N 个交易日的「选到的股票」表现 + 「漏选的热涨股」对比。 | `python smalltools/tools/pick_attribution.py` |
| `position_signal.py` | 中长线五维信号打分 + 分级仓位（2026-11-29 §130）。 | `python smalltools/tools/position_signal.py` |
| `probe_indices.py` | 探针：测试雅虎/stooq 美股指数历史日K。 | `python smalltools/tools/probe_indices.py` |
| `proc_lock.py` | 跨进程文件锁（单一事实源）。 | —（库模块） |
| `publish_close_round.py` | 收盘选股整轮补推（表格正文版，2026-11-06）。 | `python smalltools/tools/publish_close_round.py` |
| `push_bigfile.py` | 命名 push：USB 直连把 >1MB 大文件 adb push 到 APK 固定目录，免走 COS 流量。 | `python smalltools/tools/push_bigfile.py` |
| `recent_regime.py` | 近期市场状态与选股赢率下滑归因（可作为模块导入，供远程控制 backtest.quarter 复用） | `python smalltools/tools/recent_regime.py` |
| `refer_docs_watch.py` | refer_docs 新文档扫描与台账（2026-11-09 用户需求 #4）。 | `python smalltools/tools/refer_docs_watch.py` |
| `refine_picks.py` | refine_picks.py —— PC 端「模拟精选」精炼器（2026-09-26 用户需求 #3） | `python smalltools/tools/refine_picks.py` |
| `rt_quote_check.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `sector_flow_stats.py` | 板块资金流「流入后还有多少次流入」纵向统计（2026-09-27 新增，配套固化机制）。 | `python smalltools/tools/sector_flow_stats.py` |
| `sector_launch.py` | 板块「龙头启动」判定 —— 板块层（β 层）的单一事实源（2026-11-01）。 | —（库模块） |
| `sector_scan.py` | 五大板块(有色/黄金/科技/医药/电池)动量扫描,基于 data/kline_store.json | `python smalltools/tools/sector_scan.py` |
| `smoke_exe_ui.py` | exe UI 冒烟测试（2026-11-28）：离屏启动 MainWindow，遍历所有 Tab 检查加载。 | —（库模块） |
| `ssa.py` | 奇异谱分析（SSA）原型（2026-10-11）。 | —（库模块） |
| `step1_kstrength.py` | Step1（分步执行第一步）：只改 K线形态强度的**定义文件** | `python smalltools/tools/step1_kstrength.py` |
| `step1_refs.py` | Step1 第二阶段：把编译器列出的**形态引用**推进为 kStrength | —（库模块） |
| `step2_signal_strength.py` | Step2：StrategySignal.strength -> signalStrength | —（库模块） |
| `step3_minsignal.py` | Step3（在 Step2 之前独立执行）：minScore -> minSignalStrength | `python smalltools/tools/step3_minsignal.py` |
| `streak_gate.py` | DAG 节点 `streak_gate`：按手册 §37.4 的连板规则过滤短线候选池（2026-11-05）。 | —（库模块） |
| `svg_info.py` | --- 目录重构引导块（自动注入，勿删）--- | —（库模块） |
| `svg_to_png.py` | 轻量 SVG → PNG 光栅化器（针对 pipeline_visualizer 生成的架构图）。 | `python smalltools/tools/svg_to_png.py` |
| `sync_board_index.py` | 把 PC 板块映射 `data/board_index.json` 同步到 APK assets（单一事实源）。 | `python smalltools/tools/sync_board_index.py` |
| `tdx_import.py` | 通达信分钟线导入（.lc5/.lc1 → 项目统一 JSON，2026-09-19 新增）。 | `python smalltools/tools/tdx_import.py` |
| `test_em_api.py` | 打印 F10 gdrs 与 sdltgd 完整字段 | —（库模块） |
| `today_market.py` | 今日大盘综合分析：实时涨跌 + 分时走势 + 日线技术指标(MA/MACD/RSI/量能) | `python smalltools/tools/today_market.py` |
| `turning_d.py` | 转折+次日确认买点（D型）—— 2026-11-24 用户确认接入生产。 | `python smalltools/tools/turning_d.py` |
| `two_engine_diff.py` | 两套选股系统「同 asof」名单对比（研究用，不改推送口径）。 | `python smalltools/tools/two_engine_diff.py` |
| `verify_9grid.py` | 12 格 usecase 矩阵（4 周期 × 3 环境）↔ backtest_params.json ↔ sell_rule_for 三端参数一致性验证。 | `python smalltools/tools/verify_9grid.py` |
| `verify_layers.py` | [参考归档] 一次性验证脚本（2026-09-03 用户确认留档，勿删/勿当正式流程运行） | —（库模块） |
| `verify_market_db.py` | 市场库端到端验证（由 _tmp_dbverify.py 转正） | `python smalltools/tools/verify_market_db.py` |
| `verify_parity.py` | app(Kotlin) vs PC(python) 一致性验证 | `python smalltools/tools/verify_parity.py` |
| `verify_regex.py` | 模板表达式解析正则校验（Kotlin UseCaseLoader.evalStepIf 镜像） | `python smalltools/tools/verify_regex.py` |
| `verify_workbench.py` | 无头验证 AutoQuant 工作台（CI/沙箱用）。 | —（库模块） |
| `vpaper.py` | 实时虚拟交易 CLI（securities 框架的入口脚本）。 | `python smalltools/tools/vpaper.py` |
| `wave_decay.py` | Wave退潮检测（2026-11-22）—— 判断一只历史wave票是否"波峰消失、进入稳定期"。 | `python smalltools/tools/wave_decay.py` |
| `wave_direction.py` | Wave 双向波段判定（PC 单一事实源，2026-11-25）。 | —（库模块） |
| `wave_sell_strict.py` | Wave高点卖出-严格模式（2026-11-22）—— 按用户完整流程优化卖点。 | `python smalltools/tools/wave_sell_strict.py` |
| `xml_graph_audit.py` | XML DAG 图静态校验（2026-09-25 用户需求） | `python smalltools/tools/xml_graph_audit.py` |
| `xml_node_doc.py` | 生成「Node / Pipeline 用途与效果」手册（2026-11-01）。 | `python smalltools/tools/xml_node_doc.py` |
| `xml_sync_audit.py` | XML DAG 三端同步审计（2026-09-29）。 | `python smalltools/tools/xml_sync_audit.py` |
