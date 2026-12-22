# -*- coding: utf-8 -*-
"""A/B 回测：冰点/沸点「市场宽度」做T方向偏置（2026-12-22）。

问题（用户）：把 `volume_market_signal.breadth`（冰点/沸点宽度）接进做T方向/仓位，
是否真的提升正确率/盈亏比？先 A/B 证明增益，再按双端同步规则镜像 APK。

数据：`data/kline_store.json` 全历史日线 + `ice_boil_stats.build_breadth`（本地池 800+ 只
逐日上涨占比，2010-12~2026-12，无未来函数：用 t-1 日宽度决定 t 日方向）。
口径（与 `t/t_3y_bt.py` 一致，日线近似）：
  · 正T = 开盘*(1-1%) 买入；触及 +1.5% 卖，否则收盘卖；
  · 反T = 开盘*(1+1%) 卖出；触及 -1.5% 接回，否则收盘接回；cost 0.15%/腿。
输出：`data/stats_archive/breadth_t_direction_ab.json`
用法：python smalltools/bt/breadth_t_direction_ab.py
"""
from __future__ import annotations
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "stats_archive", "breadth_t_direction_ab.json")
ENTRY = 0.01
TGT = 0.015
COST = 0.15

BUCKETS = [
    ("冰点<=20%", 0.0, 0.20),
    ("偏冷20~35%", 0.20, 0.35),
    ("中性35~65%", 0.35, 0.65),
    ("偏热65~80%", 0.65, 0.80),
    ("沸点>=80%", 0.80, 1.01),
]


def leg_ret(o, h, l, c, side):
    if o <= 0 or c <= 0:
        return None
    if side == "sell_first":
        px = o * (1.0 + ENTRY)
        if h < px:
            return None
        tp = px * (1.0 - TGT)
        if l <= tp:
            return TGT * 100.0 - COST
        return (px - c) / px * 100.0 - COST
    px = o * (1.0 - ENTRY)
    if l > px:
        return None
    tp = px * (1.0 + TGT)
    if h >= tp:
        return TGT * 100.0 - COST
    return (c - px) / px * 100.0 - COST


def stats(rets):
    n = len(rets)
    if not n:
        return {"n": 0, "win": 0.0, "mean": 0.0, "pf": 0.0}
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gw = sum(wins)
    gl = sum(losses)
    return {"n": n, "win": round(len(wins) / n * 100.0, 1),
            "mean": round(sum(rets) / n, 4),
            "avg_win": round(sum(wins) / len(wins), 3) if wins else 0.0,
            "avg_loss": round(sum(losses) / len(losses), 3) if losses else 0.0,
            "pf": round(gw / abs(gl), 3) if gl < 0 else 0.0}


def paired_stats(pairs):
    """同一天同票两条腿都触发的配对差：buy - sell。"""
    if not pairs:
        return {"n": 0}
    diffs = [b - s for b, s in pairs]
    return {"n": len(pairs), "mean_diff_pp": round(sum(diffs) / len(diffs), 4),
            "buy_better_pct": round(100.0 * sum(1 for d in diffs if d > 0) / len(diffs), 1),
            "median_diff_pp": round(sorted(diffs)[len(diffs) // 2], 4)}


def main():
    from kline import kline_store as K
    from market import ice_boil_stats as IB
    t0 = time.time()
    store = K.load_store()
    breadth, nstock = IB.build_breadth(store)
    dates = sorted(breadth)
    vols = [breadth[d]["vol"] for d in dates]
    vr = {}
    for i, d in enumerate(dates):
        if i >= 20:
            base = sum(vols[i - 20:i]) / 20.0
            vr[d] = breadth[d]["vol"] / base if base > 0 else None
    dpos = {d: i for i, d in enumerate(dates)}

    buckets = {}
    for name, lo, hi in BUCKETS:
        buckets[name] = {"buy": [], "sell": [], "pair": [],
                         "vr_buy": {"缩量": [], "平量": [], "放量": []},
                         "vr_sell": {"缩量": [], "平量": [], "放量": []}}
    rules = {"always_buy": [], "always_sell": [],
             "R1_冰点偏冷正T其余反T": [],
             "R2_仅冰点正T其余反T": [],
             "R3_冰点偏冷正T沸点反T中性跳过": []}
    series = []
    for code, v in store.items():
        if not IB._is_stock(code):
            continue
        snaps = []
        for s in ((v or {}).get("snaps") or []):
            try:
                o, h, l, c = (float(s.get("open") or 0), float(s.get("high") or 0),
                              float(s.get("low") or 0), float(s.get("close") or 0))
            except (TypeError, ValueError):
                continue
            if o <= 0 or h <= 0 or l <= 0 or c <= 0 or abs(c / o - 1) > 0.25:
                continue
            snaps.append((str(s.get("date") or "")[:10], o, h, l, c))
        if len(snaps) >= 30:
            series.append((code, snaps))
    for code, snaps in series:
        for i in range(1, len(snaps)):
            d = snaps[i][0]
            p = dpos.get(d)
            if p is None or p == 0:
                continue
            prev_d = dates[p - 1]
            ur = breadth[prev_d]["up_ratio"]
            v = vr.get(prev_d)
            _, o, h, l, c = snaps[i]
            rb = leg_ret(o, h, l, c, "buy_first")
            rs = leg_ret(o, h, l, c, "sell_first")
            if rb is not None:
                rules["always_buy"].append(rb)
            if rs is not None:
                rules["always_sell"].append(rs)
            side1 = "buy" if ur < 0.35 else "sell"
            side2 = "buy" if ur <= 0.20 else "sell"
            if side1 == "buy" and rb is not None:
                rules["R1_冰点偏冷正T其余反T"].append(rb)
            elif side1 == "sell" and rs is not None:
                rules["R1_冰点偏冷正T其余反T"].append(rs)
            if side2 == "buy" and rb is not None:
                rules["R2_仅冰点正T其余反T"].append(rb)
            elif side2 == "sell" and rs is not None:
                rules["R2_仅冰点正T其余反T"].append(rs)
            if ur < 0.35:
                if rb is not None:
                    rules["R3_冰点偏冷正T沸点反T中性跳过"].append(rb)
            elif ur >= 0.80:
                if rs is not None:
                    rules["R3_冰点偏冷正T沸点反T中性跳过"].append(rs)
            for name, lo, hi in BUCKETS:
                if not (lo <= ur < hi):
                    continue
                b = buckets[name]
                if rb is not None:
                    b["buy"].append(rb)
                if rs is not None:
                    b["sell"].append(rs)
                if rb is not None and rs is not None:
                    b["pair"].append((rb, rs))
                vb = "缩量" if (v is not None and v < 0.8) else (
                    "放量" if (v is not None and v >= 1.2) else "平量")
                if rb is not None:
                    b["vr_buy"][vb].append(rb)
                if rs is not None:
                    b["vr_sell"][vb].append(rs)

    out = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "window": [dates[0], dates[-1]], "breadth_days": len(dates),
        "n_stock": nstock, "n_series": len(series),
        "caliber": ("t-1 收盘宽度 up_ratio 分档 → t 日 正T(open-1%买/+1.5%或收盘卖) vs "
                    "反T(open+1%卖/-1.5%或收盘接回)，日线近似，cost 0.15%/腿；"
                    "同票同日两腿都触发的配对差 buy-sell 排除结构偏差"),
        "buckets": {}, "rules": {},
    }
    all_b = rules["always_buy"]
    all_s = rules["always_sell"]
    ab_m = sum(all_b) / len(all_b) if all_b else 0.0
    as_m = sum(all_s) / len(all_s) if all_s else 0.0
    for name, lo, hi in BUCKETS:
        b = buckets[name]
        bs = stats(b["buy"])
        ss = stats(b["sell"])
        bs["excess_vs_all_buy_pp"] = round(bs["mean"] - ab_m, 4)
        ss["excess_vs_all_sell_pp"] = round(ss["mean"] - as_m, 4)
        out["buckets"][name] = {
            "buy_first": bs, "sell_first": ss,
            "both_trigger_pct_buy": round(100.0 * len(b["pair"]) / max(1, len(b["buy"])), 1),
            "buy_by_vr": {k: stats(v) for k, v in b["vr_buy"].items()},
            "sell_by_vr": {k: stats(v) for k, v in b["vr_sell"].items()},
        }
    for k, v in rules.items():
        out["rules"][k] = stats(v)
    out["conclusion_hint"] = (
        "看 excess_vs_all_buy_pp / excess_vs_all_sell_pp：冰点/偏冷时正T超额为正、反T超额为负 → "
        "正T方向偏置有效；沸点/偏热两边超额≈0 → 不足以支持硬反T偏置。")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("window", out["window"], "days", len(dates), "stocks", len(series),
          "%.1fs" % (time.time() - t0))
    print("== 分档（正T vs 反T，超额=相对全样本同方向）")
    for name, lo, hi in BUCKETS:
        x = out["buckets"][name]
        b, s = x["buy_first"], x["sell_first"]
        print(" %-12s 正T n=%-7d mean=%+.4f(超额%+.4f) win=%5.1f%% | 反T n=%-7d mean=%+.4f(超额%+.4f) win=%5.1f%% | 正T-反T=%+.4fpp"
              % (name, b["n"], b["mean"], b["excess_vs_all_buy_pp"], b["win"],
                 s["n"], s["mean"], s["excess_vs_all_sell_pp"], s["win"], b["mean"] - s["mean"]))
    print("== 规则")
    for k, v in out["rules"].items():
        print(" %-30s n=%-7d mean=%+.4f win=%5.1f%% pf=%.3f"
              % (k, v["n"], v["mean"], v["win"], v["pf"]))
    print("->", OUT)


if __name__ == "__main__":
    main()
