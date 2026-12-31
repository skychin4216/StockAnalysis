# -*- coding: utf-8 -*-
"""隔日反T（今日高抛 → 次日更低价接回）通用引擎（2026-12-30 用户口径）。

与「暂时防守减仓」的区别：
  · temporary_defensive：用户未表态，自动算法一律不买回；
  · overnight_reverse_t：用户显式设置买回触发价（可在持仓管理面板操作），
    次日仅在价格 ≤ 触发价时买回、不追高、不超过当日人工净卖量，收盘基准不变。

依据：A股隔夜负收益（上证 58% 低开/均值 −0.37%，中证全指日内胜 57% vs 隔夜 42%），
弱势期高抛→次日低开接回为顺风；反面教训是「偏离均价强制回补」多在趋势日亏损，
故本引擎绝不追高回补、未触发就保持减仓状态。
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

TAG_PREFIX = "OVR_T"


def _c6(raw):
    d = "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]
    return d if len(d) == 6 else ""


def _manual_sells(c6, export=None):
    try:
        doc = export if isinstance(export, dict) else \
            json.load(open(os.path.join(ROOT, "data", "qmt_bridge", "orders_export.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return 0, 0.0
    from qmt import qmt_order_monitor as QM
    qty, amt = 0, 0.0
    for r in (doc.get("orders") or []):
        if not isinstance(r, dict) or _c6(r.get("code")) != c6:
            continue
        if str(r.get("side") or "").lower() != "sell" or QM._is_strategy_order(r):
            continue
        tr = int(r.get("traded") or 0)
        if tr > 0:
            qty += tr
            amt += tr * float(r.get("price") or 0)
    return qty, (amt / qty if qty > 0 else 0.0)


def suggest(c6, export=None):
    """按当日人工卖出均价 + 当日 1m 最低价给出隔日反T买回触发价与股数。"""
    from t import t_auto_params as AP
    c6 = _c6(c6)
    sell_qty, avg_sell = _manual_sells(c6, export)
    if sell_qty <= 0 or avg_sell <= 0:
        return {"ok": False, "reason": "当日无人工卖出成交"}
    bars = AP._qmt_minute_bars(c6)
    low0 = min(float(b.get("l") or 0) for b in bars if float(b.get("l") or 0) > 0) if bars else 0.0
    tick = 0.001 if avg_sell < 10 else 0.01
    # 买回触发价：低于今日最低 2tick 或低于卖出均价 10tick，取更低者（不追高）
    trig = min((low0 - 2 * tick) if low0 > 0 else avg_sell - 10 * tick,
               avg_sell - max(10, int(round(avg_sell * 0.008 / tick))) * tick)
    return {"ok": True, "code": c6, "sell_qty": sell_qty, "sell_avg": round(avg_sell, 3),
            "day_low": round(low0, 3) if low0 > 0 else None,
            "buyback_price": round(max(tick, trig), 3),
            "buyback_qty": sell_qty,
            "basis": "今日人工卖%d股@%.3f / 日低%.3f → 仅跌破%.3f才接回，不追高" % (
                sell_qty, avg_sell, low0, max(tick, trig))}


def plan(c6, dry=True, allow_place=False, quote=None, now_hms=None):
    """对已设置 overnight_reverse_t 意图的票，按实时价判断是否买回。"""
    from t import manual_intent as MI
    from t import t_order_gate as G
    from live import qmt_bridge_order as QBO
    from qmt import request_id as RID
    from market import rt_quote as RT
    c6 = _c6(c6)
    mi = MI.active(c6)
    if not mi or mi.get("mode") != "overnight_reverse_t":
        return {"ok": False, "reason": "未设置隔日反T意图（持仓管理面板可选）", "orders": []}
    if mi.get("placed"):
        return {"ok": False, "reason": "本轮隔日反T已买回，不重复", "orders": []}
    now_hms = now_hms or time.strftime("%H%M")
    if not ("0930" <= now_hms <= "1457"):
        return {"ok": False, "reason": "非交易时段不买回", "orders": []}
    trig = float(mi.get("buyback_price") or 0)
    if trig <= 0:
        return {"ok": False, "reason": "未设买回触发价", "orders": []}
    q = (quote or (RT.rt_quote([("sh" if c6[0] in "569" else "sz") + c6]) or {}))
    rec = next(iter(q.values()), {}) if isinstance(q, dict) else {}
    px = float(rec.get("price") or 0)
    if px <= 0 or px > trig:
        return {"ok": False, "reason": "现价 %.3f > 买回触发价 %.3f → 不追高，保持减仓" % (px, trig),
                "orders": [], "cur_px": px, "trigger": trig}
    lots = int(mi.get("placed_lots") or 0)
    if lots >= 3:
        return {"ok": False, "reason": "隔日反T当日已达3档买回上限", "orders": []}
    from t import t_lot as LOT
    _base = int(mi.get("buyback_qty") or mi.get("net_sell") or 0) or LOT.decide(c6)["qty"]
    qty = min(_base, max(100, LOT.decide(c6)["qty"]))
    qty = (qty // 100) * 100
    qty = min(qty, max(100, int((mi.get("prior_hold") or 400000) * 0.2)))
    if qty <= 0:
        return {"ok": False, "reason": "买回股数不足", "orders": []}
    reason = "%s|隔日反T买回 触发%.3f 现%.3f" % (TAG_PREFIX, trig, px)
    o = QBO.build_order(c6, "", "buy", qty, px, reason=reason, tag_prefix=TAG_PREFIX, sim=False)
    if not o:
        return {"ok": False, "reason": "构造买单失败", "orders": []}
    allow, why, gate = G.check(dict(o, reason=reason))
    if not allow:
        return {"ok": False, "reason": why, "orders": [], "gate": gate}
    res = {"ok": True, "order": o, "request_id": RID.extract(o),
           "cur_px": px, "trigger": trig, "qty": qty, "place_result": None}
    if allow_place and not dry:
        res["place_result"] = QBO.submit_buy_orders([o], reason="隔日反T买回")
        if (res["place_result"] or {}).get("ok"):
            doc = MI._load()
            pos = (doc.get("positions") or {}).get(c6)
            if pos:
                pos["placed_lots"] = int(pos.get("placed_lots") or 0) + 1
                pos["placed"] = pos["placed_lots"] >= 3
                pos["placed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                MI._save(doc)
    return res


def run_once(dry=False):
    from t import manual_intent as MI
    out = []
    for c6, rec in (MI._load().get("positions") or {}).items():
        if rec.get("mode") == "overnight_reverse_t" and not rec.get("cleared") and not rec.get("placed"):
            r = plan(c6, dry=dry, allow_place=not dry)
            if r.get("ok"):
                out.append(r)
    return out


def main():
    ap = argparse.ArgumentParser(description="隔日反T（今日高抛→次日低点接回）")
    ap.add_argument("--code", default="588170")
    ap.add_argument("--suggest", action="store_true", help="按今日人工卖出给出买回触发价建议")
    ap.add_argument("--set-mode", choices=("temporary_defensive", "overnight_reverse_t"))
    ap.add_argument("--price", type=float, default=0.0)
    ap.add_argument("--qty", type=int, default=0)
    ap.add_argument("--place", action="store_true")
    a = ap.parse_args()
    from t import manual_intent as MI
    if a.suggest:
        print(json.dumps(suggest(a.code), ensure_ascii=False, indent=1))
        return
    if a.set_mode:
        print(json.dumps(MI.set_intent(a.code, a.set_mode, a.price, a.qty), ensure_ascii=False, indent=1))
        return
    print(json.dumps(plan(a.code, dry=not a.place, allow_place=a.place), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
