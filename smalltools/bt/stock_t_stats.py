# -*- coding: utf-8 -*-
"""单票一年「日K限价单做T」成功率与净利统计（2026-12-28）。

口径（无未来函数、限价单）：
  · T-1 收盘为锚；低开做正T（买 open*(1-entry)，触及后挂卖 buy*(1+tgt)），
    高开做反T（卖 open*(1+entry)，触及后挂买 sell*(1-tgt)），平开不做；
  · 当日未触及挂单价=未成交（不计收益）；成交后未达目标=按当日收盘平仓（计亏损/卖飞）；
  · 费用=单边 max(min_comm, notional*comm_rate) + 卖出印花税 stamp_rate，逐笔扣；
  · 588170 另有 1m 分钟级全量回测 smalltools/bt/t_time_opt_588170.py 与
    t_588170_dynamic_switch.py（本脚本只做日线口径的横向对比）。

用法：
  python smalltools/bt/stock_t_stats.py --codes sh588170,sz002123 --qty 20000,1000
  python smalltools/bt/stock_t_stats.py --codes sz002123 --qty 100,300,1000
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kline import kline_store as KS  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "stock_t_stats_20261228.json")
GRID = [(0.005, 0.01), (0.01, 0.015), (0.01, 0.02), (0.015, 0.025), (0.02, 0.03), (0.03, 0.045)]


def _fee(notional, side, min_comm=5.0, comm_rate=0.0003, stamp_rate=0.0005):
    return max(min_comm, notional * comm_rate) + (notional * stamp_rate if side == "S" else 0.0)


def run_one(snaps, qty, entry, tgt, min_comm=5.0, comm_rate=0.0003, stamp_rate=0.0005):
    """返回 (汇总dict, 逐笔明细)。snaps 需按日期升序，含 open/high/low/close。"""
    trades = []
    for i in range(1, len(snaps)):
        prev = float(snaps[i - 1]["close"])
        cur = snaps[i]
        op, hi, lo, cl = (float(cur["open"]), float(cur["high"]),
                          float(cur["low"]), float(cur["close"]))
        if prev <= 0 or op <= 0 or hi < lo:
            continue
        gap = op / prev - 1.0
        if gap <= -0.002:
            side = "B"
            p1 = round(op * (1.0 - entry), 4)
            if lo > p1:
                continue
            p2 = round(p1 * (1.0 + tgt), 4)
            done = hi >= p2
            exit_px = p2 if done else cl
            gross = (exit_px - p1) * qty
            fee = _fee(p1 * qty, "B", min_comm, comm_rate, stamp_rate) + \
                  _fee(exit_px * qty, "S", min_comm, comm_rate, stamp_rate)
        elif gap >= 0.002:
            side = "S"
            p1 = round(op * (1.0 + entry), 4)
            if hi < p1:
                continue
            p2 = round(p1 * (1.0 - tgt), 4)
            done = lo <= p2
            exit_px = p2 if done else cl
            gross = (p1 - exit_px) * qty
            fee = _fee(p1 * qty, "S", min_comm, comm_rate, stamp_rate) + \
                  _fee(exit_px * qty, "B", min_comm, comm_rate, stamp_rate)
        else:
            continue
        net = gross - fee
        trades.append({"date": cur["date"], "mode": "正T" if side == "B" else "反T",
                       "entry": p1, "target": p2, "exit": exit_px, "done": done,
                       "net": round(net, 2), "cost": round(fee, 2)})
    n = len(trades)
    wins = [t for t in trades if t["net"] > 0]
    loss = [t for t in trades if t["net"] <= 0]
    net_sum = sum(t["net"] for t in trades)
    gp = sum(t["net"] for t in wins)
    gl = -sum(t["net"] for t in loss)
    return {
        "n": n,
        "done": sum(1 for t in trades if t["done"]),
        "win": round(100.0 * len(wins) / n, 1) if n else 0.0,
        "net": round(net_sum, 2),
        "mean": round(net_sum / n, 2) if n else 0.0,
        "avg_win": round(gp / len(wins), 2) if wins else 0.0,
        "avg_loss": round(-gl / len(loss), 2) if loss else 0.0,
        "pf": round(gp / gl, 2) if gl > 0 else (99.0 if gp > 0 else 0.0),
        "max_dd": round(min(_cum_dd(trades)), 2) if n else 0.0,
    }, trades


def _cum_dd(trades):
    peak, acc = 0.0, 0.0
    for t in trades:
        acc += t["net"]
        peak = max(peak, acc)
        yield acc - peak


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="sh588170,sz002123")
    ap.add_argument("--qty", default="20000,1000", help="与 codes 一一对应的股数")
    ap.add_argument("--start", default="2025-12-25")
    ap.add_argument("--end", default=None)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    codes = [x.strip() for x in a.codes.split(",") if x.strip()]
    qtys = [int(x) for x in a.qty.split(",") if x.strip()]
    if len(qtys) == 1 and len(codes) > 1:
        qtys = qtys * len(codes)
    assert len(qtys) == len(codes), "qty 与 codes 数量不一致"
    store = KS.load_store_for(codes, allow_full=False)
    rows = []
    for code, qty in zip(codes, qtys):
        snaps = [s for s in (store.get(code) or {}).get("snaps") or []
                 if s.get("date", "") >= a.start and (not a.end or s.get("date", "") <= a.end)]
        name = (store.get(code) or {}).get("name") or code
        closes = [float(s["close"]) for s in snaps if float(s.get("close") or 0) > 0]
        for entry, tgt in GRID:
            st, _ = run_one(snaps, qty, entry, tgt)
            st.update({"code": code, "name": name, "qty": qty,
                       "entry": entry, "tgt": tgt, "bars": len(snaps)})
            rows.append(st)
        # 一年买入持有与位置（作为加仓参考）
        hi60 = max((float(s["high"]) for s in snaps[-60:]), default=0.0)
        lo60 = min((float(s["low"]) for s in snaps[-60:]), default=0.0)
        ma20 = sum(closes[-20:]) / 20 if len(closes) >= 20 else None
        rows.append({"code": code, "name": name, "kind": "hold",
                     "bars": len(snaps), "first": snaps[0]["date"] if snaps else None,
                     "last": snaps[-1]["date"] if snaps else None,
                     "first_close": closes[0] if closes else None,
                     "last_close": closes[-1] if closes else None,
                     "year_ret_pct": round((closes[-1] / closes[0] - 1) * 100, 2)
                     if len(closes) > 1 else None,
                     "ma20": round(ma20, 4) if ma20 else None,
                     "hi60": hi60, "lo60": lo60,
                     "pos60": round((closes[-1] - lo60) / (hi60 - lo60) * 100, 1)
                     if hi60 > lo60 and closes else None})
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
           "name": "单票一年日K限价单做T统计",
           "cmd": "python smalltools/bt/stock_t_stats.py --codes %s --qty %s --start %s"
                  % (a.codes, a.qty, a.start),
           "n": len(rows), "rows": rows,
           "conclusion": "按 open*(1±entry) 挂单、目标 tgt、双边最低5元佣金+卖出万5印花税；"
                         "日线口径仅作横向对照，588170 分钟级完整回测见 t_time_opt_588170.json"}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(doc, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for r in rows:
        if r.get("kind") == "hold":
            print("%s %s 一年日K %d根 %s~%s 收%s→%s (%+.2f%%) MA20=%s pos60=%s%%" % (
                r["code"], r["name"], r["bars"], r["first"], r["last"],
                r["first_close"], r["last_close"], r["year_ret_pct"], r["ma20"], r["pos60"]))
        else:
            print("%s qty=%-6d entry=%.3f tgt=%.3f 成交%-3d 完成率%5.1f%% 胜率%5.1f%% 净利%+9.2f 均%+7.2f PF=%.2f 回撤%.2f" % (
                r["code"], r["qty"], r["entry"], r["tgt"], r["n"],
                100.0 * r["done"] / r["n"] if r["n"] else 0, r["win"],
                r["net"], r["mean"], r["pf"], r["max_dd"]))
    print("saved:", a.out)


if __name__ == "__main__":
    main()
