---
name: four-index-gate
description: 「四大指数」口径与大闸（上证 sh000001 / 科创50 sh000688 / 创业板 sz399006 / 深证成指 sz399001）。当用户说「四大指数」「大盘几个指数」「选股要看指数」「短线正确率低」「指数集体走强要不要减仓」，或要改任何大盘闸门/仓位档/短线开关时使用。
---

# 四大指数（用户术语，2026-12-13 定）

用户说「四大指数」**一律指这四个**，不要替换、不要只取上证：

| 简称 | 代码 | 说明 |
|---|---|---|
| 上证 | `sh000001` | 上证综指 |
| 科创50 | `sh000688` | 科创板 50（2020-07 起有数据，之前缺失 → 按「少一个指数」处理） |
| 创业板 | `sz399006` | 创业板指 |
| 深证成指 | `sz399001` | 深证成指 |

## 判据（单一事实源）

单指数状态 `state(idx, asof)`：

- `UP` = `close > MA20` **且** `MA20(今日) > MA20(5日前)`
- `DOWN` = `close < MA20` **且** `MA20(今日) <= MA20(5日前)`
- 其余 = `MID`
- `up_count` = 四个指数里 `UP` 的个数；可取到数据的指数 < 2 个 → **fail-open**（不拦）

**关键结论（2026-12-13 二次修正，先看口径再看方向）**：
短线链 = 主战场低吸 **+ 🐲龙头竞价追涨（LEADER_L3）**，不是纯低吸。
按用户「合格」口径（D+1~D+5 最高价 ≥ 买入+0.2%）**合格率 96.2%**，
四大指数走强时只是**「峰值≥3% 的兑现率」下降**，不是合格率下降：

| 四大指数 UP | n | 合格率(峰值+0.2%) | 峰值≥3% | 均值hi | 收盘ret |
|---|---|---|---|---|---|
| 0 | 75 | 94.7% | 69.3% | +6.64% | +1.56% |
| 1 | 29 | 100% | 82.8% | +6.76% | +1.36% |
| 2 | 29 | 93.1% | 65.5% | +5.72% | -0.34% |
| 3 | 16 | 100% | 68.8% | +3.95% | -1.05% |
| 4 | 34 | 97.1% | 55.9% | +4.23% | -0.66% |

→ 历史默认 `report`（只标注不拦截），**2026-12-26 用户确认改为默认 `on`**（PC/APK 双端），
使「三类买点豁免四指数闸、强制打底仓」真正改变短线选票。要放宽可显式设 `report`/`off`；
隔离归因见手册 §257.7（`report→on` 短/中线各少 3 笔，中线正确率 -2.9pp）。

## 代码位置（双端必须同式）

| 端 | 文件 | 函数 |
|---|---|---|
| PC（单一事实源） | `smalltools/wbo/wbo_short.py` | `four_index_state()` / `four_index_gate()` |
| APK（镜像） | `app/src/main/java/com/chin/stockanalysis/strategy/techsignal/FourIndexGate.kt` | `state()` / `apply()` |

接线点：PC `scan_short()` 末尾 `return four_index_gate(c[:max_items], store, asof)`；
APK `WboShort.scan()` 的 `val trimmed = FourIndexGate.apply(ctx, out.take(maxItems), asof)`。

## 开关

- PC 环境变量：`SHORT_IDX_GATE=on|report|off`（默认 `on`）、`SHORT_IDX_GATE_UP=2`（阈值，默认 2）
- APK SharedPreferences：`quant_strategy/short_idx_gate`（字符串，默认 `on`）、`quant_strategy/short_idx_gate_up`（int，默认 2）
- `on`（默认）= 整轮不新开；`report` = 只标注 `extra.idx_gate` / reason 追加 `⚠四大指数UP n/4`；`off` = 不干预

## 回测依据（2026-12-13，48 锚点 2015-01~2026-12 step3，183 笔短线）

明细 `data/backtest/accuracy/_partial_2026-12-08_all-s3.jsonl`（逐笔 ret + anchor + state）。

| 四大指数 UP 个数 | n | 胜率 | 均值 |
|---|---|---|---|
| 0 | 75 | 54.7% | +1.56% |
| 1 | 29 | 55.2% | +1.36% |
| 2 | 29 | 41.4% | -0.34% |
| 3 | 16 | 43.8% | -1.05% |
| 4 | 34 | 32.4% | -0.66% |

- 全样本 183 笔：收盘/出场口径 **47.5% / +0.58%**（统计页旧「正确率」列）；
  **合格率(峰值) 96.2%**、峰值≥3% 68.3%、均值hi +5.83% ← 这才是用户说的「合格率」
- 剔除 UP≥2：**104 笔 54.8% / +1.50%**（被剔除 79 笔 38.0% / -0.62%）
- 单指数单调性同向：上证/科创50/深证成指 `UP` 组胜率 32~38%，`DOWN` 组 52~54%

## 与 `_market_env.state3` 的关系

`state3`（BULLISH/OSCILLATION/BEARISH）**只喂四相/长线的轮次闸门**，不要拿它替代四大指数：
同一 BULLISH 里，四大指数 4 个全 UP 的那批短线仍然只有 32% 胜率。四大指数更细、更贴合短线。

## 复查命令

```bash
python smalltools/bt/four_index_stat.py        # 按四大指数状态重算短线胜率/均值
```
（读 `data/backtest/accuracy/_partial_2026-12-08_all-s3.jsonl`；换基线时改脚本里的 PART 常量）

---

## 2026-12-26 改版提示

- 抄底 / 回补 / 动态分仓的前置闸已由「四指数≥3 UP + 宽度冰点」切换为**三类买点**（恐慌性 / 左侧共振 / 右侧确认 + 2026-12-27 新增「右侧入场确认」：中阳后次日 A 缩量小阴冲高回落 / B 放量低开探底回升），见 `.codebuddy/skills/market-buy-points/SKILL.md` 与 `smalltools/market/buy_point_signal.py`（APK `BuyPointGate.kt`）。
- 三类买点是**四个大盘**信号：大盘买点日当天通过 WBO 巡诊最佳票入手（top3 打底仓，标 `buy_point_patrol/wbo_patrol`；候选被硬门槛砍空时放宽再巡诊），PC `wbo_short.four_index_gate` / APK `WboShort.scan` 同口径，手册 §257.8。
- `FourIndexGate` / `breadth_regime.four_index_up_ok` 保留：仍用于短线 WBO 四指数状态/闸门与旧报告对照，不再作为抄底/回补前置闸（`revUp` 保留兼容）。
