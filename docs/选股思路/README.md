# 选股思路整合手册

> 本目录由 `E:\Android\选股思路` 的 笔记（.md/.py）于 2026-09-29 归集整理而来。
> 按「功能相似性」分 5 类，每份原始文件保留原内容；本 README 做**索引 + 功能整合映射**，
> 把零散思路对接到项目里**已经落地**的模块 / 管线 / 回测，便于后续去重与统一。

## 目录结构

```
docs/选股思路/
├── 01_板块与资金流/   板块动量、资金流、机构/国家队/北向、ETF 选股
├── 02_量化模型与系统/ 分级筛选、全周期决策、智能体、股池/龙头、选股口诀
├── 03_技术形态与量价/ K线/量价、均线粘合、D5正增长、振荡期低吸、超短/尾盘、超跌反转、缩量反弹
├── 04_板块专题/       煤炭 / 农业(草甘膦) / 元宝·豆包 AI 板块挖掘 等专题
└── 05_风控与运维/     止损线、财务健康核查、大盘环境自适应、部署运维、机构突破
```

## ① 板块与资金流（`01_板块与资金流/`）

| 文件 | 核心思路 | 项目对应实现 |
|---|---|---|
| `板块分析思路.md` §3.4 | 板块热度/舆情评分（原板块舆情评分智能体已并入） | `_sentiment_factor.py` / `sector_ambush` 热度 |
| `主力資金動向判斷.md` | 主力资金流向判定 | `_main_force.py` / `_stock_fundflow.py` |
| `国家队资金.md` | 国家队/汇金动向 | `national_etf_share`（国家队 ETF 份额节点） |
| `机构持续加仓自动选股池.md` | 机构增持保送 | `inst_buy_recent`（`InstBuyRecentNode` + `_inst_buy_recent.py`） |
| `资金流选股策略_优化设计方案_v2.1.md` | 个股资金流双层评分 | `fund_flow_pipeline.xml` / `_stock_fundflow.py` |
| `national_flow_research.md` | 北向/国家队资金研究 | 同上 + `data/_inst_pool.json` |
| `deepseek_ETF_选股思路.md` / `ETF选股思路.md` | ETF/行业主题选股 | `etf_ambush_pipeline.xml`（`_etf_ambush_scan`） |

**整合要点**：资金流类思路高度重叠，统一收敛到两条已落地管线——
「板块资金流→个股资金流双层评分」(`fund_flow_pipeline`) 与「ETF 全景/行业主题埋伏」(`etf_ambush`)。
机构/国家队类收敛到 `inst_buy_recent` 保送链。新增思路请先查上述模块是否已覆盖，避免重复。

## ② 量化模型与系统（`02_量化模型与系统/`）

| 文件 | 核心思路 | 项目对应实现 |
|---|---|---|
| `三层分级筛选系统.md` | 初筛→精选→终审 | `usecase_pipeline.py` 三态变体链（bullish/oscillation/bearish） |
| `全周期投研交易决策系统V2.md` | 全周期决策框架 | 四周期（超短/短/中/长）× 三态路由 |
| `五智能体协作完整版.md` | 多智能体协作 | `usecase_pipeline` DAG 节点编排 |
| `策略体系完整分析.md` | 系统架构/引擎实现剖析（唯一维护文件） | `QuantFragmentBase`/`StockCheckPipeline`/`AutoSellEngine`/`TTradeEngine` + `usecases/*.xml` |
| `全流程闭环 周期性规律和趋势图判断.md` | 周期规律/趋势图 | `_market_context` / `_session_factor` |
| `核心股池和龍頭股更新方案.md` | 股池/龙头维护 | `data/_inst_pool.json` + `_cybc_pool.py` |
| `选股思路.md` §2/§3.2/§6 | 精选/提纯方法论（财务排雷·PE失真拆解·顶背离规避·仓位纪律） | `signal_merge` / `_pick_archive` |
| `docs/选股思路/选股口诀.md` | 经验口诀（硬否决/加分） | `d5_gate`（`veto=false` 软模式）、`idiom` 节点 |
| `02_量化模型与系统/vnpy_qlib算法手册.md` | **vnpy/qlib 算法口径**：BM+LGB Topk20 三段式（LGB 打分→Top20 滞回→Black-Litterman 分权重）、`_bt_2020` 命令参数逐项解释、vnpy 条件单规则表 | `_lgb_rank.py`（`--topk 20`）、`_alpha158.py`、`_stop_order.py`、`_bt_2020.py` |
| `02_量化模型与系统/vnpy与qlib可挖掘清单.md` | 两个开源项目的待挖项与优先级（进度台账） | 见清单表格 |

**整合要点**：所有「筛选系统 / 决策框架 / 智能体编排」本质都是 DAG 节点组合，已统一为
XML DAG 单一事实源（`app/src/main/assets/usecases/*.xml`）。口诀类经验应转化为节点 `penalty/bonus`
参数而非散落文本。

## ③ 技术形态与量价（`03_技术形态与量价/`）

| 文件 | 核心思路 | 项目对应实现 |
|---|---|---|
| `常见K线图.md` | K 线形态库 | `_reversal_patterns.py` |
| `量价关系操作手册.md` | **通用量价方法论**（低吸/突破/派发/做T/震荡期龙头共用，非做T 专属） | `_main_force.detect()` + OBV/VWAP 类指标（DUMP 回测 `_mf_dump_backtest`） |
| `成交量逻辑与日内做T时窗.md` | **量能四态（缩半/倍/扩张/收缩 × 涨跌方向）+ 日内 8 时窗（9:30-15:00，含 14:00-15:00 黄金一小时）+ 三条纪律**，含本项目落地评估（时窗无分钟数据不可回测 → 只作提示层） | `_main_force.detect()`（量能四态日线版）、`_intraday_pull_back_backtest.py`（rp 代理尾盘定调）、`_t_range.py` / `_dynamic_sell.py`（时窗提示） |
| `均线多头粘合选股.md` | 均线粘合突破 | `n_strict`（`useMA60` 放宽档） |
| `D5正增长短线交易体系.md` | D5 缩量回调低吸 | `d5_gate`（已改 `veto=false` 软模式，详见记忆 ID 67688404） |
| `震荡期热门板块龙头低吸.md` | 震荡期龙头**双态**（缩量超跌低吸 + 放量顺势选强势龙头） | `sector_ambush` 埋伏热门 / 顺势跟强 |
| `PEG_营收增速_超跌反转.md` | PEG/营收增速超跌反转 | `_fund_guard`（基本面闸门） |
| `docs/选股思路/03_技术形态与量价/缩量中等市值反弹分析.md` | 缩量中等市值反弹 | 见 `docs/选股思路/03_技术形态与量价/缩量中等市值反弹分析.md` |
| `分时图数据获取方案.md` | 分时图/分钟级数据获取（支撑「维持」口径回溯） | `_intraday.py` / `_tdx_import.py` / `_baostock_import.py`（待建） / `_wf_2008_report.py` |

**整合要点**：量价/形态类已沉淀为 `_main_force`、`_reversal_patterns`、`d5_gate` 三个节点；
「低吸」策略（D5/振荡期/超跌反转）必须 **regime-conditional**（联动 `limit_stats` 恐慌信号 /
`index_deviation` 节点），不应每日静态硬滤（见 ID 67688404 实证：硬否决在丢好票）；`尾盘超短线思路.md` 已并入 `选股思路.md` §9（隔日超短战术），`量价关系操作手册.md` 为多策略共用基础，不在做T 文档范围内。

## ④ 板块专题（`04_板块专题/`）

| 文件 | 专题 |
|---|---|
| `煤炭板块全面投资分析.md` / `元宝煤炭板块选股思路.md` | 煤炭（周期股：买 PE 高/利润低、卖 PE 低/利润爆表） |
| `农业板块选股分析.md` | 农业板块选股（厄尔尼诺主线 + 草甘膦专题：农时/价格分位/中盘低PE/弹性） |
| `元宝选股高手深度挖掘板块信息.md` | AI 辅助板块挖掘 |
| `豆包系统化交易选股结果.md` / `豆包全套系统化交易体系.md` | 豆包 AI 产出（结果+体系） |
| `四大行业高息分析与操作指引.md` | **红利/高息四行业（电力/煤炭/油气/银行）估值×位置×股息率定位 + 三重确认分批 + 风格切换三信号 + [本文补充] 保险/通信运营/铁路/水务燃气/白酒/有色/券商/出版传媒 等 10 类高息行业清单** | `_dividend_watch.py`（`POOL_GROUPS` 已于 2026-10-29 扩容至 94 只 / 20 行业）、`DividendScanner.kt` |

**整合要点**：元宝/豆包类为**同一类 AI 辅助板块挖掘**产出，建议合并为「AI 辅助板块挖掘」单一文档，
保留「结论/标的」而剥离重复的体系描述。周期股（煤炭）铁律见记忆 ID 17237255。

## ⑤ 风控与运维（`05_风控与运维/`）

| 文件 | 核心思路 | 项目对应实现 |
|---|---|---|
| `根据大盘环境设置止损并动态调仓.md` | 大盘自适应 + 止损纪律（动态调仓→止损价算法） | `_market_context` / `adaptive_params` / `_dynamic_sell.py`（动态卖出价引擎）/ `_sl_tune` 结论 |
| `如何识别高控盘.md` | 游资/单主力/多机构控盘识别（仅加减分不拦截） | `smalltools/_control_identify.py` / `_control_chart.py` / `_chip_dist`（筹码）/ `_inst_holdings`（机构数）/ `control_identify_pipeline.xml` |
| `上市公司财务健康完整核查思路.md` | 财务健康核查 | `_fund_guard`（PE/PB/营收/净利/ROE/PEG） |
| `Alpha智投_配置与运维_部署监控手册.md` | 部署运维 | `daemon_ctl` / `tasks/` / CloudStudio 部署 |
| `institutional_breakout_guide.md` / `institutional_breakout.py` | 机构突破 | 机构突破策略（待接入 `usecase_pipeline`） |

**整合要点**：止损/财务闸门已落地（`_dynamic_sell` / `_fund_guard`）；
大盘自适应已落地（`_market_context` + `adaptive_params`）。机构突破类目前是**独立脚本**，
若纳入主线需补 `@register` + XML 节点（参照三端同步规则：Python/Kotlin/exe 三端都要实现）。

## 去重与后续
- 同类思路（资金流、低吸、AI 板块挖掘）已在「整合要点」标注统一落点，**新增笔记前先查是否已覆盖**。
- 原始 .md 多为口语/AI 对话稿，长期应逐步重写为结构化 markdown 并入对应模块文档。
- 与项目代码对不上的孤立脚本（`institutional_breakout.py` 等）建议评估是否接入主线或归档。

## 已并入（原 06_思路整理，2026-11-14 去重）

原 `06_思路整理/` 里 7 篇与 02/03/05 分类**同名重复**（分类版内容更完整：带导读与分隔），已删除重复品；
独有的 6 篇按主题归入：
- `02_量化模型与系统/`：交易体系整合文档、股票筛选和买卖思路、龙头节点选股方案
- `03_技术形态与量价/`：趋势量价辩证交易体系、盘中盘口识别与加减仓规则
- `04_板块专题/`：期货和库存
- `../基金方案/`：基金筛选与投资方案

**新增笔记前先查是否已覆盖**，不要再建 06 这类杂项目录。
