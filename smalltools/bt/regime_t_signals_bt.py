# -*- coding: utf-8 -*-
"""三区间（震荡/上涨/下跌）做T信号文档口径验证（2026-12-31）。

按 t/regime_t_signals.judge 的 as-of 日线分桶，统计 588170 248 日 1m：
  · UP    只正T：早盘支撑低吸 → +0.8% 止盈/-0.5% 止损/14:45
  · OSC   正/反T：同口径正T + 反T（14:00 高抛 → 14:45 买回差价）
  · DOWN  只反T高抛；正T仅在 early_absorb 承接确认时豁免（tp0.8/sl-0.5）
  · STOP  BB带宽>8%且扩张 → 停做
归档 data/stats_archive/regime_t_signals_bt.json。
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

MIN_DIR = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "regime_t_signals_bt.json")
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


def _exec(bars, entry, tp=0.8, sl=-0.5):
    if not bars or entry <= 0:
        return 0.0
    for b in bars:
        h, l = float(b.get("h") or 0), float(b.get("l") or 0)
        if h >= entry * (1 + tp / 100.0):
            return tp
        if l <= entry * (1 + sl / 100.0):
            return sl
    return round((float(bars[-1].get("c") or entry) / entry - 1.0) * 100, 3)


def run():
    from kline import kline_store as KS
    from t import regime_t_signals as RS
    from t import early_absorb as EA
    d = KS.load_store_for(["sh588170", "sh000001"], bars=400)
    sn = d["sh588170"]["snaps"]
    ix = d["sh000001"]["snaps"]
    by_date = {}
    for i, s in enumerate(sn):
        d8 = str(s.get("date") or "")[:10].replace("-", "")
        idx_asof = ix[:max(0, i)]
        idx_dev = ((float(idx_asof[-1]["close"]) / float(idx_asof[-21]["close"]) - 1.0) * 100
                   if len(idx_asof) >= 21 else None)
        by_date[d8] = RS.judge("588170", snaps=sn[:i + 1], idx_dev=idx_dev)
    out = {}
    for p in sorted(glob.glob(os.path.join(MIN_DIR, "20??????.json"))):
        d8 = os.path.basename(p)[:8]
        r = by_date.get(d8)
        if not r:
            continue
        bars = (_load(p, {}) or {}).get("bars") or {}
        b = bars.get(CODE) or []
        if len(b) < 200:
            continue
        reg = r["regime"]
        rec = out.setdefault(reg, {"days": 0, "fwd_buy": [], "early_exempt": [], "reverse_t": []})
        rec["days"] += 1
        # 10:00 后常规正T（低吸 VWAP 下方首根）
        cv = cpv = 0.0
        for x in b:
            cv += float(x.get("v") or 0)
            cpv += float(x.get("c") or 0) * float(x.get("v") or 0)
        vwap = cpv / cv if cv > 0 else 0
        aft = [x for x in b if "1000" <= str(x.get("t") or "")[8:12]]
        if aft and vwap > 0:
            ent = next((float(x.get("c") or 0) for x in aft if 0 < float(x.get("c") or 0) <= vwap * 1.001), 0)
            if ent > 0:
                k = aft.index(next(x for x in aft if float(x.get("c") or 0) == ent))
                rec["fwd_buy"].append(_exec(aft[k + 1:], ent))
        # 反T：14:00 高抛 → 14:45 买回（差价%）
        s14 = next((float(x.get("c") or 0) for x in b if str(x.get("t") or "")[8:12] >= "1400"), 0)
        s1445 = next((float(x.get("c") or 0) for x in reversed(b) if str(x.get("t") or "")[8:12] >= "1445"), 0)
        if s14 > 0 and s1445 > 0:
            rec["reverse_t"].append(round((s14 / s1445 - 1.0) * 100, 3))
        # 下跌区早盘承接豁免正T（tp0.8/sl-0.5）
        early = [x for x in b if "0930" <= str(x.get("t") or "")[8:12] <= "1000"]
        lows = [(i, float(x.get("l") or 0)) for i, x in enumerate(early) if float(x.get("l") or 0) > 0]
        if lows and reg == "DOWN":
            li, low = min(lows, key=lambda z: z[1])
            pre = [float(x.get("v") or 0) for x in early[max(0, li - 20):li]]
            med = (statistics.median(pre) if pre else 0) or 1
            post = early[li + 1:li + 4]
            vr = (sum(float(x.get("v") or 0) for x in post) / len(post) / med) if post else 0
            hi = max((float(x.get("h") or 0) for x in early[li + 1:li + 11]), default=low)
            if li + 1 < len(early) and (((hi / low - 1.0) >= 0.004 and vr >= 1.5) or vr >= 1.0):
                ent = float(early[li + 1].get("c") or 0)
                rec["early_exempt"].append(_exec(b[li + 2:], ent))
    summary = {k: {"days": v["days"], "fwd_buy": _stat(v["fwd_buy"]),
                   "reverse_t_1400_1445": _stat(v["reverse_t"]),
                   "early_exempt_tp08": _stat(v["early_exempt"])}
               for k, v in out.items()}
    doc = {"method": "t/regime_t_signals.judge as-of 日线分桶；正T +0.8%/-0.5%/14:45；反T=14:00卖→14:45买回",
           "summary": summary}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    run()
