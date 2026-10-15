# -*- coding: utf-8 -*-
"""日内回归带做T 回测（分钟/tick 级）—— 算法单一事实源在 PC(smalltools)。

本模块与 core.data_source.get_intraday_bars() 配合：后者提供历史分钟数据，
未接入时可用 --demo 跑合成日内路径，验证引擎与口径（数字仅供方法演示，非真实收益）。

方法（无未来函数）：
  - 用 T-1 日线经 avg_anchor_v2 算出当日锚 anchor 与回归带 [lo, hi]（与盘中 live 同口径）。
  - 遍历当日分钟序列，做"均值回归"双边做T（假设已持有底仓，可高抛低吸）：
      * FLAT 且 price < lo        -> BUY   (低吸：触下轨买)
      * LONG 且 price >= anchor   -> SELL  (回均价兑现)
      * FLAT 且 price > hi        -> SELL  (高抛：触上轨卖)
      * SHORT 且 price <= anchor  -> BUY   (回均价接回)
      * 收盘未平仓 -> 以末根价平仓
  - 每笔记录 买/卖价、盈亏%、持有分钟；汇总 笔数 / 胜率 / 平均盈亏% / 盈亏比 / 累计%。

数据合约：core.data_source.get_intraday_bars(secid, date) -> [{t, price, high, low, vol}]
升序，约 240 根/日。

用法：
  python smalltools/_t_intraday_bt.py --demo 601088           # 合成路径验证引擎
  python smalltools/_t_intraday_bt.py --codes 601088 600188   # 接真实分钟数据回测
  python smalltools/_t_intraday_bt.py --batch                 # 对全部持仓回测
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
REPO_ROOT = os.path.dirname(HERE)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

COST_PCT = 0.30  # 一笔完整做T(买+卖)双边成本余量≈0.3%


# ── 分钟数据加载（接 core，未接入则回退 None）───────────────────────
def load_minutes(code, date):
    """优先 core.data_source.get_intraday_bars；未接入返回 None。"""
    try:
        from core.data_source import get_intraday_bars
        bars = get_intraday_bars(code, date)
        if bars:
            return bars
    except Exception:
        pass
    return None


def demo_minutes(snap, seed=0):
    """用当日日线 OHLC 合成一段 240 根分钟序列（随机游走，命中 H/L/C）。
    仅用于验证引擎口径，数字无预测意义。"""
    import random
    rnd = random.Random(seed)
    o = float(snap.get("open") or 0); h = float(snap.get("high") or 0)
    l = float(snap.get("low") or 0); c = float(snap.get("close") or 0)
    if not (o and h and l and c):
        return []
    px = o
    out = []
    n = 240
    for i in range(n):
        frac = (i + 1) / n
        target = o + (c - o) * frac
        step = (target - px) * 0.05 + rnd.uniform(-1, 1) * (h - l) * 0.02
        px = max(l * 0.999, min(h * 1.001, px + step))
        if i == int(n * 0.3):
            px = l
        if i == int(n * 0.7):
            px = h
        out.append({"t": i, "price": round(px, 3), "high": round(px, 3),
                    "low": round(px, 3), "vol": 0})
    out[-1]["price"] = c
    return out


# ── 单日模拟 ───────────────────────────────────────────────────────
def simulate_day(snaps, t, minutes, k=0.6, cost=COST_PCT):
    """返回 (trades, anchor, lo, hi, regime, lowvol)。trades: list of dict。"""
    from _t_avg_pred import avg_anchor_v2
    res = avg_anchor_v2(snaps, t, 0.0, k)
    anchor, lo, hi, regime, lowvol = res[0], res[1], res[2], res[3], res[4]
    if anchor is None or lowvol or not minutes:
        return [], anchor, lo, hi, regime, lowvol
    trades = []
    state = 0  # 0 FLAT, 1 LONG(低吸待兑现), -1 SHORT(高抛待接回)
    buy_px = sell_px = 0.0
    for m in minutes:
        px = float(m.get("price") or m.get("close") or 0)
        if px <= 0:
            continue
        if state == 0:
            if px < lo:
                state = 1; buy_px = px
            elif px > hi:
                state = -1; sell_px = px
        elif state == 1:
            if px >= anchor:
                trades.append({"side": "LONG", "buy": buy_px, "sell": px,
                               "pnl": (px - buy_px) / buy_px * 100 - cost})
                state = 0
        elif state == -1:
            if px <= anchor:
                trades.append({"side": "SHORT", "buy": px, "sell": sell_px,
                               "pnl": (sell_px - px) / sell_px * 100 - cost})
                state = 0
    if state == 1 and minutes:
        px = float(minutes[-1].get("price") or minutes[-1].get("close") or 0)
        if px > 0:
            trades.append({"side": "LONG", "buy": buy_px, "sell": px,
                           "pnl": (px - buy_px) / buy_px * 100 - cost})
    elif state == -1 and minutes:
        px = float(minutes[-1].get("price") or minutes[-1].get("close") or 0)
        if px > 0:
            trades.append({"side": "SHORT", "buy": px, "sell": sell_px,
                           "pnl": (sell_px - px) / sell_px * 100 - cost})
    return trades, anchor, lo, hi, regime, lowvol


# ── 回测聚合 ───────────────────────────────────────────────────────
def run_backtest(codes, k=0.6, demo=False):
    from _t_avg_pred import snaps_of
    all_tr = []
    for code in codes:
        snaps = snaps_of(code, 400)
        if len(snaps) < 60:
            continue
        for t in range(1, len(snaps)):
            date = snaps[t].get("date", "")
            minutes = demo_minutes(snaps[t], seed=t) if demo else load_minutes(code, date)
            if not minutes:
                continue
            trades, *_ = simulate_day(snaps, t, minutes, k)
            all_tr.extend(trades)
    if not all_tr:
        print("无可用分钟数据（demo=False 且 core 未接入历史分钟源）。用 --demo 验证引擎。")
        return
    wins = [x for x in all_tr if x["pnl"] > 0]
    losses = [x for x in all_tr if x["pnl"] <= 0]
    avg_win = sum(x["pnl"] for x in wins) / len(wins) if wins else 0.0
    avg_loss = sum(x["pnl"] for x in losses) / len(losses) if losses else 0.0
    pl_ratio = (avg_win / abs(avg_loss)) if avg_loss else float("inf")
    total = sum(x["pnl"] for x in all_tr)
    print("\n═══ 日内回归带做T 回测 (k=%.2f, %s) ═══" % (k, "DEMO合成" if demo else "真实分钟"))
    print("笔数 %d | 胜率 %.1f%% | 平均每笔 %.3f%% | 盈亏比 %.2f | 累计 %.2f%%"
          % (len(all_tr), len(wins) / len(all_tr) * 100,
             total / len(all_tr), pl_ratio, total))
    print("盈利笔均 +%.3f%% | 亏损笔均 %.3f%%" % (avg_win, avg_loss))


def _codes(args):
    if args.batch:
        from _t_avg_pred import holdings_codes
        return holdings_codes() or []
    return list(args.codes) or []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*", default=[])
    ap.add_argument("--batch", action="store_true")
    ap.add_argument("--demo", action="store_true",
                    help="用合成日内路径验证引擎(非真实收益)")
    ap.add_argument("--k", type=float, default=0.6)
    args = ap.parse_args()
    codes = _codes(args)
    if not codes:
        ap.error("需要 --codes 或 --batch")
    run_backtest(codes, k=args.k, demo=args.demo)


if __name__ == "__main__":
    main()
