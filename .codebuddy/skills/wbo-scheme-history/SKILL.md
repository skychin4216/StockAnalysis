---
name: wbo-scheme-history
description: WBO 主战场「形态方案」历史与统计（缠论三笔 chan3 已删除 / 现役 A=分形5、B=ZigZag5）。当用户问「chan3 是什么」「缠论三笔为什么删了」「WBO_A/WBO_B 现在指什么」「主战场买点胜率多少」「A/B 档差异」「历史台账 by_scheme 怎么读」或要恢复旧档/对比新旧口径时使用。
---

# wbo-scheme-history：WBO 主战场形态方案（含已删除的缠论档）

## 一、现役口径（2026-12-14 起）

| 档位 | 形态 | 判定 | 默认 |
|---|---|---|---|
| **A** | `fractal5`（Bill Williams 分形 5 根） | 底/顶分型需左右各 2 根确认（滞后 2 根） | ✅ 生产默认 |
| **B** | `zigzag5`（ZigZag 5% 反转阈值） | 反转幅度 ≥5% 才确认转折点 | 不进（样本仅 1 笔） |

买点 = 形态底分型（近 2 根内）+ BB/OBV 谷拐上（近 2 根）；卖点 = 形态顶分型 + BB/OBV 峰拐下。
单一事实源：PC `smalltools/wave/wave_main_battle.py::shapes/is_buy/is_sell/mark` ↔
APK `strategy/techsignal/WboCore.kt`（同名同式）；投标入口 `wbo_short.py` / `WboShort.kt`（`WBO_SCHEMES` 默认 `A`）。

## 二、已删除：`chan3`（缠论三笔）

**定义**：底/顶分型 3 根写法——`low[i] < low[i-1] 且 low[i] <= low[i+1]` 为底分型（确认滞后 1 根）。
曾是 2026-11-25「三方案 A/B/C」里的 **A 档**，是当时默认档。

**删除时间**：2026-12-13（commit `8f2b37b8` 先从生产删除，2026-12-14 把函数本体也彻底移除）。

### 2.1 短线选股口径（已失效，仅供回溯）

| 方案 | n | 正确率(收盘) | 均收益 | PF |
|---|---|---|---|---|
| **chan3（旧 A，已删）** | 61 | 36.1% | **−0.60%** | — |
| fractal5（旧 B → 现 A） | 126 | **50.0%** | **+0.69%** | **1.46** |
| zigzag5（旧 C → 现 B） | 1 | 100% | +3.07% | — |

四项指标（正确率/合格率/兑现率/均值/PF）只留 fractal5 全部改善，代价样本 −28%。产物
`data/backtest/accuracy/short_Bonly_20261213.json`；「只 A/B」对照见手册 §169.6。

### 2.2 作为**卖点**（中长线持仓减仓）

`resonance/executor.sell_candidates()` 对所有周期持仓调 `_MB.is_sell(snaps)`，旧默认档就是 chan3 峰分型。
200 只全历史对比（卖后 5/10 日收益，越负=减仓越及时）：

| 方案 | 卖点数 | 卖后5日 | 5日内下跌占比 | 卖后10日 | 10日内下跌占比 |
|---|---|---|---|---|---|
| chan3（已删） | 260,175 | **+0.05%** | 52.1% | +0.50% | 50.3% |
| **fractal5（现 A）** | 182,971 | **−0.53%** | **56.2%** | **−0.12%** | **53.4%** |

结论：chan3 峰分型几乎无预测力（卖完还小涨、下跌占比仅 52%），fractal5 信号少 30% 但质量明显更高
→ 删 chan3 对中长线卖出是**正向**变化。产物 `data/stats/wave_sell_scheme_bt.json`（脚本已随删除一并移除）。

### 2.3 应用面（重要，别再查一遍）

| 路径 | 用 chan3 吗 |
|---|---|
| 短线选股（`wbo_short`） | 曾用，已删 |
| **中线/长线/基金选股** | **不用**——主链是 XML DAG（`mid_term_*` / `phase_long_*` / `fund_*`），全仓 `usecases/*.xml` 无任何 wave 节点 |
| 中线/长线**持仓卖出** | 用过，已随改名切到 fractal5 |

## 三、历史标签口径（读旧回测/旧台账前必看）

- 2026-12-13 之前的 `WBO_A` = **chan3**；`WBO_B` = fractal5；`WBO_C` = zigzag5
- 2026-12-13 之后：`WBO_A` = **fractal5**；`WBO_B` = zigzag5（C 取消）

跨期比较**不能按同名直接相减**。旧产物里的 `A_chan3/...` 键在
`data/stats/wave_fractal_bt.json`（历史保留，不再更新）。

## 四、恢复旧档（不建议）

chan3 的实现只有 8 行，恢复方式：

```python
def chan3(high, low):
    tr, pk = set(), set()
    for i in range(1, len(low) - 1):
        if low[i] < low[i - 1] and low[i] <= low[i + 1]:
            tr.add(i)
        if high[i] > high[i - 1] and high[i] >= high[i + 1]:
            pk.add(i)
    return tr, pk
```

但两轮统计（选股 −0.60%、卖点无预测力）都指向负增量，**不要恢复**；
除非有新的样本窗口（如 2027 年后）重跑并显著翻正。
