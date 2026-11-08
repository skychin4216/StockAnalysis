# StockAnalysis 总架构文档（入口）

> 最后更新：2026-11-07 | 对应 DB version: 26 | Kotlin + Android + AutoQuant(Python) + 外部后端 external/
> 本文档是**入口**。双端总览（含 mermaid 图）见 [architecture/dual-end-overview.md](architecture/dual-end-overview.md)；
> APK 单端 5 层 SVG 架构图见 [architecture/index.html](architecture/index.html)。

---

## 〇、双端总览（先看这里）

本项目为双端闭环：**AutoQuant（`AutoQuant/`，Python/PyQt5，Windows exe）** 负责 PC 回测/拟合/选股/Agent，
**StockAnalysis APK（`app/`，Kotlin）** 负责手机行情/工作台/对话/监控。二者经 `backtest_params.json`
（唯一参数源）、`data_service.py HTTP :8888`（PC 桥，⚠️ **2026-09-13 起定位变更：`0.0.0.0:8888` 局域网直连将降为仅本机监听，双端通讯改为腾讯云 COS 中继，不填 IP**，见 [bridge-relay-design.md](bridge-relay-design.md)）、COS/远程控制互相打通。详见
[architecture/dual-end-overview.md](architecture/dual-end-overview.md)。

## 〇.五、外部后端（external/）

> 2026-10-06 起：三个独立的「外部后端 / 桥接服务」纯源码迁入 `external/`（纳入 git 版本控制，
> 排除 `node_modules/`、密钥、日志），作为**唯一权威来源**。顶层 `E:\Android\ai_backend` /
> `codebuddy_backend` / `codebuddy_bridge` 的废弃开发副本已于 **2026-10-07 删除**（非 git 仓库，
> 仅含 `node_modules`，可从 `external/` 重新 `npm install` 重建）。

| 目录 | 类型 | 作用 | 运行方式 |
|------|------|------|----------|
| `external/ai_backend/` | Python | 阿里云百炼代理（`main.py`） | `pip install -r requirements.py` → `python main.py` |
| `external/codebuddy_backend/` | Next.js+TS | Web Agent 应用（CodeBuddy Agent SDK） | `npm install` → `npm run dev`（前端 5173 / 后端 3000） |
| `external/codebuddy_bridge/` | Node(mjs) | OpenAI 兼容桥（`openai_bridge.mjs`，Express + agent-sdk） | `npm install` → `node openai_bridge.mjs`（默认 `127.0.0.1:8787`） |

### 与 App 的接线
- `codebuddy_bridge` 暴露 OpenAI 兼容端点 `http://127.0.0.1:8787/v1/`，对应
  `AutoQuant/autoquant/ai_config.py` 的 `codebuddy` provider（预留「APK 大脑切到 CodeBuddy」接线）。
  App 通过 **URL（端口）** 访问后端，**不依赖源码所在目录**。
- 因此把源码从 `E:\Android\codebuddy_bridge` 等顶层目录移到 `external/` **不影响运行**——
  只要从 `external/` 启动同端口的服务即可。

### ✅ 顶层副本已删除（2026-10-07）
- 顶层 `E:\Android\{ai_backend, codebuddy_backend, codebuddy_bridge}` 已于 2026-10-07 删除；
  它们不是 git 仓库，仅含 `node_modules`，与 `external/` 同源，可随时从 `external/` 重建。
- 运行中的服务已改从 `external/` 拉起：`codebuddy_bridge` 现由 `smalltools/_bridge_daemon.py`
  监管的 `bridge` 守护以 `external/codebuddy_bridge/openai_bridge.mjs` 启动（监听 127.0.0.1:8787），
  删除不影响运行。
- 迁移验证（bridge 为例）：从 `external/codebuddy_bridge` 启动 →
  `curl http://127.0.0.1:8787/v1/models` 返回正常 → App 选 `codebuddy` provider 对话正常 = 迁移成功。

## 一、文档导航（点击进入子文档）

| 领域 | 子文档 | 说明 |
|------|--------|------|
| 双端总览 | [architecture/dual-end-overview.md](architecture/dual-end-overview.md) | 双端拓扑 mermaid 图 + 职责/链路对照 |
| AutoQuant exe 地图 | `skills/autoquant/README.md` | PC 端逐模块地图（Python） |
| 多 Agent 对话 | [ai-multi-agent-chat-architecture.md](ai-multi-agent-chat-architecture.md) | 对话多 Agent 重构设计（专家注册表+编排器） |
| 智能体体系 | [agent/agent-architecture.md](agent/agent-architecture.md) | 项目 Agent 架构：Orchestrator / Scout / Analyst / Guardian / Executor |
| LLM 接入 | [agent/llm-architecture.md](agent/llm-architecture.md) | LLM 架构（legacy）：Provider / 场景模型选择 / 路由 |
| AI 对话框架 | [agent/ai-conversation-framework.md](agent/ai-conversation-framework.md) | 对话历史持久化、意图解析、分享路由 |
| 智能体 TAB | [ui/agent-tab-architecture.md](ui/agent-tab-architecture.md) | 智能体 Tab：Agent 列表 / 创建 / 对话页 |
| 股票 TAB | [ui/stock-tab-architecture.md](ui/stock-tab-architecture.md) | 股票 Tab：行情 / 自选 / 板块轮动 / 机构推荐 |
| 策略 TAB | [ui/strategy-tab-architecture.md](ui/strategy-tab-architecture.md) | 策略 Tab：工作台(四周期+实仓+ETF低位) / 策略 / 数据 / AI分析 |
| 我的 TAB | [ui/mine-tab-architecture.md](ui/mine-tab-architecture.md) | 我的 Tab：设置 / 备份 / 通知配置 |
| ETF 低位 | `skills/engine-sync` + [SCRIPTS.md](../smalltools/SCRIPTS.md) | ETF 低吸引擎 v0.3 + exe/apk 双端 tab |
| 策略 · 超短线 | [strategy/strategy-ultra-short.md](strategy/strategy-ultra-short.md) | 1 天持有，盘口K线 + 祖训严选 |
| 策略 · 短线 | [strategy/strategy-short-term.md](strategy/strategy-short-term.md) | 1-14 天，主力意图 + 趋势跟随 |
| 策略 · 中线 | [strategy/strategy-mid-term.md](strategy/strategy-mid-term.md) | 30-180 天，打底仓守门 + 腾龙换鸟 |
| 策略 · 长线 | [strategy/strategy-long-term.md](strategy/strategy-long-term.md) | 180-365 天，机构积累 + 低估值 |
| 策略 · 实仓 | [strategy/strategy-real-position.md](strategy/strategy-real-position.md) | 持仓管理 / 做T反T / 风控结算 |
| 选股思路 | [strategy/stock-picking-methodology.md](strategy/stock-picking-methodology.md) | 大盘趋势 / 三天不新低 / 大A祖训 / K线图分析 |
| 后台服务 | [background/background-services.md](background/background-services.md) | AppBackgroundRunner / 通知 / 前台服务 |
| 做T系统 | [topology/t-trade-system.md](topology/t-trade-system.md) | 做T/反T 全流程（含时序图、UI 入口、时段权重） |
| 时段策略 | [topology/t-trade-time-slots.md](topology/t-trade-time-slots.md) | 做T 时段权重专项（已被 t-trade-system 收录） |
| Pipeline 编辑器 | [topology/pipeline-editor-design.md](topology/pipeline-editor-design.md) | DAG 可视化编辑器设计 |

---

## 二、系统概览

A股智能分析 Android App，核心能力：**四周期量化选股 + 日内做T + 持仓风控 + DAG Pipeline 可视化编辑**。

### 技术栈

Kotlin / MVVM / ViewBinding / Room DB / OkHttp / MPAndroidChart / Gradle (KSP)

### 入口结构（底部 5 Tab，豆包风格）

```
MainActivity
├── ChatTabFragment    (对话 · AI 助手，QUICK/DEEP/EXPERT + 多Agent编排)
├── AgentTabFragment   (智能体 · 自建 Agent 列表)
├── StockTabFragment   (股票 · 精选/K线趋势/热门行情/热点新闻 4 子页)
├── StrategyFragment   (量化选股 · 4 子页)
│   ├── Tab 0: QuantWorkbenchFragment (工作台 · 短/中/长/实仓/🧲ETF低位 5 内页)
│   ├── Tab 1: StrategyListFragment   (策略沙盒)
│   ├── Tab 2: StrategyImportFragment (数据管理/拟合/PC参数/远程)
│   └── Tab 3: AIAnalysisFragment     (AI 深度分析)
└── SettingsFragment   (我的 · API配置/云同步/远程控制)
```

> 2026-09 迁移：量化选股主入口已从「四周期直开」改为「工作台 5 页签
> （短/中/长周期 + 💰实仓 + 🧲ETF低位）」，超短引擎并入短线。

---

## 三、DAG Pipeline 引擎

### 核心抽象

```
BaseNode<I, O>          — 所有节点的基类，定义 execute(context, input): O
BasePipeline            — XML 定义的 DAG Pipeline
BaseUseCase             — 业务场景，组合多个 Pipeline
PipelineContext          — 执行上下文（stage 输出、日志、股票流动记录）
DagTradeExecutor        — 通用执行器，供四个周期 Tab 复用
```

### Kahn 拓扑排序

DAG 调度使用 Kahn 算法进行拓扑排序，确保节点按依赖顺序执行。同层节点并行执行。

### UseCase XML 定义

```
assets/usecases/
├── ultra_short_pipeline.xml   — 超短线（含盘口K线分析）
├── short_term_pipeline.xml    — 短线（含盘口K线分析）
├── mid_term_pipeline.xml      — 中线（含打底仓守门 + 持仓风控）
├── long_term_pipeline.xml     — 长线（含打底仓守门 + 持仓风控）
└── t_trade_pipeline.xml       — 做T/反T（12节点 · 5层）
```

### 节点注册 (NodeRegistry)

XML `module` 属性 → Node 工厂函数的映射。当前已注册 ~25 个 module。

### 节点股票流动追踪

每个节点通过 `context.recordStockFlow()` 记录：
- inputCount / outputCount / filterCount
- filterReason（中文过滤原因）
- outputCodes（输出的股票代码列表）

供 UI 显示「哪些节点过滤了多少股票」。

---

## 四、策略体系

### Strategy 接口

```kotlin
interface Strategy {
    val id: String
    val name: String
    val holdingPeriods: List<HoldingPeriod>
    fun screen(params: ScreenParams): List<StockCandidate>
}
```

### 四周期 HoldingPeriod

| 周期 | 持有天数 | 策略数量 | 特殊节点 |
|------|---------|---------|---------|
| ULTRA_SHORT | 1天 | 3 | 盘口K线分析 (5min) |
| SHORT | 1-14天 | 5 | 盘口K线分析 (5min) |
| MID | 30-180天 | 7 | 打底仓守门 + 持仓风控 + 腾龙换鸟 |
| LONG | 180-365天 | 5 | 打底仓守门 + 持仓风控 |

### 策略注册 (StrategyEngineHolder)

启动时注册 20 个内置策略，通过 `StrategyEngine.setEnabled()` 控制启用/禁用，状态持久化到 SharedPreferences。

### 六项严选检查 (StockEvaluationNode)

所有周期共用，`minPassCount` 控制通过门槛：
1. MA 收敛向上
2. 三日不创新低
3. 历史低位 25%
4. PE 低估
5. 周期活跃
6. 冰点买入

超短线/短线：4/6 通过（66.7%）；中线/长线：5/6 通过（83.3%）

### 大A祖训 (AncestralRulesNode)

选股/做T 通用经验规则，详见 [选股思路](strategy/stock-picking-methodology.md)。

---

## 五、做T/反T 系统

### T-Trade Pipeline (12 节点 · 5 层)

```
Layer 0: bg_manager + adaptive_params + t_trade_import
Layer 1: t_holdings_load + market_context + zipline_factor
Layer 2: t_inst_intent + candle_pattern + news_strength + news_guard
Layer 3: t_signal_synthesize (聚合)
Layer 4: t_recommend_save
```

完整流程见 [做T系统文档](topology/t-trade-system.md)（含时序图、UI 展示入口、时段权重表）。

---

## 六、持仓风控

### HoldingGuardNode (n_guard)

持仓风控评估：硬止损 / 最大回撤止损 / 阶梯止盈 / 时间强制平仓 / 趋势反转 / RSI超买 / 放量滞涨 / 板块走弱

### SwapWeakNode (n_swap)

腾龙换鸟：卖出最弱持仓，买入更强股票

### 持仓诊断分析 (HoldingDiagnosticAnalyzer)

腾龙换鸟/风控执行后，自动分析被卖出股票的原因，生成中文改进建议，写入报告。

---

## 七、失败分析 (PipelineFailureAnalyzer)

当 Pipeline 输出订单为 0 时，自动定位「杀手节点」——第一个将输出降为 0 的关键节点。在 UI 以中文显示：失败节点名称 + 原因 + 改进建议。

---

## 八、数据层

### Room Database (version 26)

主要表：daily_snapshot / strategy_trade_order / real_position / t_trade_records / t_trade_recommendations / intraday_kline / daily_period_result / institutional_pick / backtest_meta / backtest_selected_stock / user_focus_sector
（v14→v26 新增：intraday_kline、institutional_pick、backtest_*、user_focus_sector 等）

### 数据源

- 东财 API (EastMoney)：日K (klt=101) / 5分钟K (klt=5) / 实时行情
- 新闻 API：板块新闻 + 个股新闻 + 黑名单过滤
- 外盘数据：纳斯达克 / 韩国 / 恒指

---

## 九、UI 报告体系

### DagExecResult

```
success / ordersCount / mergeSummary / swapSummary / guardSummary
patternSummary / stockFlowLines / failureAnalysis / diagnosticSummary
```

### 报告持久化

`savePipelineReport()` → `daily_period_result` 表
- `pipelineFlowJson`: 完整节点流动 + 严选结果 + 失败分析 + 持仓诊断
- `filteredReasonJson`: 节点流动摘要文本

---

## 十、后台服务

`AppBackgroundRunner` 统一后台调度：定时选股 / 做T监控 / 持仓风控 / 通知推送。详见 [后台服务架构](background/background-services.md)。

---

## 附：历史/可视化文档

| 领域 | 文档 |
|------|------|
| 策略分类 | [strategy-classification-analysis.md](strategy-classification-analysis.md) |
| 策略修复 | [strategy-optimization-plan.md](strategy-optimization-plan.md) |
| 架构重构记录 | [agent-architecture-refactoring-plan.md](agent-architecture-refactoring-plan.md) |
| 任务日志 | [recent-tasks-and-implementation-review.md](recent-tasks-and-implementation-review.md) |
| 持仓利润架构 | [period_holding_profit_architecture.html](period_holding_profit_architecture.html) |
| 策略架构可视化 | [strategy/strategy-architecture/strategy-architecture.html](strategy/strategy-architecture/strategy-architecture.html) |
| 策略文档可视化 | [strategy/strategy-docs/strategy-docs.html](strategy/strategy-docs/strategy-docs.html) |
| 架构可视化 | [architecture/index.html](architecture/index.html) |
| 趋势图 | [trend_charts/index.html](trend_charts/index.html) |
| 智能体选股计划 | [agent-stock-picking-plan/agent-stock-picking-plan.html](agent-stock-picking-plan/agent-stock-picking-plan.html) |


## 十一、2026-11-07 架构变更索引
本轮新增三个月回测拟合与结构化推送链路：统一入口 smalltools/_recent3_fit.py；PC→APK push_latest 发布/消费收敛；APK→COS apk_picks_latest 上行；通知页图→表→原文横滑。详见 docs/architecture/dual-end-overview.md、docs/background/background-services.md、docs/大盘环境与节日统计手册.md §48。

## 十二、2026-11-07 第二批变更索引（口径 / 节奏 / 悬浮窗 / 图表）
1. **统计口径**：新增 `smalltools/_pick_accuracy_real.py`，从真实推送 `round_tables/*.csv` 去重统计 366 只 + APK 70 单 + 2008 起 26287 条台账，结论 `docs/大盘环境与节日统计手册.md §49`。`_usecase_bt_accuracy.py` 的 n=2 只是月度锚点，不作为「选了几只票」的答案。
2. **节奏对齐**：`_daemon_ctl.py` publish 显式 `--interval 600`、CLI 默认 300→600；`AutoPickRhythm.nextWakeAt()` 补 09:00/15:00/15:10 唤醒点。APK/PC 默认轮间隔统一 10 分钟。
3. **悬浮提醒（maosheng 设计移植）**：新增 `service/PickAlertStore.kt` / `PickAlertOverlayView.kt` / `PickAlertOverlayService.kt`；Manifest 加 `SYSTEM_ALERT_WINDOW` 与 dataSync 服务；`SettingsFragment` 加开关+授权跳转；`MainActivity.onStop/onStart` 启停；`PushBundleIngest` 成功后 `render()` 即时重绘。数据 = `filesDir/push_latest.json` 的 picks/tplan，不另起一套选股。
4. **黄金并入大盘图**：`_index_market_chart.py` 增 `load_gold_snaps()` / `_gold_series()` / `GOLD_*` 常量，归一化折线与同轴日K蜡烛均带第 6 条 COMEX 黄金；`_publish_candidates` 盘前/指数图文案同步。
5. **pre_pick 修复**：`_daily_intel._save_json_intel()` 落全字段 + `enrich_picks()` 本地日线兜底 + 同日空池防覆盖；`_publish_candidates._pre_market_pick_table()` 空池回退 19 列主表出图。
6. **四类推送演练**：`smalltools/_push_drill.py`（--dry / --push / --no-round），四类真实函数 + 失败降级摘要，结果落 `data/_stats/push_drill_YYYYMMDD.json`。

## 十三、2026-11-07 第三批变更索引（合格率口径 / 19 列统一 / 质量闸门）

1. **合格率口径定稿（用户口径）**：`smalltools/_pick_hit_rate.py` —— 「D+1~D+5 内任一日达标即合格」，三种判定并列（D+5 时点 / 区间任一日收盘 / 区间任一日盘中最高），四档阈值 0.1/1/3/5%，并给挂止盈单的期望收益。四路信号 = 实际推送表 + 龙头节点战法 + 连板战法 + 高股息埋伏；**必须配全池等权基准** `baseline` 与同窗口 `matched_rows`，否则绝对合格率从 40.6% 跳到 91.5% 只是口径红利。结论 `docs/大盘环境与节日统计手册.md §50`。
2. **新战法信号重放**：龙头复用 `_dragon_head.score_at`（T+1 开盘买），连板复用 `_limit_streak_bt` 同规则，高息用 `_dividend_watch.POOL_GROUPS` + 历史 TTM 股息率（`data/_dividend_cache.json`）+ pos60 + 20 日冷却。三者都只做**离线统计**，不改生产 DAG。
3. **眼光诊断与质量闸门**：`_pick_alpha_diag.py`（绝对 / 横截面 alpha / 相对指数三口径）与 `_pick_quality_gate.py`（train 2026-09 / valid 2026-10 起样本外）。`low_pe` 是唯一 train/valid 双正规则；闸门配置 `data/_pick_quality_gate.json` 为 `status=candidate` / `applied_to_production=false`，默认 report 不拦截。手册 §51。
4. **所有股票表统一 19 列（双轨）**：`_useful_cols.py` 新增 `ALIASES` / `_v` / `_cell` / `from_records` / `from_table`（按**列名**投影、`extra_to_note` 保留特有列）。`_daily_intel.render_pick_table()` 与 `_publish_candidates._render_pre_pick_from_bundle()` 改 19 列；`_review_tools._emit()` 给巡诊/实仓/埋伏**附加** `unified_header`/`unified_rows`（原表与 `color_cols` 不动）；APK `RemoteControlPanel` 增 `TABLE_INLINE_COLS_19` 双轨兼容。**36 列归档 CSV 原样保留**——它是 `csv_meta()` 与两个统计脚本的数据源。手册 §52。
5. **验证**：19 列 PNG 渲染（93KB / 241KB）、`project()` 回归、`cmd_holdings` 统一视图 10 行 19 列、`gradlew :app:compileDebugKotlin` BUILD SUCCESSFUL。
6. **产物**：`data/_stats/pick_hit_rate.json`、`pick_alpha_diag_20261107.json`、`pick_quality_gate.json`、`data/_pick_quality_gate.json`；登记 `smalltools/SCRIPTS.md` 第三批。

## 十四、2026-11-07 第四批变更索引（成本四档 / 高息长周期 / 闸门接生产 / APK 对话体验）

1. **成本四档单一事实源** `smalltools/_pick_grade.py`：万1免五 → 保本 `1.0007205` 倍（取整 **1.001**），四档 `亏损<0.1% / 合格0.1~1% / 良好1~3% / 优秀≥3%`。`_pick_hit_rate.agg()` 增 `grade_close/grade_high/grade_f5`。手册 §53。
2. **高股息长久布局** `smalltools/_dividend_long_bt.py`：1 年 n=125 均值 +16.06%/盈利 65.6%/盈亏比 2.25，2 年 81.8%/+41.22%，但 1 年跑输全池 11.75pp → 高息段改按「年度盈利概率 / 相对上证超额」考核，不参与短线命中率。手册 §54。
3. **正向规则接生产**（用户授权）：`_quality_gate.py` → `usecase_pipeline._generate_orders` 软降权（默认 coef）；`_publish_candidates._build_candidate_sections` 默认关停跑输基准三段 + 新增 19 列龙头/连板战法展示段；`data/_pick_quality_gate.json` 置 `applied_to_production=true`。**修 `_regime_gate._load_pe_map()` 恒空 bug**（改用归档表 PE静 列，280 码）。手册 §55。
4. **APK 对话体验**：本地实体解析统一（`StockEntityExtractor`）+ 本地优先路由（`ChatTabFragment.resolveTarget`）+ 无日线改数据缺失提示（`PeriodDeepAnalysisRunner`）+ 通用问答 300 字约束 + 报告头去厂商名；右上角下拉菜单删除，「修改标题 / 清空对话 / 历史对话」并入左侧两条杠菜单（`ChatTabFragment` / `ChatActivity` + 两份 layout）。
5. **验证**：8 个 Python 脚本 `py_compile` 通过、`gradlew :app:compileDebugKotlin` BUILD SUCCESSFUL、19 列新段 8 行实测、`_quality_gate`/`_regime_gate` 不再空转。
6. **产物**：`data/_stats/pick_hit_rate.json`（含四档）、`dividend_long_bt.json`、`data/_pick_quality_gate.json`（applied）；登记 `smalltools/SCRIPTS.md` 第四批。
7. **未改 / 待验证**：`rank>5` 排序（rank 是跨段行序，需先做段内隔离实验）；新战法段目前只做**展示出口**，不自动生成订单（要改需 PC DAG + APK `NodeRegistry` 同步）。