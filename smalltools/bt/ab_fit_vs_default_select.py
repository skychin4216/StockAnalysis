# -*- coding: utf-8 -*-
"""选股层面 A/B：select_params 拟合 vs 代码默认 backtest_guangmo.PARAMS
卖出规则固定为 9 格矩阵，只让选股参数变化，比前向收益。"""
import json, os, sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
_HERE = TOOLS
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from bt.walk_forward import collect_signals_window, RULES_KEY, PERIODS
from bt.full_cycle_backtest import load_cache, simulate_trade, stats, sell_rule_for
from backtest.backtest_guangmo import PARAMS
from dag.dag_selection import load_shared_params

cache = load_cache()
all_dates = sorted({s["date"] for v in cache.values() for s in (v.get("snaps") or []) if s.get("date")})
date_to_idx = {d: i for i, d in enumerate(all_dates)}
sp = load_shared_params().get("select_params", {})
w_end = all_dates[-1]
w_start = all_dates[max(0, len(all_dates) - 90)]


def sel_rets(period, use_fitted):
    saved = PARAMS[period]
    if use_fitted and period in sp:
        PARAMS[period] = dict(PARAMS[period], **sp[period])
    try:
        sigs, _ = collect_signals_window(cache, all_dates, date_to_idx, period, w_start, w_end)
    finally:
        PARAMS[period] = saved
    rets = []
    for sig in sigs:
        rule = sell_rule_for(RULES_KEY[period], sig[4])
        t = simulate_trade(cache, all_dates, tuple(sig), rule)
        if t:
            rets.append(t["ret"])
    return rets


print("选股层面 A/B (select_params 拟合 vs 默认), 窗口 %s~%s" % (w_start, w_end), flush=True)
for period in PERIODS:
    print(">>> %s" % period, flush=True)
    dr = sel_rets(period, False)
    fr = sel_rets(period, True)
    dn, davg, dwr, dcum, dpf, _ = stats(dr) if dr else (0, 0, 0, 0, 0, 0)
    fn, favg, fwr, fcum, fpf, _ = stats(fr) if fr else (0, 0, 0, 0, 0, 0)
    print("%s  默认 n=%d 均%+.2f/胜%.1f/净%+.2f  拟合 n=%d 均%+.2f/胜%.1f/净%+.2f" % (
        period, dn, davg, dwr, dcum, fn, favg, fwr, fcum), flush=True)
print("选股层面 A/B 完成", flush=True)
