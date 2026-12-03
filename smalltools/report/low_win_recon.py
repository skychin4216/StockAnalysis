# -*- coding: utf-8 -*-
"""低胜率高盈亏比重构验证（用户 2026-09-24 ②）：
诊断已确认输入池 5日胜率仅~50%（近随机、结构性封顶），但盈亏比 3.19、均值+2% →
edge 在「赔率」不在「胜率」。要把高盈亏比变成实赚，关键是「紧止损封顶亏损 + 让赢家跑到」。

本脚本用未来 5 日真实 K 线路径（无未来函数）直接验证：
  对每个历史信号(secid, asof)：入场=asof 收盘，持有 5 日。
    fwd5 = 第5日收盘/入场 - 1          （不止损的 5日收益）
    mae5 = 未来5日内 min(收盘/入场-1)   （最大不利回撤 = 止损会命中的位置）
  施加止损 sl(负, 如 -6)：若 mae5 <= sl → 在 -|sl| 处被止损(实现收益=sl)，否则持有到 fwd5。
    realized = sl if mae5<=sl else fwd5
  扫描 sl∈{-3,-4,-5,-6,-8,-10}，比较：胜率 / 均值 / 盈亏比(avg_win/|avg_loss|) / 累计。
最优 sl = 累计收益最大（或盈亏比最高且胜率不崩）者。

用法： python low_win_recon.py
"""
import bisect
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bt.full_cycle_backtest import load_cache  # noqa: E402

RECORD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_records")
SLS = [-3, -4, -5, -6, -8, -10]
HORIZON = 5


def load_paths(cache):
    """selected_*.json 信号 → DataFrame(secid, date, period, fwd5, mae5)。"""
    rows = []
    for f in sorted(os.listdir(RECORD_DIR)):
        if not (f.startswith("selected_") and f.endswith(".json")):
            continue
        rec = json.load(open(os.path.join(RECORD_DIR, f), encoding="utf-8"))
        for period, sigs in (rec.get("signals") or {}).items():
            for sig in sigs:
                code, asof = sig[0], sig[2]
                snaps = cache.get(code, {}).get("snaps") or []
                if len(snaps) < HORIZON + 1:
                    continue
                dates = [s["date"] for s in snaps]
                idx = bisect.bisect_right(dates, asof) - 1
                if idx < 0 or idx + HORIZON >= len(snaps):
                    continue
                entry = snaps[idx]["close"]
                if not entry:
                    continue
                nx = snaps[idx + 1: idx + HORIZON + 1]
                fwd = nx[-1]["close"] / entry - 1.0
                mae = min(c["close"] / entry - 1.0 for c in nx)
                rows.append((code, asof, period, fwd, mae))
    return pd.DataFrame(rows, columns=["secid", "date", "period", "fwd5", "mae5"])


def scan(df, debug=False):
    if debug:
        print("DEBUG mae5 min=%.4f max=%.4f mean=%.4f | fwd5 min=%.4f max=%.4f"
              % (df["mae5"].min(), df["mae5"].max(), df["mae5"].mean(),
                 df["fwd5"].min(), df["fwd5"].max()))
        print("DEBUG stopped@sl=-3(int)=%d  @sl=-0.03(frac)=%d"
              % ((df["mae5"].values <= -3).sum(),
                 (df["mae5"].values <= -0.03).sum()))
    print("\n%-7s %8s %10s %10s %12s %12s" %
          ("sl", "胜率%", "均值%", "盈亏比", "累计%", "亏损笔均%"))
    print("-" * 62)
    best = None
    for sl in SLS:
        slf = sl / 100.0
        realized = np.where(df["mae5"].values <= slf, slf, df["fwd5"].values)
        wr = (realized > 0).mean() * 100
        avg = realized.mean() * 100
        wins = realized[realized > 0]
        loss = realized[realized <= 0]
        payoff = (wins.mean() / abs(loss.mean())) if len(loss) else float("inf")
        cum = realized.sum() * 100
        loss_avg = loss.mean() * 100 if len(loss) else 0.0
        print("%-7s %7.1f%% %+9.2f%% %9.2f %+11.1f%% %+11.2f%%" %
              ("sl=%d" % sl, wr, avg, payoff, cum, loss_avg))
        if best is None or cum > best[1]:
            best = (sl, cum, wr, avg, payoff)
    print("-" * 62)
    print("最优 sl=%d：累计%+0.0f%% | 胜率%.1f%% | 均值%+0.2f%% | 盈亏比%.2f"
          % (best[0], best[1], best[2], best[3], best[4]))
    return best


def main():
    cache = load_cache()
    df = load_paths(cache)
    if len(df) == 0:
        print("无信号样本")
        return 1
    print("样本 %d 条 | 标的 %d 只 | 全周期未来5日路径扫描（无未来函数）"
          % (len(df), df["secid"].nunique()))
    print("无止损基线：胜率 %.1f%% | 均值 %+.2f%%"
          % ((df["fwd5"] > 0).mean() * 100, df["fwd5"].mean() * 100))
    best = scan(df, debug=True)
    # 逐周期
    print("\n逐周期最优 sl（按累计%）：")
    for p in sorted(df["period"].unique()):
        d = df[df["period"] == p]
        b = scan(d)
        print("  %s → sl=%d" % (p, b[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
