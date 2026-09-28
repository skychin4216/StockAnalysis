# -*- coding: utf-8 -*-
"""对比 run_backtest(在线选股) 与 simulate_trades(缓存) 的结果一致性。"""
import os
import sys
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest_selection import (load_backtest_data, precompute_signals,
                                simulate_trades, run_backtest)

START, END = "2026-08-01", "2026-08-13"

print("═══ A: run_backtest 在线选股 ═══")
a = run_backtest(start=START, use_guard=True, use_macro=True)

print("═══ B: 预计算 + simulate_trades ═══")
data = load_backtest_data()
cal = data["calendar"]
days = cal[(cal >= pd.Timestamp(START)) & (cal <= pd.Timestamp(END))].tolist()
cache = precompute_signals(data, days)
b = simulate_trades(data, cache, START, END, use_guard=True, use_macro=True)

print("\n═══ 对比 ═══")
ok = True
for key in ("guard_exits", "guard_blocked", "macro_hits"):
    va, vb = a[key], b[key]
    mark = "OK " if va == vb else "DIFF"
    if va != vb:
        ok = False
    print(f"{mark} {key}: A={va} B={vb}")
for p in ("ultra_short", "short", "mid", "long"):
    pa, pb = a["periods"][p], b["periods"][p]
    sa, sb = pa["summary"], pb["summary"]
    na = len(pa["trades"])
    nb = len(pb["trades"])
    same_n = na == nb
    same_stats = (sa is None and sb is None) or (
        sa and sb and sa["win_rate"] == sb["win_rate"]
        and abs(sa["excess"] - sb["excess"]) < 0.011)
    mark = "OK " if (same_n and same_stats) else "DIFF"
    if not (same_n and same_stats):
        ok = False
    ea = sa["excess"] if sa else None
    eb = sb["excess"] if sb else None
    print(f"{mark} {p}: A笔数{na} 超额{ea} | B笔数{nb} 超额{eb}")
ta, tb = a["total"], b["total"]
same_total = (ta is None and tb is None) or (
    ta and tb and ta["n"] == tb["n"] and ta["win_rate"] == tb["win_rate"]
    and abs(ta["excess"] - tb["excess"]) < 0.011)
if not same_total:
    ok = False
print(("OK " if same_total else "DIFF") +
      f" total: A={ta['n']}笔 胜率{ta['win_rate']} 超额{ta['excess']}"
      f" | B={tb['n']}笔 胜率{tb['win_rate']} 超额{tb['excess']}")
print("\n结论:", "一致 ✓" if ok else "存在差异 ✗")
sys.exit(0 if ok else 1)
