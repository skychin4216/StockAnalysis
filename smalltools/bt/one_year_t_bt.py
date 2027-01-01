# -*- coding: utf-8 -*-
"""一年周期做T回测：588170 + 3只周期性/高息股票（瑞芯微/兖矿能源/中国神华）。

数据源：D:/QMT/datadir/SH/60/<code>.DAT 直读（2025-12-26~2026-12-31 约246交易日 1m），
不依赖 minute_history 导出是否完成。对照 OLD（静态触发价只低吸）与
NEW_BOTH（1m 量价分流 + 量能确认正T低吸 + 放量独立反T高抛），并网格寻优。
结果落 data/stats_archive/one_year_t_bt.json。
"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from t import t_timing_split as TS  # noqa: E402
from bt import t_588170_signal_bt as TBT  # noqa: E402
from qmt import qmt_dat_reader as QDR  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "one_year_t_bt.json")
STOCKS = [("588170", "科创半导体ETF华夏"), ("603893", "瑞芯微"),
          ("600188", "兖矿能源"), ("601088", "中国神华")]
DAT_DIR = "D:/QMT/datadir/SH/60"


def _pn(tr):
    w = [r["pnl"] for r in tr if r["pnl"] > 0]
    l = [-r["pnl"] for r in tr if r["pnl"] < 0]
    payoff = (sum(w) / len(w)) / (sum(l) / len(l)) if w and l else 0
    pf = sum(w) / sum(l) if l else 0
    return {"n": len(tr), "net_yuan": round(sum(r["pnl"] for r in tr), 1),
            "win": round(100.0 * len(w) / len(tr), 1) if tr else 0,
            "payoff": round(payoff, 2), "pf": round(pf, 2)}


def _by_day(c6):
    p = os.path.join(DAT_DIR, c6 + ".DAT")
    if not os.path.isfile(p):
        return {}
    out = defaultdict(list)
    for b in QDR.read_dat(p, "20251226", "20261231"):
        out[b["t"][:8]].append(b)
    return dict(out)


def run():
    orig_judge = TS.judge
    out = {"source": DAT_DIR, "window": ["20251226", "20261231"], "stocks": {}}
    for c6, name in STOCKS:
        bbd = _by_day(c6)
        TS.judge = orig_judge
        old_tr, _ = TBT.replay("OLD", [], detail=True, bars_by_day=bbd, adaptive=True)
        new_tr, _ = TBT.replay("NEW_BOTH", [], detail=True, bars_by_day=bbd, adaptive=True)
        grid = []
        for ud in (0.6, 0.8, 1.0):
            for vr in (0.7, 0.9, 1.1):
                cfg = {"fwd_up_down_vr_min": ud, "fwd_vr_min": vr}
                TS.judge = lambda code, bars=None, price=None, cfg=cfg: orig_judge(
                    code, bars=bars, price=price, cfg=cfg)
                tr, _ = TBT.replay("NEW_BOTH", [], detail=True, bars_by_day=bbd, adaptive=True)
                grid.append({"up_down_vr": ud, "vr": vr, **_pn(tr)})
        TS.judge = orig_judge
        best = max(grid, key=lambda x: x["pf"] * 0.6 + x["net_yuan"] / 1000.0)
        out["stocks"][c6] = {"name": name, "days": len(bbd),
                             "OLD": _pn(old_tr), "NEW_BOTH": _pn(new_tr),
                             "best_grid": best, "grid": grid}
        print("%s %-10s days=%3d | OLD %s | NEW_BOTH %s | BEST(ud=%.1f,vr=%.1f) %s"
              % (c6, name, len(bbd), _pn(old_tr), _pn(new_tr),
                 best["up_down_vr"], best["vr"],
                 {k: best[k] for k in ("n", "net_yuan", "win", "payoff", "pf")}))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    run()
