# -*- coding: utf-8 -*-
"""备选池埋伏「基本面强特征 + 1m 分时特征」选股回测（2026-12-31）。

用户口径：选特征比较强的票，尽量基本面好、不会暴雷、PE 相对不高（至少不亏损），
再用分时数据回测 D+1~D+5 最高价相对买入价（不统计收盘价）。

基本面代理（本地全量可得）：
  · fund_profit.json 净利润 > 0（不亏损）；有 fund_cap.json 市值时算 PE≈市值/(净利×4/3)，
    要求 0<PE≤50（本地无全市场个股 PE 快照，市值覆盖有限，其余以 ROE/增速过滤）；
  · 最新 _em_perf_*.json（2026Q3）：ROE>0、净利同比 sjltz>−10%、营收同比 ystz>−15%；
  · ST/退市过滤走 resonance_signals.is_tradeable。
分时特征（D+1 09:30~10:00，全因果）：不追高可成交、20根斜率、量比脉冲、VWAP 下探承接、振幅。
归档 data/stats_archive/ambush_quality_minute_bt.json。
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

SOURCES = [os.path.join(ROOT, "data", "picks", "resonance_ambush.json"),
           os.path.join(ROOT, "data", "picks", "_resonance_ambush.json")]
OUT = os.path.join(ROOT, "data", "stats_archive", "ambush_quality_minute_bt.json")
MEDIAN_PE = 26.67


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _pct(vals):
    if not vals:
        return {"n": 0}
    return {"n": len(vals), "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg_hi%": round(sum(vals) / len(vals), 2),
            "ge2%": round(sum(1 for x in vals if x >= 2) * 100.0 / len(vals), 1),
            "ge5%": round(sum(1 for x in vals if x >= 5) * 100.0 / len(vals), 1)}


def quality_of(full_code):
    """分板块基本面质量（主板价值PE≤50 / 创业≤80 / 科创≤150，均要求不亏损）。"""
    from resonance import board_quality_filter as BQ
    q = BQ.judge(full_code)
    score = (2 if (q["profit"] is not None and q["profit"] > 0) else 0) \
        + (2 if q["sjltz"] > 0 else 0) + (1 if q["ystz"] > 0 else 0) \
        + (1 if q["pe"] and q["pe"] <= q["pe_limit"] else 0)
    return {"ok": q["ok"], "score": score, "profit": q["profit"], "pe": q["pe"],
            "pe_limit": q["pe_limit"], "board": q["board"],
            "roe": q["roe"], "sjltz": q["sjltz"], "ystz": q["ystz"],
            "reason": q["why"]}


def minute_features(bars, ref_px):
    """D+1 09:30~10:00 因果分时特征；全日最高价另由巡诊给出。"""
    early = [b for b in bars if "0930" <= str(b.get("t") or "")[8:12] <= "1000"]
    if len(early) < 20 or ref_px <= 0:
        return {"ok": False, "reason": "分时不足"}
    op = float(early[0].get("o") or early[0].get("c") or 0)
    lo = min(float(b.get("l") or 0) for b in early if float(b.get("l") or 0) > 0)
    hi = max(float(b.get("h") or 0) for b in early if float(b.get("h") or 0) > 0)
    cv = cpv = 0.0
    for b in early:
        v, c = float(b.get("v") or 0), float(b.get("c") or 0)
        cv += v
        cpv += c * v
    vwap = cpv / cv if cv > 0 else 0
    cur = float(early[-1].get("c") or 0)
    ref = float(early[-21].get("c") or 0)
    slope = (cur / ref - 1.0) * 100 if ref > 0 else 0.0
    vols = [float(b.get("v") or 0) for b in early]
    med = statistics.median(vols[-21:-1]) if len(vols) >= 21 else (statistics.median(vols) or 1)
    pulse = (sum(vols[-5:]) / 5.0 / med) if med > 0 else 0
    buyable = bool(op > 0 and lo <= ref_px)
    amp = (hi / lo - 1.0) * 100 if lo > 0 else 0
    strong = buyable and slope >= -0.1 and (pulse >= 1.2 or lo <= vwap)
    return {"ok": True, "buyable": buyable, "strong": strong,
            "slope20_pct": round(slope, 2), "vol_pulse": round(pulse, 2),
            "amp_pct": round(amp, 2), "vwap": round(vwap, 3)}


def run():
    from qmt import qmt_minute_reader as _MR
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
                picks.append({"date": day, "code": code, "c6": code[-6:],
                              "name": h.get("name") or "", "display_px": float(h.get("price") or 0)})
    mdoc = AMP.compute(save=True)
    mmap = {(str(h.get("code") or "")[-6:], str(g.get("date") or "")[:10]): h.get("minute") or {}
            for g in (mdoc.get("groups") or []) for h in (g.get("hits") or [])}
    cache = {}
    rows = []
    for r in picks:
        q = quality_of(r["code"])
        m = mmap.get((r["c6"], r["date"]), {})
        mf = {}
        d1 = m.get("d1~d5_hi_pct") or []
        max_hi = m.get("max_hi_pct")
        if m.get("minute_days"):
            day8 = None
            # 用巡诊买点是否与分时特征一致：买价存在即成交
            mf = {"buyable": bool(m.get("fill")), "buy_mode": m.get("buy_mode") or "",
                  "slope20_pct": m.get("slope20_pct"), "max_hi_pct": max_hi}
        rows.append(dict(r, quality=q, minute_patrol=m, features=mf, max_hi_pct=max_hi))
    cov = [r for r in rows if r["max_hi_pct"] is not None]
    groups = {
        "all_minute_covered": _pct([r["max_hi_pct"] for r in cov]),
        "quality_ok": _pct([r["max_hi_pct"] for r in cov if r["quality"]["ok"]]),
        "quality_score_ge7": _pct([r["max_hi_pct"] for r in cov if r["quality"]["score"] >= 7]),
        "quality_ok_and_buyable": _pct([r["max_hi_pct"] for r in cov
                                        if r["quality"]["ok"] and (r["minute_patrol"].get("fill"))]),
        "quality_ok_and_buyable_and_slope_ge0": _pct([r["max_hi_pct"] for r in cov
                                                      if r["quality"]["ok"] and r["minute_patrol"].get("fill")
                                                      and (r["minute_patrol"].get("slope20_pct") or -99) >= 0]),
    }
    doc = {"method": "基本面代理=净利润>0 + ROE>0 + 净利同比>-10% + 营收同比>-15% + PE<=50(有市值时)；"
                     "分时=1m D+1~D+5 最高价相对买入价，不含收盘价",
           "n_picks": len(rows), "n_minute_covered": len(cov),
           "quality_ok_n": sum(1 for r in cov if r["quality"]["ok"]),
           "pe_known_n": sum(1 for r in cov if r["quality"]["pe"] is not None),
           "summary": groups,
           "rows": [{"date": r["date"], "c6": r["c6"], "name": r["name"],
                     "display_px": r["display_px"], "quality": r["quality"],
                     "buy_px": r["minute_patrol"].get("buy_px"),
                     "buy_mode": r["minute_patrol"].get("buy_mode"),
                     "d1~d5_hi_pct": r["minute_patrol"].get("d1~d5_hi_pct"),
                     "max_hi_pct": r["max_hi_pct"]} for r in rows]}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps({"n_picks": doc["n_picks"], "covered": len(cov),
                      "quality_ok": doc["quality_ok_n"], "pe_known": doc["pe_known_n"],
                      "summary": groups}, ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    run()
