# -*- coding: utf-8 -*-
"""持仓「寻找机会卖出」单票意图（2026-12-31 用户口径）。

用户在「持仓管理」手动指定某些股票为寻找机会卖出：
  · 盈利 ≥ min_gain_pct（默认 2%）且出现拐点 → 寻高卖出；
  · 未达 2% 但出现明确走弱信号 → 走弱离场（2026-12-31 用户口径，即使未达 2% 也可卖）；
  · MACD 刚变绿 / 红柱明显收窄、KDJ K下穿D；
  · OBV 与 BOLL 出现尖峰后向下拐（OBV 自峰回落、%b 自上轨区拐头、跌破均线上行结构）；
  · 1m 放量阳线尖峰后量能萎缩 + 股价斜率转负（复用 position_trail_alert._intraday_signal）。
命中时输出 SEEK_SELL 信号（可推 APK），默认**不自动下 QMT 真单**；
意图存 data/records/seek_sell_intents.json，UI=持仓管理弹窗。
"""
from __future__ import annotations

import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PATH = os.path.join(ROOT, "data", "records", "seek_sell_intents.json")
DEFAULT_MIN_GAIN = 2.0


def _c6(raw):
    return "".join(ch for ch in str(raw or "") if ch.isdigit())[-6:]


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def save(doc):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)
    return doc


def set_intent(code, enabled=True, min_gain_pct=DEFAULT_MIN_GAIN):
    c6 = _c6(code)
    if not c6:
        return load()
    doc = load()
    if enabled:
        doc[c6] = {"enabled": True, "min_gain_pct": float(min_gain_pct or DEFAULT_MIN_GAIN),
                   "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    else:
        doc.pop(c6, None)
    return save(doc)


def active(code):
    v = (load() or {}).get(_c6(code)) or {}
    return v if v.get("enabled") else {}


def status_line(code):
    a = active(code)
    return ("🎯 寻找机会卖出：≥%+.1f%% 寻高卖；MACD/KDJ/OBV/BB/量能走弱即使未达也可卖"
            % float(a.get("min_gain_pct") or DEFAULT_MIN_GAIN)) if a else ""


def _snaps(code):
    try:
        from kline import kline_store as KS
        full = ("sh" if code[0] in "569" else ("bj" if code[0] in "48" else "sz")) + code
        st = KS.load_store_for([full], bars=120) or {}
        return next(iter(st.values())).get("snaps") or []
    except Exception:  # noqa: BLE001
        return []


def _bars(code):
    try:
        from live import position_trail_alert as PTA
        full = ("sh" if code[0] in "569" else ("bj" if code[0] in "48" else "sz")) + code
        return PTA._bars(full)
    except Exception:  # noqa: BLE001
        return []


def evaluate(code, cost=0.0, price=None, min_gain_pct=None, snaps=None, bars=None):
    """返回 {'ok': bool, 'gain_pct', 'sell_price', 'why', 'indicators': {...}}。"""
    c6 = _c6(code)
    intent = active(c6)
    if not intent:
        return {"ok": False, "why": "未设置寻找机会卖出意图"}
    min_gain = float(min_gain_pct or intent.get("min_gain_pct") or DEFAULT_MIN_GAIN)
    snaps = snaps if snaps is not None else _snaps(c6)
    bars = bars if bars is not None else _bars(c6)
    if price is None:
        try:
            from market.rt_quote import rt_quote
            full = ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6
            q = rt_quote([full]) or {}
            price = float((q.get(full) or {}).get("price") or 0)
        except Exception:  # noqa: BLE001
            price = 0.0
    if price <= 0 and bars:
        price = float(bars[-1].get("c") or 0)
    cost = float(cost or 0)
    if price <= 0 or cost <= 0:
        return {"ok": False, "why": "无有效现价/成本"}
    gain = (price / cost - 1) * 100
    from signals import indicator_gate as IG
    from t import t_timing_split as TS
    g = IG.evaluate(snaps) if len(snaps) >= 35 else {}
    mc = g.get("macd") or {}
    kd = g.get("kdj") or {}
    ob = g.get("obv_bb") or {}
    # 分时放量阳线尖峰→OBV/BB/斜率拐头（复用已有算法）
    intraday = None
    try:
        from live import position_trail_alert as PTA
        intraday = PTA._intraday_signal(bars, cost)
    except Exception:  # noqa: BLE001
        pass
    v3 = TS.volume_confirm(bars) if len(bars) >= 13 else {}
    reasons = []
    if mc.get("just_green") or mc.get("hist", 0) < 0 and mc.get("label") == "红柱收窄":
        reasons.append("MACD %s（动能转弱）" % mc.get("label"))
    if kd.get("dead_cross"):
        reasons.append("KDJ %s" % kd.get("label"))
    if ob.get("obv_bb_cross_down"):
        reasons.append("OBV/BB 自上向下穿均线（%s）" % ob.get("label"))
    if intraday:
        reasons.append("1m 放量阳线尖峰后 OBV/BB/斜率拐头（回撤%.2f%%）" % abs(intraday["pullback_pct"]))
    if v3 and not v3.get("ok"):
        reasons.append("量能确认转弱（阳/阴量比%.2f）" % float(v3.get("up_down_vr") or 0))
    # 2026-12-31 用户口径：出现变弱信号即使未达 +2% 也可以卖出；
    # 盈利≥min_gain 且出现拐点=寻高卖；未达 2% 但出现明确走弱=走弱离场。
    weak = bool(intraday or mc.get("just_green") or kd.get("dead_cross")
                or ob.get("obv_bb_cross_down")
                or (mc.get("label") == "红柱收窄" and v3 and not v3.get("ok")))
    mode = ("寻高卖出(≥%+.1f%%)" % min_gain) if (weak and gain >= min_gain) else (
        "走弱离场(未达%+.1f%%)" % min_gain if weak else "持有观察")
    sell_px = round(max(price, (intraday or {}).get("peak", 0) * 0.998), 3)
    return {"ok": weak, "code": c6, "action": "SEEK_SELL" if weak else "HOLD",
            "mode": mode, "gain_pct": round(gain, 2), "min_gain_pct": min_gain,
            "price": round(price, 3), "sell_price": sell_px,
            "indicators": {"macd": mc.get("label"), "kdj": kd.get("label"),
                           "obv_bb": ob.get("label"), "vol": v3,
                           "intraday": intraday},
            "why": ("%s｜%s" % (mode, "；".join(reasons))) if weak else (
                "浮盈%+.2f%%≥%+.1f%%但未现走弱拐点→继续寻高" % (gain, min_gain) if gain >= min_gain
                else "浮盈%+.2f%%<%+.1f%%且无走弱信号→继续持有" % (gain, min_gain))}


def collect():
    out = []
    for c6, it in (load() or {}).items():
        if not it.get("enabled"):
            continue
        try:
            from qmt import qmt_live as QL
            cost = 0.0
            for p in (QL.load() or []):
                if _c6(p.get("code")) == c6:
                    cost = float(p.get("avg") or p.get("cost") or 0)
                    break
            if cost <= 0:
                from t import holding_plan_stats as _HPS
                for h in (_HPS.load_holdings() or []):
                    if _c6(h.get("code")) == c6:
                        cost = float(h.get("avg") or h.get("cost") or 0)
                        break
            r = evaluate(c6, cost=cost)
            if r.get("action") == "SEEK_SELL":
                out.append(r)
        except Exception:  # noqa: BLE001
            continue
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="")
    ap.add_argument("--set", default="", help="k=v,k2=v2")
    ap.add_argument("--clear", action="store_true")
    a = ap.parse_args()
    if a.code and a.clear:
        print(json.dumps(set_intent(a.code, False), ensure_ascii=False))
    elif a.code and a.set:
        kw = dict(kv.split("=", 1) for kv in a.set.split(",") if "=" in kv)
        print(json.dumps(set_intent(a.code, True, float(kw.get("min_gain_pct", 2.0))), ensure_ascii=False))
    elif a.code:
        print(json.dumps(evaluate(a.code), ensure_ascii=False, indent=1))
    else:
        print(json.dumps({"intents": load(), "signals": collect()}, ensure_ascii=False, indent=1))
