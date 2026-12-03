# -*- coding: utf-8 -*-
"""State3 chain A/B overrides backtest -- 2026-11-04.

Same anchors, several `overrides` profiles, compare order count and forward
5/20-day return of the final picks. Used to decide which gate to relax.

Usage:
  python smalltools/stats/state3_ab_bt.py --period short --anchor week --start 2023-01-01 --recent 60 --configs base,topdiv0,bypass3
Out:
  data/_stats/state3_ab_<period>.json
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
from datetime import date

# 2026-12-02：搬到 stats/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

for _k in ("AGENT_ORDER_SCORE", "SCORE_LAYER"):
    os.environ.setdefault(_k, "off")
os.environ.setdefault("AGENT_ORDER_MODE", "fused")

from phase.phase_chain_bt import (build_asof_cache, cache_key, fwd_ret,  # noqa: E402
                             is_main_board, month_windows, _IDX)
from bt.regime.full_cycle_backtest import load_cache, market_state  # noqa: E402
from stats.state3_attr import agg, run_state3  # noqa: E402

CONFIGS = {
    "base": {},
    "nopos": {"generate_orders": {"maxPos60": "99"}},
    "noai": {"ai_predict": {"take": "99"}},
    "smart0": {"smart_money_filter": {"minScore": "0"}},
    "mh10": {"generate_orders": {"maxHoldings": "10"}},
    "topdiv0": {"generate_orders": {"vetoTopDiv": "false"}},
    "tdsoft": {"generate_orders": {"vetoTopDiv": "soft"}},
    "bypass3": {"generate_orders": {"bypass": "idiom,trend,pattern"}},
    "gate_on": {"generate_orders": {"intradayGate": "on"}},
    "comb": {"generate_orders": {"vetoTopDiv": "false",
                                 "bypass": "idiom,trend,pattern"}},
}


def build_anchors(all_dates, start, anchor, step, recent):
    if anchor == "week":
        wk = {}
        for d in all_dates:
            if d < start:
                continue
            iso = date(int(d[:4]), int(d[5:7]), int(d[8:10])).isocalendar()
            wk[(iso[0], iso[1])] = d
        anchors = sorted(wk.values())
    else:
        anchors = []
        for ws, we in month_windows(start):
            cands = [d for d in all_dates if ws <= d < we]
            if cands:
                anchors.append(cands[-1])
    if step > 1:
        anchors = anchors[::step]
    if recent:
        anchors = anchors[-recent:]
    return anchors


def main():
    ap = argparse.ArgumentParser(description="state3 chain overrides A/B")
    ap.add_argument("--period", default="short", choices=["short", "mid", "long"])
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--anchor", default="month", choices=["month", "week"])
    ap.add_argument("--step", type=int, default=2)
    ap.add_argument("--recent", type=int, default=18)
    ap.add_argument("--fwd", default="5,20")
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--board", default="main", choices=["main", "all"])
    ap.add_argument("--configs", default="base,nopos,noai,smart0")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    fwds = [int(x) for x in args.fwd.split(",") if x.strip()]
    names = [n.strip() for n in args.configs.split(",") if n.strip() in CONFIGS]

    print("loading kline cache ...")
    cache = load_cache()
    all_dates = sorted({s["date"] for e in cache.values()
                        for s in (e.get("snaps") or [])})
    d2i = {d: i for i, d in enumerate(all_dates)}
    anchors = build_anchors(all_dates, args.start, args.anchor, args.step,
                            args.recent)
    print("period=%s anchor=%s anchors=%d %s ~ %s configs=%s" % (
        args.period, args.anchor, len(anchors), anchors[0], anchors[-1],
        ",".join(names)))

    acc = {n: {"rows": [], "k1": [], "kk": []} for n in names}
    t0 = time.time()
    for i, asof in enumerate(anchors, 1):
        idx_snaps = {s: (cache.get(s) or {}).get("snaps") or [] for s in _IDX}
        st = market_state(idx_snaps, asof, all_dates, d2i)
        state = str(st if not isinstance(st, dict)
                    else st.get("state") or "OSCILLATION").upper()
        ac = build_asof_cache(cache, asof)
        line = []
        for n in names:
            try:
                res, _stages, _uc = run_state3(args.period, state, ac, asof,
                                               overrides=CONFIGS.get(n))
            except Exception as e:  # noqa: BLE001
                print("  %s %s FAILED %s" % (asof, n, e))
                acc[n]["rows"].append({"asof": asof, "n": 0, "err": str(e)[:80]})
                line.append("%s=ERR" % n)
                continue
            picks = []
            for o in res.get("orders") or []:
                sid = cache_key(cache, o.get("secid") or o.get("code"))
                if sid:
                    picks.append((sid, float(o.get("score") or 0.0)))
            if args.board == "main":
                picks = [x for x in picks if is_main_board(x[0])]
            picks.sort(key=lambda x: -x[1])
            acc[n]["rows"].append({"asof": asof, "n": len(picks),
                                   "codes": [c for c, _ in picks[:args.topk]]})
            for c, _s in picks[:1]:
                acc[n]["k1"].append(tuple(fwd_ret(cache, c, asof, f) for f in fwds))
            for c, _s in picks[:args.topk]:
                acc[n]["kk"].append(tuple(fwd_ret(cache, c, asof, f) for f in fwds))
            line.append("%s=%d" % (n, len(picks)))
        if i % 10 == 0 or i == len(anchors):
            print("  [%d/%d] %s %-12s %s" % (i, len(anchors), asof, state,
                                             " ".join(line)))

    out = {"period": args.period, "start": args.start, "anchor": args.anchor,
           "step": args.step, "board": args.board, "fwd": fwds,
           "topk": args.topk,
           "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
           "configs": names, "elapsed_s": int(time.time() - t0)}
    print("%-8s %6s %6s %6s %20s %20s" % ("cfg", "zero", "avgN", "k1n",
                                          "k1 fwd5|fwd20", "topk fwd5|fwd20"))
    res_tbl = {}
    for n in names:
        rows = acc[n]["rows"]
        zero = sum(1 for r in rows if r.get("n", 0) == 0)
        avg = round(sum(r.get("n", 0) for r in rows) / max(1, len(rows)), 2)
        k1 = [agg([mv[j] for mv in acc[n]["k1"]]) for j in range(len(fwds))]
        kk = [agg([mv[j] for mv in acc[n]["kk"]]) for j in range(len(fwds))]
        res_tbl[n] = {"zero": zero, "anchors": len(rows), "avg_orders": avg,
                      "k1": k1, "topk": kk, "rows": rows,
                      "overrides": CONFIGS.get(n)}
        print("%-8s %6d %6.2f %6d %20s %20s" % (
            n, zero, avg, k1[0][2],
            "%s/%.0f%%|%s/%.0f%%" % (k1[0][0], k1[0][1] or 0,
                                     k1[-1][0], k1[-1][1] or 0),
            "%s/%.0f%%|%s/%.0f%%" % (kk[0][0], kk[0][1] or 0,
                                     kk[-1][0], kk[-1][1] or 0)))
    out["table"] = res_tbl
    outp = args.out or os.path.join(ROOT, "data", "_stats",
                                    "state3_ab_%s.json" % args.period)
    os.makedirs(os.path.dirname(outp), exist_ok=True)
    with open(outp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved %s (%ds)" % (outp, out["elapsed_s"]))


if __name__ == "__main__":
    main()