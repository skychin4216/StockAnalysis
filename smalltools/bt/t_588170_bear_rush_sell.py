# -*- coding: utf-8 -*-
"""大盘下跌日「抢着卖出」A/B（2026-12-30 用户提问：大盘跌时是否应比 C1/C2 更早更低卖）。

大盘口径只用信号日当日/之前数据（上证日线收盘相对前收、state3 用前一日收盘）：
  · 弱势日：sh000001 当日跌幅 <= -0.5%
  · 急跌日：sh000001 当日跌幅 <= -1.0%
对比同一批 588170 入场下的卖出方案（40000 股/日，未扣费，14:45 截止）：
  A_C1原方案：两档 VWAP+0.005 / +0.010 各半；
  B_弱势抢卖：弱势日改「VWAP+0.002 卖 70% + VWAP+0.005 卖 30%」；
  C_弱势早全清：弱势日单档 VWAP+0.002 全清；
  D_弱势更积极：弱势日 +0.001 全清（近似抢跑）。
归档 data/stats_archive/t_588170_bear_rush_sell.json。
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
from kline import kline_store as KS  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_bear_rush_sell.json")
QTY = AB.QTY


def idx_chg():
    snaps = ((KS.load_store_for(["sh000001"], bars=400) or {}).get("sh000001") or {}).get("snaps") or []
    out = {}
    for i in range(1, len(snaps)):
        prev, cur = float(snaps[i - 1].get("close") or 0), float(snaps[i].get("close") or 0)
        if prev > 0 and cur > 0:
            out[str(snaps[i].get("date") or "")[:10]] = (cur / prev - 1.0) * 100
    return out


def sim_day(bars, mode, idx_day_chg=None):
    # 用 C1 因果入场（VWAP 下探 + 20 根斜率非下行）作为统一样本
    e = None
    cv = cpv = 0.0
    for i, b in enumerate(bars[:AB.cutoff_i(bars, "1445")]):
        cv += b["v"]; cpv += b["c"] * b["v"]
        if i < 20 or cv <= 0:
            continue
        vwap = cpv / cv
        tick = 0.001
        ref = bars[i - 20]["c"]
        sl = (b["c"] / ref - 1.0) if ref > 0 else 0.0
        if b["l"] <= vwap - 4 * tick and b["c"] > b["l"] and sl >= -0.001:
            e = (i, round(b["l"] + tick, 3), vwap)
            break
    if not e:
        return None
    i0, buy_px, vwap = e
    weak = (idx_day_chg is not None and idx_day_chg <= -0.5)
    if mode == "A_C1":
        tiers = [(vwap + 0.005, 0.5), (vwap + 0.010, 0.5)]
    elif not weak:
        tiers = [(vwap + 0.005, 0.5), (vwap + 0.010, 0.5)]
    elif mode == "B_抢卖70_30":
        tiers = [(vwap + 0.002, 0.7), (vwap + 0.005, 0.3)]
    elif mode == "C_弱势+0.002全清":
        tiers = [(vwap + 0.002, 1.0)]
    elif mode == "D_弱势+0.001抢跑":
        tiers = [(vwap + 0.001, 1.0)]
    else:
        raise ValueError(mode)
    filled = []
    for idx, (px, ratio) in enumerate(tiers):
        hit = any(b["h"] >= round(px, 3) for b in bars[i0:])
        filled.append((round(px, 3), ratio, hit))
    exit_px = float(bars[-1]["c"])
    pnl = sum(ratio * ((px if hit else exit_px) - buy_px) for px, ratio, hit in filled) * QTY
    return {"pnl": round(pnl, 1), "weak": weak, "f1": filled[0][2],
            "f2": filled[1][2] if len(filled) > 1 else False}


def agg(vals):
    n = len(vals)
    if not n:
        return {"n": 0, "net": 0, "mean": 0, "win_rate": 0, "pf": 0}
    return {"n": n, "net": round(sum(vals), 1), "mean": round(statistics.mean(vals), 1),
            "win_rate": round(100.0 * sum(1 for v in vals if v > 0) / n, 1),
            "pf": round(sum(v for v in vals if v > 0) / max(1, -sum(v for v in vals if v < 0)), 2)}


def main():
    chg = idx_chg()
    days = AB.load_days()
    modes = ("A_C1", "B_抢卖70_30", "C_弱势+0.002全清", "D_弱势+0.001抢跑")
    out = {}
    for m in modes:
        all_v, weak_v, calm_v = [], [], []
        for day, bars in days:
            d = "%s-%s-%s" % (day[:4], day[4:6], day[6:8])
            ic = chg.get(d)
            r = sim_day(bars, m, ic)
            if r is None or ic is None:
                continue
            all_v.append(r["pnl"])
            (weak_v if r["weak"] else calm_v).append(r["pnl"])
        out[m] = {"all": agg(all_v), "weak_market": agg(weak_v), "calm_market": agg(calm_v)}
    doc = {"generated": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
           "qty": QTY, "fee": "未扣费", "weak_def": "sh000001 当日跌幅<=-0.5%",
           "schemes": out}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("=== 大盘下跌日抢卖 A/B（%d 日 1m，%d 股/日）===" % (len(days), QTY))
    for m, s in out.items():
        print("%-20s 全 net=%8.0f/PF%.2f ｜弱势日 n=%3d net=%8.0f/PF%.2f/胜%.1f%% ｜非弱势 n=%3d net=%8.0f/PF%.2f"
              % (m, s["all"]["net"], s["all"]["pf"],
                 s["weak_market"]["n"], s["weak_market"]["net"], s["weak_market"]["pf"],
                 s["weak_market"]["win_rate"],
                 s["calm_market"]["n"], s["calm_market"]["net"], s["calm_market"]["pf"]))
    print("归档", OUT)


if __name__ == "__main__":
    main()
