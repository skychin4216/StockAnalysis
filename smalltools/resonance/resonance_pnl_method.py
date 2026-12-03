# -*- coding: utf-8 -*-
"""共振交易「收益口径」对比分析（2026-11-18 用户要求先分析后决定）。

用户核心约束：**卖出共振信号发出之前，不卖出**。
用户疑问：固定持有N日收盘价差只能说明趋势方向、不是收益；
          那买入价/卖出价到底怎么定才最合理？

本脚本对比 5 种口径（同一批买共振信号，兖矿 sh600188 或全池可指定）：
  A 收盘→N日收盘       fwd(N)：信号日收盘买、N日后收盘卖（只说明趋势，非交易）
  B 收盘→卖共振        信号日收盘买、卖共振次日开盘卖（高估买价=追高）
  C T+1开盘→卖共振     当前 pairedStats 口径（无未来函数，但买价是开盘非低吸）
  D 当日low→卖共振     理想上限（实盘难精准买最低，仅作参照）
  E 挂单价→卖共振【推荐】信号日算低吸挂单价(均线下方)，T+1 若 low≤挂单价则成交，
                        否则踏空；卖共振次日开盘卖。全程无未来函数、可执行。

落盘 data/_stats/resonance_pnl_method.json。
"""
from __future__ import print_function
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)

from kline.kline_store import load_store, sanitize_snaps  # 2026-11-18 消费端消毒                    # noqa: E402
from resonance.resonance_signals import _signal_points        # noqa: E402
from resonance.resonance_range import predict_resonance_range   # noqa: E402
from resonance.resonance_order import dynamic_order             # noqa: E402  动态挂单(趋势决定低吸/中档)


# 2026-11-18 审查修 #15：max_hold 与生产/其它回测统一为 10（旧版 20 导致结论不可横比）
def analyze(snaps, min_strong=3, max_hold=10, code=""):
    sig = _signal_points(snaps)
    buy = {}
    sell = {}
    for name, (bs, ss) in sig.items():
        for i in bs:
            buy[i] = buy.get(i, 0) + 1
        for i in ss:
            sell[i] = sell.get(i, 0) + 1
    buys = sorted(i for i, v in buy.items() if v >= min_strong)
    sells = sorted(i for i, v in sell.items() if v >= min_strong)
    n = len(snaps)

    def sell_price(s):
        """卖共振次日开盘；无次日则 None（真实卖出必须等卖信号）。"""
        if s is None or s >= n - 1:
            return None
        return float(snaps[s + 1]["open"])

    rows = []
    for b in buys:
        if b < 20 or b >= n - 1:
            continue
        s = next((x for x in sells if x > b and x <= b + max_hold), None)
        close_b = float(snaps[b]["close"])
        low_b = float(snaps[b]["low"])
        open_n = float(snaps[b + 1]["open"])
        low_n = float(snaps[b + 1]["low"])
        sp = sell_price(s)
        # E 挂单价：动态决策（趋势向下→低吸档，向上→中档，避免死压下沿踏空）
        sub = snaps[:b + 1]
        order = dynamic_order(sub, idx=b, live_price=0.0,
                              strength=buy[b], code=code)
        order_px = order.get("price") if order.get("action") in ("ORDER_LOW", "ORDER_MID", "BUY_NOW") else None
        filled = bool(order_px and low_n <= order_px)
        fill_px = min(open_n, order_px) if filled else None   # 开盘更低则开盘成交

        def r(entry):
            return round((sp - entry) / entry * 100, 2) if (sp and entry and entry > 0) else None

        # 2026-11-18 审查修 #4：A 口径应是「信号日收盘 → N 日后收盘」的趋势参考，
        # 旧版误用 r(close_b)（=卖共振次日开盘 sp），导致 A 与 B 完全相同。
        def r_fixed(entry, exit_px):
            return round((exit_px - entry) / entry * 100, 2) if (exit_px and entry and entry > 0) else None

        rows.append({
            "buy_date": snaps[b]["date"], "res": buy[b],
            "sell_date": snaps[s]["date"] if s is not None else None,
            "A_收盘→3日": r_fixed(close_b, float(snaps[b + 3]["close"])) if b + 3 < n else None,
            "A_收盘→5日": r_fixed(close_b, float(snaps[b + 5]["close"])) if b + 5 < n else None,
            "B_收盘→卖": r(close_b),
            "C_T1开盘→卖": r(open_n),
            "D_当日low→卖": r(low_b),
            "E_挂单→卖": r(fill_px) if filled else None,
            "挂单价": round(order_px, 3) if order_px else None,
            "成交价": round(fill_px, 3) if filled else None,
            "踏空": not filled,
        })
    return rows


def summarize(rows):
    out = {}
    for key in ["A_收盘→3日", "A_收盘→5日", "B_收盘→卖", "C_T1开盘→卖", "D_当日low→卖", "E_挂单→卖"]:
        vals = [r[key] for r in rows if r.get(key) is not None]
        if not vals:
            out[key] = {"n": 0}
            continue
        wins = [v for v in vals if v > 0]
        out[key] = {
            "n": len(vals),
            "win_pct": round(len(wins) * 100.0 / len(vals), 1),
            "avg_pct": round(sum(vals) / len(vals), 3),
            "median_pct": round(sorted(vals)[len(vals) // 2], 3),
        }
    out["挂单成交率"] = round(sum(1 for r in rows if not r.get("踏空")) * 100.0 / len(rows), 1) if rows else 0
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("code", nargs="?", default="sh600188")
    ap.add_argument("--max-hold", type=int, default=10)
    a = ap.parse_args()
    store = load_store()
    # 2026-11-18 审查修：消费端消毒假跳变（±21% 复权拼接点）
    store = {c: (dict(it, snaps=sanitize_snaps(it.get("snaps") or []))
                 if isinstance(it, dict) else it) for c, it in store.items()}
    item = store.get(a.code) or {}
    snaps = [s for s in item.get("snaps") or [] if s.get("close")][-120:]
    rows = analyze(snaps, max_hold=a.max_hold, code=a.code)
    summary = summarize(rows)
    out = {
        "ts": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "code": a.code, "n_signals": len(rows),
        "conclusion": "E(挂单价→卖共振)为无未来函数且可执行的低吸口径；"
                      "A仅趋势方向非收益；D为理想上限(实盘难达)；B/C买价偏高。",
        "summary": summary, "rows": rows,
    }
    os.makedirs(os.path.join(ROOT, "data", "_stats"), exist_ok=True)
    path = os.path.join(ROOT, "data", "_stats", "resonance_pnl_method.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("=" * 70)
    print("%s 买共振信号 %d 个" % (a.code, len(rows)))
    print("%-16s %6s %8s %10s %10s" % ("口径", "样本", "胜率%", "均收益%", "中位%"))
    for k, v in summary.items():
        if not isinstance(v, dict) or "n" not in v:
            continue
        print("%-16s %6d %8.1f %+10.2f %+10.2f" % (
            k, v["n"], v.get("win_pct", 0), v.get("avg_pct", 0), v.get("median_pct", 0)))
    print("挂单成交率 %.1f%%" % summary.get("挂单成交率", 0))
    print("落盘:", path)


if __name__ == "__main__":
    main()
