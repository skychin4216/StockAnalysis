# -*- coding: utf-8 -*-
"""调试：抓取 bridge 每窗口每周期 fitted 明细，与原版 _records 对比。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, r"e:/Android/work/dev/StockAnalysis/smalltools")
from bt.forward import walk_forward as _wf 
from bt.forward import walk_forward as wf 

CAPTURED = {}

def _wrap(orig):
    def wrapper(cache, all_dates, sigs, period, min_samples=3):
        out = orig(cache, all_dates, sigs, period, min_samples=min_samples)
        CAPTURED[(period, len(sigs))] = {st: (r["rule"], round(r["avg"], 4), r["n"])
                                         for st, r in out.items()}
        return out
    return wrapper

_wf.fit_sell = _wrap(_wf.fit_sell)

res = wf.run_walk_forward(step="month", start="2023-08-15", end="2024-02-15")
print("=== bridge 拟合明细（截至 2024-01-15 窗口）短线 ===")
for (period, n), v in CAPTURED.items():
    if period == "短线":
        print("短线 n=%d -> %s" % (n, json.dumps(v, ensure_ascii=False)))

ref = json.load(open(r"e:/Android/work/dev/StockAnalysis/smalltools/_records/selected_2024-01.json", encoding="utf-8"))
print("原版 2024-01 短线 fitted:", json.dumps(ref["fitted"]["短线"], ensure_ascii=False))
