# -*- coding: utf-8 -*-
"""生产订单「动态风控闸」阈值 A/B（2026-12-06）。

`smalltools/live/auto_orders.dynamic_gate()` 提出三条默认关闭的规则：
  · 上证当日 ≤ -2%  → 暂停新开仓 + 撤未消费指令
  · -2% < 当日 ≤ -1% → 单轮上限 2 只 + 风险预算减半
  · 上证当日 ≥ +2%  → 不追高，单轮上限 2 只

本脚本用 `data/kline_store.json` 里 sh000001 的全历史日线，按当日涨跌分桶，
统计**后续 1/5/10 日指数收益**（若当天不新开仓，避开的市场漂移），
给出阈值方向是否有统计支持、触发频率，以及生产是否该切 on。

⚠ 口径限制：指数 ≠ 个股组合收益，无逐日真实推送持仓可对齐，
   所以结论只用于「阈值方向 / 触发频率」，不能直接换算成策略 pp。

用法：
    python smalltools/live/order_dynamic_bt.py
    python smalltools/live/order_dynamic_bt.py --start 2019-01-01
落盘：data/stats_archive/order_dynamic_bt.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "smalltools"))
OUT = os.path.join(ROOT, "data", "stats_archive", "order_dynamic_bt.json")

BUCKETS = [
    ("全样本", None),
    ("急跌 chg≤-2%（暂停新开仓）", lambda c: c <= -2.0),
    ("走弱 -2%<chg≤-1%（减半）", lambda c: -2.0 < c <= -1.0),
    ("平稳 -1%<chg<1%", lambda c: -1.0 < c < 1.0),
    ("偏强 1%≤chg<2%", lambda c: 1.0 <= c < 2.0),
    ("急涨 chg≥2%（不追高）", lambda c: c >= 2.0),
]


def load_index(start: str, code: str = "sh000001"):
    from kline import kline_store as K
    snaps = (K.load_store().get(code) or {}).get("snaps") or []
    rows, prev = [], None
    for s in snaps:
        d = str(s.get("date") or "")
        if d < start:
            continue
        try:
            c = float(s.get("close") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c <= 0:                      # 复权坏点：断开基准
            prev = None
            continue
        chg = (c / prev - 1.0) * 100.0 if prev else None
        if chg is not None and abs(chg) > 21.0:   # 脏 K 线不进统计
            prev = c
            continue
        rows.append({"date": d, "close": c, "chg": chg})
        prev = c
    return rows


def stat(vals):
    a = [x for x in vals if x is not None]
    if not a:
        return {"n": 0}
    win = [x for x in a if x > 0]
    los = [x for x in a if x <= 0]
    s = sorted(a)
    return {
        "n": len(a),
        "win": round(100.0 * len(win) / len(a), 1),
        "mean": round(sum(a) / len(a), 2),
        "med": round(s[len(s) // 2], 2),
        "pl": (round((sum(win) / len(win)) / abs(sum(los) / len(los)), 2)
               if win and los and sum(los) != 0 else None),
    }


def fwd(rows, i, h):
    return ((rows[i + h]["close"] / rows[i]["close"] - 1.0) * 100.0
            if i + h < len(rows) else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2008-01-01")
    a = ap.parse_args()
    rows = load_index(a.start)
    total = sum(1 for r in rows if r["chg"] is not None)
    print("⏳ sh000001 日线 %d 根（%s ~ %s）" %
          (len(rows), rows[0]["date"], rows[-1]["date"]), flush=True)

    out_rows = []
    for label, cond in BUCKETS:
        idx = [i for i, r in enumerate(rows)
               if r["chg"] is not None and (cond is None or cond(r["chg"]))]
        rec = {"bucket": label, "n": len(idx),
               "trigger_pct": round(100.0 * len(idx) / total, 2) if total else 0.0}
        for h in (1, 5, 10):
            rec["fwd%d" % h] = stat([fwd(rows, i, h) for i in idx])
        out_rows.append(rec)

    by = {r["bucket"]: r for r in out_rows}
    all5 = by["全样本"]["fwd5"]["mean"]
    panic = next(r for r in out_rows if r["bucket"].startswith("急跌"))
    weak = next(r for r in out_rows if r["bucket"].startswith("走弱"))
    surge = next(r for r in out_rows if r["bucket"].startswith("急涨"))
    bits = [
        "全样本后续5日均 %+.2f%%；" % all5,
        "急跌日(n=%d, 触发%.2f%%) 后续5日 %+.2f%%/胜%.1f%% → %s；" % (
            panic["n"], panic["trigger_pct"], panic["fwd5"]["mean"], panic["fwd5"]["win"],
            "暂停新开仓方向有支持" if panic["fwd5"]["mean"] < all5 else "暂停新开仓反而错过反弹"),
        "走弱日(n=%d) %+.2f%% → %s；" % (
            weak["n"], weak["fwd5"]["mean"],
            "减半有支持" if weak["fwd5"]["mean"] < all5 else "减半无支持"),
        "急涨日(n=%d) %+.2f%% → %s。" % (
            surge["n"], surge["fwd5"]["mean"],
            "不追高有支持" if surge["fwd5"]["mean"] < all5 else "不追高会踏空"),
    ]
    conclusion = ("".join(bits)
                  + " 结论：仅作阈值方向参考；指数≠个股组合、无逐日推送持仓可对齐，"
                    "AUTO_ORDERS_DYNAMIC 保持默认 off，切 on 前需用真实推送前向收益复核。")

    out = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "生产订单动态风控闸阈值 A/B（上证日线）",
        "cmd": "python smalltools/live/order_dynamic_bt.py --start %s" % a.start,
        "n": total,
        "window": {"start": rows[0]["date"], "end": rows[-1]["date"]},
        "rows": out_rows,
        "conclusion": conclusion,
        "limits": "指数代理，不含个股选择 alpha；不含新闻/熔断（无逐日 MAJOR 标注）；"
                  "fwd5=收盘到收盘，未计交易成本。",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print("\n" + "=" * 96)
    print("%-30s %8s %9s %10s %10s %10s" %
          ("分桶", "n", "触发%", "fwd1", "fwd5", "fwd5胜率"))
    for r in out_rows:
        print("%-30s %8d %8.2f%% %+9.2f%% %+9.2f%% %9.1f%%" % (
            r["bucket"], r["n"], r["trigger_pct"],
            r["fwd1"].get("mean", 0), r["fwd5"].get("mean", 0),
            r["fwd5"].get("win", 0)))
    print("=" * 96)
    print("结论：" + conclusion)
    print("落盘 → " + OUT)


if __name__ == "__main__":
    main()
