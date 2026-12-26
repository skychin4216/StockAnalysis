# -*- coding: utf-8 -*-
"""滚动T动态仓位模式（2026-12-24 用户批准）。

用户口径：「当日盈利且趋势未破时放大到上限 20% 持仓」。
本模块只负责**单次滚动T下单量**的分档，不改挂单价、不改买回/止损算法。

分档（相对底仓 qty）：
  · 当日亏损停手（qmt_order_monitor.t_day.loss_stop）→ 0%（不动）
  · 当日已实现盈利 > 0 且趋势未破 → 20%（上限）
  · 当日已实现盈利 > 0 但趋势已破 → 10%（落袋保守）
  · 当日无闭环盈亏且趋势未破 → 10%
  · 当日无闭环盈亏但趋势已破，或已实现亏损 → 5%

盈亏口径：优先 sum(data/records/qmt_order_monitor.jsonl) 当日同票的
飞单不回补 / 近价买回 / 追回事件（profit_yuan / loss_yuan）；无事件时回落
data/qmt_bridge/fills.json 当日 REVT 卖买配对均价差（扣双边费）。
趋势未破：MA20 不下行（当前 MA20 >= 5 日前 MA20）且现价 >= MA20 × 0.98。

启用方式：data/t_stock_profiles.json 对应票设 `"lotMode": "dynamic"`；
缺省 `static` 完全沿用旧口径。
"""
from __future__ import print_function

import io
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MONITOR_STATE = os.path.join(ROOT, "data", "qmt_order_monitor_state.json")
MONITOR_EVENTS = os.path.join(ROOT, "data", "records", "qmt_order_monitor.jsonl")
FILLS = os.path.join(ROOT, "data", "qmt_bridge", "fills.json")
MAX_RATIO = 0.20
PNL_EVENTS = ("fly_deferred", "defer", "rebuy_chase", "rebuy_done", "t_loss_stop")


def load_json(path, default):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def same_code(raw, code6):
    return code6 in str(raw or "")


def today_pnl(code6, day=None):
    """返回 (已实现盈亏元, 口径名)：正数=盈利，负数=亏损。"""
    day = day or time.strftime("%Y-%m-%d")
    total, hits = 0.0, 0
    try:
        with io.open(MONITOR_EVENTS, encoding="utf-8") as f:
            for line in f:
                if day not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not same_code(rec.get("code"), code6):
                    continue
                if str(rec.get("event") or "") not in PNL_EVENTS:
                    continue
                p, loss = rec.get("profit_yuan"), rec.get("loss_yuan")
                if p is not None:
                    total += float(p)
                    hits += 1
                if loss is not None:
                    total -= abs(float(loss))
                    hits += 1
                if rec.get("event") == "t_loss_stop" and p is None and loss is None:
                    total -= 1.0
                    hits += 1
    except Exception:  # noqa: BLE001
        pass
    if hits:
        return round(total, 2), "monitor_events"

    # 回落 fills.json：当日同票 REVT 卖买配对（均价差 × 已配对股数 - 双边费）
    sell_amt, buy_amt, sell_qty, buy_qty = 0.0, 0.0, 0, 0
    try:
        for r in (load_json(FILLS, {}).get("fills") or []):
            if str(r.get("ts") or "")[:10] != day:
                continue
            tag = str(r.get("tag") or "")
            if not same_code(r.get("code"), code6):
                continue
            if not any(k in tag for k in ("REVT", "ETF_T", "STOCK_T")):
                continue
            q = int(r.get("qty") or 0)
            px = float(r.get("price") or 0)
            if q <= 0 or px <= 0:
                continue
            if str(r.get("side") or "").lower() == "sell":
                sell_amt += q * px
                sell_qty += q
            elif str(r.get("side") or "").lower() == "buy":
                buy_amt += q * px
                buy_qty += q
    except Exception:  # noqa: BLE001
        pass
    closed = min(sell_qty, buy_qty)
    if closed > 0 and sell_qty > 0 and buy_qty > 0:
        gross = (sell_amt / sell_qty - buy_amt / buy_qty) * closed
        fee = max(6.0, (sell_amt + buy_amt) * (0.0003 if (sell_amt / sell_qty) < 1 else 0.0006))
        return round(gross - fee, 2), "fills_paired"
    return 0.0, "unclosed"


def loss_stop_today(day=None):
    """qmt_order_monitor 当日亏损停手闸。"""
    day = day or time.strftime("%Y-%m-%d")
    td = load_json(MONITOR_STATE, {}).get("t_day") or {}
    return bool(td.get("date") == day and td.get("loss_stop"))


def adaptive_bp_cap(code6, qty, price, min_profit=50.0):
    """三类买点防卖飞封顶按「价格 / 持仓 / 双边费」自适应（2026-12-26 用户确认）。

    低价 ETF 硬套 5% 会让单轮差价被 ETF 双边最低费 6 元吃光（588170 5%=1000份，
    0.01差价=10元-6元费=4元），故从 5% 起按 100 股递增，找到首个满足
    `step × q - 双边费 >= min_profit` 的仓位比例，上限 MAX_RATIO=20%：
      · step = max(1 个最小报价单位×2 或 0.01 元, 现价×1%)（低价 ETF 0.001 tick，取 0.01）
      · 双边费 = 2 × max(6 元, q × price × 费率)（ETF 单边万3；个股含印花税按万8）
    返回 (cap_ratio, detail)。无价格/仓位上下文时保守回落 5%。
    """
    try:
        qty, price = int(qty or 0), float(price or 0)
        if qty < 100 or price <= 0:
            return 0.05, "缺价格/持仓→保守5%"
        tick = 0.001 if price < 1 else 0.01
        step = max(round(price * 0.01 / tick) * tick, 0.01 if price < 1 else 2 * tick)
        fee_rate = 0.0003 if str(code6 or "")[:2] in ("51", "52", "56", "58", "15", "16") else 0.0008
        lo = max(100, (int(qty * 0.05) // 100) * 100)
        hi = max(lo, (int(qty * MAX_RATIO) // 100) * 100)
        for q in range(lo, hi + 1, 100):
            fee = 2.0 * max(6.0, q * price * fee_rate)
            if step * q - fee >= min_profit:
                return round(min(MAX_RATIO, q / float(qty)), 4), (
                    "自适应%.1f%%(%d股,step%.3f,双边费%.1f元,净利%.1f元)"
                    % (q / float(qty) * 100, q, step, fee, step * q - fee))
        fee = 2.0 * max(6.0, hi * price * fee_rate)
        return MAX_RATIO, ("上限20%%仍不足50元净利(step%.3f×%d-费%.1f=%.1f)→按20%%上限"
                           % (step, hi, fee, step * hi - fee))
    except Exception:  # noqa: BLE001
        return 0.05, "自适应计算异常→保守5%"


def market_guard(code6=None, qty=0, price=0.0):
    """2026-12-26 改版：动态分仓滚动必须考虑「三类买点任一成立」（恐慌/左侧共振/右侧确认）。

    滚动T方向是「先卖后买(反T)」：在买点出现（低位/止跌共振/中阳确认）时重仓卖出容易卖飞，
    故把单次动态仓位从最小档 5% 起按价格/持仓/双边费自适应封顶（防低价 ETF 被最低费吃光，
    上限 20%，仍可滚动、不清零）。
    返回 {ok, regime, vol_kind, four_up, four_ok, cap_ratio, need_buyback, note, buy_label}。
    """
    out = {"ok": False, "regime": "", "vol_kind": "", "four_up": 0,
           "four_ok": False, "cap_ratio": MAX_RATIO, "need_buyback": False,
           "note": "", "buy_label": ""}
    try:
        from market import buy_point_signal as BPS
        buy_ok, st = BPS.gate_ok()
    except Exception:  # noqa: BLE001
        return out
    label = str((st or {}).get("label") or "无买点")
    types = (st or {}).get("types") or []
    if buy_ok:
        cap, detail = adaptive_bp_cap(code6, qty, price)
        note = "｜%s(%s)·低位/防卖飞→滚动单次%s（满足买回条件，回踩需买回）" % (
            label, (st or {}).get("date") or "", detail)
        out.update(ok=True, regime=label, vol_kind="", four_up=len(types),
                   four_ok=True, cap_ratio=cap, need_buyback=True,
                   note=note, buy_label=label)
        return out
    out.update(regime=label, vol_kind="", four_up=0, four_ok=False,
               buy_label=label, note=str((st or {}).get("note") or ""))
    return out


def trend_intact(snaps):
    """MA20 不下行且未破位（close >= MA20 * 0.98）。"""
    bars = [x for x in (snaps or []) if isinstance(x, dict) and float(x.get("close") or 0) > 0]
    if len(bars) < 25:
        return False
    closes = [float(x["close"]) for x in bars]
    ma20 = sum(closes[-20:]) / 20.0
    ma20_prev = sum(closes[-25:-5]) / 20.0
    return ma20 >= ma20_prev * 0.999 and closes[-1] >= ma20 * 0.98


def decide(code6, qty, snaps, day=None):
    """返回 {mode, ratio, qty, pnl, pnl_basis, trend_ok, loss_stop, why}。"""
    qty = int(qty or 0)
    pnl, basis = today_pnl(code6, day=day)
    stopped = loss_stop_today(day=day)
    trend_ok = trend_intact(snaps)
    if stopped or pnl < 0:
        ratio, why = 0.0, "当日亏损停手" if stopped else "当日已实现亏损%.1f元→缩至0%%" % pnl
    elif pnl > 0 and trend_ok:
        ratio, why = MAX_RATIO, "当日盈利%+.1f元且趋势未破→放大到上限20%%持仓" % pnl
    elif pnl > 0:
        ratio, why = 0.10, "当日盈利%+.1f元但趋势已破→保守10%%" % pnl
    elif trend_ok:
        ratio, why = 0.10, "当日无闭环盈亏(%s)且趋势未破→基准10%%" % basis
    else:
        ratio, why = 0.05, "当日无闭环盈亏且趋势已破→5%%"
    last_px = 0.0
    for _s in reversed(snaps or []):
        try:
            _c = float(_s.get("close") or 0)
        except (TypeError, ValueError):
            _c = 0.0
        if _c > 0:
            last_px = _c
            break
    mkt = market_guard(code6=code6, qty=qty, price=last_px)
    if mkt.get("ok") and mkt.get("cap_ratio") is not None:
        mkt_cap = float(mkt.get("cap_ratio"))
        if ratio > mkt_cap:
            ratio = mkt_cap
            why += mkt.get("note") or ""
        elif mkt.get("need_buyback"):
            why += (mkt.get("note") or "").split("（")[0]
    out_qty = (int(qty * ratio) // 100) * 100 if qty > 0 else 0
    return {
        "mode": "dynamic", "ratio": ratio, "qty": out_qty,
        "pnl": pnl, "pnl_basis": basis, "trend_ok": trend_ok,
        "loss_stop": stopped, "market": mkt,
        "why": "动态仓位：%s" % why,
    }
