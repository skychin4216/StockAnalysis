# -*- coding: utf-8 -*-
"""历史 12-31（元旦前最后一个交易日）大盘与科技代理走势统计（2026-12-30 用户请求）。

口径（无未来函数）：
  · 逐年找 12-31（若当年 12-31 非交易日则用该年最后一个交易日，并记录 actual_date）；
  · d0 = 12-31 当日涨跌幅（相对前一日收盘）、d0_high = 当日最高相对前收；
  · d1 = 次年第一个交易日涨跌幅（相对 12-31 收盘）、d0_d1 = 两日累计；
  · 大盘：上证 sh000001 / 深成指 sz399001 / 创业板 sz399006 / 科创50 sh000688；
  · 科技代理：科创50（2020+）、创业板（2010+）、科创50ETF sh588000、半导体ETF sh512480、588170。
归档 data/stats_archive/new_year_eve_1231.json。
"""
from __future__ import annotations

import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline import kline_store as KS  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "new_year_eve_1231.json")
CODES = {
    "sh000001": "上证指数", "sz399001": "深证成指",
    "sz399006": "创业板指", "sh000688": "科创50",
    "sh588000": "科创50ETF", "sh512480": "半导体ETF", "sh588170": "588170科创半导体ETF",
}


def _rows(store, code):
    return [r for r in ((store.get(code) or {}).get("snaps") or [])
            if r.get("close") and float(r["close"]) > 0]


def yearly(store, code):
    rows = _rows(store, code)
    idx = {}
    for i, r in enumerate(rows):
        d = str(r.get("date") or "")[:10]
        if len(d) == 10:
            idx[d] = i
    out = []
    for year in range(1991, 2027):
        cands = [d for d in idx if d.startswith("%d-" % year)]
        if not cands:
            continue
        d0 = max(cands)
        if not d0.startswith("%d-12-" % year):
            continue       # 仅统计 12 月内收盘的年末交易日
        i = idx[d0]
        if i <= 0 or i + 1 >= len(rows):
            continue
        prev, cur, nxt = float(rows[i - 1]["close"]), float(rows[i]["close"]), float(rows[i + 1]["close"])
        hi = float(rows[i].get("high") or cur)
        lo = float(rows[i].get("low") or cur)
        out.append({
            "year": year, "date": d0, "prev_close": round(prev, 3),
            "close": round(cur, 3), "high": round(hi, 3), "low": round(lo, 3),
            "d0_pct": round((cur / prev - 1) * 100, 2),
            "d0_high_pct": round((hi / prev - 1) * 100, 2),
            "d0_low_pct": round((lo / prev - 1) * 100, 2),
            "next_date": str(rows[i + 1].get("date") or "")[:10],
            "d1_pct": round((nxt / cur - 1) * 100, 2),
            "d0_d1_pct": round((nxt / prev - 1) * 100, 2),
        })
    return out


def summarize(rows, years=None):
    rs = [r for r in rows if years is None or years[0] <= r["year"] <= years[1]]
    if not rs:
        return {}
    def st(key):
        vals = [float(r[key]) for r in rs]
        return {"n": len(vals), "up_rate": round(100.0 * sum(1 for v in vals if v > 0) / len(vals), 1),
                "mean": round(statistics.mean(vals), 2), "median": round(statistics.median(vals), 2),
                "max": round(max(vals), 2), "min": round(min(vals), 2)}
    return {"years": "%d-%d" % (rs[0]["year"], rs[-1]["year"]),
            "d0": st("d0_pct"), "d0_high": st("d0_high_pct"),
            "d1": st("d1_pct"), "d0_d1": st("d0_d1_pct")}


def main():
    store = KS.load_store()
    doc = {"generated": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
           "note": "12-31 若为休市日取当年12月最后一个交易日；d1 为次年首个交易日", "series": {}}
    for code, name in CODES.items():
        rows = yearly(store, code)
        if not rows:
            continue
        doc["series"][code] = {
            "name": name, "rows": rows,
            "all": summarize(rows),
            "recent10": summarize(rows, (2017, 2026)),
            "recent5": summarize(rows, (2022, 2026)),
        }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("=== 历史 12-31 大盘 / 科技代理走势 ===")
    for code, s in doc["series"].items():
        a = s["all"] or {}
        r5 = s["recent5"] or {}
        print("%-10s %-16s n=%2d 12-31胜%.1f%% 均%+5.2f%% 中位%+5.2f%% ｜近5年胜%.1f%% 均%+5.2f%% ｜次年首日胜%.1f%% 均%+5.2f%%"
              % (code, s["name"], a.get("d0", {}).get("n", 0),
                 a.get("d0", {}).get("up_rate", 0), a.get("d0", {}).get("mean", 0),
                 a.get("d0", {}).get("median", 0),
                 r5.get("d0", {}).get("up_rate", 0), r5.get("d0", {}).get("mean", 0),
                 a.get("d1", {}).get("up_rate", 0), a.get("d1", {}).get("mean", 0)))
    print("归档", OUT)


if __name__ == "__main__":
    main()
