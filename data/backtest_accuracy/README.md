# 回测正确率归档（data/backtest_accuracy）

> 2026-10-25 建立。**以后任何「回测 / 重跑 / 改了 usecase 看效果」的任务，
> 对比数据先来这里找，不要凭记忆或只留在对话里。**

## 文件

| 文件 | 内容 |
|---|---|
| `history.jsonl` | 每次回测一行：`ts` 时间、`engine_fp` 引擎指纹、`window` 窗口/抽样、`types` 各类型 `n/wr/avg/pf/cum/mdd`、`source` 口径来源 |
| `latest.json` | 最近一次运行的完整结果 |
| `_partial_<date>.jsonl` | 逐个锚点明细（每行=锚点+各类型命中票与单笔收益），用于断点续跑 / `--reuse-partial` 重聚合 |
| `<date>_<fp>.json` | 单次运行的完整快照（便于按引擎版本归档对比） |

## 口径（不读会误比）

- 锚点 = 每月 15 日~次月 15 日窗口内最后一个交易日；`--step N` 为每 N 个锚点取 1。
- 扫描只喂 asof 及之前的 K 线（无未来函数）；**次日开盘买入**。
- 卖出 = `_full_cycle_backtest.sell_rule_for(周期, 大盘状态)`（生产 9 格矩阵）；
  基金/ETF 默认套用「中线」规则。
- 正确率 = 单笔收益 > 0 的占比（与 `_bt_2020.py` 的 `wr` 同义，不是「跑赢指数」）。

## 三个易混来源

1. **usecase 口径（本目录主口径）**：`smalltools/_usecase_bt_accuracy.py`
   → 直接用 `UseCaseRunner` 跑 `assets/usecases/*.xml`（= PC/APK/exe 生产同一份 XML）。
2. **legacy 粘合链口径**：`smalltools/_bt_2020.py` → `_records/bt_2020_summary.json`
   （三周期用 `backtest_guangmo.analyze_snaps` 老链，历史对比基准多来自这里；
   历史条目在 `history.jsonl` 里标 `source=bt_2020_legacy`）。
3. **单点统计**：`data/*_bt*.json`（如 `_nine_turn_market_bt.json`）——那是单个信号/闸门的
   统计，不是整套选股正确率，别拿来当基线。

## 比对纪律

- 先比 `window`（start/end/step）与 `engine_fp`：窗口或引擎不同 → 只能看方向，不能看具体 pp。
- 同窗口同 step 的两次运行才可直接比 `wr`（正确率）/`avg`/`pf`。
- `engine_fp` 变了说明 XML 或引擎改过，结果漂移属于预期，需记录改了什么。
