#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""防御式 nav 分批回测（2026-10-03）。

见底信号触发后「分批加仓」，见顶(超买)信号触发后「分批减仓」，对比买入持有。
支持 --bottom-mode 切换见底触发器（回答用户：九转/均线粘合 也能当备用触发器）：
  slope   : 收盘偏离MA20≤-8% 且 3日斜率转升（科创50/创业板最佳，默认）
  td      : 九转 TD≥7（指数级偏弱，作备用）
  converge: 均线粘合 MA5/10/20/60 间距≤2% 且 收盘≥MA20（用户原方法，科创50尚可）
  band    : 布林带宽收缩（波动率压缩，跨指数最稳，假信号少）
  rsi     : RSI14≤30（指数级超卖）
见顶(减仓)触发器统一用 偏离MA20≥+top_thr（默认 +12%，超买）。
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import json
from kline.kline_store import load_store


def series_of(cache, sec):
    snaps = sorted(cache.get(sec, {}).get("snaps") or [], key=lambda s: s["date"])
    return [s["date"] for s in snaps], [s["close"] for s in snaps]


def ma_arr(c, n):
    out = [None] * len(c)
    for i in range(len(c)):
        if i >= n - 1:
            out[i] = sum(c[i - n + 1:i + 1]) / n
    return out


def dev_arr(c):
    m20 = ma_arr(c, 20)
    return [(c[i] / m20[i] - 1) if m20[i] else None for i in range(len(c))]


def slope_arr(c):
    out = [None] * len(c)
    for i in range(len(c)):
        if i >= 3 and c[i] and c[i - 3]:
            out[i] = c[i] / c[i - 3] - 1
    return out


def td_count_arr(c):
    n = len(c)
    td = [0] * n
    for i in range(n):
        if i < 4:
            continue
        x = 0
        for j in range(i, 4, -1):
            if c[j] < c[j - 4]:
                x += 1
            else:
                break
        td[i] = x
    return td


def bandwidth_arr(c):
    m20 = ma_arr(c, 20)
    out = [None] * len(c)
    for i in range(len(c)):
        if i < 19 or not m20[i]:
            continue
        sd = (sum((x - m20[i]) ** 2 for x in c[i - 19:i + 1]) / 20) ** 0.5
        out[i] = 4 * sd / m20[i]
    return out


def rsi_arr(c, n=14):
    out = [None] * len(c)
    for i in range(len(c)):
        if i < n:
            continue
        ups = dns = 0.0
        for j in range(i - n + 1, i + 1):
            ch = c[j] - c[j - 1]
            if ch > 0:
                ups += ch
            else:
                dns -= ch
        out[i] = 100 - 100 / (1 + (ups / dns if dns > 0 else 999)) if dns > 0 else (100.0 if ups > 0 else 50.0)
    return out


def bottom_idxs(mode, close, thr=0.02):
    dev = dev_arr(close)
    sl = slope_arr(close)
    n = len(close)
    if mode == "slope":
        return [i for i in range(n)
                if dev[i] is not None and sl[i] is not None and sl[i - 1] is not None
                and dev[i] <= -0.08 and sl[i] >= sl[i - 1]]
    if mode == "td":
        td = td_count_arr(close)
        return [i for i in range(n) if td[i] >= 7]
    if mode == "converge":
        m5, m10, m20, m60 = (ma_arr(close, k) for k in (5, 10, 20, 60))
        out = []
        for i in range(n):
            if m5[i] and m60[i] is not None:
                mx = max(m5[i], m10[i], m20[i], m60[i])
                mn = min(m5[i], m10[i], m20[i], m60[i])
                if (mx - mn) / m20[i] <= thr and close[i] >= m20[i]:
                    out.append(i)
        return out
    if mode == "band":
        bw = bandwidth_arr(close)
        out = []
        for i in range(n):
            if bw[i] is None or i < 250:
                continue
            med = sorted(bw[j] for j in range(max(0, i - 250), i) if bw[j] is not None)
            if med and bw[i] <= 0.6 * med[len(med) // 2] and close[i] <= ma_arr(close, 20)[i] * 1.02:
                out.append(i)
        return out
    if mode == "rsi":
        rsi = rsi_arr(close)
        return [i for i in range(n) if rsi[i] is not None and rsi[i] <= 30]
    raise ValueError("unknown mode " + mode)


def simulate(close, bottom, top, tranches=5):
    n = len(close)
    bset = set(bottom)
    tset = set(top)
    step = 1.0 / tranches
    expo = 0.0
    nav = 1.0
    navs = [1.0]
    for i in range(1, n):
        if i in bset:
            expo = min(1.0, expo + step)
        if i in tset:
            expo = max(0.0, expo - step)
        r = close[i] / close[i - 1] - 1 if close[i - 1] else 0.0
        nav *= (1 + expo * r)
        navs.append(nav)
    return navs


def metrics(dates, close, navs):
    n = len(navs)
    yrs = (n - 1) / 252.0
    tot = navs[-1] - 1
    cagr = navs[-1] ** (1 / yrs) - 1 if yrs > 0 else 0
    peak = navs[0]
    mdd = 0.0
    for v in navs:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return tot, cagr, mdd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", default="sh000688")
    ap.add_argument("--bottom-mode", default="slope",
                    choices=["slope", "td", "converge", "band", "rsi"])
    ap.add_argument("--bottom-thr", type=float, default=0.02)
    ap.add_argument("--top-thr", type=float, default=0.12)
    ap.add_argument("--tranches", type=int, default=5)
    ap.add_argument("--compare", action="store_true", help="跑全部模式对比")
    args = ap.parse_args()

    cache = load_store()
    dates, close = series_of(cache, args.index)
    dev = dev_arr(close)
    top = [i for i in range(len(close)) if dev[i] is not None and dev[i] >= args.top_thr]

    def run(mode):
        b = bottom_idxs(mode, close, thr=args.bottom_thr)
        navs = simulate(close, b, top, tranches=args.tranches)
        tot, cagr, mdd = metrics(dates, close, navs)
        bh = close[-1] / close[0] - 1
        print("  %-8s 信号=%-4d 总收益=%+6.1f%% CAGR=%+5.1f%% 最大回撤=%5.1f%%  | 买入持有=%+6.1f%%"
              % (mode, len(b), tot * 100, cagr * 100, mdd * 100, bh * 100))

    print("=" * 72)
    print("防御式 nav 分批回测  指数=%s (%s~%s)  tranches=%d  减仓触发=偏离≥+%.0f%%"
          % (args.index, dates[0], dates[-1], args.tranches, args.top_thr * 100))
    print("-" * 72)
    if args.compare:
        for m in ("slope", "td", "converge", "band", "rsi"):
            run(m)
    else:
        run(args.bottom_mode)
    print("=" * 72)


if __name__ == "__main__":
    main()
