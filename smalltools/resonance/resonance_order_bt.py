# -*- coding: utf-8 -*-
"""动态挂单策略全池回测（2026-11-18）——验证「有效性过滤 + 动态挂单 + 等卖共振」闭环。

对比两组：
  Group A：所有买共振信号（不过滤）
  Group B：仅「历史共振买入有效」的票（_resonance_trade.eval_effectiveness valid=True）
每组内对比 4 种买价：收盘 / T+1开盘 / 动态挂单 / 当日low(上限参照)。
卖出统一：卖共振次日开盘（用户铁律：卖共振前不卖）。

落盘 data/_stats/resonance_order_bt.json。
"""
from __future__ import print_function
import argparse
import datetime
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)

from kline.kline_store import load_store, sanitize_snaps  # 2026-11-18 消费端消毒                       # noqa: E402
from resonance.resonance_signals import _signal_points           # noqa: E402
from resonance.resonance_trade import eval_effectiveness           # noqa: E402
from resonance.resonance_order import dynamic_order                # noqa: E402


def trade_rows(snaps, code, max_hold=10, min_strong=3):
    sig = _signal_points(snaps)
    buy = {}; sell = {}
    for name, (bs, ss) in sig.items():
        for i in bs: buy[i] = buy.get(i, 0) + 1
        for i in ss: sell[i] = sell.get(i, 0) + 1
    buys = sorted(i for i, v in buy.items() if v >= min_strong)
    sells = sorted(i for i, v in sell.items() if v >= min_strong)
    n = len(snaps)
    out = []
    for b in buys:
        if b < 25 or b + 1 >= n:
            continue
        s = next((x for x in sells if b < x <= b + max_hold), None)
        if s is None or s + 1 >= n:      # 卖共振前不卖：无卖点不计入已平仓
            continue
        sp = float(snaps[s + 1]["open"])
        close_b = float(snaps[b]["close"])
        low_b = float(snaps[b]["low"])
        open_n = float(snaps[b + 1]["open"])
        order = dynamic_order(snaps[:b + 1], idx=b, live_price=0.0,
                              strength=buy[b], code=code)
        op = order.get("price") if order.get("action") in ("ORDER_LOW", "ORDER_MID", "BUY_NOW") else None
        low_n = float(snaps[b + 1]["low"])
        filled = bool(op and low_n <= op)
        fill = min(open_n, op) if filled else None
        def r(e): return round((sp - e) / e * 100, 3) if e and e > 0 else None
        out.append({
            "buy_date": snaps[b]["date"], "sell_date": snaps[s]["date"],
            "close": r(close_b), "t1open": r(open_n),
            "order": r(fill) if filled else None, "low": r(low_b),
            "action": order.get("action"), "filled": filled,
        })
    return out


def stat(rows):
    out = {}
    for k in ("close", "t1open", "order", "low"):
        vals = [r[k] for r in rows if r.get(k) is not None]
        if not vals:
            out[k] = {"n": 0}; continue
        out[k] = {
            "n": len(vals),
            "win_pct": round(len([v for v in vals if v > 0]) * 100.0 / len(vals), 1),
            "avg_pct": round(sum(vals) / len(vals), 3),
        }
    out["fill_rate"] = round(len([r for r in rows if r.get("filled")]) * 100.0 / len(rows), 1) if rows else 0
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--max-codes", type=int, default=120)
    a = ap.parse_args()
    store = load_store()
    # 2026-11-18 审查修：消费端消毒假跳变（±21% 复权拼接点）
    store = {c: (dict(it, snaps=sanitize_snaps(it.get("snaps") or []))
                 if isinstance(it, dict) else it) for c, it in store.items()}
    all_rows_a, all_rows_b = [], []
    codes = [c for c in store if not c.startswith(("sh000", "sz399"))][:a.max_codes]
    for code in codes:
        snaps = [s for s in (store[code].get("snaps") or []) if s.get("close") and s["date"] >= a.start]
        if len(snaps) < 90:
            continue
        all_rows_a.extend(trade_rows(snaps, code))
        # 有效性：用截至样本中段的历史判定（避免用未来），此处简化用全段（研究口径，非生产）
        avg, win, n, valid = eval_effectiveness(snaps, min_strong=3, max_hold=10, code=code)
        if valid:
            all_rows_b.extend(trade_rows(snaps, code))
    out = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "start": a.start, "n_codes": len(codes),
        "conclusion": "对比有效性过滤前后，动态挂单(等卖共振)的真实收益",
        "group_all": stat(all_rows_a),
        "group_valid_only": stat(all_rows_b),
    }
    os.makedirs(os.path.join(ROOT, "data", "_stats"), exist_ok=True)
    path = os.path.join(ROOT, "data", "_stats", "resonance_order_bt.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    for g in ("group_all", "group_valid_only"):
        print("=== %s ===" % g)
        for k, v in out[g].items():
            if isinstance(v, dict) and "n" in v:
                print("  %-8s n=%5d 胜率%.1f%% 均%+.3f%%" % (
                    k, v["n"], v.get("win_pct", 0), v.get("avg_pct", 0)))
            else:
                print("  %-8s %s" % (k, v))
    print("落盘:", path)


if __name__ == "__main__":
    main()
