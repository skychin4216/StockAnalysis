# -*- coding: utf-8 -*-
"""A/B：低波红利/高股息 ETF 精选池并入生产基金源是否有积极作用（2027-01-01）。

对照口径与 `dividend_etf_dynamic_exit_bt.py` / `multi_source_10d_ab.py` 一致：
指标闸硬剔（KDJ死叉/MACD刚变绿）+ 20日持有 / 动态离场（MACD红→绿或OBV/BB下穿）
/ 近10交易日 3日持有；对比基线22只行业ETF、红利精选10只、并集32只、仅红利10只。
归档 `data/stats_archive/dividend_etf_source_ab.json`。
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

from bt.indicator_gate_bt import precompute, gate_at  # noqa: E402
from resonance import multi_source_usecase as MSU  # noqa: E402

CACHE_A = os.path.join(ROOT, "data", "etf_quality_kline_cache.json")
CACHE_B = os.path.join(ROOT, "data", "etf_dividend_kline_cache.json")
SEL = os.path.join(ROOT, "data", "picks", "etf_dividend_selection.json")
OUT = os.path.join(ROOT, "data", "stats_archive", "dividend_etf_source_ab.json")


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _ema(vals, n):
    out = [0.0] * len(vals)
    if not vals:
        return out
    k = 2.0 / (n + 1); e = vals[0]; out[0] = e
    for i in range(1, len(vals)):
        e = vals[i] * k + e * (1 - k); out[i] = e
    return out


def _events(snaps, hold=20):
    p = precompute(snaps)
    cl = p["cl"]
    if len(cl) < 80:
        return []
    dif = [a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))]
    dea = _ema(dif, 9)
    hist = [2 * (a - b) for a, b in zip(dif, dea)]
    vol = [float(s.get("volume") or 0) for s in snaps]
    obv = [0.0] * len(cl)
    for i in range(1, len(cl)):
        obv[i] = obv[i - 1] + (vol[i] if cl[i] > cl[i - 1] else (-vol[i] if cl[i] < cl[i - 1] else 0))
    maobv = [None] * len(cl); mid = [None] * len(cl)
    for i in range(30, len(cl)):
        maobv[i] = sum(obv[i - 29:i + 1]) / 30
        mid[i] = sum(cl[i - 19:i + 1]) / 20
    out = []
    for i in range(40, len(cl) - hold - 1):
        d = str(p["date"][i])[:10]
        if not d.startswith("2026") or cl[i] <= 0 or gate_at(p, i)["veto"]:
            continue
        r_hold = (cl[i + hold] / cl[i] - 1) * 100
        r_dyn = None
        for j in range(i + 1, i + hold + 1):
            sig = (hist[j] < 0 and hist[j - 1] >= 0)
            if not sig and maobv[j] and maobv[j - 1]:
                sig = obv[j - 1] >= maobv[j - 1] and obv[j] < maobv[j]
            if not sig and mid[j] and mid[j - 1]:
                sig = cl[j - 1] >= mid[j - 1] and cl[j] < mid[j]
            if sig:
                r_dyn = (cl[j] / cl[i] - 1) * 100
                break
        out.append({"date": d, "hold": r_hold, "dyn": r_dyn if r_dyn is not None else r_hold})
    return out


def _stat(xs):
    if not xs:
        return {"n": 0}
    g = sum(x for x in xs if x > 0); l = -sum(x for x in xs if x < 0)
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 2),
            "win": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def run():
    cache = dict(_load(CACHE_A, {}) or {})
    cache.update(_load(CACHE_B, {}) or {})
    base_codes = [MSU._secid(it["code"]) for it in MSU.collect("基金")]
    div_rows = (_load(SEL, {}) or {}).get("rows") or []
    div_codes = [str(r["code"]) for r in div_rows]
    all_codes = list(dict.fromkeys(base_codes + div_codes))
    ev = {}
    for c in all_codes:
        snaps = cache.get(c) or []
        ev[c] = {"20": _events(snaps, 20), "3": _events(snaps, 3)}
        if c in div_codes and not ev[c]["20"]:
            print("  警告：红利ETF无2026日线 %s" % c)
    dates3 = sorted({x["date"] for c in base_codes for x in ev[c]["3"]})
    recent = set(dates3[-10:]) if dates3 else set()

    def agg(codes, key, only_recent=False):
        xs = []
        field = "hold" if key in ("20", "3") else "dyn"
        ev_key = "20" if key == "dyn" else key
        for c in codes:
            for x in ev.get(c, {}).get(ev_key, []):
                if only_recent and x["date"] not in recent:
                    continue
                xs.append(x[field])
        return _stat(xs)

    out = {}
    for label, codes in (("基线22只行业ETF", base_codes), ("红利精选10只", div_codes),
                         ("并集32只", all_codes), ("仅红利替换输入", div_codes)):
        out[label] = {
            "n_codes": len(codes),
            "20日持有_全年": agg(codes, "20", False),
            "20日动态离场_全年": agg(codes, "dyn", False),
            "3日持有_近10日": agg(codes, "3", True),
        }
        for k, v in out[label].items():
            if isinstance(v, dict):
                print("  %-16s %-16s %s" % (label, k, v))
    b = out["基线22只行业ETF"]; u = out["并集32只"]
    pos = all(u[k]["mean"] > b[k]["mean"] and u[k]["pf"] > b[k]["pf"]
              for k in ("20日持有_全年", "20日动态离场_全年", "3日持有_近10日"))
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "name": "dividend_etf_source_ab",
           "cmd": "python smalltools/bt/dividend_etf_source_ab.py",
           "n": len(all_codes), "window": "2026-01-01~2026-12-31 + 近10交易日",
           "recent_dates": sorted(recent), "groups": out,
           "conclusion": ("并集32只在20日持有/动态离场/近10日3日持有三口径均优于基线22只 → 建议接入生产基金源"
                          if pos else "并集未在三口径全面优于基线，暂不接入或仅按并集保基线")}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("\n结论:", doc["conclusion"])
    return doc


if __name__ == "__main__":
    run()
