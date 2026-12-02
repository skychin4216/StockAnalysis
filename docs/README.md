# docs 导航（先看这一页）

> 2026-11-14 整理。**规则**：找内容先看本页，不要靠翻目录名猜。
> 目录按「读者想干什么」划分，不按「写的时候想到了什么」划分。

## 1. 我要做什么 → 看哪个文档

| 我想… | 去哪 |
|---|---|
| 查某个**统计/回测结论**（胜率、变盘、做T、止损、首板…） | `量化统计与算法手册.md`（77 节，顶部有目录） |
| 用某个**脚本/工具**（跑回测、推数据、看持仓） | `../smalltools/SCRIPTS.md` |
| 搞懂**代码/XML Pipeline 怎么走**、双端怎么分工 | `架构总览.md` → `architecture/` → `topology/` |
| 看**选股/板块思路原文**（人写的笔记，不是代码） | `选股思路/README.md`（二级索引） |
| 看**做T/解套/持仓**具体参数与实操 | `持仓管理/`、`选股思路/03_技术形态与量价/做T与自动买卖完整方案.md` |
| 看**宏观冲击**（战争/油价/黄金/加息）统计 | `战争油价黄金美元加息统计.md`（结论）+ `油价黄金每日复盘.md`（每日快照） |
| 看**分红/填权贴权**统计 | `分红填权贴权统计.md` |
| 看**每日/阶段复盘记录** | `复盘记录.md` |
| 看**AI/Agent 架构**（对话、多智能体、LLM 路由） | `agent/`、`多智能体对话架构.md` |
| 看**外部研报/PDF 的分析结论** | `refer_docs/`（配套 `.codebuddy/skills/refer-docs-watch`） |

## 2. 目录结构

```
docs/
├── README.md                       ← 本页（唯一入口）
├── 量化统计与算法手册.md            ← 【硬编码写入】所有统计结论（工具脚本 append 到这里）
├── 战争油价黄金美元加息统计.md      ← 【硬编码写入】宏观冲击统计
├── 油价黄金每日复盘.md             ← 【硬编码写入】每日宏观快照
├── 分红填权贴权统计.md             ← 【硬编码写入】
├── 复盘记录.md                     ← 【硬编码写入】每日/阶段复盘
├── 架构总览.md                 ← 双仓/双端总体架构（入口文档）
├── 四相链节点手册.md               ← 四相五层链节点逐个说明
├── 选股思路/                       ← 人写的选股/板块笔记（二级索引见其 README）
│   ├── 01_板块与资金流/  02_量化模型与系统/  03_技术形态与量价/
│   ├── 04_板块专题/      05_风控与运维/
│   └── 选股思路.md 板块分析思路.md 选股口诀.md 如何识别高控盘.md …
├── 持仓管理/                       ← 做T/解套/加减仓实操
├── 回测笔记/                       ← 回测方法与历史结果速记
├── 基金方案/                       ← ETF/基金筛选与配置
├── 宏观研判/                       ← 宏观判断随笔
├── 选股记录/                       ← 每日选股留档
├── architecture/  topology/  ui/  agent/  background/  premkt/
│                                   ← 结构化设计文档（图、XML 说明、迭代记录）
├── refer_docs/                     ← 外部资料（PDF→MD）分析结论
├── sector-hunt/                    ← 板块猎手脚本产物
├── strategy/  agent-stock-picking-plan/  trend_charts/
│                                   ← 自动生成的 HTML 报告（含 mermaid，勿手改）
└── 任务计划_20261110.md  代码审计与待办_20261110.md  经验笔记.md …
```

## 3. 五类「硬编码写入」文档（**不要改名/移动**）

这些文件路径被脚本写死（`_market_regime_stats.py` / `_war_oil_rate_stats.py` /
`_macro_oil_gold_review.py` / `_dividend_watch.py` / `_self_review.py` 等）。
改名必须同步改脚本，否则脚本会**静默写到一个新文件**、旧结论与你新看的分叉。

| 文件 | 写入者 |
|---|---|
| `量化统计与算法手册.md` | `_market_regime_stats.py`、`smalltools/regime/_regime_exit_bt.py`、`_d5_isolation.py`、`_calendar_season.py`、`_left_low_bt.py`、`_algo_ab_bt.py` 等 |
| `战争油价黄金美元加息统计.md` | `_war_oil_rate_stats.py` |
| `油价黄金每日复盘.md` | `_macro_oil_gold_review.py` |
| `分红填权贴权统计.md` | `_dividend_watch.py` |
| `复盘记录.md` | `_self_review.py` |

## 4. 命名与归档规范（新增文档请照做）

1. **统计结论 → 只进 `量化统计与算法手册.md`**：追加一节 `## N. 标题（YYYY-MM-DD 新增）`，
   写清「口径 / 样本量 / 结论 / 复现命令」，机器可读 JSON 落 `data/_stats/`。
   不要为一次统计新建 md。
2. **人写的思路笔记 → `选股思路/<分类>/`**：先查 `选股思路/README.md` 有没有覆盖；
   **不要建「06_思路整理」这类杂项目录**（2026-11-14 已因重复而撤销）。
3. **代码结构变化 → `架构总览.md` / `topology/`**：不要写进统计手册。
4. **外部资料 → `refer_docs/`**：一份资料一个 md，命名 `YYYYMMDD_主题.md`。
5. **自动生成的报告 → `strategy/` `trend_charts/` `agent-stock-picking-plan/`**：
   可以随时删了重生成，**不要手改**。
6. **文件名一律中文**（2026-11-14 定规）：除 `README.md`、`premkt/YYYY-MM-DD.md`、
   `refer_docs/postmortem_YYYYMMDD.md`（这几个是**脚本按日期生成**，改名会断写入）外，
   `.md` 文档不要用英文名。新增文档若英文名被引用后再改，要全仓搜索同步。

## 5. 2026-11-14 整理记录

- `大盘环境与节日统计手册.md` → **`量化统计与算法手册.md`**（名字只提「节日」已严重名不副实：
  实际涵盖大盘/变盘/背离/做T/止损/选股闸门/算法路由/首板/板块），全仓 66 处引用已同步替换；
  顶部加了 76 节目录。
- 删除 `选股思路/06_思路整理/`：其中 7 篇与 02/03/05 **同名重复**（分类版更完整），
  独有 6 篇按主题归入 02/03/04 与 `基金方案/`。
- 删除 `选股思路/股票功能参数实战分析_做T_解套_选股.md`（与 `持仓管理/` 同名同大小重复）。
- **英文名 `.md` 全部改中文名（45 个）**，全仓 63 处引用同步替换。典型：
  `ARCHITECTURE.md`→`架构总览.md`、`agent/agent-architecture.md`→`agent/智能体架构.md`、
  `topology/t-trade-system.md`→`topology/做T系统.md`、`strategy/stock-picking-methodology.md`→
  `strategy/选股方法论.md`、`market-db.md`→`行情数据库.md`。
  保持英文的只有：`README.md`、`premkt/YYYY-MM-DD.md`、`refer_docs/postmortem_*.md`（脚本按日期生成）、
  `*.html` 与 `architecture.xml`（生成产物 / 工具依赖）。
