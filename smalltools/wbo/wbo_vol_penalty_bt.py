# -*- coding: utf-8 -*-
"""WBO 放量滞涨 / 破位放量惩罚 —— 组合级 A/B（2026-12-21，用户口径）。

背景：WBO 原来只有「信号日放量 +8」，没有对放量滞涨/破位放量的惩罚。
本脚本用生产同款 `wbo_short.scan_short` 收集候选（WBO_VOL_PENALTY=off），
再离线模拟各档位重排取 top5：
  base_off      不罚（对照）
  stall_pen15   放量滞涨 -15 分
  break_drop    破位放量直接剔除
  both          break_drop + stall_pen15
  both_pen20    break_drop + stall_pen20

口径：锚点=sh000001 交易日，start 起每 step 个交易日一次；切片到 asof（无未来函数）；
入场=asof 收盘，前向 hold 日收盘收益（脏点剔除）；同时统计兑现>=3%。

用法：
  python smalltools/wbo/wbo_vol_penalty_bt.py --start 2022-01-01 --step 15
产物：data/stats_archive/wbo_vol_penalty_bt.json
"""
from __future__ import print_function

import argparse
import io
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline import kline_store as K          # noqa: E402
from wbo import wbo_short as W              # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "wbo_vol_penalty_bt.json")

MODES = {
    "base_off": {"drop": lambda r: False, "pen": lambda r: 0},
    "stall_pen15": {"drop": lambda r: False,
                    "pen": lambda r: 15 if r.get("stall") else 0},
    "break_drop": {"drop": lambda r: bool(r.get("break")),
                   "pen": lambda r: 0},
    "both": {"drop": lambda r: bool(r.get("break")),
             "pen": lambda r: 15 if r.get("stall") else 0},
    "both_pen20": {"drop": lambda r: bool(r.get("break")),
                   "pen": lambda r: 20 if r.get("stall") else 0},
}


def trading_dates(store, start, end=None):
    snaps = (store.get("sh000001") or {}).get("snaps") or []
    return [str(s["date"]) for s in snaps
            if s.get("close") and str(s.get("date") or "") >= start
            and (end is None or str(s.get("date") or "") <= end)]


def sliced(store, asof, keep):
    out = {}
    for code, ent in store.items():
        sn = [s for s in (ent.get("snaps") or [])
              if s.get("close") and str(s.get("date") or "") <= asof][-keep:]
        if len(sn) >= 90:
            out[code] = {"name": ent.get("name"), "snaps": sn}
    return out


def fwd(store, code, asof, days=5):
    snaps = [s for s in ((store.get(code) or {}).get("snaps") or []) if s.get("close")]
    idx = next((i for i, s in enumerate(snaps) if str(s.get("date") or "") == asof), None)
    if idx is None or idx + days >= len(snaps):
        return None, None
    win = snaps[idx:idx + days + 1]
    cs = [float(s["close"]) for s in win]
    if any(c <= 0 for c in cs):
        return None, None
    for a, b in zip(cs, cs[1:]):
        if abs(b / a - 1) > 0.21:
            return None, None
    ret = (cs[-1] / cs[0] - 1) * 100
    hs = [float(s.get("high") or s.get("close") or 0) for s in snaps[idx:idx + days + 1]]
    peak = (max(hs) / cs[0] - 1) * 100 if hs and cs[0] > 0 else None
    return ret, peak


def _stat(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0, "mean": 0.0, "median": 0.0, "win_pct": 0.0, "pf": 0.0}
    g = sum(x for x in xs if x > 0)
    l = -sum(x for x in xs if x < 0)
    return {"n": len(xs), "mean": round(sum(xs) / len(xs), 3),
            "median": round(statistics.median(xs), 3),
            "win_pct": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "pf": round(g / l, 2) if l > 0 else 99.9}


def collect(a):
    store = K.load_store()
    try:
        from ingest import dynamic_kline as DK
        for sc, se in (DK.load_short_store() or {}).items():
            store.setdefault(sc, se)
    except Exception:
        pass
    W.pool_codes = lambda st, *args, **kw: [
        (c, "all") for c in st
        if c.startswith(("sh", "sz")) and not c.startswith(("sh000", "sz399"))]
    dates = trading_dates(store, a.start, a.end)
    anchors = dates[::max(1, a.step)]
    os.environ["WBO_VOL_PENALTY"] = "off"
    os.environ["WBO_SELL_COOLDOWN"] = a.sell_mode
    os.environ["WBO_CHASE_GATE"] = "off"
    os.environ["WBO_POS60_GATE"] = "off"
    rows = []
    t0 = time.time()
    for n, asof in enumerate(anchors, 1):
        sl = sliced(store, asof, a.keep)
        try:
            picks = W.scan_short(sl, asof=asof, max_items=a.max_items, main_board=True)
        except Exception as e:  # noqa: BLE001
            print("[%d/%d] %s 扫描异常 %s" % (n, len(anchors), asof, e), flush=True)
            continue
        for p in picks:
            ex = p.get("extra") or {}
            ret, peak = fwd(store, p.get("code"), asof, a.hold)
            rows.append({
                "asof": asof, "code": p.get("code"), "name": p.get("name"),
                "score": float(p.get("score") or 0),
                "scheme": str(ex.get("wbo_scheme") or ""),
                "stall": bool(ex.get("vol_climax_stall")),
                "break": bool(ex.get("break_vol_down")),
                "fwd5": ret, "peak5": peak,
            })
        if n % 10 == 0 or n == len(anchors):
            print("[%d/%d] %s 候选 %d  %.0fs" % (n, len(anchors), asof, len(rows),
                                                time.time() - t0), flush=True)
    return rows, anchors


def _rank(cands, mode):
    spec = MODES[mode]
    kept = []
    for r in cands:
        if spec["drop"](r):
            continue
        kept.append((r["score"] - spec["pen"](r), r))
    leaders = [x for x in kept if x[1].get("scheme") == "LEADER_L3"]
    rest = [x for x in kept if x[1].get("scheme") != "LEADER_L3"]
    rest.sort(key=lambda x: (-x[0], x[1].get("code") or ""))
    return [r for _, r in leaders] + [r for _, r in rest]


def eval_mode(cands, anchors, mode, top=5):
    per_anchor, trades = [], []
    for asof in anchors:
        cs = [r for r in cands if r["asof"] == asof]
        sel = _rank(cs, mode)[:top]
        if not sel:
            continue
        rs = [r["fwd5"] for r in sel if r.get("fwd5") is not None]
        if not rs:
            continue
        per_anchor.append(sum(rs) / len(rs))
        trades.extend(sel)
    port = {
        "anchors": len(per_anchor),
        "anchor_mean": round(sum(per_anchor) / len(per_anchor), 4) if per_anchor else None,
        "anchor_median": round(statistics.median(per_anchor), 4) if per_anchor else None,
        "anchor_win_pct": round(100.0 * sum(1 for x in per_anchor if x > 0) / len(per_anchor), 1)
                          if per_anchor else None,
        "trade_fwd5": _stat([r["fwd5"] for r in trades]),
        "trade_peak5": _stat([r["peak5"] for r in trades]),
        "cash3_pct": round(100.0 * sum(1 for r in trades
                                       if r.get("peak5") is not None and r["peak5"] >= 3)
                           / max(1, len(trades)), 1),
    }
    return port, trades


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=15)
    ap.add_argument("--hold", type=int, default=5)
    ap.add_argument("--max-items", type=int, default=50)
    ap.add_argument("--keep", type=int, default=400)
    ap.add_argument("--sell-mode", default="on")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()

    rows, anchors = collect(a)
    print("\n=== WBO 放量滞涨/破位放量 组合级 A/B ===")
    print("锚点 %d 个（%s ~ %s）｜候选 %d 笔｜stall=%d break=%d"
          % (len(anchors), a.start, anchors[-1] if anchors else "-", len(rows),
             sum(1 for r in rows if r["stall"]), sum(1 for r in rows if r["break"])))
    res = {}
    for mode in MODES:
        port, trades = eval_mode(rows, anchors, mode)
        res[mode] = port
        print("%-12s 轮均 %+6.3f%% 轮胜 %5.1f%% | 逐笔 n=%-5d 均%+6.2f%% 胜%5.1f%% PF%5.2f | 兑现>=3%% %5.1f%%"
              % (mode, port["anchor_mean"] or 0, port["anchor_win_pct"] or 0,
                 port["trade_fwd5"]["n"], port["trade_fwd5"]["mean"],
                 port["trade_fwd5"]["win_pct"], port["trade_fwd5"]["pf"], port["cash3_pct"]))
    base = res["base_off"]
    conclusion = {
        "anchors": len(anchors), "candidates": len(rows),
        "stall": sum(1 for r in rows if r["stall"]),
        "break": sum(1 for r in rows if r["break"]),
        "modes": res,
        "delta_vs_base": {
            m: {
                "anchor_mean_pp": round((res[m]["anchor_mean"] or 0) - (base["anchor_mean"] or 0), 3),
                "trade_mean_pp": round(res[m]["trade_fwd5"]["mean"] - base["trade_fwd5"]["mean"], 3),
                "win_pp": round(res[m]["trade_fwd5"]["win_pct"] - base["trade_fwd5"]["win_pct"], 1),
            } for m in MODES if m != "base_off"
        },
        "note": "入场=asof收盘，hold5 收盘收益（脏点剔除）；候选=生产同款 scan_short；"
                "放量滞涨=信号日量>=1.8×前5日均量且|涨跌|<=1% 或 量>=1.5×且涨<2%且上影>=2%；"
                "破位放量=信号日跌<=-3%且量>=1.5×前5日均量且收盘<MA10*0.99。",
    }
    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "wbo_vol_penalty_bt",
        "cmd": "python smalltools/wbo/wbo_vol_penalty_bt.py --start %s --step %d"
               % (a.start, a.step),
        "window": {"start": a.start, "end": a.end or "latest", "step": a.step},
        "n": len(rows), "rows": rows[-800:], "conclusion": conclusion,
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with io.open(a.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("落盘 %s" % a.out)


if __name__ == "__main__":
    main()
