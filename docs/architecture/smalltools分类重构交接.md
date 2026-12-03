# smalltools 代码分类重构 · 交接文档

> 最后更新：2026-12-03　分支：`dev`（HEAD `30037d10`）
> 用途：把 `smalltools/` 根目录堆积的 Python 脚本/算法模块按功能归到一级子目录包，保持裸名 import 不断、产物路径不错位、PC/APK 双端算法口径不变。本文档供接手人按同一口径继续分批搬迁。
> 事实来源：进度台账 `data/_stats/refactor_layout_progress.json`（以它为准，本文档与其同步）。

---

## 1. 任务目标与红线

### 1.1 目标
1. `smalltools/` 根目录不再堆积脚本，按功能归入 `bt/ trade/ daemon/ qmt/ dividend/ fund/ tools/ securities/ tmp/ point6/ leader/ t/ vnpy/ wave/ wbo/ resonance/ regime/ pick/ phase/ market/ stat3/ trace/` 一级子目录包（各包已建 `__init__.py`；`tmp/` 只放一次性探针，暂不删除）。
2. 搬迁后**裸名 import 全部可解析**，产物（json/csv/log/图）仍写到仓库根 `data/` 下，不错位到子目录里。
3. 不改变任何选股/回测/交易算法口径；算法改动必须 PC 与 APK 双端同式镜像。

### 1.2 不可破坏的红线（见 `AGENTS.md`）
- **pipeline 是普通 Python 函数调用，无 AI/prompt 参与**；`usecase_pipeline.py` 不是把 prompt 灌进 system prompt。这些规则脚本零 LLM 调用。
- **K 线唯一数据源 = `data/kline_store.json`**；不要再用 `_kline_cache.json` 等其他缓存。实时价走 `_rt_quote`（腾讯 qt.gtimg），禁止用 kline_store 昨收当现价。
- **双端镜像**：PC `smalltools/_*.py` ↔ APK Kotlin 同名同式（参数/公式/列结构/判据一致），禁止以“APK 是跟随者”为由跳过 Kotlin 实现。
- 回测取数必须走消毒 + 脏窗口剔除（`load_store_sanitized()` / `dirty_dates()`），持仓窗口含脏点的交易整笔剔除。

---

## 2. 当前进度

### 2.1 布局计数（已核验，2026-12-02）

| 位置 | .py 数量 | 说明 |
|---|---:|---|
| `smalltools/` 根目录 | 460 | 待继续归类的主体 |
| `smalltools/bt/` | 80 | 回测/拟合/网格/消融/统计评估（=独立 backtest 目录，不再另建 `backtest/`） |
| `smalltools/tools/` | 101 | 采集/情报/监控/探针/测试/文档工具 |
| `smalltools/trade/` | 2 | 交易/订单/网关/风控/持仓（QMT 已按用户口径单列） |
| `smalltools/daemon/` | 4 | 守护控制层 / bridge / 持仓资金流守护 |
| `smalltools/qmt/` | 21 | QMT 数据导出/请求/DAT 补历史/实盘桥接 + 全部主线脚本（根目录 `_qmt*.py` 清零） |
| `smalltools/dividend/` | 4 | 分红周期 / 避险实证 / 趋势切换回测（首批，核心守护链仍在根目录） |
| `smalltools/fund_etf/` | 15 | 基金/ETF/高息/分红（原 `fund/` 已整体并入；14 模块去前缀） |
| `smalltools/kline/` | 8 | K 线维护/清洗/双源/重建/体检（核心 `_kline_store` 仍留根目录） |
| `smalltools/loss/` | 5 | 亏损诊断/明细导出/过滤/共振分析（4 模块去前缀） |
| `smalltools/trend/` | 20 | 趋势/波段/波谷纯回测脚本（19 模块去前缀） |
| `smalltools/holding/` | 7 | 持仓诊断/风控/日报/管理（6 模块去前缀） |
| `smalltools/cloud/` | 10 | COS 签名/下载/上传/远程指令/自选同步（9 模块去前缀） |
| `smalltools/august/` | 6 | 8 月拟合/诊断/轮动/选股报告 |
| `smalltools/highyield_t/` | 6 | 高息做T周期/日内/参数回测 |
| `smalltools/wbo/` | 6 | WBO 选股/出场/做T 参数寻优 |
| `smalltools/crash/` | 2 | 熔断/崩盘规则回测 |
| `smalltools/dip/` | 2 | 抄底反弹统计 |
| `smalltools/news/` | 8 | 新闻/公告/宏观哨兵/盘前简报 |
| `smalltools/dag/` | 3 | DAG 选股/回溯 |
| `smalltools/nine_turn/` | 3 | 九转/市场九转回测 |
| `smalltools/first_limit/` | 9 | 首板/连板/涨停共振 |
| `smalltools/intraday/` | 5 | 分时/日内做T信号 |
| `smalltools/securities/` | 10 | 证券/行情采集源 |
| `smalltools/tmp/` | 3 | 一次性/探针脚本暂存（暂不删除） |
| `smalltools/point6/` | 3 | 六维波谷分市场/分板块优化 |
| `smalltools/leader/` | 8 | 龙头识别 v2.4 / 启动特征 / 扩散 / 优先级 / 题材标记（原 `yao/` 已归并） |
| `smalltools/regime/` | 4 | regime 系数 / 变盘出场 / 路由对比回测 |
| `smalltools/trace/` | 3 | 相位轨迹 / 反弹形态追踪 |
| `smalltools/stats/`（state3_*） | 3 | 三态链归因与参数 A/B；**原 `stat3/` 已于 2026-12-03 并入 `stats/`，避免与 stats 混淆** |
| `smalltools/market/` | 5 | 市场档位 / 快照 / 反转通知 |
| `smalltools/t/` | 14 | 做T分析 / 回测 / 台账 |
| **smalltools 全部** | **828**（不含 `__pycache__`；含未跟踪 `_ambush_leader_fwd5_bt.py`） | 累计搬迁 **351** 个 / 去前缀 **719** 个 |

### 2.2 已落地的三条主线

1. **临时文件清理**（commit `0080b1cc`）：77 个调试截图/一次性日志/锁/备份/err 已 `git rm` 并补 `.gitignore`。台账/回测基线/`kline_store` 保留跟踪；`data/cache` 156 个可重建 csv 首跑可能依赖，暂保留。
2. **顶层包改名 `autoquant` → `ui`**（commit `9bfe3a3f`）：目录 `AutoQuant/autoquant` → `AutoQuant/ui`；110 文件 331 替换点；全量编译 1010 个 .py 0 失败，非 GUI 模块导入冒烟通过。**PyQt5 本机未装，GUI 链未能导入验证（环境限制，非改名问题）**。
3. **被引用低入度模块分批搬迁**（当前持续推进的主线）：28 批搬迁 + 第 29 批全量去前缀 + 第 30-32 批按前缀整理；每批全量编译 0 失败 + `find_spec` + 真实导入冒烟 + 产物路径校验落仓库根 `data/`。

4. **APK 龙头页涨停口径修复**（commit `d278415c`）：`f192` 实为北向持股变动比例，不是连板数；新增 `LimitStats` 用本机 `daily_snapshot` + `FirstLimitGate`（主板 9.7 / 双创 19.5 / 北交 29.5）回填 `isBoard/limitDays`，龙头页展开榜、板块详情、个股详情统一；`compileDebugKotlin` 通过。

### 2.3 已完成搬迁批次（台账 `moved.ref_round`）

| 批次 | commit | 个数 | 形态 / 去向 |
|---|---|---:|---|
| 首批 leaf_first | `27f55f86` | 4 | clean 无路径定位叶子 |
| 第二批 ref_second_A | `3e131075` | 4 | 单层 path insert：`_feature_gap`/`_with23_backtest`→bt；`_idea_scan`/`_fix_cache_names`→tools |
| 第三批 ref_third_clean | `30e21878` | 5 | 零路径纯标准库：`_name_filter`/`_dag_node_params`/`_ssa`/`_dead_cat`/`_sector_launch`→tools |
| 第四批 ref_fourth_A | `971bda6f` | 6 | 单层纯算法：`_feature_mining`/`_push_bt_d5`→bt；`_market_regime_boost`/`_position_signal`/`_turning_d`/`_wave_sell_strict`→tools |
| 第五/六批 B-root | `74789d9c`+`59a66d3b` | 4 | `_sector_rotation_bt`/`_sector_flow_bt`/`_cycle_stats`/`_phase_attr`→bt |
| 第七批 fund | `061044f4` | 1 | `_etf_share_flow`→fund；ROOT=dirname(HERE) 拼 data/app 改 `_ROOT` |
| 第八批 B-root | `9dbdef8a` | 1 | `_t_avg_pred`→bt；宿主 `_t_intraday_bt` 补 ensure_path |
| 第九批 A-plain | `dab6d234` | 3 | `_d5_system`/`_profit_backtest`→bt；`_wave_decay`→tools；7 个宿主补 ensure_path |
| 第十批 mixed | `26477ccb` | 4 | `_first_limit_bt`→bt；`_market_regime_stats`/`_bb_family`→tools；`_tencent_q`→securities；6 个宿主补 ensure_path |
| 第十一批 B-root | `d8f01a5e` | 3 | `_node_impact_bt`/`_wbo_t_bt`/`_wave_group_fit`→bt；3 个宿主补 ensure_path |
| 第十二批 B-root | `846bc4b0` | 4 | `_obv_plus_bt`/`_multi_algo_bt`/`_sector_rotation_gate_bt`/`_first_limit_gap_bt`→bt；5 个宿主补 ensure_path |
| 第十三批 B-root | `b49bbfc5` | 4 | `_factor_ic`/`_wave_full_flow_bt`/`_national_flow_fit`/`_tech_signal_weight_fit`→bt；4 个宿主补 ensure_path |
| 第十四批 B-root | `60a713f6` | 5 | `_long_full_bt`/`_wbo_managed_bt`/`_board_pos_gate`→bt；`_adj_price`→fund；`_national_flow`→securities；5 个宿主 + `usecase_pipeline` 启动段补 ensure_path（顺带修复 `_dead_cat` 迁 tools 后裸名静默失效） |
| 第十五批 HERE-join | `11f56943` | 5 | `_dilution_feed`/`_hot_sector_pool`/`_cost_floor`/`publish_close_round`/`_recent_regime`→tools；`HERE/..` 改 `_ROOT`；`_records` 与 `_last_publish.json` 固定 `smalltools/` 根；宿主 4 个补 ensure_path；`remote_control` 命令路径同步 |
| 第十六批 qmt/tmp | `b1510eee` | 5 | 按用户口径 QMT 单列：`trade/_qmt_dat_import`、`_qmt_history_probe`、`_qmt_request`→`qmt/`（两级引导块不变，产物仍仓库根 `data/`）；无引用探针 `_probe_dip_rebound`、`_probe_last_week_funnel`→`tmp/`（暂不删除）；skill/手册命令路径同步 |
| 第十七批 daemon | `2bec326e` | 3 | `_daemon_ctl`/`_bridge_daemon`/`_holdings_flow_daemon`→`daemon/`；`_daemon_ctl` 的 HERE 固定 `smalltools/` 根保 pid/log/state 不变，启动清单补 `daemon/` 前缀；`holdings_flow` 的 `_records` 固定 `smalltools/` 根、三处 `../data` 改仓库根；6 个 smalltools 宿主 + 2 个 exe Tab 补 ensure_path；AGENTS/TOOLS/skill/ps1/手册命令路径同步 |
| 第十八批 dividend | `6d2b2d1a` | 3 | `_dividend_cycle_bt`/`_dividend_defense_bt`/`_dividend_trend_timing`→`dividend/`；两层根定位改 `_TOOLS`/`_ROOT`，产物仍落仓库根 `data/_stats`；手册与 `_stats` 产物 cmd 路径同步 |
| 第十九批 QMT 主线首批 | `7a87bd18` | 6 | `_qmt_demo_flow`/`_qmt_import`/`_qmt_minute_sync`/`_qmt_preflight`/`_qmt_probe`/`_qmt_sim_positions`→`qmt/`；`HERE` 固定 `smalltools/` 根解析裸名依赖、`ROOT` 固定仓库根；demo_flow/probe 裸 `data/` 改根拼接；build_exe.bat 与两份 spec 增加 `smalltools/qmt` pathex；skill/SCRIPTS/QMT手册命令路径同步 |
| 第二十批 QMT 核心桥接 | `f920a764` | 11 | `_qmt_data_source`/`_qmt_snapshot`/`_qmt_status`/`_qmt_sim_audit`/`_qmt_sim_to_view`/`_qmt_history_sync`/`_qmt_inner_config`/`_qmt_live`/`_qmt_fills_apply`/`_qmt_pool_export`/`_qmt_store_sync`→`qmt/`；统一 `_TOOLS`/`_ROOT` 保产物落仓库根；8 个 smalltools 宿主补 `ensure_path`、2 个 exe Tab 补 `qmt` pathex；`_qmt_status --json` 与宿主导入冒烟通过；根目录 `_qmt*.py` 清零 |
| 第二十一批主题族首批 | `95122e26` | 8 | `_yao_*`→`yao/`、`_point6_*`→`point6/`、`_leader_*`→`leader/`；零宿主引用，标准 `_TOOLS`/`_ROOT` 引导块；docstring/手册路径同步；编译+导入+ROOT 断言通过 |
| 第二十二批主题族第二批 | `4c4d94c6` | 11 | `_regime_*`→`regime/`、`_phase_trace`/`_find_july_aretrace`→`trace/`、`_state3_*`→`stat3/`、`_market_*`→`market/`；三个无标记文件补标准引导块，`_market_snapshot` 产物改 `_ROOT/data`，`_state3_attr` 的 `legacy_usecase` 改 `state3_usecase`；3 个 `trace` 宿主补 `ensure_path`；手册/SCRIPTS/skill 路径同步；编译+11 模块导入+ROOT/产物断言通过 |
| 第二十三批做T组 | `af7e04e6` | 13 | `_t_batch_bt`/`_t_fuse_bt`/`_t_intraday_bt`/`_t_intraday_stats`/`_t_ledger`/`_t_manual_gate`/`_t_overlay_bt`/`_t_plan_signal`/`_t_position_gate_bt`/`_t_range_audit`/`_t_research_bt`/`_t_scale_grid`/`_t_sim_bt`→`t/`；零宿主引用，13 只全补标准引导块；`_t_ledger` 仓库根固定 `_ROOT`，`_t_position_gate_bt` 的 `HERE/_records` 保持 smalltools 根；手册/SCRIPTS/core 注释路径同步；编译+13 模块导入+ROOT/产物断言通过 |
| 第二十四批龙头归并 | `3cd36fef` | 4 | `yao/` 三脚本归并 `leader/` 并去下划线：`leader_start_features.py`/`leader_pattern_bt.py`/`theme_leader_tag.py`；新增 `leader_score.py`（v2.4 日线代理：T/LK/FE/L/H/M）；PC `_wave_alert_export` 输出 `leader_tag`，APK `PcCandidateBridge` + `ResonanceAmbushKit` 把龙头合并进「强势」列（不新增列）；编译+导入通过 |
| 第二十五批新分组 | `8eb897a2` | 25 | 新增 `loss/`（4）、`fund_etf/`（旧 `fund/` 5 个并入 + 10 个 ETF 根脚本）、`kline/`（7）；迁入脚本全部去 `_` 前缀；`_kline_store` 改 `from kline import kline_clean`；`_publish_candidates`/长线价值/ETF 回测/ops_tab/etf_lab_dialog 调用点同步；25 模块真实导入 + STORE/OUT 路径断言 + 全量编译通过 |
| 第二十六批 trend | `f1ca247a` | 19 | 零/单宿主引用纯回测脚本入 `trend/` 并去前缀；`cycle_match`/`trend_*`/`wave_*` 19 模块；高入度 wave 核心留根；真实导入 + OUT 路径断言通过 |
| 第二十七批 holding | `ba98a820` | 6 | `holder_signals`/`holdings_daily_mail`/`holdings_mgmt`/`position_diag`/`position_risk`/`position_signal_bt` 入 `holding/` 并去前缀；daemon、publish、national_flow、t_plan_text、resonance_executor、workbench_actions 调用点同步；`_hold_age`/`_holdings_sync`/`_holdings_mirror_apply` 暂留根 |
| 第二十八批 cloud | `83fc4171` | 9 | `cos_utils`/`cloud_download`/`cloud_upload_params`/`cloud_upload_db` + 去前缀 `remote_cmd`/`sync_remote_picks`/`upload_params_cos`/`watchlist_sync`/`verify_cos_sign` 入 `cloud/`；`_records/cloud` 仍固定 smalltools 根；AutoQuant/core/15 个 smalltools 宿主同步；9 模块真实导入 + 关键宿主导入 + 全量编译通过 |
| 第二十九批全量去前缀 | `75a8c313` | 719 | 719 个已跟踪 `_*.py` 全部 `git mv` 为无前缀名；同步 900 个文件的 import（保留 alias）、`.py` 路径、hiddenimports、importlib/`__import__`/find_spec 字符串；809 个模块 `find_spec` 全可解析，16 个关键模块真实导入 + 全量 compileall 通过；`_records` 与未跟踪 `_ambush_leader_fwd5_bt.py` 除外 |
| 第三十批前缀整理 | `f028411e` | 20 | `august/`（5）、`highyield_t/`（5）、`wbo/`（5）、`crash/`（1）、`dip/`（1）、`bt/`（3）；补 TOOLS/ROOT 引导，统计 JSON 仍落仓库根 `data/` |
| 第三十一批 news/dag | `9417a6b8` | 11 | `news/`（7）、`dag/`（2）、`nine_turn/`（2）；宿主 import 改 package-qualified 并保留 alias；`publish_candidates`/`market_scan` 导入通过 |
| 第三十二批 limit/intraday | `30037d10` | 12 | `first_limit/`（8）、`intraday/`（4）；`first_limit_gate`/`limit_streak_hint`/`intraday_*` 宿主改包限定 import；`t_trade_usecase`/`publish_candidates` 导入通过 |

另有台账回填提交 `5fa8ee1d`、`8f04b594`。

---

## 3. 目录分组规则

| 包 | 职责归属 |
|---|---|
| `bt/` | 回测 / 拟合 / 网格 / 消融 / 统计评估（= backtest 独立目录） |
| `trade/` | 交易 / 订单 / 网关 / 风控 / 持仓 |
| `daemon/` | 守护控制层 / bridge / 持仓资金流守护（用户 2026-12-02 拍板单列） |
| `qmt/` | QMT 数据导出 / 请求 / DAT 补历史 / 实盘桥接（用户 2026-12-02 拍板单列） |
| `dividend/` | 分红周期 / 避险实证 / 趋势切换回测（首批；`_dividend_watch` 等守护依赖留根目录） |
| `fund_etf/` | 基金 / ETF / 高息 / 分红（原 `fund/` 已整体并入） |
| `kline/` | K 线维护 / 清洗 / 双源 / 重建 / 体检 |
| `loss/` | 亏损诊断 / 明细导出 / 过滤 / 共振分析 |
| `trend/` | 趋势/波段/波谷纯回测脚本 |
| `holding/` | 持仓诊断 / 风控 / 日报 / 管理 |
| `cloud/` | COS 签名 / 下载上传 / 远程指令 / 自选同步 |
| `tools/` | 采集 / 情报 / 监控 / 探针 / 测试 / 文档工具 |
| `securities/` | 证券 / 行情采集源 |
| `tmp/` | 一次性/探针脚本暂存；不参与生产链，暂不删除 |
| `regime/` | 大盘 regime 系数 / 变盘出场 / 路由对比回测 |
| `trace/` | 相位轨迹 / 反弹形态追踪 |
| `stat3/` | 三态链归因与参数 A/B |
| `market/` | 市场档位 / 快照 / 反转通知 |
| `t/` | 做T分析 / 回测 / 台账 |
| `leader/` | 龙头识别 v2.4 / 启动特征 / 扩散 / 优先级 / 题材标记（原 `yao/` 已归并删除） |
| `news/` | 新闻 / 公告 / 宏观哨兵 / 盘前简报 |
| `dag/` | DAG 选股 / 回溯 |
| `nine_turn/` | 九转 / 市场九转回测 |
| `first_limit/` | 首板 / 连板 / 涨停共振 |
| `intraday/` | 分时 / 日内做T信号 |
| `august/` | 8 月拟合 / 诊断 / 轮动 / 选股报告 |
| `highyield_t/` | 高息做T周期 / 日内 / 参数回测 |
| `wbo/` | WBO 选股 / 出场 / 做T 参数寻优 |
| `crash/` | 熔断 / 崩盘规则回测 |
| `dip/` | 抄底反弹统计 |

归属拿不准时，先看它被谁调用：被回测/评估链调用 → bt；被交易/下单链调用 → trade；纯采集或探针 → tools。不要为凑目录硬搬。

### 3.1 产物落点 tmp / data 映射（2026-12-02 定稿）

**原则**：除「持久台账 / 回测基线 / QMT 交易运行态」三类红线外，可再生产物落 `tmp/`；已入库版本化数据与核心耦合模块保留 `data/`。目录落点统一由 `smalltools/_prod_paths.py` 单一事实源控制，新增产物不要硬编码目录字符串。

**落 `tmp/`（可再生）**

| 目录 | 路径函数 | 内容 |
|---|---|---|
| `review_tables` | `review_dir()` | 复盘图表 PNG/CSV |
| `pick_charts` | `pick_charts_dir()` | 选股图表 |
| `board_peg` | `board_peg_dir()` | 板块 PEG 日报 xlsx |
| `_apk_logs` | `apk_logs_dir()` | APK 日志抓取缓存 |

**留 `data/`（不可清）**

| 类别 | 目录 |
|---|---|
| 持久台账 | `selection_records/` `apk_picks/` `combo_picks/` `sim_picks/` `t_plans/` `morph/` `_records/` `_auction_leaders/` |
| 回测基线 | `backtest/` `_stats/` `cycle/` `reports/` `minute_history/` `intraday/` |
| 交易运行态 | `_qmt_bridge/`（订单/成交/心跳/密钥） |
| 已入库缓存/参数 | `cache/`（156 个股 K 线 csv，14 脚本耦合读取）`params/`（原型/选股宇宙）`charts/` `control_charts/` `quad_refresh/` `refer_docs/` `_postmortem/` `_deleted_20261104/` `_auction/` |
| 核心 DAG 日志 | `data/_logs/dag/`（核心模块 `_phase_registry.log_dir` 现行读写，待核心批次统一处理） |
| inbox 工作流 | `_inbox/` `_outbox/` `_processed/`（CS 网页↔PC 通道；`_processed` 永不删归档） |
| 远程会话 | `data/remote_logs/`（有入库记录） |

**本轮已落地**：`_prod_paths` 新增 `pick_charts_dir/board_peg_dir/inbox_dir/outbox_dir/processed_dir`；review/pick_charts/board_peg/apk_logs 落点改 `tmp_dir()`，inbox/outbox/processed/cache 保留 `data/`。现有 851 个产物（review_tables 809 / pick_charts 15 / board_peg 27，约 61.9MB）已归置 `tmp/`。详见台账 `tmp_migration_20261202`。

**待后续批次**：① 核心模块 dag 日志路径；② `backtest_logs/` 历史回测工作目录；③ `remote_logs` 远程会话日志定性；④ `data/` 根散落未跟踪运行态/探针 json 逐个甄别。

---

## 4. 运行机制（接手前必读）

### 4.1 裸名 import 怎么解析
现存闭环：**根目录宿主裸名 import 子目录模块，闭环为 0**。子目录裸名解析依赖两个 path 注册模块：

- `smalltools/_bootstrap.py`
  - `repo_root()`：环境变量 `STOCKANALYSIS_ROOT` → frozen 路径 → 向上探测 `core/qmt/WBO.py` 等标记 → 回退。
  - `ensure_path()`：把 `smalltools/` 根 + **全部一级子目录**挂进 `sys.path`，并返回仓库根。
- `smalltools/_data_root.py`
  - `data_dir()/data_path()`；导入时自动 `_register_code_subdirs()` 扫描注入含 `.py` 的一级子目录（幂等，重复调用无害）。
- `smalltools/_prod_paths.py`：产物目录常量，统一从这里取，不要自拼 `data`。

> 关键：**宿主必须在裸名 import 被搬模块之前补 `ensure_path()`**，否则搬到子目录后裸名解析不到。

### 4.2 被搬模块标准引导块
层级为 `smalltools/<sub>/X.py` 时，在 docstring 之后、首个裸名 import 之前插入：

```python
import os as _os, sys as _sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
```

### 4.3 宿主补 ensure_path 规则
- 普通宿主：在宿主自身 `sys.path.insert(0, ...)` 之后、裸名 import 被搬模块之前加：
  ```python
  import _bootstrap as _bs_path
  _bs_path.ensure_path()
  ```
- 核心宿主若原本没有 `import sys` / 未挂 HERE：先补 `sys.path.insert(0, HERE)`，再 import `_bootstrap`。
- AutoQuant 桥接宿主用守卫式（避免打包后缺路径直接崩）：
  ```python
  try:
      import _bootstrap as _bs_path
      _bs_path.ensure_path()
  except Exception:
      pass
  ```

### 4.4 模块形态四类（决定改造方式）

| 形态 | 识别特征 | 改造要点 |
|---|---|---|
| **clean** | 无 `__file__`，纯标准库/算法 | 直接 `git mv`，加标准引导块（如需要） |
| **A-plain** | 仅 `sys.path.insert(0, dirname(__file__))` 单层；产物走 `store_path`/`_data_root` | 加标准引导块；宿主补 ensure_path |
| **B-root** | `ROOT/REPO=dirname(HERE)` 或 `dirname(dirname(__file__))` 拼 `data/app/docs` | 引导块 `_ROOT`=仓库根；正文 `ROOT/REPO/REPO_ROOT` 全部改 `_ROOT`；裸 `os.`/`sys.` 改 `_os.`/`_sys.`；**校验产物常量解析到仓库根 `data/`，不能错位到 `smalltools/bt/data`** |
| **HERE-join** | `join(HERE, 产物名)` 往自身目录写产物 | **先统一路径口径**（改成 `_ROOT/data/...`）再搬，否则产物落进子目录 |

---

## 5. 标准搬迁 SOP（每个模块走一遍）

1. **实扫真实引用方**：用全仓 `from X` / `import X` 正则复核谁在调用，**不能只信依赖图快照**（静态覆盖不全，见 `data/_stats/dep_graph_20261202.json`，字段 indeg/outdeg/leaves/core/deps/used_by）。
2. **判形态**：clean / A-plain / B-root / HERE-join（见 4.4）。
3. **改造引导块 + 产物路径**：按 4.2 / 4.4 改；B-root 必须校验产物落到仓库根 `data/`。
4. **宿主补 ensure_path**：按 4.3。
5. **`git mv`** 到目标子目录（保留 git 历史）。
6. **校验三连**：
   - 全量编译：所有 `.py` 编译 0 失败；
   - `find_spec` / 真实导入冒烟：被搬模块与宿主都能 import；
   - 产物路径：解析到仓库根 `data/`，无错位。
7. **台账登记**：在 `data/_stats/refactor_layout_progress.json` 的 `moved.ref_round` 记批次 commit、个数、备注；更新 `layout_now` 计数。
8. **提交前排除遗留**：见第 7.4，不要把未过编译的 Kotlin / 运行态 json / EOL 噪声一起提交。

> 批量改文件**禁用 PowerShell 管道 / `Set-Content` 写文件**（曾导致整文件换行全丢）。一律用 Edit/Write 工具改；出问题先 `git checkout HEAD` 还原。

---

## 6. 剩余工作清单（按风险从低到高）

### 6.1 安全候选（B-root，宿主非守护）— 已在第14批清空

原 5 个候选已全部搬迁（`_long_full_bt`/`_wbo_managed_bt`/`_board_pos_gate`→bt，`_adj_price`→fund，`_national_flow`→securities）。
下一批直接转 6.2 的 HERE-join 组；若从根目录再挑，仍按"实扫引用方 → 判形态 → 改根定位 → 宿主补 ensure_path"的 SOP 走。

> 第14批新增经验：凡是 `app/src/main/assets/usecases/usecase_pipeline.py` 会裸名 import 的模块（如 `_board_pos_gate`），
> 搬迁后必须确认 pipeline 启动段的 `ensure_path()` 已生效，否则 `try/except` 会把 ImportError 静默吞掉，表现为"闸门不生效"而非报错。

### 6.2 HERE-join 自身目录产物类（剩 11 个，须先统一路径口径再搬）

> 第15批已搬走 5 个：`_dilution_feed`/`_hot_sector_pool`/`_cost_floor`/`publish_close_round`/`_recent_regime`。
> 剩余模块改造前仍按老规矩：先把 `join(HERE, 产物名)` 改成 `_ROOT/data/...`（或 `_TOOLS/...` 若是 smalltools 根运行文件），确认产物位置不变再搬。

| 模块 | 行数 | 模块 | 行数 |
|---|---:|---|---:|
| `_apk_picks` | 378 | `_pick_alpha_diag` | 266 |
| `_backtest_dip_rebound` | 354 | `_resonance_short_bt` | 279 |
| `_cybc_pool` | 355 | `_self_review` | 1063 |
| `_dip_scan` | 248 | `_signal_ledger` | 330 |
| `_holder_signals` | 313 | `_t_replay_bt` | 308 |
| `_t_trade_backtest` | 182 | | |

### 6.3 核心模块（入度 ≥3，约 124 个，最后处理）
- 耦合 `core/` 与 `AutoQuant/` 主链，搬迁前必须：
  1. 确认 PyInstaller hidden-import 清单的**裸名 → 包名**口径（见 7.2）；
  2. PC/APK 双端镜像同步后再动。

### 6.4 高风险暂剔组（先别搬）
- 核心守护 / 引擎宿主：`_publish_candidates`、`_holdings_flow_daemon`、`core/algorithms/auto_trader.py`、`market_scan`、`daily_intel`、`_tt_gap`（`_tt_gap` 还在 spec hidden-import 清单里）。
- QMT / 交易核心网关组：`_trade_gateway`、`_trade_params`、`_live_trade_switch`、`_resonance_order`、`_auto_orders`、`_stop_order`、`_crash_auto_exit`、`_bridge_daemon` 等，耦合 `core/` 与 `AutoQuant`，随后续批处理。

---

## 7. 已知问题、禁忌与验收

### 7.1 既有断裂（非搬迁引入，待修）
- ~~`smalltools/_state3_attr.py` 从 `_phase_chain_bt` import `legacy_usecase` 导致无法导入~~ **第22批已修**：现位于 `smalltools/stats/state3_attr.py`，符号改为 `state3_usecase`，真实导入通过。

### 7.2 打包与 hidden-import
- `build_exe.bat` 已补 `--collect-submodules smalltools`；**重打包需在系统终端（非 IDE 沙箱）实测**。
- 打包后必须同步 `app/src/main/assets/usecases/*.xml` 到 exe `_internal/app/src/main/assets/usecases/`（否则 exe 内策略页/执行用旧 XML）。
- 核心模块搬迁前，确认 hidden-import 清单是按裸名还是包名登记；子目录化后裸名解析路径变化要同步核对。

### 7.3 路径与运行约定
- 含相对路径（如 `data/kline_store.json`）的入口脚本依赖 **cwd=仓库根**运行，搬迁不改此约定。
- `.gitattributes`：`*.py text eol=crlf`，`*.kt/xml/md text eol=lf`，autocrlf=false。提交后大 insert/delete 多为 CRLF 规范化噪声，须用 `git show --ignore-cr-at-eol --numstat` 核验实质改动；纯行尾噪声文件（`_winrate_gate.py`、`dip_rebound_stat.py`）忽略 CR 后 diff 为 0，不纳入提交。
- `_vp_pipeline`、`_alpha158` 里的 `from _xxx import ...` 是 **docstring 用法示例文本，不是真实循环导入**，不要误判。

### 7.4 遗留不并入架构主线（提交时排除）
> 2026-12-02 更新：Kotlin 组已在 `:app:compileDebugKotlin` / `:app:assembleDebug` 通过后**单独成组提交**（`fae278f`，含 `strong_leaders_since2008.json`、`LimitLeaderRank.kt`、`LongValueTable.kt`、`StockNameFix.kt` 与强票统计 JSON）；本节仅保留"不要混进 smalltools 重构提交"的含义。
- **Kotlin 伏击/龙头/安全加固组**（`CommandReceiver.kt`/`CosSigner.kt`/`StockDataService.kt`/`SectorSubDivision.kt`/`StockNameHandler.kt`/`ThemeStockLibrary.kt`/`CandidatePool.kt`/`AmbushFragment.kt`/`AmbushRank.kt`/`DividendWatchFragment.kt`/`ResonanceAmbushKit.kt`/`StockDetailFragment.kt`/`StockSearchResolver.kt`/`AndroidManifest.xml`/`backup_rules.xml`/`data_extraction_rules.xml`/`version_meta.json` 等）：**已单独提交（fae278f）**，后续重构提交不要再带上它们。
- **运行态 json 不入库**：`data/_live_trade_flags.json`、`data/_stock_fflow_20261201.json`、`data/_wbo_short_bt2008.jsonl`、`data/_stats/ambush_leader_fwd5_bt.json` 等。
- 未跟踪 Kotlin/资源：`network_security_config.xml`、`smalltools/_ambush_leader_fwd5_bt.py`。
- EOL 噪声：`_winrate_gate.py`、`dip_rebound_stat.py`。

### 7.5 待拍板问题（不要自行决定）
1. ~~QMT 组目录归属：单列 `qmt/` 还是并入 `trade/`。~~ **已拍板（2026-12-02 用户口径）：单列 `qmt/`，第16批已落地 3 个脚本；根目录 `_qmt_*` 主线后续批次继续迁入。**
2. 核心模块搬迁前，hidden-import 清单是否从裸名改包名。
3. `skills/autoquant/` 目录名是否随顶层包改名同步为 `skills/ui/`；docs/*.md、Kotlin 注释内旧 `autoquant/...` 路径叙述（文档性，不影响运行）。
4. exe 重打包尚未实测。

### 7.6 每批验收标准
- [ ] 全量 `.py` 编译 0 失败；
- [ ] 被搬模块 + 全部宿主可真实导入（`find_spec` 命中）；
- [ ] 产物路径解析到仓库根 `data/`，无错位到子目录；
- [ ] 台账 `refactor_layout_progress.json` 已登记批次 commit / 个数 / 备注，`layout_now` 计数已更新；
- [ ] 未混入 7.4 的遗留 Kotlin / 运行态 json / EOL 噪声；
- [ ] 若涉及算法口径，PC 与 APK 双端已同式镜像。

---

## 8. 关键文件索引

| 用途 | 路径 |
|---|---|
| 进度台账（事实来源） | `data/_stats/refactor_layout_progress.json` |
| 依赖图快照（静态，须实扫复核） | `data/_stats/dep_graph_20261202.json` |
| 候选分桶产物 | `data/_stats/batch2_buckets.json`、`batch3_candidates.json`、`batch4_candidates.json`、`batch4_split.json`、`batch4_conservative.json` |
| path 注册机制 | `smalltools/_bootstrap.py`、`smalltools/_data_root.py`、`smalltools/_prod_paths.py` |
| 项目约定铁律 | `AGENTS.md` |
| 既有重构方案草案 | `docs/architecture/refactor_plan_20261201.md` |
