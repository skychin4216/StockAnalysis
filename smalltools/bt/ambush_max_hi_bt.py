# -*- coding: utf-8 -*-
"""备选池埋伏 PC 回测：只看 D+1~D+5「最高价 − 买入价」，不统计收盘价（2026-12-31）。

用户口径：APK 本机继续自算埋伏；PC 回测只验证「选中之后 5 个交易日内最高价
是否高于买入价、能高出多少」，不以 D+5 收盘价评判，避免死拿口径低估盘中机会。
提供两套入口价对照：
  daily_signal : 信号日收盘（§300 口径）
  display_px   : 展示信号价 = 扫描日收盘（APK/PC 页面实际看到的价格）
  minute_fill  : 1m 分时确认/限价成交价（PC 远程下载与 exe 巡诊口径）
全部只统计各日最高价与买入价之差，不含收盘/最低/盈亏比。
归档 data/stats_archive/ambush_max_hi_bt.json。
"""
from __future__ import annotations

import json
import os
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SOURCES = [os.path.join(ROOT, "data", "picks", "resonance_ambush.json"),
           os.path.join(ROOT, "data", "picks", "_resonance_ambush.json")]
OUT = os.path.join(ROOT, "data", "stats_archive", "ambush_max_hi_bt.json")


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _stat(vals):
    if not vals:
        return {"n": 0}
    return {"n": len(vals),
            "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg_hi%": round(sum(vals) / len(vals), 2),
            "median_hi%": round(sorted(vals)[len(vals) // 2], 2),
            "ge2%": round(sum(1 for x in vals if x >= 2) * 100.0 / len(vals), 1),
            "ge5%": round(sum(1 for x in vals if x >= 5) * 100.0 / len(vals), 1)}


def run():
    from review import patrol_fwd as PF
    from resonance import ambush_minute_patrol as AMP
    picks, seen = [], set()
    for p in SOURCES:
        doc = _load(p, {}) or {}
        for g in (doc.get("groups") or []):
            day = str(g.get("date") or "")[:10]
            for h in (g.get("hits") or []):
                code = str(h.get("code") or "")
                key = (code[-6:], day)
                if len(key[0]) != 6 or not day or key in seen:
                    continue
                seen.add(key)
                picks.append({"date": day, "code": code, "name": h.get("name") or "",
                              "display_px": float(h.get("price") or 0),
                              "buy_count": int(h.get("buy_count") or 0),
                              "d_type": bool(h.get("d_type")), "six_ok": bool(h.get("six_ok"))})
    store = PF.load_store_for_codes([r["code"] for r in picks]) or {}
    mdoc = AMP.compute(save=True)
    mmap = {}
    for g in (mdoc.get("groups") or []):
        for h in (g.get("hits") or []):
            mmap[(str(h.get("code") or "")[-6:], str(g.get("date") or "")[:10])] = h.get("minute") or {}

    per_day = {"daily_signal": [[] for _ in range(5)],
               "display_px": [[] for _ in range(5)],
               "minute_fill": [[] for _ in range(5)]}
    agg = {k: [] for k in per_day}
    rows = []
    for r in picks:
        snaps = PF.snaps_of(store, r["code"])
        dn = PF.dn_range(snaps, r["date"])
        days = (dn or {}).get("days") or []
        m = mmap.get((r["code"][-6:], r["date"]), {})
        hi_daily = [float(d.get("hi%")) if (d and d.get("hi%") is not None) else None for d in days[:5]]
        bases = {"daily_signal": (dn or {}).get("base"),
                 "display_px": r["display_px"],
                 "minute_fill": m.get("buy_px") if m.get("fill") else None}
        rec = {"date": r["date"], "code": r["code"][-6:], "name": r["name"],
               "display_px": r["display_px"], "signal_close": bases["daily_signal"],
               "minute_buy_px": bases["minute_fill"], "minute_mode": m.get("buy_mode") or ""}
        for k, base in bases.items():
            hi_pcts = []
            if base and base > 0 and len(hi_daily) >= 1:
                for i in range(5):
                    d = days[i] if i < len(days) else None
                    hi = float(d.get("high") or 0) if d else 0.0
                    if hi <= 0 and d and d.get("hi%") is not None and (dn or {}).get("base"):
                        hi = float((dn or {}).get("base")) * (1.0 + float(d["hi%"]) / 100.0)
                    v = round((hi / base - 1.0) * 100, 2) if hi > 0 else None
                    if k == "minute_fill" and m.get("fill"):
                        mv = m.get("d1~d5_hi_pct") or []
                        v = mv[i] if i < len(mv) and isinstance(mv[i], (int, float)) else v
                    hi_pcts.append(v)
                    if v is not None:
                        per_day[k][i].append(v)
            valid = [v for v in hi_pcts if v is not None]
            if valid:
                agg[k].append(max(valid))
            rec[k + "_d1_d5_hi%"] = hi_pcts
            rec[k + "_max_hi%"] = max(valid) if valid else None
        rows.append(rec)
    summary = {
        "caliber": "只统计 D+1~D+5 各日最高价相对买入价%，不统计收盘价/最低价/PF",
        "n_picks": len(rows),
        "overall": {k: _stat(v) for k, v in agg.items()},
        "daily_breakdown": {k: [{"day": "D+%d" % (i + 1), **_stat(per_day[k][i])}
                                for i in range(5)] for k in per_day},
        "minute_summary": mdoc.get("summary") or {},
    }
    doc = {"summary": summary, "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary["overall"], ensure_ascii=False, indent=1))
    print("minute:", json.dumps(summary["minute_summary"], ensure_ascii=False))
    return doc


if __name__ == "__main__":
    run()
