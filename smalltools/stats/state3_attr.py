# -*- coding: utf-8 -*-
"""State3 (three-state) chain node-level attribution -- 2026-11-04.

Runs the three-state term pipeline with with_stages=True on monthly anchors,
then for every node computes the forward 5/20-day return of the codes kept by
that node, plus the codes it dropped relative to the previous node in the same
pipeline. Purpose: locate the node that kills future winners (same method as
phase_attr.py does for the four-phase chain, applied to the production
short/mid three-state chain).

Usage:
  python smalltools/stats/state3_attr.py --period short --start 2022-01-01 --step 2 --recent 24
Out:
  data/_stats/state3_attr_<period>.json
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
                             is_main_board, state3_usecase, month_windows,
                             _IDX)
from bt.regime.full_cycle_backtest import load_cache, market_state  # noqa: E402
from usecase_pipeline import UseCaseRunner, parse_pipeline  # noqa: E402


def codes_of(v):
    """Node output -> ordered list of codes. dict (passthrough) -> None."""
    if v is None or isinstance(v, dict):
        return None
    if not isinstance(v, (list, tuple)):
        return None
    out = []
    for it in v:
        if isinstance(it, (list, tuple)) and it:
            out.append(str(it[0]))
        elif isinstance(it, dict):
            c = it.get("secid") or it.get("code") or it.get("code6")
            if c:
                out.append(str(c))
        elif isinstance(it, str):
            out.append(it)
    return out


def node_order(uc):
    order = []
    for ref, _a, _b in uc["steps"]:
        p = os.path.join(USECASES, str(ref).replace("usecases/", ""))
        if not os.path.exists(p):
            continue
        try:
            pl = parse_pipeline(p)
        except Exception:  # noqa: BLE001
            continue
        order.extend(list(pl.order))
    return order


def run_state3(period, state, cache, asof, overrides=None):
    uc = state3_usecase(period, state)
    runner = UseCaseRunner(uc["id"], cache=cache, asof=asof, period=period,
                           overrides=overrides or {})
    res = runner.run(usecase=uc, with_stages=True)
    return res, runner.ctx.stage_outputs, uc


def norm(codes, cache):
    out = []
    for c in codes or []:
        k = cache_key(cache, c)
        if k:
            out.append(k)
    return out


def agg(samples):
    vals = [v for v in samples if v is not None]
    if not vals:
        return [None, None, 0]
    return [round(sum(vals) / len(vals), 2),
            round(sum(1 for v in vals if v > 0) * 100.0 / len(vals), 1),
            len(vals)]
def main():
    ap = argparse.ArgumentParser(description="state3 chain node attribution")
    ap.add_argument("--period", default="short", choices=["short", "mid", "long"])
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--step", type=int, default=2)
    ap.add_argument("--recent", type=int, default=24)
    ap.add_argument("--fwd", default="5,20")
    ap.add_argument("--board", default="main", choices=["main", "all"])
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    fwds = [int(x) for x in args.fwd.split(",") if x.strip()]

    print("loading kline cache ...")
    cache = load_cache()
    all_dates = sorted({s["date"] for e in cache.values()
                        for s in (e.get("snaps") or [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}

    wins = month_windows(args.start)
    anchors = []
    for ws, we in wins:
        cands = [d for d in all_dates if ws <= d < we]
        if cands:
            anchors.append(cands[-1])
    if args.step > 1:
        anchors = anchors[::args.step]
    if args.recent:
        anchors = anchors[-args.recent:]
    print("period=%s anchors=%d %s ~ %s" % (args.period, len(anchors),
                                            anchors[0], anchors[-1]))

    nodes = {}
    order_ref = []
    rows = []
    t0 = time.time()
    for i, asof in enumerate(anchors, 1):
        idx_snaps = {s: (cache.get(s) or {}).get("snaps") or [] for s in _IDX}
        st = market_state(idx_snaps, asof, all_dates, date_to_idx)
        state = str(st if not isinstance(st, dict)
                    else st.get("state") or "OSCILLATION").upper()
        ac = build_asof_cache(cache, asof)
        try:
            res, stages, uc = run_state3(args.period, state, ac, asof)
        except Exception as e:  # noqa: BLE001
            print("  [%d/%d] %s FAILED %s" % (i, len(anchors), asof, e))
            continue
        order = node_order(uc)
        if not order_ref:
            order_ref = order
        tr = {}
        for nid in order:
            raw = codes_of(stages.get(nid))
            tr[nid] = norm(raw, cache) if raw is not None else None
            if tr[nid] is None:
                continue
            slot = nodes.setdefault(nid, {"sizes": [], "kept": [], "dropped": []})
            slot["sizes"].append(len(tr[nid]))
            for c in tr[nid]:
                slot["kept"].append((c, tuple(fwd_ret(cache, c, asof, n) for n in fwds)))
        prev = None
        for nid in order:
            cur = tr.get(nid)
            if cur is None:
                continue
            if prev is not None and nodes.get(nid):
                for c in set(prev) - set(cur):
                    nodes[nid]["dropped"].append(
                        (c, tuple(fwd_ret(cache, c, asof, n) for n in fwds)))
            prev = cur
        picks = []
        for o in res.get("orders") or []:
            sid = cache_key(cache, o.get("secid") or o.get("code"))
            if sid:
                picks.append((sid, float(o.get("score") or 0.0)))
        if args.board == "main":
            picks = [x for x in picks if is_main_board(x[0])]
        picks.sort(key=lambda x: -x[1])
        rows.append({"asof": asof, "state": state, "orders_n": len(picks),
                     "orders": [c for c, _ in picks[:args.topk]]})
        print("  [%d/%d] %s %-12s orders=%d" % (i, len(anchors), asof, state,
                                                len(picks)))

    out_nodes = {}
    for nid in order_ref:
        slot = nodes.get(nid)
        if not slot:
            continue
        rec = {"avg_size": round(sum(slot["sizes"]) / max(1, len(slot["sizes"])), 1),
               "anchors": len(slot["sizes"]), "drop_n": len(slot["dropped"])}
        for j, n in enumerate(fwds):
            rec["kept_fwd%d" % n] = agg([mv[j] for _c, mv in slot["kept"]])
            rec["drop_fwd%d" % n] = agg([mv[j] for _c, mv in slot["dropped"]])
        out_nodes[nid] = rec

    payload = {"period": args.period, "start": args.start, "step": args.step,
               "board": args.board, "fwd": fwds,
               "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
               "anchors": anchors, "nodes": out_nodes, "rows": rows,
               "elapsed_s": int(time.time() - t0)}
    outp = args.out or os.path.join(ROOT, "data", "_stats",
                                    "state3_attr_%s.json" % args.period)
    os.makedirs(os.path.dirname(outp), exist_ok=True)
    with open(outp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print("saved %s (%ds)" % (outp, payload["elapsed_s"]))

    print("%-18s %6s %16s %16s %6s %16s" % ("node", "avgN", "kept5 m/w",
                                            "kept20 m/w", "dropN", "drop5 m/w"))
    for nid in order_ref:
        r = out_nodes.get(nid)
        if not r:
            continue
        k5 = r.get("kept_fwd%d" % fwds[0]) or [None, None, 0]
        k20 = r.get("kept_fwd%d" % fwds[-1]) or [None, None, 0]
        d5 = r.get("drop_fwd%d" % fwds[0]) or [None, None, 0]
        print("%-18s %6s %16s %16s %6d %16s" % (
            nid, r["avg_size"], "%s/%.0f%%" % (k5[0], k5[1] or 0),
            "%s/%.0f%%" % (k20[0], k20[1] or 0), r["drop_n"],
            "%s/%.0f%%" % (d5[0], d5[1] or 0)))


if __name__ == "__main__":
    main()