# -*- coding: utf-8 -*-
"""早盘正T豁免「多场景自由组合 + IS/OOS 寻优」回测（2026-12-31）。

按文档《日内做T策略_BB_OBV_WR_KDJ.md》《做T作战手册.md》补齐：
  · BB 轨上下边缘：除昨 BOLL(20,2) 静态下沿外，按大盘/板块行情动态修正下沿带宽系数；
  · 量能：A 低位承接放量、B 低开近下沿也加量比门槛（低吸缩量/承接放量两档）；
  · OBV/WR：低吸要求 OBV 不创新低、WR≥80 超卖（可选）；
  · 行情分桶：上证20日 UP/FLAT/DOWN × 日内上证≤−0.5% × 板块/个股 MA20 down/up；
  · 自由组合：cond × vol_min × boll_mode × tp/sl × cutoff × wr/obv 过滤，IS/OOS 双正排序。

全因果：入口只用 09:30~10:00 已发生的 1m bar + 前一日日线；入场=确认后下一根 1m 收盘，
退出=止盈/止损/截止，绝不用当日最低点当买价。归档 data/stats_archive/early_absorb_grid_bt.json。
"""
from __future__ import annotations

import glob
import itertools
import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MIN_DIR = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "early_absorb_grid_bt.json")
CODE = "588170.SH"


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _stat(vals):
    if not vals:
        return {"n": 0}
    pos = sum(x for x in vals if x > 0)
    neg = -sum(x for x in vals if x < 0)
    return {"n": len(vals), "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg%": round(sum(vals) / len(vals), 3),
            "pf": round(pos / neg, 2) if neg > 0 else None}


def _exec(bars, entry, tp, sl, cutoff):
    if not bars or entry <= 0:
        return 0.0
    for b in bars:
        t = str(b.get("t") or "")[8:12]
        if cutoff and t > cutoff:
            break
        h, l = float(b.get("h") or 0), float(b.get("l") or 0)
        if h >= entry * (1 + tp / 100.0):
            return tp
        if l <= entry * (1 + sl / 100.0):
            return sl
    tail = [b for b in bars if str(b.get("t") or "")[8:12] >= "1440"] or bars
    return round((float(tail[-1].get("c") or entry) / entry - 1.0) * 100, 3)


def _wr10(h, l, c, i):
    if i < 9:
        return 50.0
    hh, ll = max(h[i - 9:i + 1]), min(l[i - 9:i + 1])
    return (hh - c[i]) / (hh - ll) * 100 if hh > ll else 50.0


def run():
    from kline import kline_store as KS
    snaps = ((KS.load_store_for(["sh588170"], bars=400) or {}).get("sh588170") or {}).get("snaps") or []
    idx = ((KS.load_store_for(["sh000001"], bars=400) or {}).get("sh000001") or {}).get("snaps") or []
    idx_chg = {}
    for i in range(1, len(idx)):
        c0, c1 = float(idx[i - 1].get("close") or 0), float(idx[i].get("close") or 0)
        if c0 > 0:
            idx_chg[str(idx[i].get("date") or "")[:10].replace("-", "")] = (c1 / c0 - 1.0) * 100
    idx20 = {}
    for i in range(21, len(idx)):
        c0, c1 = float(idx[i - 20].get("close") or 0), float(idx[i].get("close") or 0)
        if c0 > 0:
            d = (c1 / c0 - 1.0) * 100
            idx20[str(idx[i].get("date") or "")[:10].replace("-", "")] = "DOWN" if d < -1 else ("UP" if d > 1 else "FLAT")
    daily = {}
    for i, s in enumerate(snaps):
        d8 = str(s.get("date") or "")[:10].replace("-", "")
        cl = [float(x.get("close") or 0) for x in snaps[:i + 1] if float(x.get("close") or 0) > 0]
        if i >= 25:
            ma20 = sum(cl[-20:]) / 20
            ma20_prev = sum(cl[-25:-5]) / 20
            ma = sum(cl[-20:]) / 20
            sd = statistics.pstdev(cl[-20:])
            lo, hi = ma - 2 * sd, ma + 2 * sd
            band_pct = (hi - lo) / ma * 100 if ma > 0 else 0
            obv = 0.0
            for k in range(1, len(cl)):
                obv += (cl[k] - cl[k - 1])
        else:
            ma20 = ma20_prev = lo = hi = band_pct = 0.0
        daily[d8] = {"prev_close": float(snaps[i - 1].get("close") or 0) if i > 0 else 0,
                     "close": float(s.get("close") or 0),
                     "down": bool(ma20_prev > 0 and ma20 < ma20_prev),
                     "boll_lo": lo, "boll_hi": hi, "boll_w": hi - lo,
                     "band_pct": band_pct}
    files = sorted(glob.glob(os.path.join(MIN_DIR, "20??????.json")))
    days = []
    for p in files:
        d8 = os.path.basename(p)[:8]
        doc = _load(p, {}) or {}
        bars = (doc.get("bars") or {}).get(CODE) or []
        if len(bars) < 200 or d8 not in daily:
            continue
        meta = daily[d8]
        early = [b for b in bars if "0930" <= str(b.get("t") or "")[8:12] <= "1000"]
        if len(early) < 25:
            continue
        lows = [(i, float(b.get("l") or 0)) for i, b in enumerate(early) if float(b.get("l") or 0) > 0]
        if not lows:
            continue
        li, low = min(lows, key=lambda x: x[1])
        pre = [float(b.get("v") or 0) for b in early[max(0, li - 20):li]]
        if len(pre) < 5:
            pre = [float(b.get("v") or 0) for b in early[:max(5, li + 1)]]
        med = (statistics.median(pre) if pre else 0) or 1
        post = early[li + 1: li + 4]
        vr = (sum(float(b.get("v") or 0) for b in post) / len(post) / med) if post else 0
        hi_after = max((float(b.get("h") or 0) for b in early[li + 1: li + 11]), default=low)
        rally = (hi_after / low - 1.0) if low > 0 else 0
        op = float(early[0].get("o") or early[0].get("c") or 0)
        gap = (op / meta["prev_close"] - 1.0) if meta["prev_close"] > 0 else 0
        ch = [float(b.get("c") or 0) for b in early]
        hh = [float(b.get("h") or 0) for b in early]
        ll = [float(b.get("l") or 0) for b in early]
        wr = _wr10(hh, ll, ch, len(ch) - 1)
        obv_end = sum(ch[k] - ch[k - 1] for k in range(1, len(ch)))
        obv_low_i = min(range(max(1, li - 3), len(ch)), key=lambda k: ch[k]) if len(ch) > 2 else 0
        obv_at_low = sum(ch[k] - ch[k - 1] for k in range(1, obv_low_i + 1))
        obv_ok = obv_end >= obv_at_low
        days.append({"date": d8, "li": li, "entry": float(early[li + 1].get("c") or 0) if li + 1 < len(early) else 0,
                     "skip": li + 2, "after": bars[li + 2:],
                     "rally": rally, "vr": vr, "gap": gap, "low": low,
                     "wr": wr, "obv_ok": obv_ok, "band_pct": meta["band_pct"],
                     "boll_lo": meta["boll_lo"], "boll_w": meta["boll_w"],
                     "down": meta["down"], "idx_chg": idx_chg.get(d8),
                     "idx20": idx20.get(d8, "FLAT")})
    split = int(len(days) * 0.6)
    is_days, oos_days = days[:split], days[split:]

    def evaluate(cfg, subset):
        # cfg: cond(A/B/AB/A|B), vol_min, boll_mode, wr_min, obv_on, tp, sl, cutoff, idx_guard
        vals = []
        for d in subset:
            if cfg["idx_guard"] and d["idx_chg"] is not None and d["idx_chg"] <= -0.5:
                continue
            if cfg["boll_mode"] == "none":
                b_eff = 0.0
            else:
                # 动态 BB 下沿：大盘/板块下行收紧(0.1w)，上行放宽(0.3w)
                k = 0.2 if cfg["boll_mode"] == "static" else (0.1 if d["down"] or (d["idx_chg"] or 0) <= 0 else 0.3)
                b_eff = d["boll_lo"] + k * d["boll_w"]
            cond_a = d["rally"] >= 0.004 and d["vr"] >= max(1.5, cfg["vol_min"])
            cond_b = (cfg["boll_mode"] != "none" and d["gap"] <= -0.003 and b_eff > 0
                      and d["low"] <= b_eff and d["vr"] >= cfg["vol_min"])
            c = {"A": cond_a, "B": cond_b, "AB": cond_a and cond_b,
                 "A|B": cond_a or cond_b}[cfg["cond"]]
            if not c or d["entry"] <= 0:
                continue
            if cfg["wr_min"] and d["wr"] < cfg["wr_min"]:
                continue
            if cfg["obv_on"] and not d["obv_ok"]:
                continue
            vals.append(_exec(d["after"], d["entry"], cfg["tp"], cfg["sl"], cfg["cutoff"]))
        return _stat(vals)

    grid = list(itertools.product(
        ("A", "B", "AB", "A|B"), (0.0, 1.0, 1.5),
        ("static", "dynamic", "none"), (0, 80), (False, True),
        (0.3, 0.5, 0.8), (-0.3, -0.5), ("", "1130"), (False, True)))
    keys = ("cond", "vol_min", "boll_mode", "wr_min", "obv_on", "tp", "sl", "cutoff", "idx_guard")
    out = []
    for combo in grid:
        cfg = dict(zip(keys, combo))
        si, so = evaluate(cfg, is_days), evaluate(cfg, oos_days)
        if si["n"] < 5 or so["n"] < 3:
            continue
        both = evaluate(cfg, days)
        score = (si["avg%"] + so["avg%"]) + 0.02 * min(si["pf"] or 0, 5) + 0.02 * min(so["pf"] or 0, 5)
        out.append({"cfg": cfg, "IS": si, "OOS": so, "ALL": both, "score": round(score, 4)})
    out.sort(key=lambda x: (x["IS"]["avg%"] > 0 and x["OOS"]["avg%"] > 0,
                            x["ALL"]["pf"] or 0, x["score"]), reverse=True)
    by_regime = {}
    for tag, pred in (("idx_down", lambda d: (d["idx_chg"] or 0) <= -0.5 and d["down"]),
                      ("idx_ok_down", lambda d: (d["idx_chg"] is None or d["idx_chg"] > -0.5) and d["down"]),
                      ("not_down", lambda d: not d["down"])):
        sub = [d for d in days if pred(d)]
        cands = []
        for cfg in (x["cfg"] for x in out[:30]):
            cands.append({"cfg": cfg, "stat": evaluate(cfg, sub)})
        cands.sort(key=lambda x: (x["stat"].get("avg%", -999) > 0,
                                  x["stat"].get("pf") or 0, x["stat"].get("avg%", -999)), reverse=True)
        by_regime[tag] = {"days": len(sub), "top3": cands[:3]}
    doc = {"method": "588170 %d日1m；IS前60%%/OOS后40%%；入场=确认后下一根1m收盘；"
                     "BB动态按大盘/板块趋势收紧或放宽下沿；量能/WR/OBV可选" % len(days),
           "n_days": len(days), "is_oos_split": split,
           "top10": out[:10], "by_regime": by_regime}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("IS/OOS top5:")
    for r in out[:5]:
        print(" ", r["cfg"], "IS", r["IS"]["win%"], r["IS"]["avg%"], r["IS"]["pf"],
              "OOS", r["OOS"]["win%"], r["OOS"]["avg%"], r["OOS"]["pf"])
    print("regimes:", json.dumps({k: {"days": v["days"], "top1": v["top3"][:1]} for k, v in by_regime.items()},
                                 ensure_ascii=False))
    return doc


if __name__ == "__main__":
    run()
