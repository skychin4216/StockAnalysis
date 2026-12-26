---
name: market-buy-points
description: 大盘三类买点（恐慌性买点 / 左侧共振买点 / 右侧确认买点）的规则、统计与落地闸门。当用户说「三类买点」「恐慌性买点」「左侧买点」「右侧确认买点」「共振买点」「四指数连续三天不创新低」「中阳线放量」「跌停家数最多/调整幅度最深」「冰点+四指数三共振改版」「抄底闸门」「回补闸门」或要判断今天能不能抄底/加仓时使用。
---

# 三类买点：恐慌性 / 左侧共振 / 右侧确认（2026-12-26 替代旧「冰点 + 四指数≥3UP」）

**单一事实源**：PC `smalltools/market/buy_point_signal.py` ↔ APK `app/.../strategy/techsignal/BuyPointGate.kt`（阈值/文案/口径必须同步）。
**回测**：`python smalltools/market/buy_point_stats.py` → `data/stats_archive/three_buy_points_2008.json`；手册 §256；经验笔记 §十七。

## 1. 规则（只用信号日及之前数据，无未来函数）

四大指数 = 上证 `sh000001` / 深证成指 `sz399001` / 创业板 `sz399006` / 科创50 `sh000688`。某指数不足 25 根日线视为不可用；只对可用指数判定（≥2 个；2010-06 前仅 2 个、2020-01 前 3 个）。

### a) 恐慌性买点（panic）
- 每日全池（`kline_store` 881 只 A 股剔除指数/ETF）统计：
  - **A**：今日跌停家数进入近 **60** 交易日 TOP**3**，且 ≥ 前 **20** 交易日均值 × **2**（成倍增大）；
  - **B**：今日全池等权平均涨跌幅进入近 60 交易日跌幅 TOP3，且跌幅 ≥ 前 20 交易日负涨跌幅均值 × 2（成倍增大），且绝对跌幅 ≥ 1.0%；
  - **A 与 B 同日成立** → 恐慌性买点。
- 跌停阈值：主板 -9.8%、双创(sz30/sh688) -19.6%、名称含 ST -4.9%；剔除 |涨跌|>25% 脏点。

### b) 左侧共振买点（left）
- 每个可用指数：最近 3 日最低价不创新低且低点抬高（`low[t-2] <= low[t-1] <= low[t]`，即 StabilityChecker.ASCENDING）+ 当日止跌（`close > open` 且 `low >= 前日 low`）；**全部可用指数同时满足**。
- 等价说法：四大指数连续三天不创新低 + 收阳止跌。

### c) 右侧确认买点（right）
- 近 **5** 交易日内（含当日）出现过左侧买点；
- 今日上证**中阳线**：涨幅 ≥ **1.0%** 且 `close > open`；
- 今日**放量**：上证成交量 ≥ 前 5 日均量 × **1.0**，且可用指数多数（4 中≥3 / 3 中≥2 / 2 全部）成交量 ≥ 前 5 日均量 × **1.2**。

### d) 右侧入场确认（right_confirm，2026-12-27 新增）
中阳线之后的交易日才是入场时间；前一日任一指数中阳（近 5 日内有左侧买点），当日满足以下之一即成立并标「右侧入场确认」：
- **A 缩量小阴冲高回落**：`close<open`、实体≤中阳收盘 0.8%、量≤中阳量×0.85、`high>中阳收盘`；
- **B 放量低开探底回升（暴力洗盘）**：`close<open`、平/低开 `open≤1.003×中阳收`、无冲高 `high≤1.015×中阳收`、下探 `low<0.990×open`、拉回 `close>1.003×low`、量≥中阳量。
回测（手册 §257.8 / `data/stats_archive/right_confirm_bt.json`）：上证 A n=21 的 D+1 +0.21%/胜 66.7%（全部中阳次日基线 -0.08%/50.8%），B n=6 的 D+1 +1.26% 但 D+5 -2.17%。大盘买点日结合 WBO 巡诊最佳票入手（`wbo_short.four_index_gate` / APK `WboShort.scan`，top3 打底仓）。

## 2. 统计结论（2008-01-01~2026-12-25，4614 交易日，信号日收盘买、D+h 收盘卖，不扣费）

| 买点 | n | 上证 D+1 胜/均/盈亏比 | 上证 D+5 胜/均/盈亏比 | 全池 D+1 胜/均 | 全池 D+5 胜/均/盈亏比 |
|---|---:|---|---|---|---|---|
| 恐慌性 | 132 | 67.4% / +0.25% / 0.74 | 58.3% / +0.64% / 1.05 | 68.9% / +0.34% | 63.6% / +0.77% / 0.84 |
| 左侧共振 | 347 | 52.2% / +0.00% / 0.92 | 57.1% / +0.40% / 1.07 | 59.7% / +0.20% | 65.7% / +0.98% / 1.08 |
| 右侧确认 | 103 | 57.3% / +0.22% / 1.32 | 55.3% / +0.75% / 1.47 | **72.8% / +0.63%** | **69.9% / +1.74% / 1.40** |
| 任一(并集) | 503 | 57.1% / +0.09% / 0.92 | 56.9% / +0.45% / 1.08 | 62.8% / +0.26% | 65.0% / +0.94% / 1.00 |
| 旧闸 四指数≥3UP | 1140 | 53.9% / +0.11% / 1.11 | 52.5% / +0.35% / 1.27 | 56.8% / +0.15% | 59.3% / +0.63% |

基准：上证 D+1 52.4%/+0.03%、D+5 52.0%/+0.17%；全池 D+1 55.5%/+0.07%、D+5 56.3%/+0.37%。

**判读（用买点时必带纪律）**：
- **右侧确认最强**：全池 D+3 胜76.7%/均+1.48%/盈亏比1.61，D+5 69.9%/+1.74%/1.40；上证 D+3 57.3%/+0.60%/1.58。2016-2026 n=33 全池仍正（D+1 72.7%/+0.61%、D+5 54.5%/+0.86%），但上证 D+5 42.4%/-0.07% → **适合个股/宽基池，不作指数单边追涨**。
- **左侧共振**：全池 D+3/D+5 胜 67.7%/65.7%、均 +0.77/+0.98%，两段一致（2008-15 65.5%、2016-26 65.9%）；上证 D+1 52.2%/0.00 → 定位**左侧试仓/轻仓**，等右侧中阳放量确认再加。
- **恐慌性**：D+1 胜率最高（67~74%）但盈亏比仅 0.67~0.74（小赚大亏尾部），D+3~D+5 PF 1.48~1.74 → **小仓短打 3~5 日**，不重仓、不隔夜死拿。
- **旧闸「四指数≥3UP」被替换**：上证 D+5 52.5%/+0.35%、全池 59.3%/+0.63%，低于三类买点。

## 3. 代码位置（改一端必须同改另一端）

| 端 | 位置 | 说明 |
|---|---|---|
| PC 单一源 | `smalltools/market/buy_point_signal.py` | `evaluate(store,asof)` / `gate_ok()`（近110根指数快算+缓存）；`compute_flags()` 全历史供回测；`state_on()` 组装标签/文案 |
| PC 回测 | `smalltools/market/buy_point_stats.py` | 2008-2026、D1~D5、分段、旧闸对照 → `data/stats_archive/three_buy_points_2008.json` |
| PC 抄底确认 | `smalltools/dip/dip_confirm.py` | `index_gate()` → `gate_ok`；`confirm_dips()` 写 `dip_gate_ok/buy_point_label/types`；`summary_text()` 显示买点闸 |
| PC 抄底通知 | `smalltools/dip/dip_scan.py::notify_signals` | 仅 `dip_gate_ok` 才推，标题/正文带买点类型与依据 |
| PC 发布推送 | `smalltools/publish_candidates.py::_panic_dip_section` | 只有买点闸通过才跑/渲染抄底段 |
| PC 选股 usecase | `app/src/main/assets/usecases/usecase_pipeline.py::_dip_market_gate` + `usecases/dip_buy_pipeline.xml n_dip_gate` | `dip_buy` usecase 前置闸 = `BuyPointSignal.evaluate(ctx.cache, asof)`；gate 输出 `ok/date/fired/types/label/note/points` |
| PC QMT 回补 | `smalltools/qmt/qmt_order_monitor.py::net_reduce_rebuy_allowed` | 三类买点任一成立才允许 NET_REDUCE 回补；EXIT_CAP 永不回补（满仓滚动 `full_roll` 票豁免） |
| PC 动态分仓 | `smalltools/t/dynamic_position_lot.py::market_guard` | 三类买点任一成立 → 单轮封顶 5% + `need_buyback=True` |
| PC 短线选股（2026-12-26） | `smalltools/wbo/wbo_short.py::four_index_gate` + `AutoQuant/usecase_screen.py` | 三类买点任一成立 → 豁免四大指数闸、结合短线选股强制打底仓（top3 标 `buy_point_base/base_position`），归档写 `buy_point` 字段；闸后为空则沿用最近一次短线 top3 |
| PC 通知（2026-12-26） | `smalltools/publish_candidates.py::_buy_point_banner` | `send_wechat` 与 `_push_timed` 标题/正文注明当日三类买点类型 |
| APK 镜像 | `app/src/main/java/com/chin/stockanalysis/strategy/techsignal/BuyPointGate.kt` | Room `daily_snapshot`：四指数 `getByCode(140)` + `getRecentDays(95)` 算跌停/池均；同阈值/同文案 |
| APK 抄底页 | `strategy/trade/DipPageFragment.kt` | `BuyPointGate.evaluate(ctx)` 的 `anyOk/label/note` 代替 FourIndexGate UP≥3 |
| APK 抄底节点 | `strategy/topology/nodes/DipBuyNodes.kt::DipMarketGateNode` + `NodeRegistry.kt` | `dip_market_gate` 调 `BuyPointGate.evaluate(ctx, context.tradeDate)` |
| APK 短线选股（2026-12-26） | `strategy/techsignal/WboShort.kt` | `BuyPointGate.evaluate` 命中则豁免 `FourIndexGate.apply`、强制打底仓（top3 标「底仓」） |

**不再作为前置闸**：`breadth_regime.four_index_up_ok`、宽度冰点（仍用于做T方向偏置/通知/仓位分层，`breadth_regime`/`MarketBreadth` 未删）；`FourIndexGate` 仍用于短线 WBO 四指数大闸，不再用于抄底/回补/动态分仓闸。

## 4. 使用流程（回答「今天能不能抄底/加仓」）

1. 先跑 `python smalltools/market/buy_point_signal.py`（或看 `BuyPointGate` 状态）：输出 `label`（无买点/左侧共振买点/右侧确认买点/恐慌性买点/组合）与 `note`（各条件依据）。
2. 无买点 → 抄底段/回补/动态分仓不通过（如 2026-12-25：无买点；跌停6<阈值13、全池均-1.90% 未进TOP3、左侧0/4）。
3. 命中时按类型控仓：
   - 右侧确认 → 可正常分批买/回补（止损按原规则），个股/宽基优先；
   - 左侧共振 → 轻仓试错，等右侧中阳放量确认再加；
   - 恐慌性 → 只小仓短打 3~5 日、次日反抽可减，不重仓。
4. 该闸只决定「市场买点开/关」，个股仍走选股链（dip_buy 的连跌/超跌/右侧标记等）+ 原有风控。

## 5. 复现 / 回归验证

```bash
python smalltools/market/buy_point_signal.py        # 当前状态（如 2026-12-25 无买点）
python smalltools/market/buy_point_stats.py         # 2008-2026 回测（~10s）→ three_buy_points_2008.json
python smalltools/dip/dip_confirm.py                # 顶部应显示「买点闸是否通过」
python -m py_compile app/src/main/assets/usecases/usecase_pipeline.py smalltools/dip/dip_confirm.py smalltools/dip/dip_scan.py smalltools/publish_candidates.py smalltools/qmt/qmt_order_monitor.py smalltools/t/dynamic_position_lot.py
./gradlew.bat :app:compileDebugKotlin --offline     # APK 镜像编译
```
（2026-12-26 实测：以上全部通过；`UseCaseRunner("dip_buy", asof=2026-11-30)` gate ok=true（左侧+右侧），asof=2026-12-25 gate ok=false。）

## 6. 限制/避坑

- 回测是**指数+全池等权日线**口径（非逐票选股链），不扣手续费滑点；n 为信号日数（左侧∩右侧 79 日，并集 503），窗口可能重叠。
- 恐慌买点股票池为本地 881 只（2008 年 208 只、2026 年 860 只），绝对跌停家数跨年不可比，用 TOP3 + 相对前 20 日均值×2 相对化；无全市场 5000 只历史涨跌停数据。
- 2010-06 前仅 2 个指数、2020-01 前 3 个指数；左侧按可用指数判定。
- 右侧确认 2016-2026 样本 n=33 且上证 D+5 转弱 → 指数层面别重仓；个股池/宽基优先。
- 新口径不能与旧 `ice_boil_four_index_swing_bt` 里的「冰点+三共振」结果混用；旧统计保留作历史对照。
- 若新增阈值/改规则：只改 `buy_point_signal.py` + `BuyPointGate.kt` + `buy_point_stats.py` 常量，并重跑统计与经验笔记/手册；APK 编译验证。
