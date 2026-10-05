# CodeBuddy 人工板块筛选台账（选股记录）

> 当你让我（CodeBuddy）对**某个板块/主题做人工筛选**（如「农业农药化肥低吸」「医药低吸」这类左侧/主题扫描）时，
> 选出的结果通过本台账落档，便于后续 T+1/T+3/T+5 复盘。

## 与 daemon 引擎选股的关系（不冲突）

| 来源 | 存储位置 | 复盘工具 |
|---|---|---|
<<<<<<< Updated upstream
| **daemon 引擎自动选股** | `data/选股记录与回溯/引擎实盘/_pick_ledger.jsonl`（每天一条，含 picks） + 归档 `data/选股记录与回溯/引擎实盘/pick_history_ledger.jsonl` | `python smalltools/_review_tools.py pick` |
| **CodeBuddy 人工板块筛选**（本台账） | `data/选股记录与回溯/台账/records.jsonl` | `python smalltools/_pick_journal.py review` |
=======
| **daemon 引擎自动选股** | `data/selection_records/engine_live/_pick_ledger.jsonl`（每天一条，含 picks） + 归档 `data/selection_records/engine_live/pick_history_ledger.jsonl` | `python smalltools/_review_tools.py pick` |
| **CodeBuddy 人工板块筛选**（本台账） | `data/selection_records/ledger/records.jsonl` | `python smalltools/_pick_journal.py review` |
>>>>>>> Stashed changes

- daemon 存的是**引擎按 XML DAG 自动跑出的精选**；本台账存的是**我按你指令临时做的板块扫描**（多走新浪日K回退 + 量价/缩量/距高 人工打分），两者性质不同，互不覆盖。
- `review --merge-daemon` 可把两边合并成一张统一复盘表。

## 工作流程

1. 你提需求：「帮我选 X 板块哪个可以低吸」。
2. 我跑筛选（store + 新浪日K 回退），给出候选清单。
3. 同时把结果写入 `data/_tmp_cb_picks.json`（list of theme-block），再执行：
   ```
   python smalltools/_pick_journal.py add --file data/_tmp_cb_picks.json
   ```
4. 后续任一交易日执行复盘（daemon 日K保鲜后 T+1 起即可算）：
   ```
   python smalltools/_pick_journal.py review --theme 医药低吸
   python smalltools/_pick_journal.py review            # 全部
   python smalltools/_pick_journal.py review --merge-daemon   # 合并引擎选股
   ```
<<<<<<< Updated upstream
   复盘结果写 `data/选股记录与回溯/复盘/review_YYYY-MM-DD.md`。
=======
   复盘结果写 `data/selection_records/reviews/review_YYYY-MM-DD.md`。
>>>>>>> Stashed changes

## records.jsonl 字段

```json
{"date":"2026-09-30","theme":"医药低吸","src":"cb_adhoc","code":"sz300759","name":"康龙化成",
 "price":42.98,"period":"低吸","reason":"CRO龙头跌透缩量","target":48.0,"stop":39.5}
```

- `theme`：板块/主题名（如 医药低吸 / 农业农药化肥低吸）
- `price`：入选日快照价（复盘基准）
- `period`：计划持有周期（低吸/超短/短线/中线…）
- `target` / `stop`：目标位 / 止损位（人工标注，非强制）
- `src`：固定 `cb_adhoc` 区分引擎票

## 复盘口径

- 收益率 = 入选日及之后第一根K线收盘为基准，取 T+1 / T+3 / T+5 根K线收盘涨跌幅。
- 基准对比 = 同期上证（`sh000001`）。
- 入选日当天未来K线尚不存在 → 显示 `—`，待 `data/kline_store.json` 被 daemon 保鲜后次日自动可算。
