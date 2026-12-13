---
name: kline-coverage
description: 日线覆盖范围与「持仓/策略信号票强制补日线」纪律。当用户问「这只票有没有日线」「ETF 为什么算不出峰值/回撤」「回测下载的日线存哪、覆盖多久」「股池多少只」「要不要下全市场」，或要新增依赖日线的信号/回测时使用。
---

# 日线覆盖与自动补线（2026-12-13 用户口径）

## 数据在哪、覆盖多少

| 项 | 值 |
|---|---|
| 主库 | `data/kline_store.json`（**394MB**，全历史复权日线） |
| 行数 | **860 只**（= 股池规模，不是全市场 ~5000 只） |
| 时间范围 | 最早 **1992-05-07** → 最新交易日（每只中位 ~3,287 根；新股不足） |
| 分片 | `data/kline_shards/<code>.pkl` + `meta.json`（856 只，读单只 ~0.02s，**不要再整库 load**） |
| QMT 全历史 | `data/qmt_bridge/qmt_kline_store.json`（只有 3 只，别依赖） |

**结论：不下载全市场。** 只维护「股池 + 持仓 + 策略信号票」。池外票一律按需补。

## 强制补线（用户要求：持仓与策略信号票必须自动补）

```bash
python smalltools/tools/data/add_kline_codes.py --from-holdings   # data/holdings.json
python smalltools/tools/data/add_kline_codes.py --from-signals    # 选股台账(10天)+雷达TOP10+push本轮picks
python smalltools/tools/data/add_kline_codes.py --all             # 上面两者 + 关注池
python smalltools/tools/data/add_kline_codes.py --all --dry       # 只看待补清单
```

- 只补「根数 < `--min-bars`（默认 120）」的票，已足够的不动；merge 按 date 去重、只增不删。
- 抓取源：`ingest.expand_kstore.fetch_k`（腾讯前复权），起点 2015-01-01。
- **守护自动跑**：`holdings_flow_daemon` 每天首次启动调一次 `--all`（`KLINE_AUTOFILL=off` 可关），
  完成写 `data/records/kline_autofill.flag`。
- 2026-12-13 实测：补了 4 只（`sz000721/sz000034/sz002123/sh588170`），
  588170 拿到 410 根（2025-04-08 上市起），库从 856 → 860 只。

## 代码前缀（踩过的坑）

- `5` 开头 = **上交所 ETF/基金** → `sh5xxxxx`（588170 属于这类）
- `1` 开头 = 深交所 ETF/基金 → `sz1xxxxx`
- `6/9` → sh，`0/3` → sz，`4/8` → bj

⚠ 曾把 `588170` 归一成 `bj588170`（因为只判断了 6/9→sh、0/3→sz 就 fallback 到 bj），
导致行情取不到、持仓提醒直接漏掉。任何手写的 `_norm()` 都要按上面四条写全。

## 趋势判断（持仓/ETF 用）

`smalltools/live/position_trail_alert.py`：

- 峰值 = `近 60 根日线最高` ∪ `data/positions_peak.json` 跨日累积 ∪ `今日最高`；
- 高位回撤 = 最高浮盈 ≥8% 且 现价距峰值回撤 ≥2%（成本缺失时不做峰值判定，避免假报警）；
- 日内冲高 = 今日最高涨幅 ≥5% 且 自当日高点回落 ≥1.5%；
- **趋势转弱** = 现价 < MA20 且 MA20 不走高（ETF「趋势持有」口径的卖点），仅在浮盈 ≤0 时提示。

## 与做T/短T的关系

- `short_t_exit` 按用户口径**跳过 5/1/9 开头（ETF/LOF/可转债）**，不做短T分档与止损 →
  ETF 不会有自动卖出，只能靠上面三条提醒。
- 做T 主逻辑（`t_decision`）2026-12-13 起记录 `vol_ratio/vol_tag`（放量 ≥1.5×、缩量 ≤0.7×），
  `T_VOL_TAG=report` 默认只标注；改成 `on` 才调置信度（+8% / -10%），**方向仍由原闸门决定**。
