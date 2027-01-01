# -*- coding: utf-8 -*-
"""高息长线 / ETF 基金「MACD变绿或OBV/BB下穿动态调仓」A/B（2026 全年）。

对照：持有到期（中线20日/长线60日） vs 动态离场（入场后首次 MACD 红→绿 或
OBV/BB 自上向下穿均线即次日收盘卖出，未触发则到期卖）。
结果落 data/stats_archive/dividend_etf_dynamic_exit_bt.json。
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

from bt.indicator_gate_bt import precompute, gate_at  # noqa: E402
from signals import indicator_gate as IG  # noqa: E402
from resonance import multi_source_usecase as MSU  # noqa: E402

SHARDS = os.path.join(ROOT, "data", "kline_shards")
OUT = os.path.join(ROOT, "data", "stats_archive", "dividend_etf_dynamic_exit_bt.json")


def _etf(v, n):
    out = [0.0] * len(v)
    if not v:
        return out
    k = 2.0 / (n + 1); e = v[0]; out[0] = e
    for i in range(1, len(v)):
        e = v[i] * k + e * (1 - k); out[i] = e
    return out


def _stat(xs):
    if not xs:
        return {"n": 0}
    g = sum(x for x in xs if x > 0); l = -sum(x for x in xs if x < 0)
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 2),
            "win": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def run():
    src = {p: {MSU._c6(it["code"]) for it in MSU.collect(p)} for p in ("中线", "长线", "基金")}
    buckets = {}
    for fp in sorted(glob.glob(os.path.join(SHARDS, "*.pkl"))):
        code = os.path.basename(fp)[:-4]
        c6 = code[-6:]
        if not code.startswith(("sh60", "sz00", "sz30", "sh51", "sh58", "sz15")):
            continue
        try:
            snaps = pickle.load(open(fp, "rb")).get("snaps") or []
        except Exception:  # noqa: BLE001
            continue
        if len(snaps) < 95:
            continue
        p = precompute(snaps)
        cl = p["cl"]
        dif = [a - b for a, b in zip(_etf(cl, 12), _etf(cl, 26))]
        dea = _etf(dif, 9)
        hist = [2 * (a - b) for a, b in zip(dif, dea)]
        vol = [float(s.get("volume") or 0) for s in snaps]
        obv = [0.0] * len(cl)
        for i in range(1, len(cl)):
            obv[i] = obv[i - 1] + (vol[i] if cl[i] > cl[i - 1] else (-vol[i] if cl[i] < cl[i - 1] else 0))
        maobv = [None] * len(cl); mid = [None] * len(cl)
        for i in range(30, len(cl)):
            maobv[i] = sum(obv[i - 29:i + 1]) / 30
            mid[i] = sum(cl[i - 19:i + 1]) / 20
        is_etf = code.startswith(("sh51", "sh58", "sz15"))
        if is_etf and c6 in src["基金"]:
            period, hold = "基金", 20
        elif c6 in src["长线"]:
            period, hold = "长线", 60
        elif c6 in src["中线"]:
            period, hold = "中线", 20
        else:
            continue
        for i in range(40, len(cl) - hold - 1):
            if not p["date"][i].startswith("2026"):
                continue
            c0 = cl[i]
            if c0 <= 0:
                continue
            g = gate_at(p, i)
            if g["veto"]:
                continue
            # 持有到期
            r_hold = (cl[i + hold] / c0 - 1) * 100
            # 动态离场：入场后首次 MACD 红→绿 或 OBV/BB 自上向下穿
            r_dyn = None
            for j in range(i + 1, i + hold + 1):
                exit_sig = (hist[j] < 0 and hist[j - 1] >= 0)
                if not exit_sig and maobv[j] and maobv[j - 1]:
                    exit_sig = (obv[j - 1] >= maobv[j - 1] and obv[j] < maobv[j])
                if not exit_sig and mid[j] and mid[j - 1]:
                    exit_sig = (cl[j - 1] >= mid[j - 1] and cl[j] < mid[j])
                if exit_sig:
                    r_dyn = (cl[j] / c0 - 1) * 100
                    break
            if r_dyn is None:
                r_dyn = r_hold
            buckets.setdefault(period + "_持有", []).append(r_hold)
            buckets.setdefault(period + "_动态离场", []).append(r_dyn)
    out = {k: _stat(v) for k, v in buckets.items()}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for k, v in out.items():
        print("  %-18s %s" % (k, v))
    return out


if __name__ == "__main__":
    run()
