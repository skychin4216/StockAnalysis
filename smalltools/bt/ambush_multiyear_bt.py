# -*- coding: utf-8 -*-
"""备选池埋伏 2~5 年长周期选股回测（2022~2026，纯最高价口径，无收盘价）。

按 PC/APK 同口径在历史每个锚点因果复现「≥3 买共振 + 0 卖 + 趋势闸 + 有效性过滤」，
统计 D+1~D+5 **最高价相对买入价** 的胜率/均值/≥2%/≥5%，按年与板块/基本面分组对照。
两种入口价：信号日收盘、次日开盘（都无未来函数）。
基本面分板块：高息红利/主板价值(PE≤50) vs 创业板(≤80) vs 科创板(≤150)，
当前仅本地 Q3 财报快照，历史回测中用于分组参考（标注轻度前视，仅作分层不是选股信号）。
全历史日线走 kline/kline_stream.py 低内存流式解析。归档 data/stats_archive/ambush_multiyear_bt.json。
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

KLINE = os.path.join(ROOT, "data", "kline_store.json")
OUT = os.path.join(ROOT, "data", "stats_archive", "ambush_multiyear_bt.json")


def _load_series():
    from kline import kline_stream as KS
    out = {}
    for code, item in KS.iter_kline_store(KLINE):
        snaps = (item or {}).get("snaps") or []
        if len(snaps) < 100:
            continue
        arr = []
        for s in snaps:
            c, o, h, l = (float(s.get("close") or 0), float(s.get("open") or 0),
                          float(s.get("high") or 0), float(s.get("low") or 0))
            if c <= 0:
                continue
            arr.append((str(s.get("date") or "")[:10], o or c, h or c, l or c, c))
        if len(arr) >= 100:
            out[code] = arr
    return out


def _stat(vals):
    if not vals:
        return {"n": 0}
    return {"n": len(vals),
            "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg_hi%": round(sum(vals) / len(vals), 2),
            "ge2%": round(sum(1 for x in vals if x >= 2) * 100.0 / len(vals), 1),
            "ge5%": round(sum(1 for x in vals if x >= 5) * 100.0 / len(vals), 1)}


def run(step=10, start="2022-01-01"):
    from resonance import resonance_signals as RS
    from resonance import resonance_trade as RT
    from screen import trend_gate as TG
    from resonance import board_quality_filter as BQ
    t0 = time.time()
    series = _load_series()
    codes = sorted(series)
    dates = sorted({d for arr in series.values() for d, *_ in arr})
    anchors = [d for d in dates if d >= start]
    anchors = anchors[::max(1, step)]
    date_to_i = {d: i for i, d in enumerate(dates)}
    quality = {c[-6:]: BQ.judge(c) for c in codes}
    rows = []
    for day in anchors:
        ai = date_to_i.get(day)
        if ai is None:
            continue
        for code in codes:
            arr = series[code]
            c6 = code[-6:]
            try:
                if not RS.is_tradeable(code):
                    continue
            except Exception:  # noqa: BLE001
                pass
            # 用该票自身日期索引（下一个交易日作为入场日）
            hi = {d: i for i, (d, *_x) in enumerate(arr)}
            i = hi.get(day)
            if i is None or i < 80 or i + 1 >= len(arr):
                continue
            win = [{"close": x[4], "high": x[2], "low": x[3], "open": x[1], "date": x[0]}
                   for x in arr[i - 79:i + 1]]
            sig = RS._signal_points(win)
            # _signal_points 索引基于 win；只认信号日=最后一根
            last = len(win) - 1
            b_last = sum(1 for bs, _ in sig.values() if last in bs)
            s_last = sum(1 for _, ss in sig.values() if last in ss)
            if b_last < 3 or s_last != 0:
                continue
            ok_t, _, _, _ = TG.evaluate(win)
            if not ok_t:
                continue
            try:
                _avg, _wr, _en, valid = RT.eval_effectiveness(win, min_strong=3, max_hold=10, code=code)
                if _en >= 2 and not valid:
                    continue
            except Exception:  # noqa: BLE001
                pass
            fwd = arr[i + 1:i + 6]
            if not fwd:
                continue
            e_close, e_open = arr[i][4], fwd[0][1]
            hi5 = max(x[2] for x in fwd)
            row = {"date": day, "code": c6, "year": day[:4],
                   "board": quality[c6]["board"], "quality_ok": quality[c6]["ok"],
                   "close_hi%": round((hi5 / e_close - 1.0) * 100, 2) if e_close > 0 else None,
                   "open_hi%": round((hi5 / e_open - 1.0) * 100, 2) if e_open > 0 else None}
            rows.append(row)
    by_year, by_board, by_quality = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
    for r in rows:
        by_year[r["year"]].append(r)
        by_board[r["board"]].append(r)
        by_quality["quality_ok" if r["quality_ok"] else "quality_fail"].append(r)
    summary = {"n_codes": len(codes), "n_anchors": len(anchors), "n_picks": len(rows),
               "elapsed_sec": round(time.time() - t0, 1),
               "overall": {"signal_close": _stat([r["close_hi%"] for r in rows]),
                           "next_open": _stat([r["open_hi%"] for r in rows])},
               "by_year": {y: {"n": len(v),
                               "signal_close": _stat([r["close_hi%"] for r in v]),
                               "next_open": _stat([r["open_hi%"] for r in v])}
                           for y, v in sorted(by_year.items())},
               "by_board": {b: {"n": len(v),
                                "signal_close": _stat([r["close_hi%"] for r in v]),
                                "next_open": _stat([r["open_hi%"] for r in v])}
                            for b, v in sorted(by_board.items())},
               "by_quality": {q: {"n": len(v),
                                  "signal_close": _stat([r["close_hi%"] for r in v]),
                                  "next_open": _stat([r["open_hi%"] for r in v])}
                              for q, v in sorted(by_quality.items())},
               "caliber": "D+1~D+5 最高价相对买入价%%，不统计收盘价；step=%d 抽样锚点" % step}
    doc = {"summary": summary, "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: summary[k] for k in ("n_codes", "n_anchors", "n_picks", "overall", "by_year", "by_board", "by_quality")},
                     ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=10, help="锚点抽样步长（交易日）")
    ap.add_argument("--start", default="2022-01-01")
    a = ap.parse_args()
    run(step=a.step, start=a.start)
