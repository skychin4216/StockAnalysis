# -*- coding: utf-8 -*-
"""一年周期做T回测：588170 + 3只周期性股票（瑞芯微/兖矿能源/中国神华）。

用最新 NEW_BOTH 口径（1m 量价方向分流 + 量能确认正T低吸 + 放量独立反T高抛），
对照 OLD（静态触发价只低吸），并对 NEW_BOTH 做参数网格看能否进一步提升。
数据：data/minute_history/*.json（249 交易日，2025-12~2026-12，QMT 1m）。
结果落 data/stats_archive/one_year_t_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from t import t_timing_split as TS  # noqa: E402
from bt import t_588170_signal_bt as TBT  # noqa: E402

HIST = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "one_year_t_bt.json")
STOCKS = [("588170", "科创半导体ETF华夏"), ("603893", "瑞芯微"),
          ("600188", "兖矿能源"), ("601088", "中国神华")]


def _pn(tr):
    w = [r["pnl"] for r in tr if r["pnl"] > 0]
    l = [-r["pnl"] for r in tr if r["pnl"] < 0]
    payoff = (sum(w) / len(w)) / (sum(l) / len(l)) if w and l else 0
    pf = sum(w) / sum(l) if l else 0
    return {"n": len(tr), "net_yuan": round(sum(r["pnl"] for r in tr), 1),
            "win": round(100.0 * len(w) / len(tr), 1) if tr else 0,
            "payoff": round(payoff, 2), "pf": round(pf, 2)}


def run():
    files = sorted(glob.glob(os.path.join(HIST, "20??????.json")))
    orig_judge = TS.judge
    out = {"files": len(files), "window": [os.path.basename(files[0])[:8],
                                           os.path.basename(files[-1])[:8]], "stocks": {}}
    for c6, name in STOCKS:
        key = c6 + ".SH"
        # 只统计该票有数据的日期
        valid = [f for f in files if key in (json.load(open(f, encoding="utf-8")).get("bars") or {})]
        TS.judge = orig_judge
        old_tr, _ = TBT.replay("OLD", valid, detail=True)
        new_tr, _ = TBT.replay("NEW_BOTH", valid, detail=True)
        # 网格：找 NEW_BOTH 是否可提升（仅改量能确认/斜率阈值，不改闭环）
        grid = []
        for ud in (0.6, 0.8, 1.0):
            for vr in (0.7, 0.9, 1.1):
                cfg = {"fwd_up_down_vr_min": ud, "fwd_vr_min": vr}
                TS.judge = lambda code, bars=None, price=None, cfg=cfg: orig_judge(
                    code, bars=bars, price=price, cfg=cfg)
                tr, _ = TBT.replay("NEW_BOTH", valid, detail=True)
                st = _pn(tr)
                grid.append({"up_down_vr": ud, "vr": vr, **st})
        TS.judge = orig_judge
        best = max(grid, key=lambda x: x["pf"] * 0.6 + x["net_yuan"] / 1000.0)
        out["stocks"][c6] = {"name": name, "days": len(valid),
                             "OLD": _pn(old_tr), "NEW_BOTH": _pn(new_tr),
                             "best_grid": best, "grid": grid}
        print("%s %-10s days=%3d | OLD %s | NEW_BOTH %s | BEST(ud=%.1f,vr=%.1f) %s"
              % (c6, name, len(valid), _pn(old_tr), _pn(new_tr),
                 best["up_down_vr"], best["vr"],
                 {k: best[k] for k in ("n", "net_yuan", "win", "payoff", "pf")}))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    run()
