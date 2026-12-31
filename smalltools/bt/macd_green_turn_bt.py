# -*- coding: utf-8 -*-
"""MACD「刚变绿」后反抽 vs 反转变迁统计（2026-12-31）。

事件：MACD(12,26,9) 柱由红转绿（hist[t]<0 且 hist[t-1]>=0），937 只分片近 3.5 年。
分类（以变绿日收盘 c[t] 为基准，纯因果）：
  · 反抽(收复型)：未来 5 日内最高 ≥ c[t]×(1+2%) 或 收盘收复变绿前一日收盘；
  · 反转(转强型)：未来 5 日内 MACD 柱重新变红 且 5 日收盘 > c[t]；
  · 延续下跌：未来 5 日收盘 < c[t] 且 5 日最高 < c[t]×(1+2%)；
  · 其余=横盘/弱反抽。
同时给出 1/3/5/10/20 日均值、胜率、PF，并按趋势（close vs MA20）与量能（变绿日量比）分组。
结果落 data/stats_archive/macd_green_turn_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from signals import indicator_gate as IG  # noqa: E402

SHARDS = os.path.join(ROOT, "data", "kline_shards")
OUT = os.path.join(ROOT, "data", "stats_archive", "macd_green_turn_bt.json")


def _ema(v, n):
    out = [0.0] * len(v)
    if not v:
        return out
    k = 2.0 / (n + 1)
    e = v[0]
    out[0] = e
    for i in range(1, len(v)):
        e = v[i] * k + e * (1 - k)
        out[i] = e
    return out


def _stats(xs):
    if not xs:
        return {"n": 0}
    g = sum(x for x in xs if x > 0)
    l = -sum(x for x in xs if x < 0)
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 2),
            "win": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def run():
    files = sorted(glob.glob(os.path.join(SHARDS, "*.pkl")))
    events = []
    for fp in files:
        code = os.path.basename(fp)[:-4]
        if not code.startswith(("sh60", "sz00", "sz30")):
            continue
        try:
            snaps = pickle.load(open(fp, "rb")).get("snaps") or []
        except Exception:  # noqa: BLE001
            continue
        if len(snaps) < 70:
            continue
        cl = [float(s.get("close") or 0) for s in snaps]
        vol = [float(s.get("volume") or 0) for s in snaps]
        if min(cl) <= 0:
            continue
        hist = [2 * (a - b) for a, b in zip(
            [a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))], _ema([a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))], 9))]
        ma20 = IG._ser(cl, 20)
        for i in range(40, len(cl) - 21):
            if not (hist[i] < 0 and hist[i - 1] >= 0):
                continue
            c = cl[i]
            fut = cl[i + 1:i + 21]
            hi5 = max(float(snaps[j].get("high") or cl[j]) for j in range(i + 1, i + 6))
            lo5 = min(float(snaps[j].get("low") or cl[j]) for j in range(i + 1, i + 6))
            red_again = any(hist[j] > 0 for j in range(i + 1, i + 6))
            bounce = (hi5 >= c * 1.02) or (fut[4] >= cl[i - 1])
            reversal = red_again and fut[4] > c
            cont_down = (fut[4] < c) and (hi5 < c * 1.02)
            if reversal:
                kind = "反转转强"
            elif bounce:
                kind = "反抽收复"
            elif cont_down:
                kind = "延续下跌"
            else:
                kind = "横盘/弱反抽"
            v5 = sum(vol[i - 5:i]) / 5.0
            vr = vol[i] / v5 if v5 > 0 else 1.0
            events.append({"code": code, "date": str(snaps[i].get("date") or ""), "kind": kind,
                           "above_ma20": bool(ma20[i] and c > ma20[i]),
                           "vol_expand": vr >= 1.2, "vr": round(vr, 2),
                           "r1": round((fut[0] / c - 1) * 100, 2),
                           "r3": round((fut[2] / c - 1) * 100, 2),
                           "r5": round((fut[4] / c - 1) * 100, 2),
                           "r10": round((fut[9] / c - 1) * 100, 2),
                           "r20": round((fut[19] / c - 1) * 100, 2),
                           "hi5": round((hi5 / c - 1) * 100, 2),
                           "lo5": round((lo5 / c - 1) * 100, 2)})
    out = {"files": len(files), "events": len(events),
           "window": [min(e["date"] for e in events), max(e["date"] for e in events)],
           "by_kind": {}, "by_trend": {}, "by_volume": {}}
    for k in ("反转转强", "反抽收复", "横盘/弱反抽", "延续下跌"):
        sub = [e for e in events if e["kind"] == k]
        out["by_kind"][k] = {"n": len(sub), "pct": round(100.0 * len(sub) / len(events), 1),
                             "r1": _stats([e["r1"] for e in sub]),
                             "r3": _stats([e["r3"] for e in sub]),
                             "r5": _stats([e["r5"] for e in sub]),
                             "r10": _stats([e["r10"] for e in sub]),
                             "hi5": _stats([e["hi5"] for e in sub])}
    for label, fn in (("close>MA20", lambda e: e["above_ma20"]),
                      ("close<MA20", lambda e: not e["above_ma20"]),
                      ("放量变绿vr>=1.2", lambda e: e["vol_expand"]),
                      ("缩量变绿vr<1.2", lambda e: not e["vol_expand"])):
        sub = [e for e in events if fn(e)]
        out["by_trend" if "MA20" in label else "by_volume"][label] = {
            "n": len(sub), "r5": _stats([e["r5"] for e in sub]),
            "hi5": _stats([e["hi5"] for e in sub]),
            "bounce_pct": round(100.0 * sum(1 for e in sub if e["kind"] in ("反转转强", "反抽收复")) / len(sub), 1) if sub else 0,
            "reversal_pct": round(100.0 * sum(1 for e in sub if e["kind"] == "反转转强") / len(sub), 1) if sub else 0}
    out["overall"] = {"r1": _stats([e["r1"] for e in events]),
                      "r3": _stats([e["r3"] for e in events]),
                      "r5": _stats([e["r5"] for e in events]),
                      "r10": _stats([e["r10"] for e in events]),
                      "r20": _stats([e["r20"] for e in events]),
                      "hi5": _stats([e["hi5"] for e in events]),
                      "lo5": _stats([e["lo5"] for e in events])}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("MACD 刚变绿事件 %d / %d 分片 / %s~%s" % (len(events), len(files), *out["window"]))
    for k, v in out["by_kind"].items():
        print("  %-10s n=%5d (%4.1f%%) | D+1 %+.2f%% D+3 %+.2f%% D+5 %+.2f%%(胜%s%% PF%s) | 5日最高%+.2f%%"
              % (k, v["n"], v["pct"], v["r1"]["mean"], v["r3"]["mean"],
                 v["r5"]["mean"], v["r5"]["win"], v["r5"]["pf"], v["hi5"]["mean"]))
    o = out["overall"]
    print("  全样本 D+1 %+.2f / D+3 %+.2f / D+5 %+.2f / D+10 %+.2f / D+20 %+.2f ｜ 5日最高%+.2f 最低%+.2f"
          % (o["r1"]["mean"], o["r3"]["mean"], o["r5"]["mean"], o["r10"]["mean"], o["r20"]["mean"],
             o["hi5"]["mean"], o["lo5"]["mean"]))
    for grp in ("by_trend", "by_volume"):
        for k, v in out[grp].items():
            print("  %-16s n=%5d | D+5 %+.2f%%(胜%s%% PF%s) | 反抽/反转 %s%%/%s%%"
                  % (k, v["n"], v["r5"]["mean"], v["r5"]["win"], v["r5"]["pf"],
                     v["bounce_pct"], v["reversal_pct"]))
    return out


if __name__ == "__main__":
    run()
