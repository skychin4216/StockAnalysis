# -*- coding: utf-8 -*-
"""资金流「能不能加分」回测（2026-12-07 用户要求）。

背景：用户原话「资金流入不代表会涨，但可以加分吧？回测看看」。
东财真实主力净流入没有历史序列（`_stock_fflow_*.json` 只有几天），所以这里用
**量能代理**：`vr = 当日成交额 / 前 5 日均额`（无 amount 时用 volume）。
这是「资金流强度」的可回测近似，结论只用来决定 `fund_flow` 该不该加分，
不能当成东财净流入的等价物。

口径：
  · 入场 = 信号日收盘；前向 = 之后第 5/10 个交易日收盘涨幅
  · 胜率 = fwd5 >= +1%；合格 = >= +0.1%；盈亏比 = 正收益均值 / |负收益均值|
  · 剔除 close<=0、单日 |涨跌|>21% 的坏点

输出：`data/stats_archive/flow_proxy_bt.json` + 控制台分桶表。
"""
from __future__ import print_function

import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

OUT = os.path.join(ROOT, "data", "stats_archive", "flow_proxy_bt.json")

VR_BUCKETS = [(0.0, 0.7, "<0.7 缩量"), (0.7, 1.0, "0.7~1.0"),
              (1.0, 1.5, "1.0~1.5"), (1.5, 2.5, "1.5~2.5"), (2.5, 99, ">2.5 放量")]
CHG_BUCKETS = [(-99, -2, "跌>2%"), (-2, 0, "-2~0"), (0, 3, "0~3%"),
               (3, 7, "3~7%"), (7, 99, "涨>7%")]


def _bucket(v, table):
    for lo, hi, name in table:
        if lo <= v < hi:
            return name
    return table[-1][2]


def _stat(vals):
    n = len(vals)
    if not n:
        return None
    pos = [v for v in vals if v > 0]
    neg = [v for v in vals if v <= 0]
    return {
        "n": n,
        "avg": round(statistics.mean(vals), 3),
        "median": round(statistics.median(vals), 3),
        "win": round(sum(1 for v in vals if v >= 1.0) / n * 100, 1),
        "qual": round(sum(1 for v in vals if v >= 0.1) / n * 100, 1),
        "pl": round((statistics.mean(pos) / abs(statistics.mean(neg)))
                    if pos and neg else 0.0, 2),
    }


def run(days=500, min_bars=80):
    from kline.kline_store import load_store
    store = load_store() or {}
    vr_map, chg_map, combo_map = {}, {}, {}

    def push(d, k, v):
        d.setdefault(k, []).append(v)

    used = 0
    for code, ent in store.items():
        if not (code.startswith("sh") or code.startswith("sz")):
            continue
        snaps = [s for s in (ent.get("snaps") or []) if isinstance(s, dict)]
        if len(snaps) < min_bars:
            continue
        # 清洗坏点
        clean, prev = [], None
        for s in snaps:
            try:
                c = float(s.get("close") or 0)
            except (TypeError, ValueError):
                continue
            if c <= 0:
                continue
            if prev and abs(c / prev - 1) > 0.21:
                continue
            clean.append(s)
            prev = c
        if len(clean) < min_bars:
            continue
        used += 1
        start = max(6, len(clean) - days)
        for i in range(start, len(clean) - 11):
            amt = []
            for j in range(i - 5, i):
                a = clean[j].get("amount")
                if a in (None, "", 0):
                    a = clean[j].get("volume")
                try:
                    amt.append(float(a or 0))
                except (TypeError, ValueError):
                    amt.append(0.0)
            base = statistics.mean(amt) if amt else 0
            cur = clean[i].get("amount")
            if cur in (None, "", 0):
                cur = clean[i].get("volume")
            try:
                cur = float(cur or 0)
            except (TypeError, ValueError):
                cur = 0.0
            if base <= 0 or cur <= 0:
                continue
            vr = cur / base
            c0 = float(clean[i]["close"])
            chg = (c0 / float(clean[i - 1]["close"]) - 1) * 100
            if abs(chg) > 21:
                continue
            try:
                c5 = float(clean[i + 5]["close"])
                c10 = float(clean[i + 10]["close"])
            except (IndexError, KeyError, TypeError):
                continue
            if c5 <= 0 or c10 <= 0:
                continue
            f5 = (c5 / c0 - 1) * 100
            f10 = (c10 / c0 - 1) * 100
            push(vr_map, _bucket(vr, VR_BUCKETS), f5)
            push(chg_map, _bucket(chg, CHG_BUCKETS), f5)
            combo_map.setdefault(_bucket(vr, VR_BUCKETS), {}) \
                     .setdefault(_bucket(chg, CHG_BUCKETS), []).append(f5)

    result = {
        "generated_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "caliber": "量能代理 vr=当日额/前5日均额（非东财净流入），fwd5/fwd10 收盘",
        "days": days, "stocks": used,
        "by_vr_fwd5": {k: _stat(v) for k, v in sorted(vr_map.items())},
        "by_chg_fwd5": {k: _stat(v) for k, v in sorted(chg_map.items())},
        "combo_vr_x_chg_fwd5": {vr: {ch: _stat(v) for ch, v in d.items()}
                                for vr, d in sorted(combo_map.items())},
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    print("=== 资金流代理回测（%d 只 × 近 %d 交易日）===" % (used, days))
    print("按量能比 vr 分桶（fwd5）：")
    print("  %-10s %6s %8s %7s %7s %6s" % ("vr", "n", "均值%", "胜率%", "合格%", "盈亏比"))
    for k, s in result["by_vr_fwd5"].items():
        if s:
            print("  %-10s %6d %8.2f %7.1f %7.1f %6.2f"
                  % (k, s["n"], s["avg"], s["win"], s["qual"], s["pl"]))
    print("按当日涨幅分桶（fwd5）：")
    for k, s in result["by_chg_fwd5"].items():
        if s:
            print("  %-10s %6d %8.2f %7.1f %7.1f %6.2f"
                  % (k, s["n"], s["avg"], s["win"], s["qual"], s["pl"]))
    print("交叉：放量(>1.5) × 涨幅")
    for vr in (">2.5 放量", "1.5~2.5"):
        d = result["combo_vr_x_chg_fwd5"].get(vr) or {}
        for ch, s in d.items():
            if s and s["n"] >= 200:
                print("  vr=%-9s chg=%-7s n=%-6d 均值%+.2f 胜率%.1f 盈亏比%.2f"
                      % (vr, ch, s["n"], s["avg"], s["win"], s["pl"]))
    print("→ %s" % OUT)
    return result


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=500)
    a = ap.parse_args()
    run(days=a.days)
