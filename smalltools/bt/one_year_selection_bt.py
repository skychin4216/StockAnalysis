# -*- coding: utf-8 -*-
"""一年周期选股回测（2026-01~2026-12，逐日因果，O(n)预计算）。

对照：
  · 短线：WBO+信号共振代理（买≥3卖=0、涨幅≤3%）± 通用 indicator_pipeline 硬闸/软加分；
  · 中线（20交易日）：高息精选 + indicator_pipeline；
  · 长线（60交易日）：高息观察池 + indicator_pipeline；
  · 基金（20交易日）：ETF池 + indicator_pipeline；
  · 多源并集 vs 纯基线（高息/ETF 按周期并入中长线/基金，短线不被替换）。
前向收益用 D+3 最高价（短线）与 D+20/D+60 收盘（中长线/基金）。
结果落 data/stats_archive/one_year_selection_bt.json。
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
from resonance import resonance_signals as RS  # noqa: E402
from resonance import multi_source_usecase as MSU  # noqa: E402

SHARDS = os.path.join(ROOT, "data", "kline_shards")
OUT = os.path.join(ROOT, "data", "stats_archive", "one_year_selection_bt.json")


def _stat(rows, key):
    if not rows:
        return {"n": 0}
    xs = [r[key] for r in rows]
    g = sum(x for x in xs if x > 0)
    l = -sum(x for x in xs if x < 0)
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 2),
            "win": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def _buy_arrays(snaps):
    try:
        pts = RS._signal_points(snaps)
        buys = [0] * len(snaps); sells = [0] * len(snaps)
        for b, s in pts.values():
            for i in b:
                if 0 <= i < len(snaps):
                    buys[i] += 1
            for i in s:
                if 0 <= i < len(snaps):
                    sells[i] += 1
        return buys, sells
    except Exception:  # noqa: BLE001
        return [0] * len(snaps), [0] * len(snaps)


def run():
    sources = {p: {MSU._c6(it["code"]) for it in MSU.collect(p)}
               for p in ("中线", "长线", "基金")}
    buckets = {k: [] for k in ("短线_无闸", "短线_有闸", "短线_高优先",
                               "中线_高息_无闸", "中线_高息_有闸",
                               "长线_高息_无闸", "长线_高息_有闸",
                               "基金_ETF_无闸", "基金_ETF_有闸")}
    for fp in sorted(glob.glob(os.path.join(SHARDS, "*.pkl"))):
        code = os.path.basename(fp)[:-4]
        c6 = code[-6:]
        if not code.startswith(("sh60", "sz00", "sz30", "sh51", "sh58", "sz15")):
            continue
        try:
            snaps = pickle.load(open(fp, "rb")).get("snaps") or []
        except Exception:  # noqa: BLE001
            continue
        if len(snaps) < 80:
            continue
        p = precompute(snaps)
        buys, sells = _buy_arrays(snaps)
        dates = p["date"]
        is_etf = code.startswith(("sh51", "sh58", "sz15"))
        n = len(snaps)
        for i in range(40, n - 61):
            if not dates[i].startswith("2026"):
                continue
            c = p["cl"][i]
            if c <= 0:
                continue
            pc = p["cl"][i - 1]
            gain = (c / pc - 1) * 100 if pc > 0 else 0
            g = gate_at(p, i)
            hi3 = round((max(float(snaps[j].get("high") or p["cl"][j])
                             for j in range(i + 1, i + 4)) / c - 1) * 100, 2)
            cl20 = round((p["cl"][i + 20] / c - 1) * 100, 2)
            cl60 = round((p["cl"][i + 60] / c - 1) * 100, 2)
            rec = {"code": code, "date": dates[i], "hi3": hi3, "cl20": cl20, "cl60": cl60}
            # 短线：WBO+共振代理（不并入雷达/抄底）
            if not is_etf and buys[i] >= 3 and sells[i] == 0 and gain <= 3.0:
                buckets["短线_无闸"].append(rec)
                if not g["veto"]:
                    buckets["短线_有闸"].append(rec)
                    if g["priority"] >= 3:
                        buckets["短线_高优先"].append(rec)
            # 中长线：高息周期性配置（每月首日/或持有20、60交易日）
            if c6 in sources["中线"]:
                buckets["中线_高息_无闸"].append(rec)
                if not g["veto"]:
                    buckets["中线_高息_有闸"].append(rec)
            if c6 in sources["长线"]:
                buckets["长线_高息_无闸"].append(rec)
                if not g["veto"]:
                    buckets["长线_高息_有闸"].append(rec)
            if is_etf and c6 in sources["基金"]:
                buckets["基金_ETF_无闸"].append(rec)
                if not g["veto"]:
                    buckets["基金_ETF_有闸"].append(rec)
    out = {"sources": {k: len(v) for k, v in sources.items()}, "buckets": {}}
    for k, rows in buckets.items():
        key = "hi3" if k.startswith("短线") else ("cl60" if k.startswith("长线") else "cl20")
        out["buckets"][k] = {"horizon": key, **_stat(rows, key)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for k, v in out["buckets"].items():
        print("  %-18s n=%5d | %s 均%+.2f%% 胜%s%% PF%s"
              % (k, v["n"], v["horizon"], v["mean"], v["win"], v["pf"]))
    return out


if __name__ == "__main__":
    run()
