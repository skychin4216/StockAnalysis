# -*- coding: utf-8 -*-
"""588170 做T「入场×趋势闸×档位×止损」自动组合回测（IS/OOS，2026-12-30 用户请求）。

因果口径（无未来函数）：所有 VWAP / 量能基准 / 趋势斜率只用信号时刻及之前 1m bar；
未触及目标按 14:45 收盘了结；IS=前半段、OOS=后半段，避免只看全样本挑最优。
仅输出候选方案与证据，不自动改生产。
归档 data/stats_archive/t_588170_combo_grid.json。
"""
from __future__ import annotations

import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bt import t_588170_two_tier_ab as AB  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_combo_grid.json")
CUTOFF = "1445"
QTY = AB.QTY


def _entry(bars, mode, cutoff=CUTOFF):
    """返回 (buy_i, buy_px)；因果。"""
    cv = cpv = 0.0
    for i, b in enumerate(bars[:AB.cutoff_i(bars, cutoff)]):
        cv += b["v"]
        cpv += b["c"] * b["v"]
        if i < 20 or cv <= 0:
            continue
        hms = b["t"][8:12]
        vwap = cpv / cv
        if mode == "vwap_dip":
            if b["l"] <= vwap - 0.004 and b["c"] > b["l"]:
                return i, round(b["l"] + 0.003, 3)
        elif mode == "mid_win":
            if "1110" <= hms <= "1130" and b["l"] <= vwap - 0.004 and b["c"] > b["l"]:
                return i, round(b["l"] + 0.003, 3)
        elif mode == "slope_vol":
            if "1000" <= hms <= "1130" and AB.slope_up(bars, i, 3) and AB.vol_surge(bars, i, 2.0):
                return i, round(b["c"], 3)
    return None


def _trend_ok(bars, i, mode):
    if mode == "none":
        return True
    ref = bars[max(0, i - 20)]["c"]
    sl = (bars[i]["c"] / ref - 1.0) if ref > 0 else 0.0
    if mode == "not_down":
        return sl >= -0.001
    if mode == "up":
        return sl >= 0.002
    return True


def sim_one(bars, entry, trend, tier, stop):
    e = _entry(bars, entry)
    if not e:
        return None
    buy_i, buy_px = e
    if not _trend_ok(bars, buy_i, trend):
        return None
    cv = cpv = 0.0
    for b in bars[:buy_i + 1]:
        cv += b["v"]
        cpv += b["c"] * b["v"]
    vwap = cpv / cv if cv > 0 else buy_px
    two = (tier == "two") or (tier == "cond_two" and _trend_ok(bars, buy_i, "not_down"))
    p1 = round(vwap + 0.005, 3)
    p2 = round(vwap + 0.010, 3)
    if not two:
        p2 = p1
    f1 = f2 = stopped = False
    for b in bars[buy_i:]:
        if stop and not f1 and b["l"] <= buy_px * (1 - stop):
            stopped = True
            break
        if b["h"] >= p1:
            f1 = True
        if b["h"] >= p2:
            f2 = True
    exit_px = buy_px * (1 - stop) if stopped else float(bars[-1]["c"])
    pnl = (0.5 * (p1 if f1 else exit_px) + 0.5 * (p2 if (f2 and two) else (p1 if f1 else exit_px)) - buy_px) * QTY
    return {"pnl": round(pnl, 1), "f1": f1, "f2": f2, "stop": stopped}


def agg(vals):
    n = len(vals)
    if not n:
        return {"n": 0, "net": 0, "mean": 0, "win_rate": 0, "pf": 0}
    return {"n": n, "net": round(sum(vals), 1), "mean": round(statistics.mean(vals), 1),
            "win_rate": round(100.0 * sum(1 for v in vals if v > 0) / n, 1),
            "pf": round(sum(v for v in vals if v > 0) / max(1, -sum(v for v in vals if v < 0)), 2)}


def main():
    days = AB.load_days()
    mid = len(days) // 2
    combos = []
    for entry in ("vwap_dip", "mid_win", "slope_vol"):
        for trend in ("none", "not_down", "up"):
            for tier in ("single", "two", "cond_two"):
                for stop in (0, 0.005):
                    all_v, is_v, oos_v = [], [], []
                    for idx, (_, bars) in enumerate(days):
                        r = sim_one(bars, entry, trend, tier, stop)
                        if r is None:
                            continue
                        all_v.append(r["pnl"])
                        (is_v if idx < mid else oos_v).append(r["pnl"])
                    a, i_, o = agg(all_v), agg(is_v), agg(oos_v)
                    combos.append({
                        "entry": entry, "trend": trend, "tier": tier, "stop": stop,
                        "all": a, "IS": i_, "OOS": o,
                        "consistent": (i_["pf"] > 1 and o["pf"] > 1) or (i_["net"] > 0 and o["net"] > 0),
                        "score": round(min(i_["pf"], o["pf"]) * 100 + (i_["net"] + o["net"]) / 100, 1),
                    })
    combos.sort(key=lambda c: (-c["consistent"], -c["score"]))
    doc = {"generated": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
           "n_days": len(days), "IS_days": mid, "OOS_days": len(days) - mid,
           "qty": QTY, "fee": "未扣费（ETF免印花税，佣金约万1）",
           "n_combos": len(combos), "top": combos[:15],
           "consistent_count": sum(1 for c in combos if c["consistent"]),
           "all": combos}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("=== 588170 组合回测 %d 组（IS %d 日 / OOS %d 日，%d 股/日）==="
          % (len(combos), mid, len(days) - mid, QTY))
    print("IS+OOS 双正组合数：%d / %d" % (doc["consistent_count"], len(combos)))
    for c in combos[:12]:
        print("  %-10s %-9s %-9s stop=%-5s ｜全 n=%3d net=%8.0f PF%.2f ｜IS %+.0f/PF%.2f ｜OOS %+.0f/PF%.2f %s"
              % (c["entry"], c["trend"], c["tier"], c["stop"], c["all"]["n"], c["all"]["net"],
                 c["all"]["pf"], c["IS"]["net"], c["IS"]["pf"], c["OOS"]["net"], c["OOS"]["pf"],
                 "✅双正" if c["consistent"] else ""))
    print("归档", OUT)


if __name__ == "__main__":
    main()
