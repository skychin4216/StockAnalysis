# -*- coding: utf-8 -*-
"""MACD「绿翻红」判定（2026-12-14 用户需求，PC 单一事实源）。

用户口径：「增加 MACD 从股池筛选从绿翻红的票，放到埋伏里，增加一列」。

## 定义
绿翻红 = MACD 柱 `HIST = (DIF − DEA) × 2` 由 **≤0 转 >0**，即 DIF 上穿 DEA（金叉）。
参数用市场标准 **(12, 26, 9)**，与 `signals/indicators.macd` 同式（vnpy `ArrayManager.macd` 口径，
EMA 递推、HIST 乘 2）。注意 `TechSignalEngine` 里的 `MACD(6,13,9)` 是「绿柱收缩=买」，
**不是**金叉，两者不可混用。

## 口径
`hit` = 近 `lookback` 个交易日内出现过金叉，**且当前这一根仍是红柱**（HIST>0）。
即「翻红之后没再翻绿」——这才是用户说的「从绿翻红」，而不是历史任意一次金叉。

## 回测（`smalltools/bt/macd_turn_bt.py`，2012-2026 全池 844 只 / 71,266 个金叉）
| 分桶 | n | fwd5 | fwd10 | fwd20 |
|---|---|---|---|---|
| 全部金叉 | 71266 | +0.92% 胜47.0% PF1.52 | +1.45% PF1.65 | +2.35% PF1.85 |
| +站上MA20 | 45265 | +1.00% 胜46.2% PF1.54 | +1.50% PF1.64 | +2.36% PF1.81 |
| +MA5>MA10 | 39751 | +0.82% PF1.44 | +1.36% PF1.58 | +2.23% PF1.78 |
15 个年度无负值（最差 2018 +0.02%、2017 +0.21%）。
→ 结论：纯金叉即正期望，**不叠加额外硬条件**（MA20 只作展示标注）。

APK 镜像：`app/.../strategy/techsignal/MacdTurnAlgo.kt`（同式，改必须两端同改）。
"""
from signals.indicators import macd as _macd


def hist_series(closes, fast=12, slow=26, sig=9):
    """返回 (dif, dea, hist) 三条序列，与 signals.indicators.macd 完全一致。"""
    return _macd(list(closes), fast=fast, slow=slow, sig=sig)


def macd_turn(closes, lookback=5, fast=12, slow=26, sig=9, drop60_max=None):
    """近 lookback 日内「绿翻红」且当前仍红柱。

    返回 (hit: bool, days_ago: int, hist_now: float)
      · days_ago=0 表示**今日**金叉；-1 表示无信号。
      · 数据不足（<35 根）一律无信号。
      · drop60_max：可选低位闸，如 -20.0 = 要求「距 60 日最高收盘 ≤ −20%」。

    2026-12-14 用户「69 只太多、正确率低」→ 回测（--bars 3000，2012-2026）：
      · +距60日高≤−20%  n=16787 收盘+1.17% 胜48.8% PF1.64 · 兑现≥3% 45.2% ≥5% 30.9%
      · 纯金叉         n=71256 收盘+0.92% 胜47.0% PF1.52 · 兑现≥3% 39.2% ≥5% 25.5%
      · 「金叉后没怎么涨」反而差（PF1.30）→ 不可加；首次翻红/红柱/量能/MA5 均无增量。
    → 低位是唯一稳定提升项，故入池默认带 -20%。
    """
    n = len(closes or [])
    if n < 35 + 2:
        return False, -1, 0.0
    _dif, _dea, hist = hist_series(closes, fast, slow, sig)
    last = n - 1
    if hist[last] <= 0:
        return False, -1, float(hist[last])       # 当前是绿柱 → 不算「翻红」
    if drop60_max is not None:
        hi60 = max(closes[-60:]) if n >= 60 else max(closes)
        if hi60 <= 0 or (closes[last] / hi60 - 1.0) * 100.0 > float(drop60_max):
            return False, -1, float(hist[last])
    lo = max(1, last - int(lookback))
    for i in range(last, lo - 1, -1):
        if hist[i] > 0 and hist[i - 1] <= 0:       # i 日金叉
            return True, last - i, float(hist[last])
    return False, -1, float(hist[last])
