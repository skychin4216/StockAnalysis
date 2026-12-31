# -*- coding: utf-8 -*-
"""备选池埋伏结果注入短/中/长线选股过滤 A/B 回测（2022~2026，2026-12-31）。

回答：把 PC 备选池埋伏命中注入短线/中线/长线 usecase 过滤，能否提高盈亏比？
口径（因果代理，非 XML DAG 全套）：
  · 周期候选：按各周期动量+均线趋势打分取 Top20（短线20日/中线60日/长线120日）；
  · A 基线：周期分数 Top8；
  · B 硬过滤：周期 Top20 ∩ 同期备选池埋伏命中，取前8；
  · C 软优先：周期 Top20 中埋伏命中排前、其余补足 Top8；
  · 收益：D+1~D+5 最高价% 与收盘%（盈亏比=平均盈利/平均亏损，另附 max_hi/|min_lo|）。
归档 data/stats_archive/ambush_filter_usecase_bt.json。
"""
from __future__ import annotations

import collections
import json
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "stats_archive", "ambush_filter_usecase_bt.json")
PERIODS = {"短线": 20, "中线": 60, "长线": 120}


def _stat(rets):
    if not rets:
        return {"n": 0}
    pos, neg = sum(x for x in rets if x > 0), -sum(x for x in rets if x < 0)
    return {"n": len(rets), "win%": round(sum(1 for x in rets if x > 0) * 100.0 / len(rets), 1),
            "avg%": round(sum(rets) / len(rets), 2),
            "pf": round(pos / neg, 2) if neg > 0 else None}


def run(step=10, start="2022-01-01"):
    from bt import ambush_multiyear_bt as AB
    from resonance import resonance_signals as RS
    amb_doc = json.load(open(AB.OUT, encoding="utf-8"))
    amb = {(r["date"], r["code"]) for r in amb_doc["rows"]}
    series = AB._load_series()
    codes = sorted(series)
    dates = sorted({d for arr in series.values() for d, *_ in arr})
    anchors = [d for d in dates if d >= start][::max(1, step)]
    acc = {p: {k: {"hi": [], "cl": [], "ratio": []} for k in ("base", "filter", "boost")}
           for p in PERIODS}
    for day in anchors:
        scores = {p: {} for p in PERIODS}
        for code in codes:
            arr = series[code]
            hi = {d: i for i, (d, *_x) in enumerate(arr)}
            i = hi.get(day)
            if i is None or i + 6 >= len(arr):
                continue
            try:
                if not RS.is_tradeable(code):
                    continue
            except Exception:  # noqa: BLE001
                pass
            c6 = code[-6:]
            c0, c1 = arr[i][4], arr[i + 1][1]
            if c0 <= 0 or c1 <= 0:
                continue
            fwd = arr[i + 1:i + 6]
            hi5 = max(x[2] for x in fwd)
            cl5 = fwd[-1][4]
            hi_pct = (hi5 / c1 - 1.0) * 100
            cl_pct = (cl5 / c1 - 1.0) * 100
            lo5 = min(x[3] for x in fwd)
            ratio = (hi5 / c1 - 1.0) / abs(lo5 / c1 - 1.0) if lo5 < c1 else None
            is_amb = (day, c6) in amb
            for p, win in PERIODS.items():
                if i < win:
                    continue
                mom = (c0 / arr[i - win][4] - 1.0) * 100 if arr[i - win][4] > 0 else -999
                ma = sum(x[4] for x in arr[i - 20:i + 1]) / 20
                ma_long = sum(x[4] for x in arr[i - win:i + 1]) / win
                sc = mom + (5 if c0 > ma and ma > ma_long else 0)
                scores[p][code] = (sc, hi_pct, cl_pct, ratio, is_amb)
        for p in PERIODS:
            ranked = sorted(scores[p].items(), key=lambda kv: kv[1][0], reverse=True)
            top20 = ranked[:20]
            base = ranked[:8]
            filt = [x for x in top20 if x[1][4]][:8]
            boost = ([x for x in top20 if x[1][4]] + [x for x in top20 if not x[1][4]])[:8]
            for k, lst in (("base", base), ("filter", filt), ("boost", boost)):
                for _c, (sc, hp, cp, rt, _a) in lst:
                    acc[p][k]["hi"].append(hp)
                    acc[p][k]["cl"].append(cp)
                    if rt is not None:
                        acc[p][k]["ratio"].append(rt)
    summary = {p: {k: {"hi": _stat(v["hi"]), "close": _stat(v["cl"]),
                       "hi_over_dd": round(sum(v["ratio"]) / len(v["ratio"]), 2) if v["ratio"] else None}
                   for k, v in d.items()} for p, d in acc.items()}
    doc = {"method": "2022~2026 step=%d 锚点；周期Top20动量+均线候选；A基线Top8 / B埋伏硬过滤 / C埋伏优先补足"
                     % step,
           "summary": summary}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    run()
