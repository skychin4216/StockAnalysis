# -*- coding: utf-8 -*-
"""wave_allow 特征票「主动优先」验证（2026-11-20）。

用户观察：策略成交的票里 wave_allow（下跌趋势+深折价低吸）占比高，问是否该主动优先找这类票。
本脚本把共振买点严格分两组，用同一退出规则对比前向表现：
  wave   组 = 下跌趋势(收盘<MA10 且 MA10下行) + 共振>=3 + 低吸价<=现价*0.985（对齐 executor）
  normal 组 = 非下跌趋势 + 共振>=3
退出：T+1 参照 plan_entry 挂单成交，共振卖或 10 日到期，winsorize5/95。2024 起，全池。
输出：data/_stats/wave_priority_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse, json, os, sys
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

OUT = os.path.join(ROOT, "data", "_stats", "wave_priority_bt.json")
START = "2024-01-01"
MIN_BARS = 70


def is_down(snaps, i):
    c = [s["close"] for s in snaps[:i + 1]]
    if len(c) < 11: return False
    ma10 = sum(c[-10:]) / 10.0
    pma10 = sum(c[-15:-5]) / 10.0
    return c[-1] < ma10 and ma10 < pma10


def stats(trades):
    if not trades: return {"n": 0}
    r = sorted(trades); wins = [x for x in r if x > 0]; losses = [x for x in r if x < 0]
    lo, hi = r[int(len(r) * .05)], r[min(len(r) - 1, int(len(r) * .95))]
    clipped = [max(lo, min(hi, x)) for x in r]
    return {
        "n": len(r),
        "win_rate": round(len(wins) * 100.0 / len(r), 2),
        "avg_ret": round(sum(r) / len(r), 3),
        "median_ret": round(r[len(r) // 2], 3),
        "pl_ratio": round((sum(wins) / len(wins)) / (abs(sum(losses) / len(losses))), 2)
                    if wins and losses else None,
        "avg_ret_clipped": round(sum(clipped) / len(clipped), 3),
        "avg_loss": round(sum(losses) / len(losses), 3) if losses else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-codes", type=int, default=500)
    a = ap.parse_args()
    store = K.load_store_sanitized()[0]
    codes = [c for c in store if len(store[c].get("snaps") or []) >= MIN_BARS + 30][:a.max_codes]
    print("预计算 %d 只..." % len(codes))
    groups = {"wave": [], "normal": [], "down_no_discount": []}
    for ci, code in enumerate(codes):
        full = [s for s in (store[code].get("snaps") or []) if s.get("close")]
        if len(full) < MIN_BARS + 12: continue
        sig = S._signal_points(full)
        from collections import defaultdict as dd
        buy, sell = dd(int), dd(int)
        for nm, (bs, ss) in sig.items():
            for i in bs: buy[i] += 1
            for i in ss: sell[i] += 1
        sell_idx = sorted(i for i, v in sell.items() if v >= 3)
        i = MIN_BARS; n = len(full)
        while i < n - 2:
            d = full[i]["date"]
            if d < START or buy.get(i, 0) < 3:
                i += 1; continue
            ok, entry, _ = RT.plan_entry(full, i, code)
            if not ok or entry <= 0:
                i += 1; continue
            cur = float(full[i]["close"])
            discount = cur > 0 and entry <= cur * 0.985
            down = is_down(full, i)
            # 分组（互斥）：下跌+折价=wave；下跌无折价=down_no_discount；非下跌=normal
            if down and discount: grp = "wave"
            elif down and not discount: grp = "down_no_discount"
            else: grp = "normal"
            exit_i = next((j for j in sell_idx if i < j <= i + 10), None)
            if exit_i is not None:
                exit_px, _, real_exit = RT.plan_exit(full, i, exit_i, code, use_trailing=True)
                if not exit_px:
                    i += 1; continue
                exit_i = real_exit if real_exit is not None else exit_i + 1
            else:
                exit_i = min(i + 10, n - 1)
                exit_px = float(full[exit_i]["close"])
            ret = (exit_px - entry) / entry * 100.0
            groups[grp].append(ret)
            i = max(exit_i + 1, i + 2)
        if (ci + 1) % 100 == 0: print("  已处理 %d/%d" % (ci + 1, len(codes)))
    result = {g: stats(v) for g, v in groups.items()}
    wave = result["wave"]; normal = result["normal"]
    spread = round(wave.get("avg_ret", 0) - normal.get("avg_ret", 0), 3) if wave.get("n") and normal.get("n") else None
    doc = {
        "note": "wave_allow特征票主动优先验证: wave=下跌趋势+共振>=3+折价>=1.5%; normal=非下跌趋势共振买点; 同退出规则; 2024起全池",
        "spread_wave_minus_normal_avg": spread,
        "groups": result,
        "conclusion": "",
    }
    if spread is not None:
        doc["conclusion"] = ("wave组均收益高于normal %+.3f%% -> 支持主动优先找wave特征票" % spread) if spread > 0.1 \
            else (("wave组略低/接近(%+.3f%%) -> 不支持主动优先,维持现状被动放行即可" % spread))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    for g, s in result.items():
        print("%-18s n=%-6d 胜率=%5.1f%% 均=%+.3f%% 稳健=%+.3f%% 盈亏比=%s" % (
            g, s.get("n", 0), s.get("win_rate", 0), s.get("avg_ret", 0),
            s.get("avg_ret_clipped", 0), s.get("pl_ratio")))
    print("spread(wave-normal)=", spread)
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
