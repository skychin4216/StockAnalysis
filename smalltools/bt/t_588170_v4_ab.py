# -*- coding: utf-8 -*-
"""588170：外部 v4 打分引擎 vs 已定稿 QMT 1m | A 单档固定 离线 A/B（2026-12-29）。

只做离线对照，不改生产。数据源：
  · 1m：data/minute_history/YYYYMMDD.json（246 日 QMT 真实 1m，同 t_588170_1m5m_ab.load_days）
  · 日线：data/kline_shards（sh588170 + sh000001/sh000688/sz399006 + 同行 sh512480/sz159995）
无未来函数：信号用 T-1 日线指标 + 当日已走完的 1m bar；成交用下一 bar open + 滑点 0.001；
成本按 v4 文档 §0/§12：滑点 0.001、佣金万2.5最低5元、ETF 免印花税。
A 基线同时给「v4 同成本」与「既有保守成本（万1+最低5+卖出万5印花税）」两套以便拆开成本差。
"""
from __future__ import print_function
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import t_588170_1m5m_ab as AB
from kline import kline_store as KS

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_v4_vs_A_ab.json")
DAILY_CODES = ["sh588170", "sh000001", "sh000688", "sz399006", "sh512480", "sz159995"]
W = {
    "BULL":     {"macd": 1.2, "boll": 0.8, "kdj": 0.4, "obv": 1.2, "vol": 1.0, "cost": 1.0, "zone": 1.0},
    "RANGE":    {"macd": 0.5, "boll": 1.5, "kdj": 1.3, "obv": 0.8, "vol": 1.0, "cost": 1.2, "zone": 1.3},
    "SQUEEZE":  {"macd": 0.6, "boll": 1.4, "kdj": 1.0, "obv": 1.0, "vol": 1.2, "cost": 1.3, "zone": 1.2},
    "BEAR":     {"macd": 0.8, "boll": 1.0, "kdj": 0.8, "obv": 1.2, "vol": 1.0, "cost": 0.7, "zone": 1.0},
    "BEAR_HARD":{"macd": 0.5, "boll": 0.5, "kdj": 0.3, "obv": 0.5, "vol": 1.5, "cost": 0.3, "zone": 0.5},
}
SLIP = 0.001
COMM_V4 = 0.00025
MIN_COMM = 5.0


def fee_v4(notional, side):
    return max(MIN_COMM, notional * COMM_V4) + (notional * AB.STAMP_RATE if (side == "S" and AB.STAMP_RATE > 0) else 0.0)


def _ma(xs, n):
    return sum(xs[-n:]) / min(n, len(xs)) if xs else 0.0


def _ema(xs, span):
    a = 2.0 / (span + 1.0)
    out, prev = [], xs[0] if xs else 0.0
    for x in xs:
        prev = a * x + (1 - a) * prev
        out.append(prev)
    return out


def daily_indicators(snaps):
    """纯 Python 实现 v4 §2 指标（MA/BOLL/MACD/KDJ/RSI6/OBV/ATR20）。"""
    c = [float(r.get("close") or 0) for r in snaps]
    h = [float(r.get("high") or 0) for r in snaps]
    l = [float(r.get("low") or 0) for r in snaps]
    v = [float(r.get("volume") or 0) for r in snaps]
    amt = [float(snaps[i].get("amount") or 0) or v[i] * c[i] for i in range(len(c))]
    n = len(c)
    rows = []
    obv = 0.0
    e12, e26, edea = _ema(c, 12), _ema(c, 26), None
    dea_in = []
    for i in range(n):
        delta = c[i] - (c[i - 1] if i > 0 else c[i])
        obv += (1 if delta > 0 else (-1 if delta < 0 else 0)) * v[i]
        dea_in.append(2 * (e12[i] - e26[i]))
        edea = (dea_in[i] if edea is None else (2.0 / 10.0) * dea_in[i] + 0.8 * edea)
        mid = _ma(c[:i + 1], 20)
        var = sum((x - mid) ** 2 for x in c[max(0, i - 19):i + 1]) / min(20, i + 1)
        std = math.sqrt(max(0.0, var))
        up, dn = mid + 2 * std, mid - 2 * std
        bw = (up - dn) / mid if mid > 0 else 0.0
        low9 = min(l[max(0, i - 8):i + 1])
        high9 = max(h[max(0, i - 8):i + 1])
        rsv = (c[i] - low9) / (high9 - low9 + 1e-9) * 100
        K = (1.0 / 3.0) * rsv + (2.0 / 3.0) * (rows[-1]["K"] if rows else 50.0)
        D = (1.0 / 3.0) * K + (2.0 / 3.0) * (rows[-1]["D"] if rows else 50.0)
        tr = max(h[i] - l[i], abs(h[i] - c[i - 1]) if i > 0 else 0, abs(l[i] - c[i - 1]) if i > 0 else 0)
        trs = [r["tr"] for r in rows[-19:]] + [tr]
        rows.append({
            "i": i, "date": str(snaps[i].get("date") or "")[:10], "close": c[i], "open": float(snaps[i].get("open") or 0),
            "high": h[i], "low": l[i], "volume": v[i], "amount": amt[i], "tr": tr,
            "ma5": _ma(c[:i + 1], 5), "ma10": _ma(c[:i + 1], 10),
            "ma20": mid, "ma60": _ma(c[:i + 1], 60),
            "up": up, "dn": dn, "bw": bw,
            "diff": e12[i] - e26[i], "dea": edea, "macd": 2 * (dea_in[i] - edea),
            "K": K, "D": D, "J": 3 * K - 2 * D,
            "obv": obv, "obv_ma5": _ma([r["obv"] for r in rows[-4:]] + [obv], 5),
            "obv_ma20": _ma([r["obv"] for r in rows[-19:]] + [obv], 20),
            "atr20": sum(trs) / len(trs),
        })
    return rows


def build_zones(daily, lookback=10):
    zones = []
    closes = [r["close"] for r in daily]
    for i in range(1, lookback + 1):
        sub = closes[:max(0, len(closes) - i + 1)]
        if len(sub) < 20:
            continue
        mid = _ma(sub, 20)
        std = math.sqrt(sum((x - mid) ** 2 for x in sub[-20:]) / 20)
        zones.append((mid - 2 * std, 1.0 / i, "BOLL_LOW_D%d" % i))
        zones.append((mid, 1.0 / i, "BOLL_MID_D%d" % i))
    for nn in (3, 5, 10, 20):
        zones.append((min(r["low"] for r in daily[-nn:]), 1.0, "LOW_%d" % nn))
    atr = daily[-1]["atr20"] or 0.001
    zones.sort(key=lambda x: x[0])
    merged = []
    for p, w, tag in zones:
        if merged and p - merged[-1]["p"] < 0.3 * atr:
            m = merged[-1]
            mw = m["w"] + w
            m["p"] = (m["p"] * m["w"] + p * w) / mw
            m["w"] = mw
            m["tags"].append(tag)
        else:
            merged.append({"p": p, "w": w, "tags": [tag]})
    price = closes[-1]
    below = sorted([m for m in merged if m["p"] < price], key=lambda x: -x["p"])
    above = sorted([m for m in merged if m["p"] >= price], key=lambda x: x["p"])
    return {"supports": below[:3], "resists": above[:3], "all": merged}


def estimate_cost(daily, days=20, bins=80):
    sub = daily[-days:]
    prices, weights = [], []
    for r in sub:
        typ = (r["high"] + r["low"] + 2 * r["close"]) / 4.0
        vol = r["amount"] / typ if typ > 0 else r["volume"]
        lo, hi = r["low"], r["high"]
        if hi <= lo:
            continue
        step = (hi - lo) / 5.0
        for k in range(5):
            prices.append(lo + k * step)
            weights.append(vol / 5.0)
    if not weights or sum(weights) <= 0:
        p = sub[-1]["close"]
        return {"avg": p, "peak": p, "lower": p, "upper": p}
    lo, hi = min(prices), max(prices) + 1e-9
    hist = [0.0] * bins
    for p, w in zip(prices, weights):
        hist[min(bins - 1, int((p - lo) / (hi - lo) * bins))] += w
    tot = sum(hist)
    cum = 0.0
    q30 = q50 = q70 = lo
    for k, x in enumerate(hist):
        cum += x
        px = lo + (k + 0.5) * (hi - lo) / bins
        if q30 == lo and cum >= 0.30 * tot: q30 = px
        if q50 == lo and cum >= 0.50 * tot: q50 = px
        if q70 == lo and cum >= 0.70 * tot: q70 = px
    return {"avg": q50, "peak": lo + hist.index(max(hist)) * (hi - lo) / bins, "lower": q30, "upper": q70}


def market_regime(daily, sh, peers):
    c, ma20, ma60 = daily[-1]["close"], daily[-1]["ma20"], daily[-1]["ma60"]
    slope20 = (ma20 / daily[-6]["ma20"] - 1) * 100 if len(daily) > 6 and daily[-6]["ma20"] > 0 else 0.0
    if c > ma20 > ma60 and slope20 > 0.5: trend = "BULL"
    elif c < ma20 < ma60 and slope20 < -0.5: trend = "BEAR"
    else: trend = "RANGE"
    bw_pct = sum(1 for r in daily[-60:] if r["bw"] < daily[-1]["bw"]) / max(1, len(daily[-60:]))
    idx_ok = (sh[-1]["close"] > sh[-1]["ma20"] and
              (sh[-1]["close"] / sh[-6]["close"] - 1) * 100 > -1.5 if len(sh) > 6 and sh[-6]["close"] > 0 else False)
    peer_ok = (sum(1 for p in peers if p[-1]["close"] > p[-1]["ma20"]) / len(peers)) > 0.5 if peers else False
    r1 = c / daily[-2]["close"] - 1 if len(daily) > 1 and daily[-2]["close"] > 0 else 0.0
    r3 = c / daily[-4]["close"] - 1 if len(daily) > 4 and daily[-4]["close"] > 0 else 0.0
    hard = (r1 <= -0.03) or (r3 <= -0.07)
    if trend == "BEAR" and (hard or not idx_ok): regime = "BEAR_HARD"
    elif trend == "BEAR": regime = "BEAR"
    elif trend == "BULL" and idx_ok: regime = "BULL"
    elif bw_pct < 0.20: regime = "SQUEEZE"
    else: regime = "RANGE"
    return regime


def hierarchy(snap, sh, star, chi, peers, regime):
    sh_ok = sh[-1]["close"] > sh[-1]["ma20"] and sh[-1]["sh5"] > -1.5
    star_ok = (star[-1]["close"] / star[-2]["close"] - 1) * 100 > -1.5 if len(star) > 1 else False
    chi_ok = (chi[-1]["close"] / chi[-2]["close"] - 1) * 100 > -2.0 if len(chi) > 1 else False
    big_ok = sh_ok and (star_ok or chi_ok)
    pr = [(p[-1]["close"] / p[-2]["close"] - 1) * 100 for p in peers if len(p) > 1 and p[-2]["close"] > 0]
    peer_ok = (sum(pr) / len(pr) > -2.0 and
               sum(1 for p in peers if p[-1]["close"] > p[-1]["ma20"]) >= len(peers) // 2) if pr else False
    rs = (snap["c"] / snap["preclose"] - 1 - snap["sh30m"]) if snap["preclose"] > 0 else 0.0
    if (not big_ok) and regime in ("BULL", "RANGE", "SQUEEZE"): return "NO_BUY", rs
    if not peer_ok: return "NO_BUY", rs
    if big_ok and peer_ok and rs >= 0: return "OK", rs
    return "NEUTRAL", rs


def tick_features(bars, cum_amt_by_hhmm, hhmm, zones, ind, day):
    hist = [cum_amt_by_hhmm.get(d, {}).get(hhmm, 0) for d in sorted(cum_amt_by_hhmm)[-6:-1]]
    hist = [x for x in hist if x > 0]
    arr = cum_amt_by_hhmm.get(day, {}).get(hhmm, 0) / (sum(hist) / len(hist) + 1e-9) if hist else 1.0
    v5 = []
    for k in range(0, len(bars), 5):
        chunk = bars[k:k + 5]
        v5.append({"c": chunk[-1]["c"], "v": sum(x["v"] for x in chunk)})
    up_v = [x["v"] for i, x in enumerate(v5) if i > 0 and x["c"] > v5[i - 1]["c"]]
    dn_v = [x["v"] for i, x in enumerate(v5) if i > 0 and x["c"] < v5[i - 1]["c"]]
    up_m = sum(up_v) / len(up_v) if up_v else 0.0
    dn_m = sum(dn_v) / len(dn_v) if dn_v else 0.0
    down_shrink = dn_m < up_m * 0.8
    no_new_low = (min(x["l"] for x in bars[-15:]) >=
                  min(x["l"] for x in bars[-30:-15]) * 0.998 if len(bars) >= 30 else True)
    vwap = sum(x["c"] * x["v"] for x in bars) / max(1e-9, sum(x["v"] for x in bars))
    price = bars[-1]["c"]
    res = zones["resists"][0]["p"] if zones["resists"] else 0
    breakout = ((price > ind["up"] * 1.002 or (res > 0 and price > res * 1.002))
                and arr > 1.5 and price > vwap)
    return {"amt_rate": arr, "down_shrink": down_shrink, "no_new_low": no_new_low,
            "breakout": breakout, "vwap_dev": (price - vwap) / vwap if vwap > 0 else 0.0}


def score_v4(regime, ind, prev, level, cost, zones, tf, price, time_str, t_cnt):
    w = W[regime]
    s = 0.0
    if regime in ("RANGE", "SQUEEZE"):
        if price < ind["dn"] * 1.005 and tf["no_new_low"]: s += 2.5 * w["boll"]
        if price > ind["up"] * 0.995: s -= 2.0 * w["boll"]
    elif price < ind["dn"]:
        s += 1.5 * w["boll"]
    if ind["macd"] > 0 and ind["diff"] > ind["dea"] and ind["diff"] > 0: s += 2.0 * w["macd"]
    if ind["macd"] < 0 and ind["diff"] < ind["dea"] and ind["diff"] < 0: s -= 1.5 * w["macd"]
    if regime == "BEAR" and ind["macd"] < 0 and ind["macd"] > prev["macd"]: s += 1.0 * w["macd"]
    if ind["J"] < 10 and ind["K"] > ind["D"]: s += 1.5 * w["kdj"]
    if ind["J"] > 90 and ind["K"] < ind["D"]: s -= 1.5 * w["kdj"]
    if ind["obv"] > ind["obv_ma5"] and ind["obv_ma5"] > ind["obv_ma20"]: s += 1.5 * w["obv"]
    if price < prev["close"] and ind["obv"] > prev["obv"]: s += 1.5 * w["obv"]
    if tf["amt_rate"] < 0.7 and tf["no_new_low"]: s += 1.5 * w["vol"]
    if tf["amt_rate"] > 1.8 and tf["vwap_dev"] > 0: s += 1.0 * w["vol"]
    if zones["supports"]:
        s1 = zones["supports"][0]["p"]
        if abs(price - s1) / s1 < 0.005 and tf["no_new_low"]: s += 2.5 * w["zone"]
        if price < s1 * 0.995 and tf["amt_rate"] > 1.5: s -= 2.0 * w["zone"]
    if tf["breakout"]: s += 2.5
    if price < cost["lower"] and regime != "BEAR_HARD": s += 1.5 * w["cost"]
    if cost["peak"] > 0 and abs(price - cost["peak"]) / cost["peak"] < 0.02: s += 0.5 * w["cost"]
    if price > cost["upper"] and regime in ("BEAR", "BEAR_HARD"): s -= 1.0 * w["cost"]
    if level == "OK": s += 1.5
    if level == "NO_BUY": s -= 3.0
    if time_str >= "14:30" and s < 6: s -= 1.0
    if t_cnt >= 1: s -= 1.2
    return s


def run_v4(days, daily, sh_d, star_d, chi_d, peers_d, qty=40000,
           open_thr=7.0, t_stop=0.015, tp1_pct=0.010, tp2_pct=0.020,
           max_t_per_day=2, order_ttl=45, order_dev=0.003, ignore_level=False):
    day_list = sorted(days)
    cum_amt = {}
    for d in day_list:
        acc = 0.0
        by_hhmm = {}
        for b in days[d]:
            acc += b["v"] * b["c"]
            by_hhmm[b["hhmm"]] = acc
        cum_amt[d] = by_hhmm
    trades, cancels, regimes_seen, scores = [], 0, {}, []
    levels_seen, ge_thr = {}, 0
    for di, day in enumerate(day_list):
        bars = [b for b in days[day] if 931 <= b["hhmm"] <= 1500]
        if len(bars) < 30:
            continue
        day_iso = "%s-%s-%s" % (day[:4], day[4:6], day[6:8])
        prev_close = bars[0]["o"]
        if di > 0:
            pb = [b for b in days[day_list[di - 1]] if b["hhmm"] <= 1500]
            prev_close = pb[-1]["c"] if pb else bars[0]["o"]
        d_idx = next((k for k in range(len(daily) - 1, -1, -1) if daily[k]["date"] < day_iso), -1)
        if d_idx < 60:
            continue
        d_now = daily[:d_idx + 1]
        sh_now = [r for r in sh_d if r["date"] < day_iso]
        star_now = [r for r in star_d if r["date"] < day_iso]
        chi_now = [r for r in chi_d if r["date"] < day_iso]
        peers_now = [[r for r in p if r["date"] < day_iso] for p in peers_d]
        if len(sh_now) < 7 or len(star_now) < 2 or len(chi_now) < 2 or any(len(p) < 2 for p in peers_now):
            continue
        for p in sh_now:
            p["sh5"] = (p["close"] / sh_now[-6]["close"] - 1) * 100 if sh_now[-6]["close"] > 0 else 0.0
        regime = market_regime(d_now, sh_now, peers_now)
        regimes_seen[regime] = regimes_seen.get(regime, 0) + 1
        zones = build_zones(d_now)
        cost = estimate_cost(d_now)
        ind, prev_ind = d_now[-1], d_now[-2]
        sh30m = 0.0
        t_cnt, t_qty, t_px, stop, tp1, tp2, tp1_done = 0, 0, 0.0, 0.0, 0.0, 0.0, False
        pending = None       # {"place_i", "px", "qty"}
        for bi in range(1, len(bars)):
            b = bars[bi]
            hhmm = b["hhmm"]
            # 挂单成交判定（下一 bar open + 滑点）
            if pending and b["o"] <= pending["px"]:
                t_px = round(pending["px"] + SLIP, 4)
                t_qty = pending["qty"]
                stop, tp1, tp2 = t_px * (1 - t_stop), t_px * (1 + tp1_pct), t_px * (1 + tp2_pct)
                tp1_done = False
                pending = None
            elif pending:
                if bi - pending["place_i"] >= order_ttl or abs(b["c"] - pending["px"]) / pending["px"] > order_dev:
                    cancels += 1
                    pending = None
            # 持仓 T 仓退出
            if t_qty > 0:
                if hhmm >= 1445 or b["l"] <= stop:
                    exit_px = min(b["o"], stop) if b["l"] <= stop else b["c"]
                    trades.append(_v4_trade(day, "B", t_px, exit_px, t_qty, "STOP" if b["l"] <= stop else "EOD"))
                    t_qty = 0
                elif b["h"] >= tp2:
                    trades.append(_v4_trade(day, "B", t_px, tp2, t_qty, "TP2"))
                    t_qty = 0
                elif b["h"] >= tp1 and not tp1_done:
                    half = t_qty // 2 // 100 * 100
                    if half > 0:
                        trades.append(_v4_trade(day, "B", t_px, tp1, half, "TP1"))
                        t_qty -= half
                    tp1_done = True
                continue
            if pending or regime == "BEAR_HARD" or t_cnt >= max_t_per_day or hhmm >= 1440 or hhmm < 931:
                continue
            snap = {"c": b["c"], "preclose": prev_close, "sh30m": sh30m}
            level, rs = hierarchy(snap, sh_now, star_now, chi_now, peers_now, regime)
            levels_seen[level] = levels_seen.get(level, 0) + 1
            tf = tick_features(bars[:bi + 1], cum_amt, hhmm, zones, ind, day)
            s = score_v4(regime, ind, prev_ind, level, cost, zones, tf,
                         b["c"], "%02d:%02d" % (hhmm // 100, hhmm % 100), t_cnt)
            scores.append(s)
            if s >= open_thr and level != "NO_BUY":
                ge_thr += 1
            if s >= open_thr and (ignore_level or level != "NO_BUY"):
                px = round(b["c"] + SLIP, 4)
                pending = {"place_i": bi, "px": px, "qty": qty}
                t_cnt += 1
    return AB._summary(trades, {"cancels": cancels, "regimes": regimes_seen,
                                "levels": levels_seen, "ge_thr": ge_thr,
                                "score_mean": round(sum(scores) / len(scores), 2) if scores else 0.0,
                                "score_max": round(max(scores), 2) if scores else 0.0})


def _v4_trade(day, side, entry, exit_px, qty, tag):
    net = (exit_px - entry) * qty - fee_v4(entry * qty, "B") - fee_v4(exit_px * qty, "S")
    return {"day": day, "side": side, "net": round(net, 2), "is": 0.0,
            "complete": True, "qty": qty, "cancel": 0, "tag": tag}


def halves(days, fn):
    ds = sorted(days)
    mid = len(ds) // 2
    return fn({k: days[k] for k in ds[:mid]}), fn({k: days[k] for k in ds[mid:]})


def main():
    ap = argparse.ArgumentParser(description="588170 v4 打分 vs A 单档固定离线 A/B")
    ap.add_argument("--qty", type=int, default=40000)
    a = ap.parse_args()
    days = AB.load_days(AB.H1, 100)
    st = KS.load_store_for(DAILY_CODES)
    daily = daily_indicators((st.get("sh588170") or {}).get("snaps") or [])
    sh_d = daily_indicators((st.get("sh000001") or {}).get("snaps") or [])
    star_d = daily_indicators((st.get("sh000688") or {}).get("snaps") or [])
    chi_d = daily_indicators((st.get("sz399006") or {}).get("snaps") or [])
    peers_d = [daily_indicators((st.get(c) or {}).get("snaps") or [])
               for c in ("sh512480", "sz159995") if (st.get(c) or {}).get("snaps")]
    print("days=%d daily=%d peers=%d" % (len(days), len(daily), len(peers_d)))

    # A 基线同成本（v4 成本：佣金万2.5最低5元/免印花；A 挂单价已含 0.3% 折价，不再重复扣滑点）
    old_rate, old_stamp = AB.COMM_RATE, AB.STAMP_RATE
    AB.COMM_RATE, AB.STAMP_RATE = COMM_V4, 0.0
    a_same = AB.run_baseline(days, a.qty, 0.003, 0.006)
    AB.COMM_RATE, AB.STAMP_RATE = old_rate, old_stamp   # 还原既有保守成本
    a_prod = AB.run_baseline(days, a.qty, 0.003, 0.006)

    grid = []
    for thr in (6.0, 7.0, 8.0):
        for stop, tp1, tp2 in ((0.015, 0.010, 0.020), (0.010, 0.006, 0.012), (0.020, 0.010, 0.020)):
            for max_n in (1, 2):
                r = run_v4(days, daily, sh_d, star_d, chi_d, peers_d, qty=a.qty,
                           open_thr=thr, t_stop=stop, tp1_pct=tp1, tp2_pct=tp2, max_t_per_day=max_n)
                grid.append({"thr": thr, "stop": stop, "tp1": tp1, "tp2": tp2,
                             "max_n": max_n, "ignore_level": False, **r})
    # 附加对照：去掉层级闸、只裸用 v4 打分（确认高分是否本身有 edge）
    for thr in (4.0, 5.0, 6.0):
        for stop, tp1, tp2 in ((0.015, 0.010, 0.020), (0.010, 0.006, 0.012)):
            r = run_v4(days, daily, sh_d, star_d, chi_d, peers_d, qty=a.qty,
                       open_thr=thr, t_stop=stop, tp1_pct=tp1, tp2_pct=tp2,
                       max_t_per_day=1, ignore_level=True)
            grid.append({"thr": thr, "stop": stop, "tp1": tp1, "tp2": tp2,
                         "max_n": 1, "ignore_level": True, **r})
    documented = [x for x in grid if not x["ignore_level"]]
    bare = [x for x in grid if x["ignore_level"]]
    best = documented[0]
    best_bare = bare[0] if bare else {}
    h1, h2 = halves(days, lambda d: run_v4(d, daily, sh_d, star_d, chi_d, peers_d, qty=a.qty,
                                           open_thr=best_bare["thr"], t_stop=best_bare["stop"],
                                           tp1_pct=best_bare["tp1"], tp2_pct=best_bare["tp2"],
                                           max_t_per_day=1, ignore_level=True)) if best_bare else ({}, {})
    out = {
        "ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S"), "days": len(days), "qty": a.qty,
        "cost": "v4: 滑点0.001/佣金万2.5最低5元/ETF免印花；A_prod=万1+最低5+卖出万5印花税",
        "A_same_cost": a_same, "A_prod_cost": a_prod,
        "v4_documented_best": best, "v4_bare_best": best_bare,
        "v4_bare_best_halves": {"is": h1, "oos": h2},
        "v4_grid_top10": [{k: x[k] for k in ("thr","stop","tp1","tp2","max_n","ignore_level","n","win_rate","net","pf","max_dd","cancels")}
                          for x in grid[:10]],
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("A同成本:", {k: a_same[k] for k in ("n","win_rate","net","pf","max_dd")})
    print("A生产成本:", {k: a_prod[k] for k in ("n","win_rate","net","pf","max_dd")})
    print("v4文档口径最佳:", {k: best[k] for k in ("n","win_rate","net","pf","max_dd","levels","score_max")})
    print("v4裸打分最佳:", {k: best_bare[k] for k in ("thr","stop","tp1","n","win_rate","net","pf","max_dd","cancels")})
    for x in grid[:5]:
        print("v4 thr=%.1f stop=%.3f tp1=%.3f tp2=%.3f max=%d | n=%d 胜%.1f%% 净%.0f PF=%.2f DD=%.0f 撤单%d"
              % (x["thr"], x["stop"], x["tp1"], x["tp2"], x["max_n"],
                 x["n"], x["win_rate"], x["net"], x["pf"], x["max_dd"], x["cancels"]))
    print("saved:", OUT)


if __name__ == "__main__":
    main()
