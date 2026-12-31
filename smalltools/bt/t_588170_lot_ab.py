# -*- coding: utf-8 -*-
"""588170 做T单笔股数 10000/20000/30000/40000 对照 + 主升浪踏空敞口（2026-12-29）。

用户口径：震荡磨底+量能低时，8.8% 仓位（40000 股）做T是否可能错过主升浪？
用 246 日 QMT 1m A 单档固定（entry 0.3% / tgt 0.6%）做股数网格，并统计
「卖出日后 5/10 日强涨」的概率与踏空机会成本。
"""
from __future__ import annotations
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import t_588170_1m5m_ab as AB  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_lot_ab.json")
ENTRY, TGT = 0.003, 0.006


def main():
    days = AB.load_days(AB.H1, 100)
    keys = sorted(days)
    grid = {}
    for qty in (10000, 20000, 30000, 40000):
        s = AB.run_baseline(days, qty, ENTRY, TGT)
        grid[str(qty)] = {"n": s["n"], "done_rate": s["done_rate"],
                          "win_rate": s["win_rate"], "net": s["net"], "pf": s["pf"],
                          "max_dd": s["max_dd"], "mean": round(s["net"] / max(1, s["n"]), 2),
                          "net_per_day": round(s["net"] / max(1, len(days)), 2),
                          "pf_per_dd": round(s["net"] / max(1.0, -s["max_dd"]), 3)}
    # 主升浪敞口：以日线收盘统计卖出信号日后 5/10 日强涨概率与幅度
    with open(os.path.join(ROOT, "data", "kline_store.json"), "rb") as f:
        raw = f.read()
    from market.etf_volume_regime_stats import extract_key
    snaps = (extract_key(raw, "sh588170") or {}).get("snaps") or []
    cl = [(str(r.get("date") or "")[:10], float(r.get("close") or 0)) for r in snaps
          if float(r.get("close") or 0) > 0]
    sig5, sig10 = [], []
    for i, (d, c) in enumerate(cl):
        # 高开 >=+0.2% 触发反T卖出（与 A 单档一致）
        op = float(snaps[i].get("open") or c)
        pre = float(snaps[i - 1].get("close") or c) if i > 0 else c
        if op / pre - 1 < 0.002:
            continue
        if i + 5 < len(cl):
            sig5.append((cl[i + 5][1] / c - 1) * 100)
        if i + 10 < len(cl):
            sig10.append((cl[i + 10][1] / c - 1) * 100)
    p5 = round(100.0 * sum(1 for x in sig5 if x >= 5.0) / max(1, len(sig5)), 1)
    p10 = round(100.0 * sum(1 for x in sig10 if x >= 8.0) / max(1, len(sig10)), 1)
    m5 = round(sum(sig5) / max(1, len(sig5)), 2)
    m10 = round(sum(sig10) / max(1, len(sig10)), 2)
    rally = {"sell_days": len(sig5), "fwd5_mean_pct": m5, "fwd10_mean_pct": m10,
             "fwd5_ge_5pct_prob": p5, "fwd10_ge_8pct_prob": p10,
             # 单笔做T卖出股数 × 强涨日均值 = 潜在踏空金额（未考虑买回/止盈）
             "miss_cost_5d_yuan": {q: round(q * m5 / 100, 1) for q in (20000, 40000)},
             "miss_cost_10d_yuan": {q: round(q * m10 / 100, 1) for q in (20000, 40000)}}
    out = {"days": len(days), "entry": ENTRY, "tgt": TGT, "grid": grid, "rally_exposure": rally}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("qty     n   完成%  胜%     净利     PF    回撤    日均    净利/回撤")
    for q, v in grid.items():
        print("%-6s %4d  %5.1f %5.1f %+8.0f %5.2f %8.0f %+7.1f %6.3f" % (
            q, v["n"], v["done_rate"], v["win_rate"], v["net"], v["pf"],
            v["max_dd"], v["net_per_day"], v["pf_per_dd"]))
    print("反T卖出日 n=%d｜后5日均值 %+.2f%%(≥5%%概率%.1f%%)｜后10日均值 %+.2f%%(≥8%%概率%.1f%%)" % (
        rally["sell_days"], m5, p5, m10, p10))
    print("踏空敞口(单笔×均值): 5日 2万=%+.0f / 4万=%+.0f；10日 2万=%+.0f / 4万=%+.0f" % (
        rally["miss_cost_5d_yuan"][20000], rally["miss_cost_5d_yuan"][40000],
        rally["miss_cost_10d_yuan"][20000], rally["miss_cost_10d_yuan"][40000]))
    print("saved:", OUT)


if __name__ == "__main__":
    main()
