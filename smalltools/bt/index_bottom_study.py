#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""指数见底信号实测扩展（2026-10-03）。

在 偏离+斜率(slope) / 九转(td) / 连跌+三天不新低 之外，新增用户提到的「均线粘合」
以及 布林带宽收缩 / 地量 / RSI超卖 / 组合，在三指数(上证/科创50/创业板)上同场 PK
未来20日准确率，回答："还能怎么预测上证/科创50/创业板见底？"

信号族（均在指数日K上算，未来20日 close→close 衡量）：
  A slope : 收盘偏离MA20 ≤ -8% 且 3日斜率转升（上一轮最佳）
  B td    : 九转 TD≥7（连续 close[i]<close[i-4]）
  C dd    : 连跌7天(按low)+三天不新低
  D conv  : 均线粘合（MA5/10/20/60 相互间距 ≤ thr 且 收盘价≥MA20）
  E band  : 布林带宽收缩（width ≤ 0.6×前250日width中位数）且 价格未远离MA20(≤+2%)
  F vol   : 地量（量 ≤ 0.6×20日均量）且 偏离 ≤ -5%
  G rsi   : RSI14 ≤ 30（指数级超卖）
  H combo : A 且 D(4%)
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json
from kline.kline_store import load_store


def load():
    return load_store()


def series_of(cache, sec):
    snaps = sorted(cache.get(sec, {}).get("snaps") or [], key=lambda s: s["date"])
    return ([s["date"] for s in snaps],
            [s["close"] for s in snaps],
            [s["low"] for s in snaps],
            [s["volume"] for s in snaps])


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


def down_streak_arr(low):
    n = len(low)
    ds = [0] * n
    for i in range(n):
        if i < 2:
            continue
        x = 0
        for j in range(i - 1, 0, -1):
            if low[j] < low[j - 1]:
                x += 1
            else:
                break
        ds[i] = x
    return ds


def three_nnl_arr(low):
    n = len(low)
    t = [False] * n
    for i in range(n):
        if i < 3:
            continue
        p = low[i - 3]
        t[i] = (low[i - 2] >= p) and (low[i - 1] >= p) and (low[i] >= p)
    return t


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
        if dns <= 0:
            out[i] = 100.0 if ups > 0 else 50.0
        else:
            rs = ups / dns
            out[i] = 100 - 100 / (1 + rs)
    return out


def bandwidth_arr(c):
    m20 = ma_arr(c, 20)
    out = [None] * len(c)
    for i in range(len(c)):
        if i < 19 or not m20[i]:
            continue
        sd = (sum((x - m20[i]) ** 2 for x in c[i - 19:i + 1]) / 20) ** 0.5
        out[i] = 4 * sd / m20[i]
    return out


def fwd(c, i):
    if i + 20 < len(c) and c[i] and c[i + 20]:
        return c[i + 20] / c[i] - 1
    return None


def report(name, c, idxs):
    fwds = [fwd(c, i) for i in idxs if fwd(c, i) is not None]
    if not fwds:
        print("  [%-22s] n=0" % name)
        return
    up = sum(1 for x in fwds if x >= 0.05)
    dn = sum(1 for x in fwds if x <= -0.05)
    win = sum(1 for x in fwds if x > 0)
    print("  [%-22s] n=%-4d win20=%2d%% avg20=%+6.2f%%  真≥+5%%=%2d(%2d%%)  假≤-5%%=%2d(%2d%%)"
          % (name, len(idxs), win * 100 // len(fwds), sum(fwds) / len(fwds) * 100,
             up, up * 100 // len(fwds), dn, dn * 100 // len(fwds)))


def main():
    cache = load()
    for sec in ("sh000001", "sh000688", "sz399006"):
        dates, close, low, vol = series_of(cache, sec)
        if len(close) < 120:
            continue
        dev = dev_arr(close)
        sl = slope_arr(close)
        td = td_count_arr(close)
        ds = down_streak_arr(low)
        tnnl = three_nnl_arr(low)
        rsi = rsi_arr(close)
        m5, m10, m20, m60 = (ma_arr(close, k) for k in (5, 10, 20, 60))
        bw = bandwidth_arr(close)

        conv = {}
        for thr in (0.02, 0.03, 0.04):
            conv[thr] = [i for i in range(len(close))
                         if m5[i] and m60[i] is not None
                         and (max(m5[i], m10[i], m20[i], m60[i]) - min(m5[i], m10[i], m20[i], m60[i])) / m20[i] <= thr
                         and close[i] >= m20[i]]
        # E 布林带宽收缩
        band_sig = []
        for i in range(len(close)):
            if bw[i] is None or i < 250:
                continue
            med = sorted(bw[j] for j in range(max(0, i - 250), i) if bw[j] is not None)
            if not med:
                continue
            mm = med[len(med) // 2]
            if bw[i] <= 0.6 * mm and close[i] <= m20[i] * 1.02:
                band_sig.append(i)
        # F 地量 + 偏离
        vol_avg = ma_arr(vol, 20)
        vol_sig = [i for i in range(len(close))
                   if vol_avg[i] and vol[i] <= 0.6 * vol_avg[i] and dev[i] is not None and dev[i] <= -0.05]
        # A / H
        a_sig = [i for i in range(len(close))
                 if dev[i] is not None and sl[i] is not None and sl[i - 1] is not None
                 and dev[i] <= -0.08 and sl[i] >= sl[i - 1]]
        conv_set = set(conv[0.02])
        h_sig = list(set(a_sig) | conv_set)

        print("=" * 74)
        print("指数 %s  (%s~%s)" % (sec, dates[0], dates[-1]))
        print("-" * 74)
        report("A 偏离≤-8%+斜率转升", close, a_sig)
        report("B 九转TD≥7", close, [i for i in range(len(close)) if td[i] >= 7])
        report("C 连跌7+3不新低", close, [i for i in range(len(close)) if i >= 5 and ds[i - 2] >= 7 and tnnl[i]])
        report("D 均线粘合2%", close, conv[0.02])
        report("D 均线粘合3%", close, conv[0.03])
        report("D 均线粘合4%", close, conv[0.04])
        report("E 布林带宽收缩", close, band_sig)
        report("F 地量+偏离≤-5%", close, vol_sig)
        report("G RSI14≤30", close, [i for i in range(len(close)) if rsi[i] is not None and rsi[i] <= 30])
        report("H 组合 A或粘合2%", close, h_sig)
        print("=" * 74)


if __name__ == "__main__":
    main()
