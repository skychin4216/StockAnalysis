#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""连跌反弹策略回测（2026-10-24 v2）。

用统一 K 线源 data/kline_store.json，扫描「连跌/超跌/短线连跌」信号，
按用户定义的「成功」口径回溯：信号出现后 5 个交易日内，最高点 > 买入点 +0.2%
即算成功（投1万、收益>20；若按 +2% 口径则收益>200 —— 对应「收益200以上」示例）。

同时对比两种买点：
  - 收盘买：以信号日收盘价为买入点
  - 最低买：以信号日最低价为买入点（对应「超跌时尽量选当天最低价格区域」）

用法：
    python smalltools/_dip_streak_bt.py
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _kline_store import load_store


def rsi6(closes):
    if len(closes) < 7:
        return 50.0
    ups = 0.0
    dns = 0.0
    for a, b in zip(closes[-7:-1], closes[-6:]):
        d = b - a
        if d > 0:
            ups += d
        else:
            dns -= d
    s = ups + dns
    return 100.0 * ups / s if s > 0 else 50.0


def wr10(highs, lows, last):
    if len(highs) < 10:
        return 50.0
    hh = max(highs[-10:])
    ll = min(lows[-10:])
    return (hh - last) / (hh - ll) * 100.0 if hh > ll else 50.0


VARIANTS = [
    ("V1_连跌>=8", lambda st, dr, rs, wr: st >= 8),
    ("V2_连跌>=5", lambda st, dr, rs, wr: st >= 5),
    ("V3_旧超跌(>=4,跌>=12,RSI<=25,WR>=80)",
     lambda st, dr, rs, wr: st >= 4 and dr >= 12 and rs <= 25 and wr >= 80),
    ("V4_新超跌(>=4,跌>=10,(RSI<=30或WR>=75))",
     lambda st, dr, rs, wr: st >= 4 and dr >= 10 and (rs <= 30 or wr >= 75)),
    ("V5_短线连跌(>=4,跌>=8)", lambda st, dr, rs, wr: st >= 4 and dr >= 8),
]

MINBARS = 60


def main():
    store = load_store()
    # cnt, win_c02, win_l02, win_c2, win_l2, sumMaxRb
    stats = {lab: [0, 0, 0, 0, 0, 0.0] for lab, _ in VARIANTS}
    scanned = 0
    for code, ent in store.items():
        snaps = ent.get("snaps") if isinstance(ent, dict) else ent
        if not snaps or len(snaps) < MINBARS:
            continue
        snaps = sorted(snaps, key=lambda s: s.get("date", ""))
        closes = [s.get("close") for s in snaps]
        highs = [s.get("high") for s in snaps]
        lows = [s.get("low") for s in snaps]
        chg = [s.get("changePct") for s in snaps]
        n = len(snaps)
        scanned += 1
        for i in range(1, n):
            st = 0
            j = i
            while j >= 1 and (chg[j] is not None and chg[j] < 0):
                st += 1
                j -= 1
                if st >= 20:
                    break
            if st < 4:
                continue
            start = i - st
            c0 = closes[start]
            c1 = closes[i]
            low_i = lows[i]
            dr = (c0 / c1 - 1.0) * 100.0 if (c0 and c1 and c0 > 0 and c1 > 0) else 0.0
            rs = rsi6(closes[:i + 1])
            wr = wr10(highs[:i + 1], lows[:i + 1], closes[i])
            for lab, fn in VARIANTS:
                if not fn(st, dr, rs, wr):
                    continue
                if i + 5 >= n:
                    continue
                maxHigh = max(highs[k] for k in range(i + 1, i + 6))
                s_c02 = 1 if maxHigh > c1 * 1.002 else 0
                s_l02 = 1 if (low_i and maxHigh > low_i * 1.002) else 0
                s_c2 = 1 if maxHigh > c1 * 1.02 else 0
                s_l2 = 1 if (low_i and maxHigh > low_i * 1.02) else 0
                maxRb = (maxHigh / c1 - 1.0) * 100.0
                stt = stats[lab]
                stt[0] += 1
                stt[1] += s_c02
                stt[2] += s_l02
                stt[3] += s_c2
                stt[4] += s_l2
                stt[5] += maxRb
    print("扫描股票数: %d" % scanned)
    print("=" * 96)
    print("%-46s %6s %9s %9s %9s %9s %10s" %
          ("variant", "样本", "收盘+0.2%", "最低+0.2%", "收盘+2%", "最低+2%", "5日最高均弹"))
    print("-" * 96)
    for lab, _ in VARIANTS:
        cnt, wc02, wl02, wc2, wl2, smax = stats[lab]
        if cnt == 0:
            print("%-46s : 无样本" % lab)
            continue
        print("%-46s %6d %8.1f%% %8.1f%% %8.1f%% %8.1f%% %9.2f%%" %
              (lab, cnt, wc02 / cnt * 100.0, wl02 / cnt * 100.0,
               wc2 / cnt * 100.0, wl2 / cnt * 100.0, smax / cnt))


if __name__ == "__main__":
    main()
