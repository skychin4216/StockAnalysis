# `core/` —— 量化交易核心层

> 2026-12-27 用户口径：`core/` **只提交到 AlphaQuantSystem（`alpha` 远端），不同步到 StockAnalysis（`origin` 远端，含 dev/main 镜像分支）**；提交前确认 `git push alpha dev`，不要 push 到 `origin`。
> 2026-09-24 重组：把"券商接口 / 实盘记录 / 算法 / 复盘"四类能力收口到统一命名空间。
> `exe/` 与 `smalltools/` 后期统一从 `core.*` 取接口去实盘操作，不再直接依赖具体券商 SDK 或散落脚本。

## 目录结构

```
core/
├── _init__.py
├── broker_api/         # 券商接口层（行情 + 交易）
│   └── _init__.py        get_quote_source() / get_trade_channel()
├── records/            # 实盘/模拟持仓与交易记录
│   └── _init__.py        trade_ledger_path() / read_trade_ledger() / review_records_dir()
├── algorithms/         # 选股 / 回测 / 持仓评估算法
│   └── _init__.py        run_backtest()
└── review/             # 复盘回溯
    └── _init__.py        run_daily_review() / diagnose_losses()
```

## 各子包职责与现有代码映射

### `core.broker_api`（券商接口）
- **框架契约**已在 `smalltools/securities/`：`QuoteSource`（行情）、`TradeChannel`（交易）两个 ABC + 能力标签 + 实时虚拟交易引擎 `RealtimePaperTrader`。
- **真实券商实现**（华宝/同花顺/国君… 柜台直连）按 2026-09-22 约定放在**本仓库**：入口即 `core.broker_api.get_trade_channel("live_broker")`。未接入时返回明确的 `NotReadyError` 并指引，绝不静默。
- `paper` / `qmt` / `xtquant` 真实实现就位后，在 `core.broker_api` 里 `@register` 即被上层无感使用。

### `core.records`（记录）
- 实盘交易流水：`data/trade_orders.jsonl(.enc)`（加密落盘，密钥在本地）。
- 选股记忆/复盘账本：`smalltools/records/`（`pick_reviews.json` / `selfreview_report.json`）；`pick_ledger.jsonl` 已迁移至 `data/selection_records/engine_live/`。
- 本层给统一读取入口，供 `core.review` 与 `exe` 直接调用。

### `core.algorithms`（算法）
- 选股：`AutoQuant/autoquant/period_selector.py` + `app/src/main/assets/usecases` XML DAG。
- 回测：`smalltools/bt/regime/full_cycle_backtest.py` / `walk_forward.py` / `_backtest_*_*.py`。
- 持仓评估：`AutoQuant/autoquant/holding_evaluator.py`。
- `run_backtest()` 为统一便利入口（懒加载，避免无谓 import）。

### `core.review`（复盘）
- `self_review.py`：每日选股记忆+自检（命中率 vs walk-forward 基线，出收紧/放松建议，默认 dry 不自动影响推送）。
- `loss/loss_diagnose.py`：亏损诊断（为什么亏）。
- `pick_attribution.py`：选股归因（为什么选到/没选到）。
- `review_backtest.py` / `six_month_review.py`：区间复盘。
- `run_daily_review()` 刷新当日复盘摘要；`diagnose_losses()` 跑亏损诊断。

## 调用约定
```python
from core.broker_api import get_trade_channel
ch = get_trade_channel("live_broker")   # 真实报单入口（未接入→NotReadyError 指引）

from core.records import read_trade_ledger
rows, status = read_trade_ledger()      # 读实盘流水

from core.review import run_daily_review
run_daily_review()                      # 刷新 selfreview_report.json
```

## 后续
1. 把 `smalltools/securities/` 真实实现接入 `core.broker_api`（live_broker / qmt / xtquant）。
2. 将 `AutoQuant/autoquant` 尚未落地的 `period_selector/position_planner/holding_evaluator/data` 迁入 `core.algorithms`。
3. 复盘脚本逐步从 `smalltools/` 收口进 `core.review/`。
