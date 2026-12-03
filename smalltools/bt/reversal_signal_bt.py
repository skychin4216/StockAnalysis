# -*- coding: utf-8 -*-
"""底部反转形态信号收益回测（2026-11-20）。

目的：验证「下跌中继 vs 触底反弹」的形态判据有没有真实 alpha，
决定是否把形态信号接进选股链（用户 11-20 要求）。

检测器：_reversal_patterns.detect(snaps)（R1双锤子/R2早晨之星/R3吞没/R4岛形/R5V形/R6圆弧底）。
对照：
  pattern_only  = 形态命中即买
  pattern+gate  = 形态命中 且 趋势闸通过(TrendGate MA10)  ← 过滤下跌中继
  pattern+strong= 形态分≥4.0（R1/R2 高质量形态）

无未来函数：用 snaps[:i+1] 检测，T+1 开盘买，T+N 收盘卖。
用法：python -u smalltools/bt/reversal_signal_bt.py [--max-codes 150] [--step 3]
输出：data/_stats/reversal_signal_bt.json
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

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from kline import kline_store as K 
from signals import reversal_patterns as RP 

OUT = os.path.join(ROOT, "data", "_stats", "reversal_signal_bt.json")
HOLDS = (5, 10)


def trend_ok(snaps):
    """简化趋势闸：收盘≥MA10 且 MA10 走平/上行（与 TrendGate 同口径）。"""
    c = [s["close"] for s in snaps]
    if len(c) < 25:
        return True
    ma10 = sum(c[-10:]) / 10
    pma10 = sum(c[-15:-5]) / 10
    return c[-1] >= ma10 * 0.995 and ma10 >= pma10 * 0.999


def classify(rets):
    if not rets:
        return {"n": 0}
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r < 0]
    sr = sorted(rets)
    clipped = [max(sr[int(len(sr)*.05)], min(sr[min(len(sr)-1, int(len(sr)*.95))], r)) for r in rets] if len(rets)>=20 else rets
    return {
        "n": len(rets),
        "win_rate": round(100.0 * len(wins) / len(rets), 2),
        "avg_ret": round(sum(rets) / len(rets), 3),
        "median": round(sr[len(sr)//2], 3),
        "pl_ratio": round((sum(wins)/len(wins)) / abs(sum(losses)/len(losses)), 2)
        if wins and losses else None,
        "avg_clipped": round(sum(clipped)/len(clipped), 3),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-codes", type=int, default=150)
    ap.add_argument("--step", type=int, default=3, help="每隔N根采样一次(加速)")
    ap.add_argument("--start", default="2022-01-01")
    a = ap.parse_args()
    store = K.load_store_sanitized()[0]
    codes = [c for c in store if len(store[c].get("snaps") or []) >= 300][:a.max_codes]
    buckets = {k: {h: [] for h in HOLDS} for k in ("pattern_only", "pattern_gate", "pattern_strong")}
    n_scan = 0
    for code in codes:
        snaps = [s for s in store[code]["snaps"] if s.get("close")]
        n = len(snaps)
        for i in range(250, n - max(HOLDS) - 1, a.step):
            d = str(snaps[i].get("date") or "")
            if d < a.start:
                continue
            w = snaps[max(0, i - 249): i + 1]
            try:
                rp = RP.detect(w)
            except Exception:
                continue
            n_scan += 1
            pats = rp.get("patterns") or []
            if not pats:
                continue
            score = float(rp.get("score") or 0)
            entry = snaps[i + 1].get("open") or snaps[i + 1]["close"]  # T+1开盘买
            if entry <= 0:
                continue
            gated = trend_ok(w)
            groups = ["pattern_only"]
            if gated:
                groups.append("pattern_gate")
            if score >= 4.0:
                groups.append("pattern_strong")
            for h in HOLDS:
                exit_px = snaps[i + h]["close"]
                ret = (exit_px - entry) / entry * 100.0
                for g in groups:
                    buckets[g][h].append(ret)
    out = {
        "note": "底部形态detect(最后一根构成形态)×T+1开盘买×T+N收盘卖; step采样加速; 无未来函数",
        "start": a.start, "codes": len(codes), "scanned_points": n_scan,
        "results": {g: {str(h): classify(rs) for h, rs in hv.items()} for g, hv in buckets.items()},
    }
    print("扫描 %d 只 × %d 采样点" % (len(codes), n_scan))
    for g, hv in buckets.items():
        for h, rs in hv.items():
            c = classify(rs)
            print("%-14s T+%-2d n=%-6d 胜率=%5.1f%% 均=%+.3f%% 稳健=%+.3f%% PF=%s" % (
                g, h, c["n"], c.get("win_rate", 0), c.get("avg_ret", 0),
                c.get("avg_clipped", 0), c.get("pl_ratio")))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
