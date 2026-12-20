# -*- coding: utf-8 -*-
"""近三年做T回测（2023-12-01~2026-12-18，日线全历史库）—— 正确率/盈亏比 + 今晚规则 A/B。

数据：`data/kline_store.json`（pklcache，全历史日线）；ETF / 个股分开。
测：
  1) 基线日内做T：同日反T（open*(1+1%) 卖→-1.5% 或收盘接回）与正T（open*(1-1%) 买→+1.5% 或收盘卖），
     cost 0.15%/腿；统计 n / 胜率 / 均值 / PF。
  2) ETF 今晚规则（KDJ 确认 + MACD 仓位规则）：
     - KDJ 确认版做T：正T 仅 J<=20 或 KD金叉；反T 红区 J>=80/KD金叉、绿区 J<=20/KD死叉；
     - MACD 仓位规则：红=满仓、绿=30%、绿+收盘<MA20 清仓、绿转红分批加回（≤3成/次，优先回原仓）；
       统计减仓腿 n/胜率/PF + 策略累计/回撤 vs 持有。
  3) 个股 KDJ 低吸加成：正T 腿中 J<=15 或 K<=20 子集 vs 全样本。

用法：python smalltools/t/t_3y_bt.py --start 2023-12-01 --end 2026-12-18 \
        --json data/stats_archive/t_3y_20261221.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

COST = 0.15
ENTRY = 0.01
TGT = 0.015


def _ema(xs, n):
    k = 2.0 / (n + 1.0)
    e = xs[0]
    out = [e]
    for x in xs[1:]:
        e = x * k + e * (1.0 - k)
        out.append(e)
    return out


def macd_hist(closes):
    e12, e26 = _ema(closes, 12), _ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = _ema(dif, 9)
    return [2.0 * (a - b) for a, b in zip(dif, dea)]


def kdj_series(snaps, n=9):
    K, D, J = [], [], []
    k = d = 50.0
    for i, s in enumerate(snaps):
        seg = snaps[max(0, i - n + 1):i + 1]
        hi = max(x["high"] for x in seg)
        lo = min(x["low"] for x in seg)
        rsv = 50.0 if hi <= lo else (s["close"] - lo) / (hi - lo) * 100.0
        k = 2.0 / 3.0 * k + 1.0 / 3.0 * rsv
        d = 2.0 / 3.0 * d + 1.0 / 3.0 * k
        K.append(k); D.append(d); J.append(3.0 * k - 2.0 * d)
    return K, D, J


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
    aw = sum(wins) / len(wins) if wins else 0.0
    al = sum(losses) / len(losses) if losses else 0.0
    gw = sum(wins)
    gl = sum(losses)
    return {"n": n, "win": round(len(wins) / n * 100.0, 1),
            "mean": round(sum(rets) / n, 4),
            "avg_win": round(aw, 3), "avg_loss": round(al, 3),
            "pf": round(gw / abs(gl), 3) if gl < 0 else 0.0}


def classify(key, name):
    c6 = str(key)[-6:]
    nm = str(name or "")
    if c6.startswith(("000", "399")) and str(key)[:2] in ("sh", "sz"):
        return None
    if "ETF" in nm.upper() or "基金" in nm or c6.startswith(("51", "56", "58", "15", "16", "18")):
        return "etf"
    return "stock"


def clean(snaps):
    out = []
    for s in snaps or []:
        try:
            o = float(s.get("open") or 0); h = float(s.get("high") or 0)
            l = float(s.get("low") or 0); c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if c <= 0 or o <= 0 or h <= 0 or l <= 0 or h < l:
            continue
        if out and abs(c / out[-1]["close"] - 1.0) > 0.21:
            continue
        out.append({"date": str(s.get("date") or "")[:10], "open": o, "high": h,
                    "low": l, "close": c})
    return out


def run(start="2023-12-01", end="2026-12-18"):
    from kline import kline_store as KS
    store = KS.load_store() or {}
    acc = {}
    for key, ent in store.items():
        if not isinstance(ent, dict):
            continue
        g = classify(key, ent.get("name"))
        if not g:
            continue
        snaps = clean(ent.get("snaps") or [])
        if len(snaps) < 80:
            continue
        closes = [s["close"] for s in snaps]
        hist = macd_hist(closes)
        K, D, J = kdj_series(snaps)
        ma20 = [sum(closes[max(0, i - 19):i + 1]) / min(20, i + 1) for i in range(len(closes))]
        a = acc.setdefault(g, {
            "base_sell": [], "base_buy": [],
            "etf_kdj_sell": [], "etf_kdj_buy": [],
            "stock_kdj_buy": [],
            "trim_legs": [], "strat": [], "hold": [], "mdd": [], "hmdd": [],
        })
        pos = 1.0
        eq = hold = 1.0
        peak = hpeak = 1.0
        mdd = hmdd = 0.0
        legs = []
        for i in range(40, len(snaps)):
            s = snaps[i]
            if s["date"] < start or s["date"] > end:
                # 仍需推进仓位/净值（区间外也按规则走，只是不统计交易腿）
                pass
            h, hp = hist[i - 1], hist[i - 2]
            state = ("red_to_green" if hp > 0 >= h else
                     ("green_to_red" if hp <= 0 < h else ("red" if h > 0 else "green")))
            j, k, d = J[i - 1], K[i - 1], D[i - 1]
            kd_gold = k > d
            in_win = start <= s["date"] <= end
            rs = leg_ret(s["open"], s["high"], s["low"], s["close"], "sell_first")
            rb = leg_ret(s["open"], s["high"], s["low"], s["close"], "buy_first")
            if in_win:
                if rs is not None:
                    a["base_sell"].append(rs)
                if rb is not None:
                    a["base_buy"].append(rb)
                if g == "etf":
                    sell_ok = ((j >= 80 or kd_gold) if h > 0 else (j <= 20 or not kd_gold))
                    buy_ok = (j <= 20 or kd_gold)
                    if rs is not None and sell_ok:
                        a["etf_kdj_sell"].append(rs)
                    if rb is not None and buy_ok:
                        a["etf_kdj_buy"].append(rb)
                elif g == "stock":
                    if rb is not None and (j <= 15 or k <= 20):
                        a["stock_kdj_buy"].append(rb)
            # MACD 仓位规则（ETF 主测；个股也统计）
            if h > 0:
                tgt = 1.0
            else:
                tgt = 0.3
                if s["close"] < ma20[i]:
                    tgt = 0.0
            if abs(tgt - pos) > 1e-9:
                px = s["open"]
                if tgt < pos:
                    legs.append({"sell": px, "qty": pos - tgt, "date": s["date"]})
                else:
                    need = tgt - pos
                    while need > 1e-9 and legs:
                        lg = next((x for x in legs if "buy" not in x and x["qty"] > 1e-9), None)
                        if not lg:
                            break
                        q = min(need, lg["qty"])
                        if start <= s["date"] <= end:
                            a["trim_legs"].append((lg["sell"] - px) / lg["sell"] * 100 - COST)
                        lg["qty"] -= q
                        if lg["qty"] <= 1e-9:
                            lg["buy"] = px
                        need -= q
                pos = tgt
            if i > 40:
                r = s["close"] / snaps[i - 1]["close"] - 1.0
                eq *= (1.0 + pos * r)
                hold *= (1.0 + r)
                peak = max(peak, eq); mdd = min(mdd, eq / peak - 1.0)
                hpeak = max(hpeak, hold); hmdd = min(hmdd, hold / hpeak - 1.0)
        if start <= snaps[-1]["date"] <= end:
            last = snaps[-1]["close"]
            for lg in legs:
                if "buy" not in lg and lg["qty"] > 1e-9:
                    a["trim_legs"].append((lg["sell"] - last) / lg["sell"] * 100 - COST)
            a["strat"].append((eq - 1.0) * 100)
            a["hold"].append((hold - 1.0) * 100)
            a["mdd"].append(mdd * 100)
            a["hmdd"].append(hmdd * 100)

    def med(xs):
        xs = sorted(xs)
        return round(xs[len(xs) // 2], 2) if xs else 0.0

    out = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "window": {"start": start, "end": end},
           "params": {"entry_pct": ENTRY * 100, "tgt_pct": TGT * 100, "cost_pct": COST},
           "groups": {}}
    for g in ("etf", "stock"):
        a = acc.get(g) or {}
        out["groups"][g] = {
            "base_all": stats((a.get("base_sell") or []) + (a.get("base_buy") or [])),
            "base_sell_first": stats(a.get("base_sell") or []),
            "base_buy_first": stats(a.get("base_buy") or []),
            "etf_kdj_sell_first": stats(a.get("etf_kdj_sell") or []) if g == "etf" else None,
            "etf_kdj_buy_first": stats(a.get("etf_kdj_buy") or []) if g == "etf" else None,
            "stock_kdj_buy_bonus": stats(a.get("stock_kdj_buy") or []) if g == "stock" else None,
            "macd_trim": stats(a.get("trim_legs") or []),
            "macd_position": {
                "n_codes": len(a.get("strat") or []),
                "strat_median_cum": med(a.get("strat") or []),
                "hold_median_cum": med(a.get("hold") or []),
                "strat_median_mdd": med(a.get("mdd") or []),
                "hold_median_mdd": med(a.get("hmdd") or []),
            },
        }
    return out


def _p(name, st):
    if not st:
        return
    print("  %-22s n=%-7d 胜率=%5.1f%% 均值=%+.3f%% PF=%.2f" % (
        name, st["n"], st["win"], st["mean"], st["pf"]))


def main():
    ap = argparse.ArgumentParser(description="近三年做T回测（正确率/盈亏比 + 规则A/B）")
    ap.add_argument("--start", default="2023-12-01")
    ap.add_argument("--end", default="2026-12-18")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    out = run(a.start, a.end)
    for g in ("etf", "stock"):
        d = out["groups"][g]
        print("\n===== %s =====" % g.upper())
        _p("基线·做T(反+正)", d["base_all"])
        _p("基线·反T", d["base_sell_first"])
        _p("基线·正T", d["base_buy_first"])
        if g == "etf":
            _p("KDJ确认·反T", d["etf_kdj_sell_first"])
            _p("KDJ确认·正T", d["etf_kdj_buy_first"])
        else:
            _p("KDJ超卖·正T加成", d["stock_kdj_buy_bonus"])
        _p("MACD降仓·减仓腿", d["macd_trim"])
        mp = d["macd_position"]
        print("  MACD仓位: 策略累计中位=%+.2f%% vs 持有=%+.2f%% | 回撤中位=%.2f%% vs 持有=%.2f%% (n=%d只)" % (
            mp["strat_median_cum"], mp["hold_median_cum"],
            mp["strat_median_mdd"], mp["hold_median_mdd"], mp["n_codes"]))
    if a.json:
        os.makedirs(os.path.dirname(a.json), exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("\n归档 -> %s" % a.json)


if __name__ == "__main__":
    main()
