# -*- coding: utf-8 -*-
"""ATR 波动率止损回溯（用户 2026-09-24 ③）：
验证用「ATR 倍数」替固定%止损（超短/短线 5日近随机池）是否提升期望收益。
对 selected_*.json 信号：入场=asof收盘；ATR14 由入场前 K 线算，atr_pct=ATR/entry。
止损 sl = -k*atr_pct（k∈{1.0,1.5,2.0,2.5,3.0}）；mae5 触 stop 即实现=stop，否则持有 fwd5。
对比固定 sl=-3（当前 _dynamic_sell 超短/短线基线）。最优 k = 累计收益最大。

用法： python _atr_stop_backtest.py
"""
import bisect
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _full_cycle_backtest import load_cache  # noqa: E402

RECORD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_records")
HORIZON = 5
ATR_N = 14
SHORTS = {"ULTRA_SHORT", "SHORT", "超短", "短线"}


def true_range(snaps, i):
    h, l, c = snaps[i]["high"], snaps[i]["low"], snaps[i]["close"]
    pc = snaps[i - 1]["close"]
    return max(h - l, abs(h - pc), abs(l - pc))


def atr_pct(snaps, idx):
    if idx < ATR_N:
        return None
    trs = [true_range(snaps, j) for j in range(idx - ATR_N + 1, idx + 1)]
    atr = sum(trs) / len(trs)
    e = snaps[idx]["close"]
    return atr / e if e else None


def load_paths(cache):
    rows = []
    for f in sorted(os.listdir(RECORD_DIR)):
        if not (f.startswith("selected_") and f.endswith(".json")):
            continue
        rec = json.load(open(os.path.join(RECORD_DIR, f), encoding="utf-8"))
        for period, sigs in (rec.get("signals") or {}).items():
            if period not in SHORTS:
                continue
            for sig in sigs:
                code, asof = sig[0], sig[2]
                snaps = cache.get(code, {}).get("snaps") or []
                if len(snaps) < ATR_N + HORIZON:
                    continue
                dates = [s["date"] for s in snaps]
                idx = bisect.bisect_right(dates, asof) - 1
                if idx < ATR_N - 1 or idx + HORIZON >= len(snaps):
                    continue
                entry = snaps[idx]["close"]
                if not entry:
                    continue
                ap = atr_pct(snaps, idx)
                if ap is None:
                    continue
                nx = snaps[idx + 1: idx + HORIZON + 1]
                fwd = nx[-1]["close"] / entry - 1.0
                mae = min(c["close"] / entry - 1.0 for c in nx)
                rows.append((code, asof, period, fwd, mae, ap))
    return pd.DataFrame(rows, columns=["secid", "date", "period", "fwd5", "mae5", "atr_pct"])


def _report(sl_vec, fwd, label):
    realized = np.where(fwd.mae5.values <= sl_vec, sl_vec, fwd.fwd5.values)
    wr = (realized > 0).mean() * 100
    avg = realized.mean() * 100
    wins = realized[realized > 0]
    loss = realized[realized <= 0]
    payoff = (wins.mean() / abs(loss.mean())) if len(loss) else float("inf")
    cum = realized.sum() * 100
    print("%-9s %7.1f%% %+9.2f%% %9.2f %+11.1f%%" % (label, wr, avg, payoff, cum))
    return cum, wr, avg, payoff


def main():
    cache = load_cache()
    df = load_paths(cache)
    if len(df) == 0:
        print("无信号样本")
        return 1
    print("超短/短线样本 %d 条 | 标的 %d 只 | ATR 止损回溯（无未来函数）"
          % (len(df), df["secid"].nunique()))
    print("atr_pct 均值 %.2f%% 中位 %.2f%%" % (df["atr_pct"].mean() * 100, df["atr_pct"].median() * 100))
    print("\n%-9s %8s %10s %10s %12s" % ("stop", "胜率%", "均值%", "盈亏比", "累计%"))
    print("-" * 52)
    base_cum, _, _, _ = _report(np.full(len(df), -0.03), df, "固定-3%")
    best = None
    for k in [1.0, 1.5, 2.0, 2.5, 3.0]:
        cum, wr, avg, pay = _report((-k * df["atr_pct"].values), df, "ATR×%.1f" % k)
        if best is None or cum > best[1]:
            best = (k, cum, wr, avg, pay)
    print("-" * 52)
    print("最优 ATR 倍数 = %.1f：累计%+0.0f%% | 胜率%.1f%% | 均值%+0.2f%% | 盈亏比%.2f"
          % (best[0], best[1], best[2], best[3], best[4]))
    print("  vs 固定-3%% 累计%+0.0f%%  → %s" % (base_cum, "↑ATR更优" if best[1] > base_cum else "≈持平"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
