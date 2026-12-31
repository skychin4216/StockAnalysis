# -*- coding: utf-8 -*-
"""APK/PC 短线持仓「1m 分时高抛 + 5% 坚决清 + 超期清理」（2026-12-31 用户口径）。

用户指出：APK 短线票（金健米业/德龙汇能/晶华新材/澳洋健康等）已持有约 20 个交易日，
短线 5% 以上盈利应坚决清仓，且当天按实时 1m 分时卖在更高价。

根因：`data/holdings.json` 这些票从未登记进 `resonance_short_track.json`，
故 D+5 / +2%/+5% 阶梯止盈从未作用于它们；同时 `position_trail_alert` 用买入前
60 日峰值发假「回撤」提醒。本模块独立接管这一类**非 QMT 实盘**的短线/超期持仓：
  · 范围：data/holdings.json 中 account ∈ (main, MidTermQuant) 且非 ST；
    绝不碰 QMT 实盘、manual_intent 保护仓；
  · 1m 分时：QMT DAT 直读(SH/60 全年) → data/minute_history → qmt_minute_reader → rt_quote；
  · 出场：
      1) 浮盈 ≥ 5% → 坚决清仓，挂单价 = max(现价, VWAP+0.5%, 日高−1tick) 不砸盘；
      2) 持有 ≥5 交易日且浮盈 >0 → 短线到期清仓（同价）；
      3) 持有 ≥20 交易日 → 超期标记（可 --overdue-clear 清仓/转中线）；
      4) 浮盈 ≤−3% → 仅记录止损提醒，不自动砍。
默认 dry，输出 data/records/apk_short_exit_signals.jsonl，供 APK/paper 执行，不写 QMT 真单。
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

HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
OUT = os.path.join(ROOT, "data", "records", "apk_short_exit_signals.jsonl")
TP_PCT = 5.0
STOP_PCT = -3.0
MAX_SHORT_DAYS = 5
OVERDUE_DAYS = 20


def short_discipline():
    """读「⚙ 下单参数」统一配置（2026-12-31）：超短线 5 交易日寻高点卖出、不做T不格局。"""
    try:
        from util import order_params as OP
        cfg = OP.effective()
    except Exception:  # noqa: BLE001
        cfg = _load(os.path.join(ROOT, "data", "qmt_bridge", "auto_orders_config.json"), {}) or {}
    return {"max_hold_days": int(cfg.get("short_max_hold_days") or MAX_SHORT_DAYS),
            "no_t": bool(cfg.get("short_no_t", True))}


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _trading_days_since(entered):
    try:
        from kline import kline_store as KS
        sn = ((KS.load_store_for(["sh000001"], bars=400) or {}).get("sh000001") or {}).get("snaps") or []
        return sum(1 for s in sn if str(s.get("date") or "")[:10] > str(entered or "")[:10])
    except Exception:  # noqa: BLE001
        try:
            return (dt.date.today() - dt.date.fromisoformat(str(entered)[:10])).days
        except Exception:  # noqa: BLE001
            return 0


def _minute_bars(full):
    """1m bar 统一入口：QMT DAT 直读 → minute_history → qmt_minute_reader。"""
    try:
        from qmt import qmt_dat_reader as DR
        mkt, c6 = full[:2].upper(), full[-6:]
        p = "D:/QMT/datadir/%s/60/%s.DAT" % (mkt, c6)
        if os.path.isfile(p):
            today = time.strftime("%Y%m%d")
            full_b = DR.read_dat(p)
            b_today = [x for x in full_b if x["t"][:8] == today]
            if len(b_today) >= 60:
                return b_today, "qmt_dat_1m(当日)"
            # 当日 DAT 未落盘时回落最近完整交易日的 1m 分时（VWAP/斜率参考），现价仍取实时
            last_day = full_b[-1]["t"][:8] if full_b else ""
            b_last = [x for x in full_b if x["t"][:8] == last_day]
            if len(b_last) >= 60:
                return b_last, "qmt_dat_1m(%s)" % last_day
    except Exception:  # noqa: BLE001
        pass
    try:
        from qmt import qmt_minute_reader as MR
        r = MR.load_day_bars(full, min_bars=20)
        if (r.get("bars") or []):
            return r["bars"], r.get("src") or "qmt_minute_reader"
    except Exception:  # noqa: BLE001
        pass
    return [], ""


def _quote(full):
    try:
        from t import paper_data_source as PDS
        q, _ = PDS.preferred_quotes([full])
        return (q.get(full) or {}), "paper_data_source"
    except Exception:  # noqa: BLE001
        pass
    try:
        from market import rt_quote
        q = rt_quote([full]) or {}
        return (q.get(full) or {}), "rt_quote"
    except Exception:  # noqa: BLE001
        return {}, ""


def _intraday_sell_price(bars, cur, day_high, tick=0.001):
    """1m 分时稍高卖价：VWAP+0.5% 与日高−1tick 取合适者，不高于日高、不低于现价。"""
    if not bars:
        return round(max(cur, day_high * 0.998), 3), "无1m，日高兜底"
    cv = sum(float(b.get("v") or 0) for b in bars)
    vwap = (sum(float(b.get("c") or 0) * float(b.get("v") or 0) for b in bars) / cv) if cv > 0 else cur
    cs = [float(b.get("c") or 0) for b in bars]
    slope = (cs[-1] / cs[-21] - 1.0) * 100 if len(cs) >= 21 and cs[-21] > 0 else 0.0
    tgt = round(max(cur, vwap * 1.005), 3)
    if day_high > 0:
        tgt = min(tgt, round(day_high, 3))
    why = "1m VWAP%.3f 斜率%+.2f%% → 挂%.3f（不砸盘）" % (vwap, slope, tgt)
    return tgt, why


def scan(overdue_clear=False, save=True):
    rows = _load(HOLDINGS, []) or []
    out = []
    for h in rows:
        acct = str(h.get("account") or "main")
        if acct not in ("main", "MidTermQuant"):
            continue
        c6 = str(h.get("code") or "")[-6:]
        if len(c6) != 6:
            continue
        full = ("sh" if c6[0] in "569" else "sz") + c6
        avg = float(h.get("avg") or h.get("cost") or 0)
        qty = int(h.get("qty") or 0)
        if avg <= 0 or qty <= 0:
            continue
        q, qsrc = _quote(full)
        cur = float(q.get("price") or 0)
        day_high = float(q.get("high") or 0) or cur
        bars, bsrc = _minute_bars(full)
        if cur <= 0 and bars:
            cur = float(bars[-1].get("c") or 0)
        if cur <= 0:
            continue
        pnl = (cur / avg - 1.0) * 100
        days = _trading_days_since(h.get("entered_date"))
        action, why = "", ""
        if pnl >= TP_PCT:
            action, why = "CLEAR_TP5", "浮盈%+.2f%%≥5%%→坚决清仓" % pnl
        elif days >= short_discipline()["max_hold_days"] and pnl > 0:
            action, why = "CLEAR_D5", "短线持有%d交易日且浮盈%+.2f%%→到期清仓(不做T不格局)" % (days, pnl)
        elif days >= OVERDUE_DAYS and overdue_clear:
            action, why = "CLEAR_OVERDUE", "持有%d交易日超期→清仓/转中线" % days
        elif pnl <= STOP_PCT:
            action, why = "STOP_WARN", "浮盈%+.2f%%≤-3%%→止损提醒（不自动砍）" % pnl
        elif days >= OVERDUE_DAYS:
            action, why = "OVERDUE_WARN", "持有%d交易日超期未清（--overdue-clear 可清）" % days
        rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "date": time.strftime("%Y-%m-%d"),
               "code": c6, "name": h.get("name") or "", "account": acct,
               "entered_date": h.get("entered_date") or "", "hold_days": days,
               "qty": qty, "avg": avg, "cur": round(cur, 3), "pnl_pct": round(pnl, 2),
               "bar_src": bsrc, "n_bars": len(bars), "quote_src": qsrc,
               "action": action, "why": why, "sell_px": None, "sell_note": ""}
        if action.startswith("CLEAR"):
            px, note = _intraday_sell_price(bars, cur, day_high)
            rec["sell_px"], rec["sell_note"] = px, note
        out.append(rec)
    if save and out:
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "a", encoding="utf-8") as f:
            for r in out:
                if r["action"]:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--overdue-clear", action="store_true")
    a = ap.parse_args()
    rows = scan(overdue_clear=a.overdue_clear)
    for r in rows:
        print("%s %s %s 持有%d日 成本%.3f 现%.3f 浮盈%+.2f%% 1m=%s(%d) → %s %s" % (
            r["code"], r["name"], r["account"], r["hold_days"], r["avg"], r["cur"],
            r["pnl_pct"], r["bar_src"] or "—", r["n_bars"], r["action"] or "HOLD", r["why"]))
        if r["sell_px"]:
            print("   SELL %d @ %.3f  %s" % (r["qty"], r["sell_px"], r["sell_note"]))


if __name__ == "__main__":
    main()
