---
name: stock-t-profile-playbook
description: StockAnalysis 个股/ETF 做T参数方案生成与落地手册。当用户要求给某只股票或 ETF 配置做T（差价、股数、买回策略、时段、近价买回、稳健/激进档）或问「做T参数怎么定/是否通用/卖飞怎么办」时使用。直接按本手册生成完整方案并执行，无需反复询问；核心：框架全票通用、数值按价格/tick/双边费自适应、近价买回目标=step/2、亏损>50元不买回只记录。
---

# 做T参数方案生成手册（StockAnalysis，2026-12-23 定稿）

## 0. 一句话口径
**框架、参数库、REVT 完全统一；数值与风控不照搬。** 任何 ETF/个股走同一份 `data/t_stock_profiles.json` + `smalltools/t/rolling_t.plan_t`（旧 `etf_t.py` 保留兼容垫片）+ `smalltools/qmt/qmt_order_monitor.decide_reverse_t`，只按「当时股价 / 最小报价单位 / 双边费 / 振幅 / 持仓量」生成不同数值。

## 1. 何时使用与输出物
触发：用户点名某只票（如「给 588170 / 601001 配做T」）或要求「把做T参数扩展到全池」。
直接产出并执行（无需再问）：
1. 跑 `python smalltools/t/stock_t_profile.py --code <6位>` 看动态档案与关联指数；
2. 跑 `python smalltools/t/stock_t_profile.py --refresh` 刷新全持仓动态量；
3. 跑 `python smalltools/bt/etf_t_backtest.py`（或 `stock_t_profile.backtest_best(code)`）出 120 日三档候选；
4. 按 §2~§6 给出「稳健 / 激进 / 买回阈值 / 时段 / 仓位」一张表，写入 `data/t_stock_profiles.json`（挡位默认动态，不写死 spread/lot）；
5. 必要的 Java/Python 改动只在对应单点做，不重写算法；
6. 统计落 `data/stats_archive/` + `docs/量化统计与算法手册.md`（遵循 stats-knowledge-base skill）。

## 2. 统一框架（已落地的代码位置）
| 层 | 文件 | 职责 |
|---|---|---|
| 参数库 | `smalltools/t/stock_t_profile.py` | 静态 `spread/lot/rebuy/window/dir_bias/enabled/dynamic_tier` + 动态 `amp_med/chg5/chg20/trend/bench/best_spread`，`profile(code)` 合并；`pick_tier()` 动态选档；`near_rebuy_delta()` 近价折价；`predict_next_open()` 次日高开概率 |
| 定价 | `smalltools/t/rolling_t.py`（`plan_t`，旧 `etf_t.py` 垫片） | 现价 ±step/2 高抛/低吸，tick 对齐，费用下限，20% 持仓上限，`_rebuy_decision` 决定 REVT/NET_REDUCE |
| 消费端 | `smalltools/live/short_t_exit.py` | `mode=tt` 的个股与 ETF 同走 `plan_t`；风控优先（止损/涨停破位不覆盖） |
| 回补 | `smalltools/qmt/qmt_order_monitor.py` | `decide_reverse_t`：深回落回补 → 近价买回（step/2，净利≥50元）→ 亏损>50元/差价不足则 `defer` 只记录；`reverse_t_near_rebuy` 等开关在 `data/qmt_order_monitor.json` |
| 回测/证据 | `smalltools/bt/etf_t_backtest.py`、`etf_t_sellfly_ab.py`、`etf_t_fly_nextopen.py` | 120/400 日网格、卖飞画像、次日开盘概率、分钟级严格「先高后低」 |

## 3. 差价与仓位：按价格/tick/费用自适应（不要照搬绝对值）
- **动态档位**（`pick_tier`）：上证≥−0.3% 且关联指数≥+0.5% 且个股≥+1%、趋势非 DOWN、振幅中位≥3% → **激进**；上证或关联指数≤−1% 或趋势 DOWN → **稳健**；其余稳健。全用 `rt_quote` 实时价，无未来函数。
- **两档基准**（588170 近 120 日实测）：稳健 `step=0.01 × lot=20000`（完成率 72.5%、净利 16429 元）；激进 `step=0.02 × lot=40000`（完成率 44.2%、净利 41171 元）。
- **低价 ETF（<1元，tick=0.001）**：直接用绝对差价 0.01/0.02（588170 实测最优，0.01 触发 75%、0.02 触发 53%）。
- **高价个股（≥1元，tick=0.01）**：按 `step = max(2*tick, round(px * base_step / 0.75 / tick) * tick)` 换算，并对齐 tick。例：16.87 元票稳健档约 0.23 元（1.33%），而不是 0.01 元（0.06%，连双边费都覆盖不了）。
- **费用保护**：单边 ETF 万3、个股含印花税约万6，双边最低 6 元；`min_spread_pct ≥ max(1.0%, (2*fee+2)/(qty*px)*100)`。
- **仓位**：`qty = min(tier_lot, 持仓×20%, 可卖)`，向下取整百；<100 股不触发（100 股小仓做不了 T）。

## 4. 卖飞与近价买回（核心教训，必须按此实现）
- **卖飞画像**（588170 418 日）：19/37 天卖飞全部是单边走强日（588170 当日 +4.4~4.9%，科创50 +2.3~2.6%）；成交量**不放大**（vr5 中位 1.00~1.07）。
- **次日高开无正向信号**：卖飞日次日开盘>当日尾盘仅 42~45%，全样本 399 日仅 **38.1%**（均 −0.38%），放量/尾盘强/大盘强组合均 <50% → `predict_next_open()` 默认 `down`，不预测次日高开、不强制当天追回、只记 `fly_deferred`；仅当未来出现 n≥30 且 >55% 的正向桶才登记次日 09:30~09:35 开盘买回。
- **近价买回最优折价 = `step/2`**（120/400 日 A/B + 分钟级严格先高后低验证）：
  - `step 0.01×20000`：折价 0.005 → 完成 98%、净利/轮 91 元、累计 17970（120日）/46229（400日）；折价 0.001 仅净 11 元/轮。
  - `step 0.02×40000`：折价 0.010 → 完成 100%、净利/轮 382 元、累计 55218/115517；折价 0.001 仅 22 元/轮。
  - 规则实现在 `stock_t_profile.near_rebuy_delta(px, lot, step, min_profit_yuan=50, max_ticks=10)`：目标 `step/2`，下限 `(双边费+50元)/lot` 向上取整到 tick，上限 `min(max_ticks*tick, step/2)`；目标达不到下限 → 返回 0（不买回并记录）。
- **买回价风控双闸**（`decide_reverse_t`，2026-12-24 修订）：
  1. 近价买回价必须 `≤ sell_px - delta`，净利 `<50元` 则不买回（50 元是「最低净利」而非「最大亏损」）；
  2. **高于卖价买回的唯一标准 = 动态成本上限 + 次日上涨概率**（不再用「亏 50 元」或统一比例拍脑袋）：`stock_t_profile.chase_cost_limit(sell_px, qty)` 按「双边费/(股数×卖价)」算盈亏平衡上浮% + `buffer_pct=0.05` 个点，并受 `reverse_t_max_chase_pct` 总闸约束（默认 0.0 = 绝不高于卖价买回，只做盈利滚动 T）；若显式开启，还必须同时满足 `predict_next_open()` 返回 `pred='up'`（统计桶 n≥30 且 >55%，且 60 MACD/OBV/BB/KDJ/MA60 五项至少 4 项偏多）。不满足一律 `action=defer`，写 `fly_deferred`（含 `premium_pct/limit_pct/limit_yuan/p_up/votes`），**不追单、不强行买回**。
  - 统计证据（588170 400 日）：次日开盘>当日尾盘基线 39.2%（均 −0.27%），单指标 MACD/OBV/BB/KDJ/MA60 均未过 50%，仅 `MACD死叉+BB下轨` n=37 达 56.8%（小样本仅参考）→ 默认 `down`。
- **严禁的写法**：`new_price = sell_px - delta`（忽略现价直接挂在卖价下方固定价，会在深回落时买贵）；正确是 `min(sell_px - delta, cur * 1.003)`，即以当前价略高挂单，且以上限 `sell_px - delta` 封顶。

## 5. 时段与方向
- 分钟高点集中 09:30–10:00（57/99），低点集中 09:30–10:00（36/99）与 14:00–14:30（22/99）；`t_direction_gate` 已限 10:00–14:45，反T截止 14:40，默认 `window=['09:30','14:30']`（可收至 10:00–14:30）。
- 排除大盘强势日会砍掉最大利润（净利 16429→11320），**不要硬排除**；大盘实时走势只用于选档（§3）。
- 个股与 ETF 差异：ETF 免印花税、0.001 报价、无归零风险，适合满仓小份滚动；个股有卖出印花税 0.05%+佣金、0.01 报价、涨跌停与黑天鹅，故差价按价格/tick/费用放大，止损/涨停豁免/解套操作方式仍保留为优先风控腿。

## 6. 落地检查清单（给任意新票生成方案时逐项确认）
1. `profile(code)` 动态量是否充足（`n_bars≥25`），关联 `bench` 是否正确（自动按近 60 日相关性选）；
2. `backtest_best(code, lookback=120)` 是否跑过，三档候选（稳健/激进/最高完成率）是否写入档案 `backtest` 字段；
3. `dynamic_tier` 默认 True；若要强制静态，用 `stock_t_profile.py --set spread=<元> lot=<股> rebuy=auto`；
4. `data/qmt_order_monitor.json` 的 `reverse_t_near_rebuy=true / max_ticks=10 / min_profit_yuan=50 / max_loss_yuan=50 / allow_chase_rebuy=false / reverse_t_defer_on_fly=true`；
5. 若改了 `core/qmt/WBO.py`，`_export_minute` 沪市判定必须是 `_c[0] in "569"`（5xxxxx ETF 为 SH）；QMT 端密文需重新部署重载；
6. 验证：`python -m py_compile`、模拟 `_price` 跑 `plan_t`（稳健→激进切换）、`decide_reverse_t` 三种价（近价/深回落/追高亏损）分别出 buyback/buyback/defer；
7. 统计写 `data/stats_archive/` + 手册 §227~§231，复现命令一并登记 `smalltools/SCRIPTS.md`。
