# -*- coding: utf-8 -*-
"""涨停积累池星级（3/2/1 星）回调选股加权 A/B 回测（2026-12-19）。

问题（用户）：涨停积累池选股加权——不知道加权好还是不加权，回测看看效果。
口径：
  · 样本 = 全池 kline_shards（约 840 只 × 近 400 根日线，清洗 close>0 / |涨跌|>21%）。
  · 触板/涨停识别与生产同源（`first_limit_archive._limit_bar`）：
      3星=开盘封死未开板；2星=盘中/尾盘封板或炸板回封；1星=炸板未回封。
  · 信号 = 首次触板/涨停后 10 个交易日内，收盘落回涨停/触板价 -15%~-3%（回调买点），
    首次进入区间的当日收盘为入选价；之后回填 D+1 / D+3 / D+5 收益与 5 日最高。
  · A/B：① 各星级分桶 D+1/D+3/D+5 均值/胜率（加权有没有依据）；
         ② 每日多信号时「按星级优先取前2」vs「按日期先后取前2（不加权）」vs「全取」，
            D+5 均值与胜率（权重是否提高组合收益）。

产物：data/stats_archive/limit_star_bt_20261219.json
用法：python -m smalltools.bt.limit_star_bt [--step 1]
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT = os.path.join(ROOT, "data", "stats_archive", "limit_star_bt_20261219.json")
WINDOW = 10       # 回调窗口（交易日，同生产 KEEP_DAYS/PULLBACK_DAYS）
LOOKBACK = 5      # 首次触板回看（交易日）


def _load():
    from kline.kline_store import load_store_for
    mp = os.path.join(ROOT, "data", "kline_shards", "meta.json")
    if not os.path.isfile(mp):
        return {}
    meta = json.load(open(mp, encoding="utf-8")) or {}
    codes = [c for c in (meta.get("codes") or {})
             if not c.startswith(("sh000", "sz399"))]
    out = {}
    for i in range(0, len(codes), 200):
        try:
            out.update(load_store_for(codes[i:i + 200], bars=400))
        except Exception:  # noqa: BLE001
            continue
    return out


def _clean(snaps):
    out, prev = [], 0.0
    for b in snaps or []:
        try:
            c = float(b.get("close") or 0)
            hi = float(b.get("high") or 0)
            lo = float(b.get("low") or 0)
            op = float(b.get("open") or c)
        except (TypeError, ValueError):
            continue
        if c <= 0 or hi <= 0 or lo <= 0:
            continue
        if prev > 0 and abs(c / prev - 1) * 100 > 21.0:
            continue
        if hi < max(c, lo) * 0.999 or lo > min(c, hi) * 1.001:
            continue
        out.append({"date": str(b.get("date") or "")[:10], "open": op, "high": hi,
                    "low": lo, "close": c})
        prev = c
    return out


def _stat(xs):
    if not xs:
        return {"n": 0}
    ups = [v for v in xs if v > 0]
    dns = [abs(v) for v in xs if v < 0]
    return {"n": len(xs), "mean": round(statistics.mean(xs), 2),
            "median": round(statistics.median(xs), 2),
            "win": round(len(ups) * 100.0 / len(xs), 1),
            "pf": round(statistics.mean(ups) / statistics.mean(dns), 2) if ups and dns else 0.0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--top", type=int, default=2)
    a = ap.parse_args()
    from first_limit import first_limit_archive as FL
    store = _load()
    # signals: (date, code, stars, ret1, ret3, ret5, hi5)
    sigs = []
    stocks = 0
    for code, ent in store.items():
        if FL._is_fund(code):
            continue
        snaps = _clean((ent or {}).get("snaps") or [])
        if len(snaps) < 40:
            continue
        stocks += 1
        nm = (ent or {}).get("name") or ""
        # 先对每根 K 线判触板/涨停（需要 prev）
        bars_info = [None] * len(snaps)
        for i in range(1, len(snaps)):
            t, cl, stars, st, lpx = FL._limit_bar(code, snaps[i], snaps[i - 1], nm)
            bars_info[i] = (t, cl, stars, st, lpx)
        for i in range(LOOKBACK + 1, len(snaps) - 1):
            info = bars_info[i]
            if not info or not info[0]:
                continue
            # 首次触板：前 LOOKBACK 日无触板
            if any((bars_info[j] or (False,))[0] for j in range(max(1, i - LOOKBACK), i)):
                continue
            stars, lpx = info[2], info[4]
            if lpx <= 0:
                continue
            # 回调窗口内首次进入 -15%~-3%
            for k in range(1, WINDOW + 1):
                j = i + k
                if j >= len(snaps) - 1:
                    break
                cl0 = snaps[j]["close"]
                pull = (cl0 / lpx - 1.0) * 100.0
                if -15.0 <= pull <= -3.0:
                    base = cl0
                    def _fwd(n):
                        jj = j + n
                        return (snaps[jj]["close"] / base - 1.0) * 100.0 if jj < len(snaps) else None
                    r1 = _fwd(1)
                    r3 = _fwd(3)
                    r5 = _fwd(5)
                    if r5 is None:
                        break       # 数据不够回填，跳过该信号
                    hi5 = max(snaps[jj]["high"] for jj in range(j + 1, min(len(snaps), j + 6)))
                    # 2026-12-19 追加：D+1~D+5 逐日「最高价相对入选价」涨幅（用户问 1星最高点上涨概率）
                    highs = []
                    for n in range(1, 6):
                        jj = j + n
                        highs.append(((snaps[jj]["high"] / base - 1.0) * 100.0)
                                     if jj < len(snaps) else None)
                    sigs.append({"date": snaps[j]["date"], "code": code, "name": nm,
                                 "stars": int(stars), "ret1": r1, "ret3": r3, "ret5": r5,
                                 "hi5": (hi5 / base - 1.0) * 100.0, "highs": highs})
                    break
    # 分桶
    by_star = {}
    for s in (1, 2, 3):
        sub = [x for x in sigs if x["stars"] == s]
        high_by_day = {}
        for n in range(1, 6):
            vals = [x["highs"][n - 1] for x in sub if x.get("highs") and x["highs"][n - 1] is not None]
            high_by_day["D+%d" % n] = {
                "n": len(vals),
                "mean_high_pct": round(statistics.mean(vals), 2) if vals else 0.0,
                "p_high_gt0": round(sum(1 for v in vals if v > 0) * 100.0 / len(vals), 1) if vals else 0.0,
                "p_high_ge1": round(sum(1 for v in vals if v >= 1.0) * 100.0 / len(vals), 1) if vals else 0.0,
                "p_high_ge2": round(sum(1 for v in vals if v >= 2.0) * 100.0 / len(vals), 1) if vals else 0.0,
            }
        by_star[str(s)] = {"n": len(sub),
                           "d1": _stat([x["ret1"] for x in sub]),
                           "d3": _stat([x["ret3"] for x in sub]),
                           "d5": _stat([x["ret5"] for x in sub]),
                           "hi5": _stat([x["hi5"] for x in sub]),
                           "high_by_day": high_by_day}
    # 每日多信号：星级优先 vs 先后顺序
    days = {}
    for x in sigs:
        days.setdefault(x["date"], []).append(x)
    all_d5 = [x["ret5"] for x in sigs]
    sel_star, sel_date = [], []
    for d, xs in days.items():
        if len(xs) <= 1:
            continue
        # 先后顺序：按信号出现日期（相同日期按代码）
        xs_date = sorted(xs, key=lambda z: z["code"])[:a.top]
        xs_star = sorted(xs, key=lambda z: (-z["stars"], z["code"]))[:a.top]
        sel_date.extend(z["ret5"] for z in xs_date)
        sel_star.extend(z["ret5"] for z in xs_star)
    # 全样本按星级加权后的「每日分布」也看单调性
    res = {
        "meta": {"stocks": stocks, "signals": len(sigs), "window": WINDOW,
                 "lookback": LOOKBACK, "top": a.top,
                 "note": "首次触板后10日内回调-15%~-3%首次进入日收盘买入，D+5收盘；"
                         "同一涨停仅记一次；未扣交易成本（约0.3%）"},
        "by_star": by_star,
        "selection": {
            "all_signals_d5": _stat(all_d5),
            "multi_day_top2_by_date_d5": _stat(sel_date),
            "multi_day_top2_by_stars_d5": _stat(sel_star),
            "multi_selection_days": sum(1 for xs in days.values() if len(xs) > 1),
        },
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("样本 stocks=%d signals=%d" % (stocks, len(sigs)))
    for s in ("3", "2", "1"):
        b = res["by_star"][s]
        print("  %s星 n=%d  D+1 %+.2f%%/胜%.0f%%  D+5 %+.2f%%/胜%.0f%%  hi5 %+.2f%%"
              % (s, b["n"], b["d1"].get("mean", 0), b["d1"].get("win", 0),
                 b["d5"].get("mean", 0), b["d5"].get("win", 0), b["hi5"].get("mean", 0)))
        if b.get("high_by_day"):
            print("     逐日最高: " + " | ".join(
                "%s 均%+.2f%% >0:x%.0f%% ≥1%%:x%.0f%% ≥2%%:x%.0f%%"
                % (k, v["mean_high_pct"], v["p_high_gt0"], v["p_high_ge1"], v["p_high_ge2"])
                for k, v in b["high_by_day"].items()))
    print("选股 A/B：all=%s | top2按日期=%s | top2按星级=%s | 多信号日=%d"
          % (res["selection"]["all_signals_d5"], res["selection"]["multi_day_top2_by_date_d5"],
             res["selection"]["multi_day_top2_by_stars_d5"],
             res["selection"]["multi_selection_days"]))
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
