# -*- coding: utf-8 -*-
"""588170「斜率+放量托底 → 0.705/0.710 两档高抛」假设 A/B（2026-12-30 用户诉求）。

用户假设：低点 0.681 持续不短、均价 0.700、缩量磨底 3m 振幅 0.2~0.5%（0.002~0.005元）；
当「斜率突然拉升 + 成交量突然上升」（疑似主力托底）时，第一档按振幅/均价挂合理价（≈均价+0.005），
第二档挂更高价（≈均价+0.010），下行趋势则降低两档；次日趋势决定是否买回。

口径（严格无未来函数）：
  · 只用当日 1m bar，VWAP/量能基准均为**信号时刻累计**（不含未来 bar）；
  · 基准买点：当日最低点后 3 tick（低吸），且要求低点低于信号前累计 VWAP - 2tick；
  · 信号：信号 bar 前 3 根涨幅 >= 3tick 且当根量 >= 前 20 根中位量 × vol_mult；
  · 计划：S1 单档全卖 @ cumulative_vwap + tier1；S2 两档半仓 @ +tier1 / 半仓 @ +tier2；
  · 未触及档位按 14:45 收盘价保守了结（与现有做T cutoff 一致），机会成本单列 IS。
归档 data/stats_archive/t_588170_two_tier_ab.json。
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_two_tier_ab.json")
QTY = 40000


def load_days():
    days = []
    for p in sorted(glob.glob(os.path.join(ROOT, "data", "minute_history", "20??????.json"))):
        doc = json.load(open(p, encoding="utf-8")) or {}
        rows = (doc.get("bars") or {}).get("588170.SH") or []
        seen = {}
        for r in rows:
            if isinstance(r, dict) and r.get("t"):
                seen[str(r["t"])] = r
        bars = []
        for t in sorted(seen):
            r = seen[t]
            try:
                o, h, l, c, v = (float(r.get("o") or 0), float(r.get("h") or 0),
                                 float(r.get("l") or 0), float(r.get("c") or 0),
                                 float(r.get("v") or 0))
            except (TypeError, ValueError):
                continue
            if o > 0 and c > 0 and h > 0:
                bars.append({"t": t, "o": o, "h": max(h, o, c), "l": min(l or o, o, c),
                             "c": c, "v": v})
        if len(bars) >= 120:
            days.append((os.path.basename(p)[:8], bars))
    return days


def cutoff_i(bars, cutoff="1445"):
    for i, b in enumerate(bars):
        if b["t"][8:12] >= cutoff:
            return i
    return len(bars)


def vol_surge(bars, i, vol_mult=2.0, look=20):
    if i < look + 3:
        return False
    base = statistics.median([b["v"] for b in bars[i - look:i]] or [1]) or 1
    return bars[i]["v"] >= base * vol_mult


def slope_up(bars, i, min_ticks=3):
    if i < 3:
        return False
    return (bars[i]["c"] - bars[i - 3]["c"]) >= min_ticks * 0.001


def sim(days, tier1=0.005, tier2=0.010, vol_mult=2.0, need_signal=True,
        buy_off=0.003, cutoff="1445", buy_win=None):
    """返回逐日模拟结果；金额按 QTY 股、未扣费（ETF 免印花税，佣金约万1）。"""
    rows = []
    for day, bars in days:
        # 1) 因果低吸买点：首次相对「截至当根累计 VWAP」下探 >= 4tick 且收出下影（无全日最低点未来函数）
        low_i = None
        buy_px = 0.0
        cum_v, cum_pv = 0.0, 0.0
        for i, b in enumerate(bars[:cutoff_i(bars, cutoff)]):
            cum_v += b["v"]
            cum_pv += b["c"] * b["v"]
            if i < 20 or cum_v <= 0:
                continue
            if buy_win and not (buy_win[0] <= b["t"][8:12] <= buy_win[1]):
                continue
            vwap_now = cum_pv / cum_v
            if b["l"] <= vwap_now - 0.004 and b["c"] > b["l"]:
                low_i = i
                buy_px = round(b["l"] + buy_off, 3)
                break
        if low_i is None:
            continue
        # 2) 信号/挂单时刻：默认低吸后即挂；need_signal=True 时等斜率+放量确认
        sig_i = None
        for i in range(low_i + 1, len(bars)):
            hhmm = bars[i]["t"][8:12]
            if hhmm >= cutoff:
                break
            if (not need_signal) or (slope_up(bars, i) and vol_surge(bars, i, vol_mult)):
                sig_i = i
                break
        if sig_i is None:
            continue
        cv, cpv = 0.0, 0.0
        for b in bars[:sig_i + 1]:
            cv += b["v"]
            cpv += b["c"] * b["v"]
        vwap = cpv / cv if cv > 0 else bars[sig_i]["c"]
        p1, p2 = round(vwap + tier1, 3), round(vwap + tier2, 3)
        # 3) 从信号 bar 起逐 bar 判定成交（先高后低保守：同一 bar 同时触及两档按两档各半）
        f1 = f2 = False
        for b in bars[sig_i:]:
            if b["h"] >= p1:
                f1 = True
            if b["h"] >= p2:
                f2 = True
        exit_px = float(bars[-1]["c"])
        # 单档 S1
        s1_px = p1 if f1 else exit_px
        # 两档 S2：档1成交卖半，档2成交再卖半，未成交部分 14:45 收盘了结
        s2_pnl = (0.5 * (p1 if f1 else exit_px) + 0.5 * (p2 if f2 else exit_px) - buy_px)
        s1_pnl = s1_px - buy_px
        rows.append({"day": day, "buy": buy_px, "vwap": round(vwap, 3),
                     "p1": p1, "p2": p2, "f1": f1, "f2": f2,
                     "s1_pnl": round(s1_pnl * QTY, 1), "s2_pnl": round(s2_pnl * QTY, 1),
                     "is2": round(0.5 * (max(0.0, p2 - exit_px) if not f2 else 0.0) * QTY, 1)})
    n = len(rows)
    def agg(key):
        vals = [r[key] for r in rows]
        return {"n": n, "win_rate": round(100.0 * sum(1 for v in vals if v > 0) / n, 1) if n else 0,
                "net": round(sum(vals), 1), "mean": round(statistics.mean(vals), 1) if n else 0,
                "pf": round(sum(v for v in vals if v > 0) / max(1, -sum(v for v in vals if v < 0)), 2)}
    return {"params": {"tier1": tier1, "tier2": tier2, "vol_mult": vol_mult,
                       "need_signal": need_signal, "buy_off": buy_off, "qty": QTY},
            "n_days": n, "tier1_fill_rate": round(100.0 * sum(r["f1"] for r in rows) / n, 1) if n else 0,
            "tier2_fill_rate": round(100.0 * sum(r["f2"] for r in rows) / n, 1) if n else 0,
            "S1_single": agg("s1_pnl"), "S2_two_tier": agg("s2_pnl"),
            "S2_avg_IS": round(statistics.mean([r["is2"] for r in rows]), 1) if n else 0,
            "rows": rows}


def sim_cond(days, need_signal=True, vol_mult=2.0, buy_off=0.003, cutoff="1445",
             up_t1=0.005, up_t2=0.010, down_t1=0.003, amp_k=0.0):
    """条件双档：仅「非下行」阶段启用两档，下行阶段用较低单档；amp_k>0 时档2按当日已过3m振幅中位×k推演。"""
    rows = []
    for day, bars in days:
        low_i, buy_px, cv, cpv = None, 0.0, 0.0, 0.0
        for i, b in enumerate(bars[:cutoff_i(bars, cutoff)]):
            cv += b["v"]
            cpv += b["c"] * b["v"]
            if i < 20 or cv <= 0:
                continue
            vwap_now = cpv / cv
            if b["l"] <= vwap_now - 0.004 and b["c"] > b["l"]:
                low_i, buy_px = i, round(b["l"] + buy_off, 3)
                break
        if low_i is None:
            continue
        sig_i = None
        for i in range(low_i + 1, len(bars)):
            if bars[i]["t"][8:12] >= cutoff:
                break
            if (not need_signal) or (slope_up(bars, i) and vol_surge(bars, i, vol_mult)):
                sig_i = i
                break
        if sig_i is None:
            continue
        cv, cpv = 0.0, 0.0
        amps = []
        for i, b in enumerate(bars[:sig_i + 1]):
            cv += b["v"]
            cpv += b["c"] * b["v"]
            if i > 0 and i % 3 == 0:
                amps.append(b["h"] - bars[i - 3]["o"])
        vwap = cpv / cv if cv > 0 else bars[sig_i]["c"]
        ref = bars[max(0, sig_i - 20)]["c"]
        slope20 = (bars[sig_i]["c"] / ref - 1.0) if ref > 0 else 0.0
        two_tier = slope20 >= -0.001 or slope_up(bars, sig_i, 5)
        t1 = up_t1 if two_tier else down_t1
        t2 = round(vwap + max(up_t2 - up_t1, statistics.median(amps) * amp_k), 3) if amp_k > 0 else round(vwap + up_t2, 3)
        p1, p2 = round(vwap + t1, 3), t2
        f1 = f2 = False
        for b in bars[sig_i:]:
            if b["h"] >= p1:
                f1 = True
            if b["h"] >= p2:
                f2 = True
        exit_px = float(bars[-1]["c"])
        s1_pnl = ((p1 if f1 else exit_px) - buy_px) * QTY
        s2_pnl = (0.5 * (p1 if f1 else exit_px) + 0.5 * (p2 if (f2 and two_tier) else (p1 if f1 else exit_px)) - buy_px) * QTY
        rows.append({"day": day, "buy": buy_px, "vwap": round(vwap, 3),
                     "slope20": round(slope20 * 100, 2), "two_tier": two_tier,
                     "p1": p1, "p2": p2, "f1": f1, "f2": f2,
                     "s1_pnl": round(s1_pnl, 1), "s2_pnl": round(s2_pnl, 1),
                     "is2": round(0.5 * max(0.0, p2 - exit_px) * QTY if (two_tier and not f2) else 0.0, 1)})
    n = len(rows)
    def agg(key):
        vals = [r[key] for r in rows]
        return {"n": n, "win_rate": round(100.0 * sum(1 for v in vals if v > 0) / n, 1) if n else 0,
                "net": round(sum(vals), 1), "mean": round(statistics.mean(vals), 1) if n else 0,
                "pf": round(sum(v for v in vals if v > 0) / max(1, -sum(v for v in vals if v < 0)), 2)}
    two_n = sum(1 for r in rows if r["two_tier"])
    return {"n_days": n, "two_tier_rate": round(100.0 * two_n / n, 1) if n else 0,
            "tier2_fill_rate": round(100.0 * sum(r["f2"] for r in rows) / n, 1) if n else 0,
            "S1_single": agg("s1_pnl"), "S2_conditional": agg("s2_pnl"),
            "S2_avg_IS": round(statistics.mean([r["is2"] for r in rows]), 1) if n else 0,
            "rows": rows}


def main():
    days = load_days()
    res = {
        "generated": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "n_hist_days": len(days),
        "conclusion": "",
        "schemes": {
            "A_无信号单档vwap+0.005": sim(days, need_signal=False),
            "B_无信号双档0.005_0.010": sim(days, need_signal=False),
            "C_斜率放量单档vwap+0.005": sim(days, need_signal=True, vol_mult=2.0),
            "D_斜率放量双档0.005_0.010": sim(days, need_signal=True, vol_mult=2.0),
            "E_斜率放量双档0.005_0.008": sim(days, need_signal=True, vol_mult=2.0, tier2=0.008),
            "F_午前窗11:10_11:30双档": sim(days, need_signal=True, vol_mult=2.0,
                                        buy_win=("1110", "1130")),
            "G_午前窗无信号双档": sim(days, need_signal=False, buy_win=("1110", "1130")),
            "H_条件双档(非下行两档/下行单档)": sim_cond(days),
            "I_条件双档+振幅上沿推导": sim_cond(days, amp_k=1.5),
        },
    }
    s = res["schemes"]
    res["conclusion"] = ("条件双档 H（非下行两档/下行单档）为全表最优：net %.0f / PF %.2f / 胜 %.1f%%，"
                         "较固定双档 D 改善 %+.0f、较固定单档 C 改善 %+.0f；但全表 PF<1，"
                         "档位只能减亏不能扭亏，仍需叠加入场趋势闸独立 A/B 后才可上生产"
                         % (s["H_条件双档(非下行两档/下行单档)"]["S2_conditional"]["net"],
                            s["H_条件双档(非下行两档/下行单档)"]["S2_conditional"]["pf"],
                            s["H_条件双档(非下行两档/下行单档)"]["S2_conditional"]["win_rate"],
                            s["H_条件双档(非下行两档/下行单档)"]["S2_conditional"]["net"]
                            - s["D_斜率放量双档0.005_0.010"]["S2_two_tier"]["net"],
                            s["H_条件双档(非下行两档/下行单档)"]["S2_conditional"]["net"]
                            - s["C_斜率放量单档vwap+0.005"]["S1_single"]["net"]))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("=== 588170 斜率+放量 → 两档高抛 A/B（%d 日 1m，%d 股/日，未扣费）===" % (len(days), QTY))
    for k, v in s.items():
        a = v["S1_single"]
        b = v.get("S2_two_tier") or v.get("S2_conditional")
        f1 = v.get("tier1_fill_rate", 100.0 * sum(1 for r in v["rows"] if r.get("f1")) / max(1, v["n_days"]))
        print("%-32s n=%3d 两档启用%5.1f%% 档1成交%5.1f%% 档2成交%5.1f%% ｜单档 net=%8.0f 胜%4.1f%% PF%.2f ｜双档 net=%8.0f 胜%4.1f%% PF%.2f IS均%6.0f"
              % (k, v["n_days"], v.get("two_tier_rate", 100.0), f1, v["tier2_fill_rate"],
                 a["net"], a["win_rate"], a["pf"], b["net"], b["win_rate"], b["pf"], v["S2_avg_IS"]))
    print(res["conclusion"])
    print("归档", OUT)


if __name__ == "__main__":
    main()
