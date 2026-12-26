---
name: stats-knowledge-base
description: 大盘/节日/背离/变盘/选股闸门/成本模型等统计或回测结论的沉淀规范。**默认强制生效，不需要用户说"保存"**：只要本次任务跑出了任何统计、回测、对照实验或分桶表，就必须落盘（docs 手册 + data/stats_archive/*.json），禁止只留在对话或日志里。
---

# 统计结论知识库（stats-knowledge-base）

StockAnalysis 项目会持续产出**大盘环境与选股行为的实证统计**（节日效应、顶/底背离、变盘提前止损、
各选股闸门硬否决对照、指数偏离、季节律、因子分桶、成本模型等）。这些结论**必须单一沉淀**，避免散落在对话/日志里下次又重算。

## 触发场景（2026-10-28 修订：默认生效，无需用户开口）

**只要本次任务产生了统计数字，就自动触发本 skill 的沉淀流程** —— 用户不必说"保存统计/记下来"。
具体包括：
- 大盘统计：节日(春节/国庆/五一/元旦/中秋/清明)前后涨跌、顶背离/底背离确认与收益、指数偏离、变盘信号。
- 选股行为统计：某闸门(如 d5_gate / financial_health / smart_money_filter)的硬否决/软模式对照、盈亏比/胜率/期望回测、变盘提前止损形态对比。
- **因子分桶**（如集合竞价 gap、量比、振幅、控盘标签）的前向收益表。
- **成本/成交模型对照**（如 Exchange 建模前后、`BT_EXCHANGE=0/1`）、参数 A/B、换窗口复验。
- 任何"用历史数据验证某个交易想法有没有用"的回测或对照实验。

> 判据很简单：**我在回答里贴了一张带 n 和收益率的表 → 就必须落盘**。
> 只贴对话不落盘 = 下次重算、且无法被后续任务引用，视为未完成任务。

## 执行规范
1. **先算后写**：结论必须来自可复现的统计（脚本跑出数字 + 样本 n + 数据口径），不要凭记忆或拍脑袋。
   复用/新增 `smalltools/` 下的统计脚本（如 `_market_regime_stats.py`、`smalltools/regime/_regime_exit_bt.py`、`_d5_isolation.py`、`_calendar_season.py`、`_war_oil_rate_stats.py`）。
2. **单一文档（按主题分两份）**：
   - **大盘/节日/背离/变盘/选股闸门类** → 追加到 `docs/量化统计与算法手册.md`。
   - **战争/油价/黄金/美元/加息 等宏观冲击类** → 追加到 `docs/战争油价黄金美元加息统计.md`（工具 `_war_oil_rate_stats.py`）。
   两份文档顶部都已声明此定位；不要新建第三个统计文档、不要只留对话。
   - 不要新建第二个统计文档；不要写进对话总结。
   - 按主题归入已有章节：§1 节日效应 / §2 顶底背离(如何确认+如何操作) / §3 变盘与提前止损 / §4 其它相关结论 / §5 复现命令 / §6 数据口径与限制。
   - 新统计类型若不属于前四类，在 §4 追加小节。
3. **条目要素**（每条结论都要有，便于日后直接采信）：
   - **结论**（一句话，含方向，如"春节节后5日 +1.77% 胜率74% → 持股过节"）。
   - **样本 n**（样本 <8 必须标注"仅参考，不能当规则"）。
   - **数据口径**（哪年~哪年、哪个指数、是否无未来函数、来源文件）。
   - **反直觉/关键教训**（如有，如"变盘就砍是错的，期望0.40→0.27"）。
   - **操作建议**（基于证据的可执行规则）。
   - **复现命令**（贴脚本调用，加到 §5）。
4. **更新顶部"最近更新"日期**与 §6 的已知限制（如沪深300 样本不足、某指数缺长历史）。
5. **新统计脚本**若具有复用价值，提交到 `smalltools/<功能>/`（并记入文档 §5）；一次性探针脚本按 `tmp-file-hygiene` 清理。
   **命名/落位（2026-12-03 用户要求，2026-12-24 扩展）**：新增文件、文件夹、变量、函数、类、字段、参数一律**不得以下划线 `_` 开头**（详见 `tmp-file-hygiene` 命名铁律）；
   临时脚本放仓库根 `tmp/`，测试输出/日志放仓库根 `output/`，不要再写进 `smalltools/`。
   `data/stats_archive/` 是既有目录（保留），但**新落进去的 json 文件名不要带 `_` 前缀**（如 `first_limit_bt.json`，不是 `_first_limit_bt.json`）。
6. **机器可读副本（新增，强制）**：每份统计同时落 `data/stats_archive/<主题>.json`
   （字段至少 `ts / name / cmd / n / rows[] / conclusion`），便于后续脚本/AI 直接消费，不用再解析 md。
   现成例子：`data/stats_archive/exchange_cost_bt.json`、`data/auction_gap_bt_legacy.json`、`data/backtest_accuracy/history.jsonl`。
7. **落盘清单（一次统计写三处）**：
   | 去处 | 内容 |
   |---|---|
   | `docs/量化统计与算法手册.md`（或 `战争油价黄金美元加息统计.md`） | 人读的结论 + 表格 + 限制 + 复现命令 |
   | `data/stats_archive/<主题>.json` | 机器读的结构化数字 |
   | `smalltools/SCRIPTS.md` | 若新增/改动了脚本，登记用法 |

## 回测正确率基线（改 usecase / 引擎后必比，2026-10-25 建立）

**以后任何「回测 / 重跑看效果 / 正确率有没有变好」的任务，对比数据一律去 `data/backtest_accuracy/` 找，
不要凭记忆、也不要只留在对话里。**

| 文件 | 用途 |
|---|---|
| `data/backtest_accuracy/history.jsonl` | **主基线**：每次回测一行（`engine_fp` 引擎指纹 + `window` 窗口/step + 各周期/基金 `n / wr正确率 / avg / pf / cum / mdd`） |
| `data/backtest_accuracy/latest.json` | 最近一次运行完整结果 |
| `data/backtest_accuracy/_partial_<date>.jsonl` | 逐锚点明细（断点续跑 / `--reuse-partial` 重聚合） |
| `data/backtest_accuracy/README.md` | 口径 + 三个易混来源（usecase / legacy 粘合链 / 单点统计） |

命令：

- 新口径（推荐，直接用生产同一份 XML）：`python smalltools/_usecase_bt_accuracy.py --start 2020-01-01 --step 2`
  → 跑 `UseCaseRunner`（三周期 `*_period_usecase` + 基金 `etf_five_condition`），结果自动归档并打印 vs 上次。
- 只看历史对比：`python smalltools/_usecase_bt_accuracy.py --compare`
- 只重聚合明细：`python smalltools/_usecase_bt_accuracy.py --reuse-partial`
- legacy 粘合链旧基线：`smalltools/records/bt_2020_summary.json`（`_bt_2020.py` 产物，`history.jsonl` 里标 `source=bt_2020_legacy`）。

比对纪律：**先比 `window`(start/end/step) 与 `engine_fp`**——窗口或引擎不同只能看方向，不能比具体 pp；
同窗口同 step 的两次运行才可直接比正确率/均收益/盈亏比。

## 反模式（不要做）
- ❌ 只把数字贴在对话里、下次又重算。
- ❌ 新建第二个"统计文档"分散知识。
- ❌ 结论不给样本 n 和口径（无法判断是否可信）。
- ❌ 把"记忆中的结论"当事实写入——必须重新跑脚本核对（记忆可能过时，如"沪深300 不在 kline_store"后来发现已在 index_market.json）。

## 示例
用户："把顶背离底背离的确认方法和操作结论存下来。"
→ 跑 `_market_regime_stats.py --div`，把 fwd3/5/10 收益与胜率按指数填入 §2，标注样本 n，
  写明"顶背离后反而涨(动量延续)→不据此减仓；底背离无超额→不据此抄底"，附复现命令。
