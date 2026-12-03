# -*- coding: utf-8 -*-
"""wave_allow 阈值 A/B 回测（2026-11-20）。

用户问：把 wave_allow 的「下跌趋势 + 共振≥3 + 挂单折价≥1.5% 放行」
改成「共振≥4」或「对近期暴跌板块收紧」是否更好？

本脚本模拟 3 档（只作用于下跌趋势票的放行门槛）：
  thr3  = 现状（共振≥3 就放下跌票）
  thr4  = 下跌票必须共振≥4 才放行
  off   = 下跌票一律不放行

正常趋势票（非下跌）不受影响，走常规路径。
对照口径：T+1开盘买、卖共振/10日到期、winsorize5/95，2024起，全池。

用法：python -u smalltools/_wave_allow_ab.py [--max-codes 300]
输出：data/_stats/wave_allow_ab.json
"""
from __future__ import print_function
import argparse
import datetime
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()

from kline import kline_store as K 
from resonance import resonance_signals as S 
from resonance import resonance_trade as RT 
from screen import trend_gate as T 

OUT = os.path.join(ROOT, "data", "_stats", "wave_allow_ab.json")
START = "2024-01-01"
MIN_BARS = 70


def is_down(snaps, i):
    """与 executor order.trend 同口径近似：收盘<MA10 且 MA10下行。"""
    c = [s["close"] for s in snaps[:i + 1]]
    if len(c) < 11:
        return False
    ma10 = sum(c[-10:]) / 10
    pma10 = sum(c[-15:-5]) / 10
    return c[-1] < ma10 and ma10 < pma10


def recent_crash(snaps, i, days=5, pct=-8):
    """近N日跌幅超阈值（暴跌票，用于'暴跌收紧'档）。"""
    if i < days:
        return False
    c = [s["close"] for s in snaps[:i + 1]]
    return (c[-1] / c[-1 - days] - 1) * 100 <= pct


def run_variant(codes, cache, mode):
    trades = []
    for code in codes:
        full, buy, sell_idx = cache[code]
        n = len(full)
        i = MIN_BARS
        while i < n - 2:
            d = full[i]["date"]
            if d < START or buy.get(i, 0) < 3:
                i += 1
                continue
            ok, entry, _ = RT.plan_entry(full, i, code)
            if not ok or entry <= 0:
                i += 1
                continue
            # 挂单折价（wave_allow 的 1.5% 条件）
            cur = float(full[i]["close"])
            discount = cur > 0 and entry <= cur * 0.985
            down = is_down(full, i)
            # wave_allow 门槛（只作用于下跌票）
            if down:
                if mode == "off":
                    i += 1
                    continue
                need = 4 if mode == "thr4" else 3
                if mode == "crash_strict" and recent_crash(full, i):
                    need = 5          # 近期暴跌票更严
                if buy.get(i, 0) < need or not discount:
                    i += 1
                    continue
            exit_i = next((j for j in sell_idx if i < j <= i + 10), None)
            if exit_i is not None:
                exit_px, _, real_exit = RT.plan_exit(full, i, exit_i, code, use_trailing=True)
                if not exit_px:
                    i += 1
                    continue
                exit_i = real_exit if real_exit is not None else exit_i + 1
            else:
                exit_i = min(i + 10, n - 1)
                exit_px = float(full[exit_i]["close"])
            ret = (exit_px - entry) / entry * 100.0
            trades.append(ret)
            i = max(exit_i + 1, i + 2)
    if not trades:
        return {"mode": mode, "n": 0}
    rets = sorted(trades)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r < 0]
    lo_q, hi_q = rets[int(len(rets) * .05)], rets[min(len(rets) - 1, int(len(rets) * .95))]
    clipped = [max(lo_q, min(hi_q, r)) for r in rets]
    return {
        "mode": mode, "n": len(trades),
        "win_rate": round(len(wins) * 100.0 / len(trades), 2),
        "avg_ret": round(sum(trades) / len(trades), 3),
        "median_ret": round(rets[len(rets) // 2], 3),
        "pl_ratio": round((sum(wins) / len(wins)) / (abs(sum(losses) / len(losses))), 2)
        if wins and losses else None,
        "avg_ret_clipped": round(sum(clipped) / len(clipped), 3),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-codes", type=int, default=300)
    a = ap.parse_args()
    store = K.load_store_sanitized()[0]
    codes = [c for c in store if len(store[c].get("snaps") or []) >= MIN_BARS + 30][:a.max_codes]
    print("预计算 %d 只…" % len(codes))
    cache = {}
    for code in codes:
        full = [s for s in (store[code].get("snaps") or []) if s.get("close")]
        sig = S._signal_points(full)
        from collections import defaultdict as dd
        buy, sell = dd(int), dd(int)
        for nm, (bs, ss) in sig.items():
            for i in bs: buy[i] += 1
            for i in ss: sell[i] += 1
        cache[code] = (full, dict(buy), sorted(i for i, v in sell.items() if v >= 3))
    results = []
    for mode in ("thr3", "thr4", "crash_strict", "off"):
        r = run_variant(codes, cache, mode)
        results.append(r)
        print("%-14s n=%-6d 胜率=%5.1f%% 均=%+.3f%% 稳健=%+.3f%% 盈亏比=%s" % (
            mode, r["n"], r.get("win_rate", 0), r.get("avg_ret", 0),
            r.get("avg_ret_clipped", 0), r.get("pl_ratio")))
    doc = {
        "note": "wave_allow下跌票放行门槛A/B: thr3=现状(共振≥3), thr4=共振≥4, crash_strict=近5日跌>8%需≥5, off=一律不放行; 正常票不变; 2024起",
        "variants": results,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
