# StockAnalysis Agent 工作约定

> 本文件供 CodeBuddy/Claude/Codex 等 IDE Agent 启动时自动加载，作为本项目 AI 协作的统一上下文。
> 目的：减少重复上下文加载、明确轻量任务路由、固化已确认的设计口径。
> 最近更新：2026-11-07

## 1. 项目一句话

A 股选股引擎（PC + Android APK 双端），数据单一事实源 = `app/src/main/assets/`。
XML DAG 是选股主线（`usecases/*.xml` + `usecase_pipeline.py`），
`smalltools/` 是 PC 侧守护与回溯拟合工具。事件库 = `app/src/main/assets/macro_events/event_library.json`。

## 2. 轻量任务路由（少用 AI，多用脚本）

下列请求**优先走 PowerShell/脚本**，不要先大段读代码再回答。脚本输出已足够用户决策：

| 用户问 | 直接执行（不调 AI） |
|--------|---------------------|
| 后台进程有没有在跑 | `powershell -File .codebuddy/skills/stock-daemon/daemon_status.ps1` |
| 守护日志尾巴 | `Get-Content smalltools\_daemon_publish.log -Tail 80` |
| 收件箱/outbox 清单 | `Get-ChildItem data\_inbox, data\_outbox` |
| 当日推送记录 | `Get-Content data\selection_records\引擎实盘\_pick_ledger.jsonl -Tail 20` |
| 事件库活跃实例 | `python smalltools\_event_kb.py 2026-09-17` |
| 非交易时段新闻池 | `python smalltools\_offhour_watch.py --drain` |
| 六类权威新闻 | `Get-Content smalltools\_news_authoritative.json \| ConvertFrom-Json` |
| 归档新闻网址清单 | `python smalltools\_news_watch.py --links 20`（全源留档 `smalltools/_records/_news_links.jsonl`） |
| 看看某只票（**永远实时**） | `python -c "from smalltools._rt_quote import rt_quote; import json; print(json.dumps(rt_quote(['sz002281']),ensure_ascii=False,indent=2))"`（腾讯 qt.gtimg 实时价，**禁止用 kline_store 昨收当现价**） |

对**已读取过的文件**（见 §4），用记忆中已有的摘要复用，不要重复 read_file。

## 3. 已确认的设计口径（不要质疑，直接遵守）

- **选股主链**：XML DAG = 单一事实源；Kotlin/PC 双端读同一份 XML。
- **四相五层链（2026-11-01，两端已对齐）**：`assets/usecases/phase_a_prior / phase_b_screen /
  phase_c_score / phase_d_veto / phase_e_exec`（5 个层文件）+ 10 个 `phase_*_usecase.xml`，
  两端都注册了 `phase_prior / phase_screen / phase_score / phase_veto`
  （PC=`usecase_pipeline._register_phase_nodes`→`smalltools/_phase_core.py`；
  APK=`topology/nodes/PhaseNodes.kt` + 算法镜像 `PhaseAlgo.kt`）。
  三条铁律：①层 XML **不写**周期参数（minBars/c1MaxOut/chasePos/expScale/wLaunch/launchSign），
  走 `PERIOD_TUNE`/`PERIOD_DEF` 档位；②`launchSign` 三周期统一 **+1**，强度只调 `wLaunch`
  （"sign 取 −1"是覆盖率 30.8% 时代的假结论，已翻案，见 docs §30）；③5 层是 5 条独立 pipeline，
  层间靠 `stageOutputs`（`n_prior` / `phase_feats` / `phase_hard`）传参，E 相 `n_orders` 是根节点，
  必须用 `sourceNode` 取 `n_veto` 输出。
  **✅ 2026-11-01 已接入每日自动选股主链（PC + APK 两端）**：
  · PC：`AutoQuant/usecase_screen.py` 跑 `phase_{period}_{stake}`，stake 由 `_market_env.state3` 定；
    回退 `PHASE_CHAIN=0` → `short/mid/long` 三态链。
  · APK：`UseCaseLoader.resolvePhaseId()` 把旧 `*_period` id 自动解析成 `phase_{period}_{stake}`
    （stake 用 `PhaseAlgo.state3` 镜像判定，按天缓存）；XML 缺失时自动回退旧 id。
    `AutoPickScheduler` 显式传 `phase_*`；`AiSelectionQualityGate` 改为按周期前缀判到齐。
  · **三态验证节点未丢弃**：`phase_c_score_pipeline.xml` 的 C2 段之后接回
    `n_strict → n_ancestral → n_idiom → n_inst_tips → n_direction → n_news_str → n_rot_pen →
     n_finance → n_d5gate → n_ai → n_smart → n_candle → n_cyc_tag → n_mf_score → n_newsguard`
    （node id 与三态一致，参数走 `_xml_params` 按周期自动取，所以 9 个 usecase 共用一份结构）。
    删掉这一段 = 只跑四相原生打分（`phase_veto.srcNode` 会自动回落 `n_score2`）。
  · 对照回测：`smalltools/_phase_chain_bt.py`（四相 vs 三态，同锚点前向 5/10/20）。
- **四相轮次闸门（2026-11-01，用户口径「不是每天都买」）**：`_market_env.trend3`（科创50 趋势三档）
  + `_phase_core.gate_of(regime, kc, mode)`（stock/etf/dividend/dip 四套规则集中一处）
  + `phase_score.minScore`（短65/中60/长55）+ `phase_veto.gate`（不放行→整轮空仓）
  + 通用 `phase_gate` 节点（ETF/高息/抄底链前置 A 相后挂它）。
  实测（69 锚点）：**科创50 空头排列时个股 20日 −7.6%、胜率 16.7% → 一律不新开仓**；
  大盘中线+科创不下+分≥65 取 2~3 只：+6.3%/20日、胜率 60%、盈亏比 1.8、开仓率 35%。
  ⚠ 胜率天花板 60~66%（20日收盘口径），80% 只能靠小止盈/命中率口径凑，不要对外承诺。
  回测 `_phase_gate_bt.py` / 网格 `_phase_gate_grid.py`，结论见 docs §31。
- **⚠️ pipeline 就是函数调用，无 AI/prompt 参与**（2026-09-17 澄清）：
  `usecase_pipeline.py` 是普通 Python 模块，选股走 `run_pipeline(xml)` 之类的**直接函数调用**；
  `_market_scan` / `_offhour_watch` / `_daily_intel` / `_publish_candidates` 全部是**零 LLM 调用的规则脚本**。
  它们**不消耗 CodeBuddy 积分**。真正消耗积分的是 **IDE Agent（我）读文件/日志/分析**。
  → 不要再声称"pipeline 被灌进 system prompt"，那是错的。要省积分 = 降低喂给 Agent 的文本量
  （少读大文件、收敛新闻源、降推送频率、复用摘要）。
- **K 线数据**：唯一数据源 = `data/kline_store.json`（688 只全历史 2008 起），不再使用 smalltools/_kline_cache.json 等其他缓存。
- **推送统一表**：`_TABLE_HEAD` 29 列主力成本后 PE静/PB/营收%/净利%/ROE%/PEG 成组；`_annotate_fundamentals` 导出前回填。
- **买入上限**：单轮 5 只（2026-09-17 调 3→5）。
- **机构保送**：东财十大流通股东披露≤35天 + 增持 + 机构身份（国家队 95/社保 90/大基金 88/公募 78/险资 76/QFII 74/北向 72）；机构最新披露 CHANGE≤0 不保送；最新报告期<票级最新报告期 = 已退出（旧增持作废仅曾增持过才提示）。
- **推送节奏**（2026-09-17 用户口径，降频省上下文）：
  - 盘前 **08:00（pre8）** 一次完整情报推送。
  - **交易时段**：`_market_scan` 每 **1 小时**（`DEFAULT_INTERVAL=3600`）采集+推送一次。
  - **非交易时段**：**不推送**，只采集 + 去重 + 存库（`_offhour_watch` 写 `_records/_offhour_news_pool.jsonl`；
    `_market_scan` 走 `run_once(dry=True, push=False)` 30 分钟采集一次写 `_last_scan.json` 去重基线）。
  - 非交易时段的新闻池由次日 08:00 pre8 / 盘中消费（消费即清空）。
- **新闻源收敛**（2026-09-17 用户口径）：只分析 **美国 1财经+1政治+1机构 / 中国 1财经+1政治+1机构**，
  实现见 `_news_watch.collect_authoritative()`（≤18 条，5 分钟复用缓存，定向源华尔街见闻/美联储RSS，
  不可达时东财+新浪关键词过滤兜底）。`_daily_intel.collect_news()` 默认走它。
- **日志轮转**：`daemon_start.ps1` 启动前把 `_daemon_*.log/.err.log` 归档为 `*.YYYYmmdd_HHMMSS.bak`，保留最近 7 份。
- **运行节奏**：用户任务没有次数/轮次上限；不要因担心 token 提前收尾；不可恢复硬错误才停下报告。
- **资金流 pipeline**（2026-09-18 新增）：`assets/usecases/fund_flow_pipeline.xml`（+`fund_flow_usecase.xml`）
  = 板块资金流榜 → 个股资金流 v2.1 双层评分（趋势分0-6 + 质量分0-4）→ 级别闸 → generate_orders。
  级别参数 `level`：1=strict(≥8) / 2=normal(≥6，默认) / 3=aggressive(≥5) / **4=direct（≥8 写 ffDirectHits 直达订单）**；
  generate_orders 新增 `directField` 参数（默认 instBuyHits，资金流传 ffDirectHits），直达票跳过趋势/形态/口诀三重拦截。
  数据源：板块=东财 push2delay（push2his/push2 本机不可达）；个股=新浪 MoneyFlow.ssl_qsfx_zjlrqs；
  工具 `smalltools/_stock_fundflow.py`（评分 + 缓存 data/_stock_fflow_YYYYMMDD.json）。
- **埋伏板块**（2026-09-18 用户需求）：sector_ambush `topSectors=10`（动量榜）+ `inflowSectors=10`
  （东财板块主力净流入>0 降序）并集去重；etf 版 topSectors 5→10。
- **模型锁定（仅限 CodeBuddy 对话）**：CodeBuddy 客户端的模型选择器锁定 DeepSeek 并取消 Auto
  （Auto 会路由到其它模型，是积分消耗过快的主因），详见 `skills/deepseek-enforcement.md` §5。
  ⚠️ **仅约束 IDE 里的 Agent 对话**：exe / smalltools / APK 内部的 AI 调用**可用任意厂商**
  （火山方舟 / 通义 / 硅基流动 / 智谱 / 讯飞等，见 `smalltools/ai_config.py`），
  禁止以"只用 DeepSeek"为由删改这些端点——2026-09-19 用户明确澄清。

## 3.2 APK 后台自动选股守护（2026-11-06 定稿）

- **PC = 主算（优先），APK = 同算法独立实现**（2026-11-10 用户口径澄清，覆盖此前「唯一主算 / 跟随者」表述）：
  PC 有 714 只全历史 K 线 / 拟合 / 宏观情报 / COS，是**最主要**的算者；APK **默认优先**消费
  `push_latest.json`（PC 已并入 9:25 竞价直达票），但**不是纯消费者** —— 文件缺失 / 非当日 / 解析失败时，
  APK 必须用本机 `daily_snapshot` 跑**完整同口径算法**本地 DAG 兜底，具备独立运行能力。
  ⚠ 四大功能（选股/做T/解套/回测）新增或修改算法，**必须双端镜像**：PC `smalltools/_*.py` ↔ APK Kotlin
  同名同式（参数/公式/列结构/判据一致），禁止以「APK 是跟随者」为由跳过 Kotlin 实现
  （2026-11-10 首板三闸曾踩此坑，当日补上 `FirstLimitGate.kt`）。
  source 标 `auto_pc_*` / `auto_auction_*` / `auto_local_*`（含 `auto_local_first_limit`）——
  两端各自算的结果用不同 source 前缀**分开记账**避免污染胜率台账，而不是禁止 APK 独立算。
- **守护入口**：`StockApp`(Application) → `AutoPickDaemon`（应用级 scope，不绑 Activity lifecycleScope）
  + `AutoPickForegroundService`(START_STICKY + 常驻 WakeLock) + `BootReceiver` + `AutoPickWatchdogWorker`(15min 兜底)。
- **节奏规范**（移植 PC `_publish_candidates.py`）：`AutoPickRhythm` 墙钟对齐 / 跨日重置 / 段首必跑 /
  唤醒补跑 `>= interval-30s` / **finally 必须 markRound（失败也标记）** / 推送指纹去重 + 空池节流 /
  COS 15min 限频 / 盘中只轻活，收盘后 `afterClose` 做参数回流 + 胜率回写 + 上传。
- **开关**：设置页「⚙ 后台盘段守护」面板（总开关 / PC 主算优先 / 自动做T / 本地兜底启用首板三闸 / 轮间隔 / 忽略电池优化 / 立即跑一轮）。
- **打分口径**：`PhaseScoreNode` 已接 `StockCheckPipeline.analyzeSnaps` 六项严选，与 PC
  `_phase_core.phase_score` 对齐；`scorePct` 与 `minScore` 串联；短线 minScore=15。改任一端必须同步另一端。
- 结论与统计见 `docs/大盘环境与节日统计手册.md` §43。

---
## 4. 本会话已读取的「大文件」摘要（不要重复读）

读取过的文件如需再次引用，按下方摘要复用，**除非明确要求看新内容**：

| 文件 | 大小 | 已读摘要 |
|------|------|----------|
| `smalltools/_offhour_watch.py` | 12KB | fed/cn/eu 分类 + ≥3 命中才 MAJOR；push=False 只采集存池；append/drain_news_pool |
| `smalltools/_daily_intel.py` | 62KB | snapshot/run_slot 加 prefetched；collect_news 走权威源 + drain_pool；其余未读 |
| `smalltools/_news_watch.py` | 14KB | collect_ext（气候/外媒/名人/研报）+ collect_authoritative（六类权威源）；源级 5min 缓存共享（同轮不重复抓同源）；全源留档 `_records/_news_links.jsonl`（url/标题去重，上限 20000），`--links N` 查看 |
| `smalltools/_market_scan.py` | 30KB | DEFAULT_INTERVAL=3600；run_once(push=)；非交易时段只采集 |
| `smalltools/_event_kb.py` | 3KB | mtime cache 已实现；EVENT_JSON=app/.../event_library.json |
| `smalltools/_publish_candidates.py` | ~400KB（分段读） | 2640 行 `_macro_events_lines`；4676 行 `_offhour_watch_until`；其余分段 |
| `.codebuddy/skills/stock-daemon/daemon_start.ps1` | 1.6KB | 启动前 Rotate-Log 归档，保留 7 份 |
| `app/src/main/assets/macro_events/event_library.json` | 12KB | 事件类型 + 实例；magnitude 0~2；窗口 start/end |

## 5. 推送/事件卡已知要点

- 美联储决议日自动追加 `rate_cycle_card`（深度利率卡，pre8/pre9/offhour 触发链），方向判定用关键词计数防多条快讯混合误判。
- 机构保送门禁（`InstBuyRecentNode.kt` / `_inst_buy_recent`）：香港中央结算（代理人）≠ 北向，双端排除。

## 6. 用户工作习惯（用以判断响应方式）

- 中文交流，简洁回答优先；技术结论直接说，不绕弯。
- 用户每次"全部优化"代表**全部推进并验证**，不要只挑部分。
- 用户希望守护进程**始终在跑**——守护停掉后立刻重启。
- 表格化复盘（review slot）= PNG 文件 `data/review_tables/`。
- **选股/板块「思路」在哪查**：用户提到 思路 / 选股思路 / 板块思路 等，优先去 `docs/` 下找——
  `docs/选股思路/` 子目录（原始笔记归集，`README.md` 为索引，按 `01_板块与资金流 / 02_量化模型与系统 / 03_技术形态与量价 / 04_板块专题 / 05_风控与运维` 五类，已统一为 .md）；
  顶层综合文档已并入选股思路目录：`docs/选股思路/选股思路.md` / `docs/选股思路/板块分析思路.md` / `docs/选股思路/02_量化模型与系统/策略体系完整分析.md`（`docs/选股思路/选股口诀.md` 为口诀总集）；
  另：`docs/大盘环境与节日统计手册.md`、`docs/战争油价黄金美元加息统计.md`、`docs/油价黄金每日复盘.md`、`docs/分红填权贴权统计.md`、`docs/复盘记录.md` 为统计/复盘脚本的**硬编码写入目标**，须留在 `docs/` 根目录（勿移走，否则脚本写不进）。
  相关 agent skill：`.codebuddy/skills/sector-picks`、`sector-hunter`。
- **APK 界面控件尺寸（2026-10-28 定规）**：一律「刚好覆盖文字」—— 按钮压掉默认 `minHeight/minWidth`，
  横向 padding ≤10dp、纵向 ≤4dp，参考 `EtfHoldingsFragment` 控制条；折叠区点标题即展开、**不加 ▶/▼ 三角**。
  详见 `.codebuddy/skills/apk-ui-style/SKILL.md`。

## 3.1 选股链路分工（2026-11-04 定稿，覆盖此前"全局开关"口径）

- **长线 → 四相五层链**：`phase_long_{bullish,oscillation,bearish}`（PC `usecase_screen.py` +
  APK `UseCaseLoader.resolvePhaseId` / `AutoPickScheduler` 均已硬切）。
  依据：长线四相净值 **1.06** vs 三态 **0.61**（三态长线 18 年负收益、胜率 47.1%）。
- **短线 / 中线 → 三态链**：`short/mid_term_{bullish,oscillation,bearish}_pipeline`。
  依据：短线三态 20 日净值 **4.27** vs 四相 2.85（5 日 7.70 vs 1.46）；中线打平（1.35 vs 1.24）。
- **已删除**：`long_term_pipeline.xml`、`long_term_{bullish,oscillation,bearish}_pipeline.xml`、
  `long_term_usecase.xml`、`long_term_period_usecase.xml`（备份 `data/_deleted_20261104/`）。
  连带清理：`complete_closed_loop_usecase.xml` / `direction_usecase.xml` 的长线步骤、
  `_gen_env_pipelines.py` 的长线 spec、`_phase_migration_map.py` / `generate_diagrams.py` 引用。
- **已移除**：选股页「四相/三态」胶囊开关 + prefs `strategy.phase_chain`（不再允许手动切）；
  PC `usecase_screen.py` 的 `PHASE_CHAIN` 环境变量同步废弃。
- **四相 C 相新增三态加权层**（2026-11-04）：`n_vp` 量价 → `n_boost` 板块 → `n_reversal` 反转 →
  `n_channel_weave` 通道软罚，D 相 `srcNode=n_channel_weave`。只加权/只罚分不剔除。
  节点取候选统一走 `_in_or(ctx, inputs, *keys)`（inputs 优先），否则四相没有 `n_merge` 会静默空转。
  A/B 开关：`PHASE_LEGACY_WEIGHT=0` = 退回纯四相（C2 原生分）；变量名沿用旧称，含义是「三态加权层」。


## 3.3 最近三个月回测拟合与结构化链路（2026-11-07）
- 回测/拟合主基线一律查 data/backtest_accuracy/；本次三个月窗口结论见 docs/大盘环境与节日统计手册.md §48 与 data/_stats/recent3_fit_20261107.json。
- 三个月只有 3 个月度锚点，候选门槛 applied_to_production=false；禁止把 usecase 正确率/盈亏比与台账合格率/盈亏比横向相减。
- PC 远程 candidates 推送前走 _push_bundle.publish_push_bundle 统一出口；APK 由 PushBundleIngest 统一消费 push_latest 并写 quant_auto（pc 精选），不再三处各自 refine。
- APK 后台自动选股结果写 ai_selected_stock + main（apk 精选），并上行 apk_picks_latest.json；PC cloud_download.sync_apk_picks_latest 每轮同步到 data/apk_picks/orders.jsonl。
- 架构地图：生成文档由 smalltools/_arch_map.py 刷新；链路说明见 docs/architecture/dual-end-overview.md、docs/background/background-services.md。

## 3.4 2026-11-07 口径修正、黄金图与 APK 悬浮提醒
- **「最近选了几只票」以实际推送表为准**：`_usecase_bt_accuracy.py` 是月度锚点引擎回测（3 个月 3 锚点→2 笔），不代表实际选股数。统计真实推送票走 `smalltools/_pick_accuracy_real.py`（吃 `smalltools/data/round_tables/*.csv` + APK 订单 + 2008 起历史台账），结论见 `docs/大盘环境与节日统计手册.md §49`：最近 3 个月 366 只 D+5 合格率 34.5%/盈亏比 0.78，2008 全历史 26287 条 D+5 48.8%/1.48。
- **PC/APK 轮间隔已对齐 10 分钟**：`_daemon_ctl.py` 的 publish 显式传 `--interval 600`，`_publish_candidates.py` CLI 默认 300→600，与 `AutoPickRhythm.DEFAULT_INTERVAL_MS` 及 daemon 时刻表注释一致。`AutoPickRhythm.nextWakeAt()` 唤醒点补齐 09:00/15:00/15:10（对齐 PC `_next_slot_at()`），保留 APK 独有 15:20 afterClose。
- **maosheng 悬浮设计已移植**：`origin/maosheng` 的 `SsaAlertOverlayService/View` 骨架（授权自检 / 小浮窗 marquee / 展开表格 / 拖拽 / 前台服务 / 退后台才显示）落成 `service/PickAlertOverlay{Service,View}.kt` + `PickAlertStore.kt`；数据改为 PC 主算 `filesDir/push_latest.json` 的 picks/tplan（dev 端无 SSA 体系）。开关与授权按钮在 `SettingsFragment.setupDaemonControls()`，`MainActivity.onStop/onStart` 启停，`PushBundleIngest.ingest()` 成功后调 `render()` 即时重绘（只重绘不下载，避免递归）。
- **两张大盘图并入黄金**：`_index_market_chart.py` 以 `AutoQuant/data/cache/macro_gold.csv`（COMEX GC，OHLC）为第 6 条序列，`_gold_series()` 按 A 股交易日 ffill 对齐（不缩短窗口）；归一化折线图与同轴真实点位日K蜡烛图都带黄金，量级 1000~4000 美元与指数点位接近故共用一根 Y 轴。缓存 `data/_index_gold.json`。
- **盘前 pre_pick 空列已修**：根因是 `_daily_intel._save_json_intel()` 只落 5 个字段而候选表要 10 列，且 09:00 空 picks 覆盖 08:00 结果。现落 `PICK_FIELDS` 全字段 + `enrich_picks()` 用 kline_store 兜底 + 同日空池防覆盖；`_publish_candidates._pre_market_pick_table()` 再空池时回退渲染 `push_latest.json` 的 19 列主表。
- **四类推送演练**：`smalltools/_push_drill.py --push`（盘前/盘中选股/盘中总结/收盘总结），非交易日靠 `PUSH_DEBUG=1` 放行门控，结果落 `data/_stats/push_drill_YYYYMMDD.json`。