# -*- coding: utf-8 -*-
"""MACD 刚变绿后「先排除、等次日共振确认」是否有利（2026-12-31）。

验证用户假设：变绿当天先剔除；若真会反转，次日共振买点（买≥3且卖=0）应自然满足，
从而只接回反转、避开 30.8% 延续下跌。
全序列一次预计算信号下标集合（O(n)，与逐日截断重算等价，无未来函数）。
对比四组（买入价均为信号日收盘）：
  A 当天硬买（无视变绿）  B 变绿+次日共振确认买  C 变绿+次日无共振  D 全样本普通共振买
结果落 data/stats_archive/macd_green_next_resonance_bt.json。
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

from resonance import resonance_signals as RS  # noqa: E402

SHARDS = os.path.join(ROOT, "data", "kline_shards")
OUT = os.path.join(ROOT, "data", "stats_archive", "macd_green_next_resonance_bt.json")


def _ema(v, n):
    out = [0.0] * len(v)
    if not v:
        return out
    k = 2.0 / (n + 1)
    e = v[0]; out[0] = e
    for i in range(1, len(v)):
        e = v[i] * k + e * (1 - k); out[i] = e
    return out


def _stats(rows):
    if not rows:
        return {"n": 0}
    r5 = [r["r5"] for r in rows]
    hi = [r["hi5"] for r in rows]
    g = sum(x for x in r5 if x > 0)
    l = -sum(x for x in r5 if x < 0)
    return {"n": len(rows), "r5_mean": round(sum(r5) / len(r5), 2),
            "r5_win": round(100.0 * sum(1 for x in r5 if x > 0) / len(r5), 1),
            "pf": round(g / l, 2) if l > 0 else 0,
            "hi5_mean": round(sum(hi) / len(hi), 2),
            "hi5_win2": round(100.0 * sum(1 for x in hi if x >= 2) / len(hi), 1)}


def _sig_arrays(snaps):
    """全序列一次算逐 bar 买共振/卖信号数（与 PC 共振伏击严格口径一致，无未来函数）。"""
    try:
        pts = RS._signal_points(snaps)
        n = len(snaps)
        buys = [0] * n; sells = [0] * n
        for b, s in pts.values():
            for i in b:
                if 0 <= i < n:
                    buys[i] += 1
            for i in s:
                if 0 <= i < n:
                    sells[i] += 1
        return buys, sells
    except Exception:  # noqa: BLE001
        return [0] * len(snaps), [0] * len(snaps)


def run():
    files = sorted(glob.glob(os.path.join(SHARDS, "*.pkl")))
    A, B, C, D = [], [], [], []
    n_green, n_next_res, n_reversal, n_recovered = 0, 0, 0, 0
    for fp in files:
        code = os.path.basename(fp)[:-4]
        if not code.startswith(("sh60", "sz00", "sz30")):
            continue
        try:
            snaps = pickle.load(open(fp, "rb")).get("snaps") or []
        except Exception:  # noqa: BLE001
            continue
        if len(snaps) < 80:
            continue
        cl = [float(s.get("close") or 0) for s in snaps]
        if min(cl) <= 0:
            continue
        dif = [a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))]
        dea = _ema(dif, 9)
        hist = [2 * (a - b) for a, b in zip(dif, dea)]
        buys, sells = _sig_arrays(snaps)
        for i in range(40, len(cl) - 7):
            hit = buys[i] >= 3 and sells[i] == 0
            if hit:
                fut = cl[i + 1:i + 6]
                hi5 = max(float(snaps[j].get("high") or cl[j]) for j in range(i + 1, i + 6))
                D.append({"date": str(snaps[i].get("date") or ""),
                          "r5": round((fut[-1] / cl[i] - 1) * 100, 2),
                          "hi5": round((hi5 / cl[i] - 1) * 100, 2),
                          "green": hist[i] < 0 and hist[i - 1] >= 0})
            if not (hist[i] < 0 and hist[i - 1] >= 0):
                continue
            n_green += 1
            c0 = cl[i]
            fut0 = cl[i + 1:i + 6]
            hi0 = max(float(snaps[j].get("high") or cl[j]) for j in range(i + 1, i + 6))
            is_rev = any(hist[j] > 0 for j in range(i + 1, i + 6)) and fut0[-1] > c0
            n_reversal += 1 if is_rev else 0
            rec = {"date": str(snaps[i].get("date") or ""),
                   "r5": round((fut0[-1] / c0 - 1) * 100, 2),
                   "hi5": round((hi0 / c0 - 1) * 100, 2), "reversal": is_rev}
            A.append(rec)
            hit1 = buys[i + 1] >= 3 and sells[i + 1] == 0
            if hit1:
                n_next_res += 1
                n_recovered += 1 if is_rev else 0
                c1 = cl[i + 1]
                fut1 = cl[i + 2:i + 7]
                hi1 = max(float(snaps[j].get("high") or cl[j]) for j in range(i + 2, i + 7))
                B.append({"date": str(snaps[i + 1].get("date") or ""),
                          "r5": round((fut1[-1] / c1 - 1) * 100, 2),
                          "hi5": round((hi1 / c1 - 1) * 100, 2), "reversal": is_rev})
            else:
                C.append(rec)
    out = {"files": len(files), "green_n": n_green, "reversal_n": n_reversal,
           "next_resonance_n": n_next_res, "reversal_recovered_n": n_recovered,
           "next_resonance_of_green_pct": round(100.0 * n_next_res / n_green, 1),
           "reversal_recovered_pct": round(100.0 * n_recovered / n_reversal, 1),
           "A_green_buy_same_day": _stats(A), "B_green_next_resonance_buy": _stats(B),
           "C_green_no_next_resonance": _stats(C), "D_all_resonance_buy": _stats(D),
           "D_resonance_on_green_day": _stats([r for r in D if r["green"]])}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("MACD刚变绿 %d 次 / 其中反转 %d 次" % (n_green, n_reversal))
    print("次日共振命中 %d 次(%.1f%%)，接回反转 %d/%d(%.1f%%)"
          % (n_next_res, out["next_resonance_of_green_pct"], n_recovered,
             n_reversal, out["reversal_recovered_pct"]))
    for k in ("A_green_buy_same_day", "B_green_next_resonance_buy",
              "C_green_no_next_resonance", "D_all_resonance_buy", "D_resonance_on_green_day"):
        v = out[k]
        print("  %-26s n=%5d | D+5 %+.2f%% 胜%s%% PF%s | 5日最高%+.2f%%(≥2%% %s%%)"
              % (k, v["n"], v["r5_mean"], v["r5_win"], v["pf"], v["hi5_mean"], v["hi5_win2"]))
    return out


if __name__ == "__main__":
    run()
