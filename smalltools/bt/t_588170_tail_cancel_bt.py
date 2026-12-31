# -*- coding: utf-8 -*-
"""588170 尾盘 14:45 未成交挂单：撤单 vs 卖出再买入 vs 强制买回（QMT 1m，2026-12-29）。

用户口径复核：
  · 14:11 / 14:30 挂出的反T卖单到 14:45 没成交 → 撤单最稳妥；
  · 尾盘拉升大概率诱多，尾盘即使回落幅度也小，卖出再买入没性价比；
  · 因此「截止/超时→当天市价买回保总股数」应改为「未成交→撤单平局」。

数据：data/minute_history/YYYYMMDD.json（QMT 60s 归档，按 bar.t[:8] 归并去重）。
口径：ETF 免印花税，双边佣金万1（最低5元），滑点按 1 tick = 0.001 计。

用法：
  python smalltools/bt/t_588170_tail_cancel_bt.py
  python smalltools/bt/t_588170_tail_cancel_bt.py --entry 0.005 --qty 40000
"""
from __future__ import annotations
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import t_588170_1m5m_ab as AB  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_tail_cancel_bt.json")
QTY = 40000
TICK = 0.001
COMM_RATE = 0.0001
MIN_COMM = 5.0


def fee(notional):
    return max(MIN_COMM, notional * COMM_RATE)


def _bar(bars, hhmm):
    for b in bars:
        if b["hhmm"] >= hhmm:
            return b
    return None


def _seg(bars, lo, hi):
    return [b for b in bars if lo <= b["hhmm"] <= hi]


def _stats(vals):
    if not vals:
        return {"n": 0, "mean": 0.0, "median": 0.0, "pos": 0.0, "sum": 0.0}
    s = sorted(vals)
    n = len(s)
    return {"n": n, "mean": round(sum(s) / n, 2),
            "median": round(s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2, 2),
            "pos": round(100.0 * sum(1 for x in s if x > 0) / n, 1),
            "sum": round(sum(s), 2)}


def main():
    ap = argparse.ArgumentParser(description="588170 尾盘撤单 vs 卖出再买入回测")
    ap.add_argument("--entry", type=float, default=0.005, help="挂单高于挂时现价的比例")
    ap.add_argument("--qty", type=int, default=QTY)
    a = ap.parse_args()

    days = AB.load_days(AB.H1, 100)
    keys = sorted(days)
    rows = []
    for i, d in enumerate(keys[:-1]):
        bars = days[d]
        nxt = days[keys[i + 1]]
        b_open = _bar(bars, 930)
        b_1445 = _bar(bars, 1445)
        b_1500 = _bar(bars, 1500)
        n_open = _bar(nxt, 930)
        if not (b_open and b_1445 and b_1500 and n_open):
            continue
        op, c45, c00, nop = b_open["c"], b_1445["c"], b_1500["c"], n_open["c"]
        tail = _seg(bars, 1446, 1500)
        tail_hi = max([b_1445["h"]] + [b["h"] for b in tail])
        tail_lo = min([b_1445["l"]] + [b["l"] for b in tail])
        rows.append({"day": d, "open": op, "c1445": c45, "c1500": c00, "next_open": nop,
                     "tail_hi": tail_hi, "tail_lo": tail_lo, "bars": bars, "next_bars": nxt})

    # ── A. 14:11 / 14:30 挂单到 14:45 未成交 ──────────────────────────
    unfilled = []
    tail_rally = []
    for r in rows:
        c45, c00, nop = r["c1445"], r["c1500"], r["next_open"]
        tail_pct = (r["tail_hi"] / c45 - 1) * 100
        gap_pct = (nop / c45 - 1) * 100
        if tail_pct >= 0.3:
            tail_rally.append({"day": r["day"], "tail_hi_pct": round(tail_pct, 3),
                               "next_open_pct": round(gap_pct, 3)})
        for t0 in (1411, 1430):
            b0 = _bar(r["bars"], t0)
            if not b0:
                continue
            p_sell = round(b0["c"] * (1 + a.entry), 3)
            mid = _seg(r["bars"], t0 + 1, 1445)
            hit_before = any(b["h"] >= p_sell for b in mid)
            if hit_before:
                continue
            tail = _seg(r["bars"], 1446, 1500)
            hit_tail = any(b["h"] >= p_sell for b in tail)
            # ① 撤单平局
            pnl_cancel = 0.0
            # ② 14:45 主动卖出再买入（逐 bar 顺序判定，无未来函数：
            #    尾盘首次触及 -0.6% 才按目标价买回，否则收盘价买回）
            tgt = round(c45 * 0.994, 3)
            rebuy = c00
            for b in tail:
                if b["l"] <= tgt:
                    rebuy = tgt
                    break
            pnl_rt = (c45 - rebuy) * a.qty - fee(c45 * a.qty) - fee(rebuy * a.qty) - TICK * a.qty
            # ③ 不撤，继续挂到收盘：成交则隔夜持有（按次日开盘衡量机会成本/风险）
            pnl_hold = 0.0
            if hit_tail:
                pnl_hold = (p_sell - nop) * a.qty
            unfilled.append({"day": r["day"], "t0": t0, "p_sell": p_sell,
                             "c1445": c45, "c1500": c00, "next_open": nop,
                             "tail_hi_pct": round(tail_pct, 3), "next_open_pct": round(gap_pct, 3),
                             "hit_tail": bool(hit_tail),
                             "pnl_cancel": round(pnl_cancel, 2),
                             "pnl_sell_then_buy": round(pnl_rt, 2),
                             "pnl_keep_till_close": round(pnl_hold, 2)})

    # ── B. 已成交卖单在 14:45 高于卖价：当天强制买回 vs 次日开盘补回 ──
    forced = []
    for r in rows:
        op, c45, nop = r["open"], r["c1445"], r["next_open"]
        p_sell = round(op * 1.003, 3)  # 高开 +0.3% 反T卖价
        early = _seg(r["bars"], 930, 1445)
        if not any(b["h"] >= p_sell for b in early):
            continue
        if c45 <= p_sell:
            continue  # 已回落，低吸买回路径，不属「截止强制买回」
        buy_today = round(c45 * 1.003, 3)
        buy_next = round(nop * 1.002, 3)
        forced.append({"day": r["day"], "sell_px": p_sell, "c1445": c45,
                       "next_open": nop, "buy_today": buy_today, "buy_next": buy_next,
                       "pnl_buy_today": round((p_sell - buy_today) * a.qty
                                              - fee(p_sell * a.qty) - fee(buy_today * a.qty), 2),
                       "pnl_buy_next": round((p_sell - buy_next) * a.qty
                                             - fee(p_sell * a.qty) - fee(buy_next * a.qty), 2),
                       "overnight_gap_pct": round((nop / c45 - 1) * 100, 3)})

    # ── 汇总 ──
    tail_summary = {
        "tail_rally_days": len(tail_rally),
        "tail_rally_pct_ge_0.3": round(100.0 * len(tail_rally) / max(1, len(rows)), 1),
        "next_open_pct_when_rally": _stats([x["next_open_pct"] for x in tail_rally]),
        "next_open_down_prob_when_rally": round(
            100.0 * sum(1 for x in tail_rally if x["next_open_pct"] < 0) / max(1, len(tail_rally)), 1),
        "tail_hi_pct_all": _stats([(r["tail_hi"] / r["c1445"] - 1) * 100 for r in rows]),
        "tail_lo_pct_all": _stats([(r["tail_lo"] / r["c1445"] - 1) * 100 for r in rows]),
    }
    unfilled_summary = {
        "n": len(unfilled),
        "tail_hit_prob": round(100.0 * sum(1 for x in unfilled if x["hit_tail"])
                               / max(1, len(unfilled)), 1),
        "cancel_vs_sell_then_buy": {
            "撤单平局": _stats([x["pnl_cancel"] for x in unfilled]),
            "14:45主动卖再买回": _stats([x["pnl_sell_then_buy"] for x in unfilled]),
            "不撤继续挂到收盘": _stats([x["pnl_keep_till_close"] for x in unfilled]),
        },
        "next_open_pct": _stats([x["next_open_pct"] for x in unfilled]),
    }
    forced_summary = {
        "n": len(forced),
        "当天14:45强制买回": _stats([x["pnl_buy_today"] for x in forced]),
        "次日开盘补回": _stats([x["pnl_buy_next"] for x in forced]),
        "overnight_gap_pct": _stats([x["overnight_gap_pct"] for x in forced]),
        "next_open_better_prob": round(100.0 * sum(
            1 for x in forced if x["pnl_buy_next"] > x["pnl_buy_today"]) / max(1, len(forced)), 1),
    }
    out = {"days": len(rows), "entry": a.entry, "qty": a.qty,
           "tail_rally": tail_summary, "unfilled_orders": unfilled_summary,
           "forced_buyback": forced_summary,
           "samples": {"unfilled": unfilled[:60], "forced": forced[:60]}}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("days=%d entry=%.3f qty=%d" % (len(rows), a.entry, a.qty))
    print("尾盘拉升>=0.3%%: %d日(%.1f%%) 次日开盘均值 %+.2f%% 低开概率 %.1f%%" % (
        tail_summary["tail_rally_days"], tail_summary["tail_rally_pct_ge_0.3"],
        tail_summary["next_open_pct_when_rally"]["mean"],
        tail_summary["next_open_down_prob_when_rally"]))
    print("尾盘14:11/14:30挂单未成交 n=%d 尾盘成交概率 %.1f%%" % (
        unfilled_summary["n"], unfilled_summary["tail_hit_prob"]))
    for k, v in unfilled_summary["cancel_vs_sell_then_buy"].items():
        print("  %-18s 均%+8.2f 中位%+8.2f 正收益%.1f%% 合计%+9.2f" % (
            k, v["mean"], v["median"], v["pos"], v["sum"]))
    print("已成交卖单截止买回 n=%d" % forced_summary["n"])
    for k in ("当天14:45强制买回", "次日开盘补回"):
        v = forced_summary[k]
        print("  %-18s 均%+8.2f 中位%+8.2f 正收益%.1f%% 合计%+9.2f" % (
            k, v["mean"], v["median"], v["pos"], v["sum"]))
    print("  次日开盘补回更优概率 %.1f%%｜隔夜跳空均值 %+.2f%%" % (
        forced_summary["next_open_better_prob"], forced_summary["overnight_gap_pct"]["mean"]))
    print("saved:", OUT)


if __name__ == "__main__":
    main()
