#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
形态 → 未来 3/5/10 日上涨概率（真实回测，替换 APK 端硬编码经验值）。

方法：
  - 数据源 = data/kline_store.json（688 只全历史 2008 起）
  - 对每个交易日 t，用 [0..t] 的「历史」数据判定形态（无未来函数）：
      * 看涨吞没：前一日阴、当日阳，阳实体包住前阴实体
      * 锤子线(反转)：下影 ≥ 2×实体、上影 ≤ 实体
      * 三白兵：末 3 日连阳且收盘递增
      * 上升趋势：收盘 > MA60
      * SAR·绿翻红 / SAR·多头 / SAR·红翻绿 / SAR·空头：parabolic_sar 方向序列翻转
  - 前向收益 = close[t+N]/close[t] - 1（N=3/5/10），上涨=收益>0
  - 输出 data/stats/_pattern_winrate.json：{ 标签: {p3,p5,p10,n} }，供 APK PatternProbability 加载

运行：python smalltools/signals/pattern_winrate.py
"""
import sys, os, json
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, os.path.dirname(__file__))
from kline.kline_store import load_store
from signals.technicals import parabolic_sar, _dir_series

MIN_BARS = 70
FWD = [3, 5, 10]


def fnum(s, k):
    v = s.get(k)
    return float(v) if v is not None else 0.0


def ma(vals, n):
    if len(vals) < n:
        return None
    return sum(vals[-n:]) / n


def bullish_engulf(snaps, i):
    if i < 1:
        return False
    p, c = snaps[i - 1], snaps[i]
    if fnum(p, "close") >= fnum(p, "open"):
        return False
    if fnum(c, "close") <= fnum(c, "open"):
        return False
    return fnum(c, "close") > fnum(p, "open") and fnum(c, "open") < fnum(p, "close")


def hammer(snaps, i):
    c = snaps[i]
    o, hi, lo, cl = fnum(c, "open"), fnum(c, "high"), fnum(c, "low"), fnum(c, "close")
    if hi == lo:
        return False
    body = abs(cl - o)
    lower = max(o, cl) - lo
    upper = hi - min(o, cl)
    return lower >= 2 * body and upper <= body


def three_white(snaps, i):
    if i < 2:
        return False
    for j in range(i - 2, i + 1):
        if fnum(snaps[j], "close") <= fnum(snaps[j], "open"):
            return False
    closes = [fnum(snaps[j], "close") for j in range(i - 2, i + 1)]
    return closes[2] > closes[1] > closes[0]


def uptrend(snaps, i):
    closes = [fnum(s, "close") for s in snaps[: i + 1]]
    m = ma(closes, 60)
    if m is None:
        return None
    return fnum(snaps[i], "close") > m


def detect(snaps, i, dirs):
    tags = []
    if bullish_engulf(snaps, i):
        tags.append("看涨吞没")
    if hammer(snaps, i):
        tags.append("锤子线(反转)")
    if three_white(snaps, i):
        tags.append("三白兵")
    if uptrend(snaps, i) is True:
        tags.append("上升趋势")
    if i >= 1 and dirs[i] == "UP" and dirs[i - 1] == "DOWN":
        tags.append("SAR·绿翻红")
    elif dirs[i] == "UP":
        tags.append("SAR·多头")
    elif i >= 1 and dirs[i] == "DOWN" and dirs[i - 1] == "UP":
        tags.append("SAR·红翻绿")
    elif dirs[i] == "DOWN":
        tags.append("SAR·空头")
    return tags


def main():
    store = load_store()
    # 累加器：tag -> [w3,t3,w5,t5,w10,t10]
    stats = {}

    def bump(t, fwd_ret):
        st = stats.setdefault(t, [0, 0, 0, 0, 0, 0])
        for k, n in enumerate(FWD):
            idx = k * 2
            if fwd_ret[k] is not None:
                st[idx] += 1 if fwd_ret[k] > 0 else 0
                st[idx + 1] += 1

    for code, rec in store.items():
        snaps = rec.get("snaps") or [] if isinstance(rec, dict) else (rec or [])
        if len(snaps) < MIN_BARS:
            continue
        highs = [fnum(s, "high") for s in snaps]
        lows = [fnum(s, "low") for s in snaps]
        closes = [fnum(s, "close") for s in snaps]
        sar = parabolic_sar(highs, lows, closes)
        dirs = _dir_series(closes, sar)
        n = len(snaps)
        for i in range(2, n - 10):
            if dirs[i] is None or closes[i] <= 0:
                continue
            cur = closes[i]
            fwd_ret = []
            for k in FWD:
                j = i + k
                fwd_ret.append((closes[j] / cur - 1) if j < n else None)
            for t in detect(snaps, i, dirs):
                bump(t, fwd_ret)

    out = {}
    for t, st in stats.items():
        out[t] = {
            "p3": round(st[0] / st[1], 4) if st[1] else 0.0,
            "p5": round(st[2] / st[3], 4) if st[3] else 0.0,
            "p10": round(st[4] / st[5], 4) if st[5] else 0.0,
            "n": st[1],
        }
    os.makedirs("data", exist_ok=True)
    with open("data/stats/_pattern_winrate.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("=== 形态 → 未来 3/5/10 日上涨概率（kline_store 全样本回测）===")
    for t, v in sorted(out.items(), key=lambda x: -x[1]["n"]):
        print(f"{t:12s} n={v['n']:>7d}  p3={v['p3']:.2%}  p5={v['p5']:.2%}  p10={v['p10']:.2%}")


if __name__ == "__main__":
    main()
