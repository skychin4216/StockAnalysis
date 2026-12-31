# -*- coding: utf-8 -*-
"""人工买入后的自动高抛协作（2026-12-30 用户诉求，手册 §301/§304）。

场景：用户在下行阶段手工买入（如 588170 0.690×20400），希望系统自动在 0.695~0.700
挂卖做T、保留资金空间；用户单与策略单归属分离、但在途敞口统一聚合。

口径（§301 246 日 QMT 1m 统计 + §302 阶梯思路）：
  · 档1 = 买入价 + 0.005（0.695 ≈ +0.72%，对应下午 +0.8% 档触及 55.7%），卖 1/2；
  · 档2 = 买入价 + 0.010（0.700 ≈ +1.45%），卖余量；
  · 自动扣除已在途的「人工+策略」卖单（inflight_exposure），不重复挂单；
  · 14:45 未成交撤单，不追跌；不做回补（下行阶段板块 trend=down 只许高抛减仓）；
  · 挂单标记 `AUTO|ASSIST|...`（归属 STRATEGY，人工可随时撤销，优先级最高）。

默认 --dry 只打印建议；--place 且 TRADE_LIVE 总闸开启才真报单。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _find_manual_buy(c6, avg_hint=0.0, qty_hint=0):
    """从 orders_export.json 找当日人工买入成交（无策略标记且已成/部成）。"""
    p = os.path.join(ROOT, "data", "qmt_bridge", "orders_export.json")
    try:
        doc = json.load(open(p, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return None
    cands = []
    for r in (doc.get("orders") or []):
        if c6 not in str(r.get("code") or "")[-6:]:
            continue
        if str(r.get("side") or "").lower() != "buy":
            continue
        from qmt import qmt_order_monitor as QM
        if QM._is_strategy_order(r):
            continue
        qty = int(r.get("traded") or 0) or (int(r.get("qty") or 0) if str(r.get("status")) in ("56", "已成") else 0)
        px = float(r.get("price") or 0)
        if qty > 0 and px > 0:
            cands.append({"price": px, "qty": qty, "time": r.get("time"), "order_id": r.get("order_id")})
    if not cands:
        return None
    if avg_hint > 0:
        near = [c for c in cands if abs(c["price"] - avg_hint) <= 0.003]
        if near:
            cands = near
    if qty_hint > 0:
        near = [c for c in cands if abs(c["qty"] - qty_hint) <= max(100, qty_hint * 0.2)]
        if near:
            cands = near
    return cands[-1]


def _sold_since_buy(c6, buy):
    """人工买入之后已成交的卖量（含人工单与策略单），防止重复高抛同一批仓位。"""
    p = os.path.join(ROOT, "data", "qmt_bridge", "orders_export.json")
    try:
        doc = json.load(open(p, encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return 0
    buy_t = str(buy.get("time") or "")
    total = 0
    for r in (doc.get("orders") or []):
        if c6 not in str(r.get("code") or "")[-6:]:
            continue
        if str(r.get("side") or "").lower() != "sell":
            continue
        t = str(r.get("time") or "")
        if buy_t and t and t < buy_t:
            continue
        st = str(r.get("status") if r.get("status") is not None else "")
        st_txt = str(r.get("status_text") or "")
        if st in ("53", "54", "56", "57") or any(x in st_txt for x in ("部撤", "已撤", "已成", "废单")):
            total += int(r.get("traded") or 0)
    return total


def plan(c6, avg=None, qty=None, step1=0.005, step2=0.010):
    """给出人工买入后的自动高抛两档计划（扣减在途卖单，不重复挂）。"""
    c6 = "".join(ch for ch in str(c6 or "") if ch.isdigit())[-6:]
    buy = _find_manual_buy(c6, float(avg or 0), int(qty or 0))
    if not buy and float(avg or 0) > 0 and int(qty or 0) > 0:
        buy = {"price": float(avg), "qty": int(qty), "time": "", "order_id": ""}
    if not buy:
        return {"ok": False, "why": "当日未找到人工买入成交（或传入 --avg/--qty）"}
    ep, eq = float(buy["price"]), int(buy["qty"])
    from qmt import inflight_exposure as IE
    infl = (IE.snapshot([c6]) or {}).get(c6) or {}
    # 保守：已在途卖单 + 买入后已成交卖单（人工+策略）都占用高抛额度，避免重复卖同一批仓位
    done_sell = _sold_since_buy(c6, buy)
    remain = max(0, eq - int(infl.get("active_sell") or 0) - done_sell)
    if remain < 100:
        return {"ok": False, "why": "人工买入后已挂/已成卖单已覆盖该批仓位（已成%d/在途%d）" % (
            done_sell, int(infl.get("active_sell") or 0)),
            "code": c6, "buy": buy, "inflight": infl, "done_sell": done_sell, "rows": []}
    q1 = (remain // 2 // 100) * 100
    q2 = ((remain - q1) // 100) * 100
    px1, px2 = round(ep + step1, 3), round(ep + step2, 3)
    rows = []
    if q1 > 0:
        rows.append({"price": px1, "qty": q1, "pct": round((px1 / ep - 1) * 100, 2),
                     "tag": "AUTO|ASSIST|人工买%.3f|档1" % ep})
    if q2 > 0:
        rows.append({"price": px2, "qty": q2, "pct": round((px2 / ep - 1) * 100, 2),
                     "tag": "AUTO|ASSIST|人工买%.3f|档2" % ep})
    return {"ok": bool(rows), "code": c6, "buy": buy, "inflight": infl,
            "done_sell": done_sell, "cutoff": "14:45", "rows": rows,
            "note": "人工单与策略单归属分离，在途敞口统一聚合；14:45 未成交撤单，不做回补"}


def place(res, dry=True):
    if not res.get("ok") or dry:
        return {"placed": 0, "dry": dry}
    if time.strftime("%H%M") >= "1445":
        return {"placed": 0, "dry": False, "why": "已过14:45截止，不新挂高抛"}
    from trade import trade_gateway as tg
    from t import t_order_gate as G
    from live import live_trade_switch as LTS
    ok_live, _why = LTS.should_live("resonance")
    if not ok_live:
        return {"placed": 0, "dry": False, "why": "实盘总闸未开，拒单"}
    gw = tg.build("qmt", dry_run=False)
    built = []
    for r in res["rows"]:
        order = {"code": res["code"], "side": "sell", "price": r["price"],
                 "qty": r["qty"], "reason": r["tag"]}
        allow, why, gate = G.check(order)
        if not allow:
            continue
        built.append(tg.Order(symbol=res["code"], side="sell", qty=r["qty"],
                              price=r["price"], order_type="limit", reason=r["tag"]))
    if not built:
        return {"placed": 0, "dry": False, "why": "全部被下单闸拦截"}
    out = gw.place(built, reason="assist manual T [%s]" % res["code"])
    return {"placed": len(out.get("ok") or []), "dry": False, "result": out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="588170")
    ap.add_argument("--avg", type=float, default=0.0)
    ap.add_argument("--qty", type=int, default=0)
    ap.add_argument("--place", action="store_true")
    a = ap.parse_args()
    res = plan(a.code, a.avg, a.qty)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if a.place:
        print("下单：", json.dumps(place(res, dry=False), ensure_ascii=False))


if __name__ == "__main__":
    main()
