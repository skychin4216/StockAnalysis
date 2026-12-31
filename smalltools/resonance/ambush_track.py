# -*- coding: utf-8 -*-
"""备选池埋伏独立追踪 + 分时动态高抛（2026-12-30 用户口径）。

区别于「短线/中线/长线选股」与 `resonance_short_track`（仅震荡市短线）：
  · 凡 PC 备选池埋伏命中名单（data/picks/resonance_ambush.json）且**实际持仓成交**
    的股票，统一登记到本独立台账 data/records/resonance_ambush_track.json，
    标记 strategy="resonance_ambush"，不与三周期选股混同；
  · 退出参考做T算法（1m VWAP + 20根斜率 + 量能脉冲 + 上证涨跌 + 板块 trend）：
    - 大盘弱势（上证当日 ≤ -0.5%）或板块 down 且斜率转负 → 抢先高抛，不格局；
    - +2% 达标且斜率向上/放量承接/VWAP上方 → 不急于按固定 +2% 卖出，
      用「峰值回撤 trailing（0.3%）/斜率转负/跌破 VWAP」在稍高价兑现半仓；
    - +5% 清余、-3% 止损、D+5 到期清余兜底。
依据：bt/ambush_signal_minute_bt.py（23 只有 1m 样本：momentum_high +1.92%/PF10.62
略优于 1m 阶梯 +1.91%/PF10.56），手册 §302（日线 75 条 ladder25 78.7%/PF3.84）。

默认 dry=True 只输出信号并更新台账，不自动报单；--place 仍受实盘总闸。
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

AMBUSH = os.path.join(ROOT, "data", "picks", "resonance_ambush.json")
TRACK = os.path.join(ROOT, "data", "records", "resonance_ambush_track.json")
SIGNALS = os.path.join(ROOT, "data", "records", "resonance_ambush_signals.jsonl")
MAX_HOLD_DAYS = 5
TP1_PCT, TP2_PCT, STOP_PCT = 2.0, 5.0, -3.0
TRAIL_PCT = 0.3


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
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _append_signal(rec):
    try:
        os.makedirs(os.path.dirname(SIGNALS), exist_ok=True)
        with open(SIGNALS, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _ambush_fresh():
    """近 5 个交易日备选池埋伏命中（code -> (date, signal_px, buy_count)）。"""
    from resonance import resonance_short_track as RST
    doc = _load(AMBUSH, {}) or {}
    out = {}
    for g in (doc.get("groups") or []):
        day = str(g.get("date") or "")[:10]
        try:
            d = RST._trading_days_since(day)
        except Exception:  # noqa: BLE001
            d = 99
        if d < 0 or d > MAX_HOLD_DAYS:
            continue
        for h in (g.get("hits") or []):
            c6 = str(h.get("code") or "")[-6:]
            if len(c6) == 6 and c6 not in out:
                out[c6] = (day, float(h.get("price") or 0), int(h.get("buy_count") or 0))
    return out


def _t_context(c6):
    """参考做T算法取当日 1m 分时/VWAP/斜率/量比 + 大盘 + 板块趋势（全因果）。"""
    from t import t_auto_params as AP
    from t import combo_t_engine as CE
    from t import t_sector_gate as SG
    bars = AP._qmt_minute_bars(c6) or []
    cv = cpv = 0.0
    for b in bars:
        cv += float(b.get("v") or 0)
        cpv += float(b.get("c") or 0) * float(b.get("v") or 0)
    vwap = cpv / cv if cv > 0 else 0.0
    cur = float(bars[-1].get("c") or 0) if bars else 0.0
    ref = float(bars[max(0, len(bars) - 21)].get("c") or 0) if bars else 0.0
    slope = (cur / ref - 1.0) * 100 if ref > 0 else 0.0
    med = statistics.median([float(b.get("v") or 0) for b in bars[-21:-1]]) if len(bars) >= 21 else 0.0
    vr = (float(bars[-1].get("v") or 0) / med) if med and med > 0 else 0.0
    return {"vwap": round(vwap, 3), "cur": round(cur, 3),
            "slope20_pct": round(slope, 2), "vol_ratio": round(vr, 2),
            "idx_chg_pct": CE._index_day_chg(), "sector": SG.sector_info(c6)}


def track_once(dry=True, place=False):
    """只追踪「备选池埋伏」命中且实际成交的持仓，给出/执行动态高抛。"""
    from resonance import resonance_short_track as RST
    doc = _load(TRACK, {"updated": "", "positions": {}}) or {}
    pos = doc.setdefault("positions", {})
    holds = RST.load_holdings()
    doc["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    today = time.strftime("%Y-%m-%d")
    fresh = _ambush_fresh()
    # 按实际持仓自动登记（不提前按候选登记）
    for c6, h in holds.items():
        if c6 in pos or c6 not in fresh:
            continue
        day, sig_px, _bc = fresh[c6]
        qty, avg = int(h.get("qty") or 0), float(h.get("avg") or 0)
        if qty <= 0 or avg <= 0:
            continue
        if sig_px > 0 and (avg / sig_px > 1.3 or avg / sig_px < 0.7):
            continue
        pos[c6] = {"strategy": "resonance_ambush", "entry_date": day,
                   "entry_price": avg, "qty": qty, "half_done": False,
                   "peak_pct": 0.0, "last_check": ""}
    tracked = [c6 for c6, rec in pos.items()
               if rec.get("strategy") == "resonance_ambush" and c6 in holds]
    for c6 in list(pos):
        if pos[c6].get("strategy") != "resonance_ambush" or c6 not in holds:
            pos.pop(c6, None)
    quotes = RST.realtime_prices(tracked)
    sells, exits = [], []
    for c6 in tracked:
        h, rec = holds[c6], pos[c6]
        entry = float(rec.get("entry_price") or h["avg"])
        cur = quotes.get(c6) or 0.0
        tc = _t_context(c6)
        px = cur if cur > 0 else (tc["cur"] or entry)
        pnl = (px / entry - 1.0) * 100 if entry > 0 else 0.0
        peak = max(float(rec.get("peak_pct") or 0.0), pnl)
        rec.update({"cur_price": round(px, 3), "pnl_pct": round(pnl, 2),
                    "peak_pct": round(peak, 2), "last_check": doc["updated"],
                    "vwap": tc["vwap"], "slope20_pct": tc["slope20_pct"]})
        days = RST._trading_days_since(rec.get("entry_date") or today)
        idx = tc["idx_chg_pct"]
        sec = tc["sector"]
        momentum = tc["slope20_pct"] >= 0 and tc["vol_ratio"] >= 1.2 and px >= (tc["vwap"] or px)
        strong_up = pnl >= TP2_PCT
        weak_market = (idx is not None and idx <= -0.5)
        ratio, why, sell_px = 0.0, "", round(px, 3)
        if pnl <= STOP_PCT:
            ratio, why = 1.0, "跌破-3%止损→清仓"
        elif strong_up:
            ratio, why = 1.0, "+5%达标→清余"
        elif weak_market and pnl > 0:
            # 参考做T C3：大盘弱势抢先兑现，不格局
            ratio, why = 1.0, "大盘%+.2f%%弱势抢卖→现价兑现" % idx
        elif pnl >= TP1_PCT and not rec.get("half_done"):
            if momentum and px < tc["vwap"] * 1.008:
                # 稍高价格卖出：动量未衰不按固定+2%砸出，挂 VWAP+0.5% 与峰值回撤上限
                target = max(px, round(tc["vwap"] * 1.005, 3))
                ratio, why, sell_px = 0.5, "分时动量向上+VWAP上方→挂稍高%.3f卖半" % target, target
                rec["pending_high"] = sell_px
            else:
                ratio, why = 0.5, "+2%达标/动量转弱→先卖半"
                rec["half_done"] = True
                rec.pop("pending_high", None)
        elif rec.get("half_done") and (peak - pnl >= TRAIL_PCT or px < tc["vwap"] or sec.get("trend") == "down"):
            ratio, why = 1.0, "峰值回撤≥%.1f%%/破VWAP/板块%s→清余" % (TRAIL_PCT, sec.get("trend") or "-")
        elif days >= MAX_HOLD_DAYS:
            ratio, why = 1.0, "D+5到期→清余"
        if ratio > 0:
            held = int(h["qty"])
            qty = (int(held * ratio / 100) * 100) if held * ratio >= 100 else held
            qty = min(qty, held)
            item = {"code": c6, "name": h["name"], "price": sell_px,
                    "held_qty": held, "qty": qty, "sell_ratio": ratio,
                    "sell_signal": 0, "date": today,
                    "reason": "备选池埋伏追踪：%s（浮盈%+.2f%%，峰值%+.2f%%）" % (
                        why, pnl, peak)}
            sells.append(item)
            exits.append({"code": c6, "qty": qty, "why": why, "pnl_pct": round(pnl, 2)})
            _append_signal(dict(item, ts=doc["updated"], dry=dry))
    _dump(TRACK, doc)
    res = {"gateway": "dry", "ok": [], "rejected": []}
    if sells and place and not dry:
        from resonance import resonance_executor as RE
        ok_live, _why = RE.live_allowed()
        res = RE.place_sells(sells, mode=("API_LIVE" if ok_live else "API_SIM"))
    return {"sells": sells, "tracked": len(tracked), "exits": exits,
            "place_result": res, "updated": doc["updated"]}


def main():
    ap = argparse.ArgumentParser(description="备选池埋伏独立追踪与分时动态高抛")
    ap.add_argument("--place", action="store_true")
    a = ap.parse_args()
    r = track_once(dry=not a.place, place=a.place)
    print("备选池埋伏追踪 %d 只 · 卖出信号 %d @%s" % (
        r["tracked"], len(r["sells"]), r["updated"]))
    for s in r["sells"]:
        print("  SELL", s["code"], s["qty"], "@%.3f" % s["price"], s["reason"])


if __name__ == "__main__":
    main()
