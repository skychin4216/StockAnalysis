# -*- coding: utf-8 -*-
"""四相闸门参数网格搜索（2026-11-01）。

读 `data/stats/phase_gate_bt.json` 里逐锚点的 picks（已含 score / relRank / 前向收益），
在「大盘 × 科创50 × 板块 × 个股分 × top-k」上做网格，找出**胜率 / 盈亏比**最优组合，
作为 `_phase_core` 顶层闸门的参数依据。

不重跑回测，秒级出结果；改了 `phase_gate_bt.py` 的口径后需先重跑它。

用法：
  python smalltools/phase_gate_grid.py                       # 全部前向口径
  python smalltools/phase_gate_grid.py --min-n 20 --horizon 20
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---
ROOT = _ROOT

import argparse
import json
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from statistics import mean
SRC = os.path.join(ROOT, "data", "stats", "phase_gate_bt.json")


def stats(xs, hit_thr=None):
    if not xs:
        return None
    wins = [x for x in xs if x > 0]
    losses = [x for x in xs if x < 0]
    pl = (mean(wins) / abs(mean(losses))) if wins and losses else None
    hit = None
    if hit_thr is not None:
        hit = round(sum(1 for x in xs if x >= hit_thr) / len(xs) * 100, 1)
    return dict(n=len(xs), avg=round(mean(xs), 3),
                win=round(len(wins) / len(xs) * 100, 1),
                pl=round(pl, 2) if pl else None, hit=hit)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-n", type=int, default=15)
    ap.add_argument("--horizon", type=int, default=20)
    ap.add_argument("--hit", type=float, default=1.0, help="命中率阈值（fwd>=x%%%%）")
    ap.add_argument("--src", default=SRC)
    args = ap.parse_args()

    d = json.load(open(args.src, encoding="utf-8"))
    rounds = d.get("rounds") or []
    hkey = "h%d" % args.horizon
    if not rounds:
        print("no rounds in", args.src)
        return

    idx_gates = {
        "any": lambda r: True,
        "not_weak": lambda r: r["idx"] != "跌透",
        "mid_or_strong": lambda r: r["idx"] in ("中线", "强势"),
        "mid_only": lambda r: r["idx"] == "中线",
        "strong_only": lambda r: r["idx"] == "强势",
    }
    kc_gates = {
        "any": lambda r: True,
        "not_down": lambda r: r["kc"] != "下",
        "up": lambda r: r["kc"] == "上",
        "flat_or_up": lambda r: r["kc"] in ("上", "平"),
    }
    board_thrs = [0.0, 0.5, 0.6, 0.8]
    score_thrs = [0.0, 55.0, 60.0, 65.0, 70.0]
    kk = [1, 2, 3]

    rows = []
    for iname, ifn in idx_gates.items():
        for kname, kfn in kc_gates.items():
            for bth in board_thrs:
                for sth in score_thrs:
                    for k in kk:
                        vals = []
                        n_rounds = 0
                        for r in rounds:
                            if not ifn(r) or not kfn(r):
                                continue
                            picks = [p for p in (r.get("picks") or [])[:k]
                                     if (p.get("relRank") or 0) >= bth
                                     and (p.get("score") or 0) >= sth]
                            if not picks:
                                continue
                            got = False
                            for p in picks:
                                v = (p.get("fwd") or {}).get(str(args.horizon))
                                if v is None:
                                    v = (p.get("fwd") or {}).get(args.horizon)
                                if v is None:
                                    continue
                                vals.append(v)
                                got = True
                            if got:
                                n_rounds += 1
                        st = stats(vals, hit_thr=args.hit)
                        if not st or st["n"] < args.min_n:
                            continue
                        rows.append(dict(idx=iname, kc=kname, board=bth, score=sth,
                                         k=k, rounds=n_rounds, **st))

    if not rows:
        print("没有满足 min-n=%d 的组合" % args.min_n)
        return

    print("\n分桶总样本 %d 锚点 | 前向 h=%d | 命中率阈值 %+.1f%%\n"
          % (len(rounds), args.horizon, args.hit))
    print("%-14s %-11s %-5s %-5s %-2s %6s %6s %8s %7s %7s %6s" % (
        "大盘闸门", "科创闸门", "板块", "个股分", "k", "笔数", "轮次",
        "均值", "胜率", "盈亏比", "命中率"))
    print("-" * 104)

    def show(rs, title):
        if not rs:
            return
        print("── %s ──" % title)
        for r in rs[:12]:
            print("%-14s %-11s %-5.2f %-5.0f %-2d %6d %6d %+7.2f%% %6.1f%% %6s %5.1f%%" % (
                r["idx"], r["kc"], r["board"], r["score"], r["k"], r["n"], r["rounds"],
                r["avg"], r["win"], ("%.2f" % r["pl"]) if r["pl"] else "-",
                r["hit"] if r["hit"] is not None else -1))
        print()

    by_win = sorted(rows, key=lambda r: (-(r["win"] or 0), -(r["avg"] or 0)))
    by_pl = sorted(rows, key=lambda r: (-(r["pl"] or 0), -(r["avg"] or 0)))
    by_avg = sorted(rows, key=lambda r: -(r["avg"] or 0))
    by_hit = sorted(rows, key=lambda r: (-(r["hit"] or 0), -(r["avg"] or 0)))

    show(by_hit, "命中率最高（fwd20 >= %+.1f%%）" % args.hit)
    show(by_win, "收盘胜率最高")
    show(by_pl, "盈亏比最高")
    show(by_avg, "均值最高")

    out = os.path.join(ROOT, "data", "stats", "phase_gate_grid.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(dict(horizon=args.horizon, hit_thr=args.hit, min_n=args.min_n,
                       rows=sorted(rows, key=lambda r: -(r["avg"] or 0))),
                  f, ensure_ascii=False, indent=1)
    print("落盘:", out)


if __name__ == "__main__":
    main()
