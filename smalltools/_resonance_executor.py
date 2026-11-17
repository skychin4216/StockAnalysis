# -*- coding: utf-8 -*-
"""共振交易·真实下单执行器（2026-11-18 用户：「上面的思路应用到真实下单里」）。

把已验证的动态挂单闭环接到真实下单链路：
  买：候选(有效票) → 动态挂单价(_resonance_order) → 实盘开关(_live_trade_switch 三闸)
      → _trade_gateway.build("qmt"/"paper") → 限价单
  卖：持仓 → 卖共振确认 → 次日开盘卖（用户铁律：**卖共振信号发出前不卖**）

安全（fail-closed）：
  - 真单必须 TRADE_LIVE=1 AND LIVE_TRADING=1 AND LIVE_RESONANCE=1；默认全关=模拟。
  - 有效性过滤：历史共振买入均收益≤0 的票不买（_resonance_trade.eval_effectiveness）。
  - 风控：复用 trade_gateway.place 的 risk_check + data/trade_guard.json 闸门。
  - 状态去重：每日每票只买一次（data/_resonance_orders.jsonl）。

用法：
  python smalltools/_resonance_executor.py --dry              # 模拟（默认，不真下单）
  python smalltools/_resonance_executor.py --dry --check      # 只检查候选与挂单价，不下单
  python smalltools/_resonance_executor.py                    # 走开关判定（默认仍模拟，除非三闸全开）
  python smalltools/_resonance_executor.py --sell             # 卖共振平仓检查
"""
from __future__ import print_function
import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)

from _kline_store import load_store                       # noqa: E402
from _watch_resonance_buy import _signal_points           # noqa: E402
from _resonance_trade import eval_effectiveness           # noqa: E402
from _resonance_order import dynamic_order                # noqa: E402

ORDER_LOG = os.path.join(ROOT, "data", "_resonance_orders.jsonl")
HOLDINGS = os.path.join(ROOT, "data", "_quant_holdings.json")


def _today():
    return dt.date.today().isoformat()


def _already_bought(code, today):
    try:
        with open(ORDER_LOG, "r", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("code") == code and r.get("date") == today and r.get("side") == "buy":
                    return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _log(rec):
    rec = dict(rec)
    rec.setdefault("ts", dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    with open(ORDER_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def candidates(store, max_items=5, min_strong=3):
    """从全池挑：当日买共振≥3、趋势非下跌、历史共振有效、给出动态挂单价。"""
    out = []
    for code, item in store.items():
        if code.startswith(("sh000", "sz399")):
            continue
        snaps = [s for s in (item.get("snaps") or []) if s.get("close") and s.get("date", "") >= "2022-01-01"]
        if len(snaps) < 90:
            continue
        sig = _signal_points(snaps[-80:])
        buy = {}; sell = {}
        for name, (bs, ss) in sig.items():
            for i in bs: buy[i] = buy.get(i, 0) + 1
            for i in ss: sell[i] = sell.get(i, 0) + 1
        last = len(snaps[-80:]) - 1
        if buy.get(last, 0) < min_strong:
            continue
        # 卖共振抵消：末根有强卖则不买
        if sell.get(last, 0) >= min_strong:
            continue
        win = snaps[-80:]
        order = dynamic_order(win, idx=last, live_price=0.0, strength=buy[last], code=code)
        if order.get("action") == "SKIP":
            continue
        # 有效性过滤（均收益≤0 的票不买）
        avg, wr, n, valid = eval_effectiveness(win, min_strong=min_strong, max_hold=10, code=code)
        if n >= 2 and not valid:
            continue
        out.append({
            "code": code, "name": item.get("name", ""), "resonance": buy[last],
            "trend": order.get("trend"), "action": order["action"],
            "price": round(order["price"], 3), "reason": order["reason"],
            "eff_avg": avg, "eff_win": wr, "eff_n": n,
        })
    # 排序：共振强 → 历史有效收益高
    out.sort(key=lambda x: (-x["resonance"], -x["eff_avg"]))
    return out[:max_items]


def sell_candidates(store):
    """持仓中当日出现卖共振 → 次日开盘卖（用户铁律：卖共振前不卖）。"""
    try:
        with open(HOLDINGS, "r", encoding="utf-8") as f:
            holds = json.load(f).get("positions") or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for p in holds:
        code = p.get("code") or p.get("symbol")
        snaps = [s for s in (store.get(code, {}).get("snaps") or []) if s.get("close")][-80:]
        if len(snaps) < 30:
            continue
        sig = _signal_points(snaps)
        sell = {}
        for name, (_, ss) in sig.items():
            for i in ss: sell[i] = sell.get(i, 0) + 1
        last = len(snaps) - 1
        if sell.get(last, 0) >= 3:
            out.append({
                "code": code, "name": p.get("name", ""),
                "sell_signal": sell[last], "date": snaps[last]["date"],
                "next_open": None,   # 实盘：次日开盘价（盘中由实时价填）
            })
    return out


def live_allowed():
    try:
        import _live_trade_switch as lts
        return lts.should_live("resonance")
    except Exception as e:  # noqa: BLE001
        return False, "实盘开关模块不可用：%s" % e


def place_buys(cands, do_order=False, capital_each=10000.0):
    import _trade_gateway as tg
    ok_live, why = live_allowed()
    gateway = "qmt" if (ok_live and do_order) else "paper"
    gw = tg.build(gateway, dry_run=not (ok_live and do_order))
    today = _today()
    built = []
    for c in cands:
        if _already_bought(c["code"], today):
            continue
        px = c["price"]
        if px <= 0:
            continue
        qty = max(100, int(capital_each / px / 100) * 100)
        built.append(tg.Order(
            symbol=c["code"], side="buy", qty=qty, price=px, order_type="limit",
            reason="共振动态挂单[%s] res%d trend%s eff%.2f%%" % (
                c["action"], c["resonance"], c["trend"], c["eff_avg"])))
    if not built:
        return {"gateway": gateway, "reason": why if do_order else "dry", "ok": [], "rejected": []}
    res = gw.place(built, reason="resonance dynamic order")
    for o in built:
        _log({"date": today, "code": o.symbol, "side": "buy", "price": o.price,
              "qty": o.qty, "gateway": gateway, "live": (ok_live and do_order),
              "reason": o.reason})
    return dict(res, gateway=gateway, reason=why if do_order else "dry")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="强制模拟（默认行为，安全）")
    ap.add_argument("--check", action="store_true", help="只检查候选/挂单价，不下单")
    ap.add_argument("--sell", action="store_true", help="卖共振平仓检查")
    ap.add_argument("--max", type=int, default=5)
    a = ap.parse_args()

    store = load_store()
    if a.sell:
        sells = sell_candidates(store)
        print("=== 卖共振平仓信号（卖共振前不卖）===")
        for s in sells:
            print("  %s %s 卖共振%d @%s → 次日开盘卖" % (
                s["code"], s["name"], s["sell_signal"], s["date"]))
        if not sells:
            print("  无卖共振信号，继续持有")
        return

    cands = candidates(store, max_items=a.max)
    print("=== 共振买入候选（动态挂单）===")
    for c in cands:
        print("  %s %s 共振%d 趋势%s → %s %.2f (eff %.2f%%/%d笔)" % (
            c["code"], c["name"], c["resonance"], c["trend"],
            c["action"], c["price"], c["eff_avg"], c["eff_n"]))
    if not cands:
        print("  无符合条件的候选")
        return
    if a.check:
        print("  --check：只检查不下单")
        return
    do_order = (not a.dry)
    res = place_buys(cands, do_order=do_order)
    print("下单结果 gateway=%s reason=%s ok=%d rejected=%d" % (
        res.get("gateway"), res.get("reason"), len(res.get("ok") or []), len(res.get("rejected") or [])))


if __name__ == "__main__":
    main()
