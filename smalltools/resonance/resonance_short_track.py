# -*- coding: utf-8 -*-
"""震荡市备选池埋伏 → 短线选股 + 持仓追踪卖出（2026-12-30 用户口径，手册 §302）。

设计依据（87 条 PC 备选池埋伏记录，n=75 有后续）：
  +2% 减半 / +5% 清余：胜率 78.7%、均 +1.79%、PF 3.84（死拿 D+5 仅 54.7%/PF 2.47）。
落地口径：
  · 选股闸门：大盘 state3(sh000001) == "中线"（震荡） + 备选池埋伏命中（≥3 买/0 卖 + 趋势闸）；
  · 买入：作为短线选股候选输出（含 +2%/+5%/-3% 计划），实盘下单仍受 resonance_executor 总闸控制；
  · 持仓追踪：登记到 data/records/resonance_short_track.json，按实时价/日线持续更新最高浮盈；
  · 卖出优先级：卖共振≥3(清) > -3%止损(清) > +5%达标(清) > +2%减半(一次) > D+5到期(清余)。
默认 dry=True 只输出信号并更新台账，不自动报单；--place 且 live_allowed() 通过才调用下单。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

AMBUSH = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")
TRACK = os.path.join(ROOT, "data", "records", "resonance_short_track.json")
SIGNALS = os.path.join(ROOT, "data", "records", "resonance_short_signals.jsonl")
SHORT_PICKS = os.path.join(ROOT, "data", "picks", "oscillation_ambush_short.json")
TP1_PCT = 2.0
TP2_PCT = 5.0
STOP_PCT = -3.0
MAX_HOLD_DAYS = 5


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def _append_signal(rec):
    try:
        os.makedirs(os.path.dirname(SIGNALS), exist_ok=True)
        with open(SIGNALS, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def market_is_oscillation():
    """信号日 as-of 上证三态是否「中线」=震荡（无未来函数）。"""
    try:
        from kline import kline_store as KS
        from market import market_env as ME
        snaps = ((KS.load_store_for(["sh000001"], bars=400) or {}).get("sh000001") or {}).get("snaps") or []
        st = ME.state3(snaps)
        return st.get("label") == "中线", st
    except Exception:  # noqa: BLE001
        return False, {}


def realtime_prices(codes):
    try:
        from t import paper_data_source as PDS
        q, _src = PDS.preferred_quotes(codes)
        return {str(k)[-6:]: float((v or {}).get("price") or 0)
                for k, v in q.items() if isinstance(v, dict)}
    except Exception:  # noqa: BLE001
        pass
    try:
        from market.rt_quote import rt_quote
        q = rt_quote(codes) or {}
        return {str(k)[-6:]: float((v or {}).get("price") or 0)
                for k, v in q.items() if isinstance(v, dict)}
    except Exception:  # noqa: BLE001
        return {}


def short_candidates(max_items=5, save=True):
    """震荡市备选池埋伏命中 → 短线选股候选（含 +2%/+5%/-3% 计划）。"""
    ok, st = market_is_oscillation()
    if not ok:
        return {"ok": False, "regime": st.get("label"), "candidates": []}
    doc = _load(AMBUSH, {}) or {}
    out = []
    today = time.strftime("%Y-%m-%d")
    for g in (doc.get("groups") or []):
        day = str(g.get("date") or "")[:10]
        for h in (g.get("hits") or []):
            c6 = str(h.get("code") or "")[-6:]
            if len(c6) != 6:
                continue
            px = float(h.get("price") or 0)
            out.append({
                "date": day, "code": c6, "name": h.get("name") or "",
                "signal_date": day, "entry_price": px,
                "buy_count": int(h.get("buy_count") or 0),
                "six_ok": bool(h.get("six_ok")), "d_type": bool(h.get("d_type")),
                "strong": bool(h.get("strong")),
                "tp1_pct": TP1_PCT, "tp2_pct": TP2_PCT, "stop_pct": STOP_PCT,
                "max_hold_days": MAX_HOLD_DAYS,
                "plan": "+2%减半 / +5%清余 / -3%止损 / D+5到期清",
                "strategy": "oscillation_ambush_short",
                "is_today": day == today,
            })
    out.sort(key=lambda r: (not r["is_today"], -(r["d_type"] * 100 + r["buy_count"] * 10 + int(r["six_ok"]) * 5)))
    try:
        from t import intraday_ref as _IR
        _ref = _IR.selection_ref([c["code"] for c in out[:max_items]], bar_min=3)
    except Exception:  # noqa: BLE001
        _ref = {"ok": False, "text": ""}
    res = {"ok": True, "regime": st.get("label", "中线"), "candidates": out[:max_items],
           "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
           "intraday_3m_ref": _ref.get("text") or "",
           "plan": "+2%减半 / +5%清余 / -3%止损 / D+5到期清"}
    if save:
        _dump(SHORT_PICKS, res)
    return res


def load_holdings():
    """统一读 QMT 真实持仓 + paper 纸面持仓（与 exe 账户口径同源）。"""
    out, seen = {}, set()
    try:
        from qmt import qmt_live as QL
        for p in (QL.load() or []):
            c6 = str(p.get("code") or "")[-6:]
            qty, avg = int(p.get("qty") or 0), float(p.get("avg") or 0)
            if len(c6) == 6 and qty > 0 and avg > 0:
                out[c6] = {"code": c6, "name": p.get("name") or "", "qty": qty,
                           "avg": avg, "account": "qmt_live"}
                seen.add(c6)
    except Exception:  # noqa: BLE001
        pass
    try:
        from push.push_bundle import paper_holdings_section as PH
        for r in (PH().get("rows") or []):
            c6 = str(r[0] or "")[-6:]
            qty, avg = int(r[2] or 0), float(r[3] or 0)
            if len(c6) == 6 and qty > 0 and avg > 0 and c6 not in seen:
                out[c6] = {"code": c6, "name": r[1] or "", "qty": qty,
                           "avg": avg, "account": "paper"}
                seen.add(c6)
    except Exception:  # noqa: BLE001
        pass
    return out


def _sell_resonance_today(code):
    """当日卖共振≥3 且买=0（与 resonance_executor 同口径，无未来函数）。"""
    try:
        from kline import kline_store as KS
        from resonance import resonance_signals as RS
        full = ("sh" if code[0] in "569" else "bj" if code[0] in "48" else "sz") + code
        snaps = ((KS.load_store_for([full], bars=100) or {}).get(full) or {}).get("snaps") or []
        sig = RS._signal_points(snaps[-80:])
        buy, sell = {}, {}
        for _n, (bs, ss) in sig.items():
            for i in bs:
                buy[i] = buy.get(i, 0) + 1
            for i in ss:
                sell[i] = sell.get(i, 0) + 1
        last = len(snaps[-80:]) - 1
        return (sell.get(last, 0) >= 3 and buy.get(last, 0) == 0)
    except Exception:  # noqa: BLE001
        return False


def register(c6, avg, qty, date=None):
    """买入成交后登记一只「震荡备选埋伏短线」持仓，后续由 track_and_sell 追踪。"""
    c6 = str(c6 or "")[-6:]
    if len(c6) != 6 or float(avg or 0) <= 0 or int(qty or 0) <= 0:
        return False
    doc = _load(TRACK, {"updated": "", "positions": {}}) or {}
    pos = doc.setdefault("positions", {})
    pos[c6] = {"strategy": "oscillation_ambush_short",
               "entry_date": date or time.strftime("%Y-%m-%d"),
               "entry_price": float(avg), "qty": int(qty),
               "half_done": False, "peak_pct": 0.0, "last_check": doc.get("updated", "")}
    doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _dump(TRACK, doc)
    return True


def _auto_register_from_holdings(pos, holds, today):
    """按**实际持仓成交**自动登记，绝不按报单/候选提前登记。

    仅当持仓票在近 MAX_HOLD_DAYS 个交易日内的备选埋伏命中名单中才纳入，
    防止把用户手工建的无关持仓误当成「震荡备选埋伏短线」自动卖出。
    """
    amb = _load(AMBUSH, {}) or {}
    fresh = {}
    for g in (amb.get("groups") or []):
        day = str(g.get("date") or "")[:10]
        try:
            d = _trading_days_since(day)
        except Exception:  # noqa: BLE001
            d = 99
        if d < 0 or d > MAX_HOLD_DAYS:
            continue
        for h in (g.get("hits") or []):
            c6 = str(h.get("code") or "")[-6:]
            if len(c6) == 6 and c6 not in fresh:
                fresh[c6] = (day, float(h.get("price") or 0))
    added = []
    for c6, h in holds.items():
        if c6 in pos or c6 not in fresh:
            continue
        day, sig_px = fresh[c6]
        qty, avg = int(h.get("qty") or 0), float(h.get("avg") or 0)
        if qty <= 0 or avg <= 0:
            continue
        # 成交均价与信号价偏离超过 30% 视为无关持仓（除权/错配兜底）
        if sig_px > 0 and (avg / sig_px > 1.3 or avg / sig_px < 0.7):
            continue
        pos[c6] = {"strategy": "oscillation_ambush_short",
                   "entry_date": day if day <= today else today,
                   "entry_price": avg, "qty": qty,
                   "half_done": False, "peak_pct": 0.0, "last_check": ""}
        added.append(c6)
    return added


def _trading_days_since(entry_date):
    """从上证交易日历数已过交易日（D+5 用交易日而非自然日，避免跨周末提前到期）。"""
    try:
        from kline import kline_store as KS
        snaps = ((KS.load_store_for(["sh000001"], bars=400) or {}).get("sh000001") or {}).get("snaps") or []
        d0 = str(entry_date or "")[:10]
        dates = [str(s.get("date") or "")[:10] for s in snaps]
        return sum(1 for d in dates if d > d0)
    except Exception:  # noqa: BLE001
        try:
            return (dt.date.today() - dt.date.fromisoformat(str(entry_date or "")[:10])).days
        except Exception:  # noqa: BLE001
            return 0


def track_and_sell(dry=True, place=False):
    """只追踪已登记的「震荡备选埋伏短线」持仓并给出/执行卖出，绝不碰其它持仓。"""
    doc = _load(TRACK, {"updated": "", "positions": {}}) or {}
    pos = doc.setdefault("positions", {})
    holds = load_holdings()
    doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    today = time.strftime("%Y-%m-%d")
    _auto_register_from_holdings(pos, holds, today)
    tracked_codes = [c6 for c6, rec in pos.items()
                     if rec.get("strategy") == "oscillation_ambush_short" and c6 in holds]
    for c6 in list(pos):
        if pos[c6].get("strategy") != "oscillation_ambush_short" or c6 not in holds:
            pos.pop(c6, None)
    quotes = realtime_prices(tracked_codes)
    sells, exits = [], []
    for c6 in tracked_codes:
        h = holds[c6]
        rec = pos[c6]
        cur = quotes.get(c6) or 0.0
        px = cur if cur > 0 else float(rec.get("entry_price") or h["avg"])
        entry = float(rec.get("entry_price") or h["avg"])
        pnl = (px / entry - 1.0) * 100.0 if entry > 0 else 0.0
        rec["cur_price"] = round(px, 3)
        rec["pnl_pct"] = round(pnl, 2)
        rec["peak_pct"] = round(max(float(rec.get("peak_pct") or 0.0), pnl), 2)
        rec["last_check"] = doc["updated"]
        held = int(h["qty"])
        days = _trading_days_since(rec.get("entry_date") or today)
        ratio, why = 0.0, ""
        if _sell_resonance_today(c6):
            ratio, why = 1.0, "卖共振≥3→清仓"
        elif pnl <= STOP_PCT:
            ratio, why = 1.0, "跌破-3%止损→清仓"
        elif pnl >= TP2_PCT:
            ratio, why = 1.0, "+5%达标→清余"
        elif pnl >= TP1_PCT and not rec.get("half_done"):
            ratio, why = 0.5, "+2%减半→先卖1/2"
            rec["half_done"] = True
        elif days >= MAX_HOLD_DAYS:
            ratio, why = 1.0, "D+5到期→清余"
        if ratio > 0:
            qty = (int(held * ratio / 100) * 100) if held * ratio >= 100 else held
            qty = min(qty, held)
            item = {"code": c6, "name": h["name"], "price": round(px, 3),
                    "held_qty": held, "qty": qty, "sell_ratio": ratio,
                    "sell_signal": 0, "date": today,
                    "reason": "震荡备选埋伏短线：%s（浮盈%+.2f%%，峰值%+.2f%%）" % (
                        why, pnl, rec["peak_pct"])}
            sells.append(item)
            exits.append({"code": c6, "qty": qty, "why": why, "pnl_pct": round(pnl, 2)})
            _append_signal(dict(item, ts=doc["updated"], dry=dry))
    _dump(TRACK, doc)
    res = {"gateway": "dry", "ok": [], "rejected": []}
    if sells and place and not dry:
        from resonance import resonance_executor as RE
        ok_live, _why = RE.live_allowed()
        res = RE.place_sells(sells, mode=("API_LIVE" if ok_live else "API_SIM"))
    return {"sells": sells, "tracked": len(tracked_codes), "exits": exits, "place_result": res,
            "updated": doc["updated"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", action="store_true", help="只看震荡备选埋伏短线候选")
    ap.add_argument("--place", action="store_true", help="允许调用下单（仍受实盘总闸）")
    ap.add_argument("--max", type=int, default=5)
    a = ap.parse_args()
    if a.candidates:
        r = short_candidates(a.max)
        print("震荡闸门", r["ok"], r["regime"], "候选", len(r["candidates"]))
        for c in r["candidates"]:
            print(" ", c["date"], c["code"], c["name"], "共振%d" % c["buy_count"],
                  "D型" if c["d_type"] else "", c["plan"])
        return
    r = track_and_sell(dry=not a.place, place=a.place)
    print("追踪", r["tracked"], "只 · 卖出信号", len(r["sells"]), "@", r["updated"])
    for s in r["sells"]:
        print("  SELL", s["code"], s["qty"], "@%.3f" % s["price"], s["reason"])


if __name__ == "__main__":
    main()
