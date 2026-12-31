# -*- coding: utf-8 -*-
"""按票统计「持仓管理」系统默认参数（量能 / 成交额 / 成交量趋势 / 历史统计）。

设计：
  · 每只票独立统计，588170 直接采用已定稿的 QMT 1m | A 单档固定结论（§279/§280）；
    其他票若 QMT 1m 归档覆盖，则用同一套 1m A 单档固定小网格重算最优 entry/tgt/qty；
    无 1m 则回落 stock_t_profile.backtest_best（日线口径，标注 low_confidence）。
  · 底仓 / 加仓档 / 防守档按持仓股数、成交额趋势、均线趋势、上证点位分桶统计给出。
  · 结果缓存 data/records/holding_plan_defaults.json（按 code），UI 优先读缓存秒开。

用法：
  python smalltools/t/holding_plan_stats.py --code 588170
  python smalltools/t/holding_plan_stats.py --all          # 当前全部持仓
  python smalltools/t/holding_plan_stats.py --code 588170 --refresh
"""
from __future__ import print_function
import argparse
import collections
import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT, os.path.join(TOOLS, "bt")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

CACHE = os.path.join(ROOT, "data", "records", "holding_plan_defaults.json")
HOLDINGS = os.path.join(ROOT, "data", "holdings.json")
SCHEME_588170 = os.path.join(ROOT, "data", "records", "t_588170_scheme.json")
SSE_STATS = os.path.join(ROOT, "data", "stats_archive", "sa588170_hold_plan_stats.json")


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _save(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _r100(x):
    return max(100, int(round(float(x) / 100.0)) * 100)


def full_code(code):
    c = str(code)[-6:]
    return ("sh" if c[0] in "569" else ("bj" if c[0] in "48" else "sz")) + c


def holding_of(code):
    c6 = str(code)[-6:]
    for h in (_load(HOLDINGS, []) or []):
        if str(h.get("code") or "")[-6:] == c6:
            return h
    return {}


def _daily(code):
    from kline import kline_store as KS
    full = full_code(code)
    st = KS.load_store_for([full, "sh000001"])
    return (st.get(full) or {}).get("snaps") or [], (st.get("sh000001") or {}).get("snaps") or []


def _ma(vals, n):
    return sum(vals[-n:]) / min(n, len(vals)) if vals else 0.0


def _1m_grid(code, qty):
    """用 QMT 1m A 单档固定小网格为该票重新标定 entry/tgt。"""
    import t_588170_1m5m_ab as AB
    sym = full_code(code)[2:] + "." + full_code(code)[:2].upper()
    days = AB.load_days(AB.H1, 100)
    # load_days 固定 SYM=588170.SH；其余票按同结构单独归并
    if sym != AB.SYM:
        by_day = {}
        for fp in sorted(glob.glob(os.path.join(AB.H1, "????????.json"))):
            try:
                doc = _load(fp, {}) or {}
            except Exception:  # noqa: BLE001
                continue
            for r in (doc.get("bars") or {}).get(sym) or []:
                t = str(r.get("t") or "")
                if len(t) < 12:
                    continue
                hhmm = int(t[8:12])
                if not (930 <= hhmm <= 1500):
                    continue
                by_day.setdefault(t[:8], {})[t] = {
                    "t": t, "hhmm": hhmm,
                    "o": float(r.get("o") or 0), "h": float(r.get("h") or 0),
                    "l": float(r.get("l") or 0), "c": float(r.get("c") or 0),
                    "v": float(r.get("v") or 0)}
        days = {d: [bs[k] for k in sorted(bs)] for d, bs in sorted(by_day.items()) if len(bs) >= 100}
    if len(days) < 30:
        return None
    best = None
    for entry, tgt in ((0.003, 0.006), (0.003, 0.010), (0.005, 0.010), (0.005, 0.015), (0.007, 0.020)):
        s = AB.run_baseline(days, qty, entry, tgt)
        if s["n"] < 40:
            continue
        score = s["pf"] * 1000 + s["win_rate"] - abs(s["max_dd"]) / 10.0
        if best is None or score > best[0]:
            best = (score, entry, tgt, qty, s)
    if not best:
        return None
    _, entry, tgt, qty, s = best
    return {"source": "QMT 1m | A 单档固定", "days": len(days), "entry": entry,
            "tgt": tgt, "qty": qty, "n": s["n"], "net": s["net"], "win": s["win_rate"],
            "pf": s["pf"], "max_dd": s["max_dd"], "done_rate": s["done_rate"]}


def compute(code, force=False):
    cache = _load(CACHE, {}) or {}
    c6 = str(code)[-6:]
    if (not force and c6 in cache and "t_enabled" in (cache[c6].get("plan") or {})
            and time.time() - float(cache[c6].get("_ts") or 0) < 86400):
        return cache[c6]
    snaps, sse = _daily(c6)
    if len(snaps) < 25:
        return {"error": "日线不足(%d根)" % len(snaps)}
    h = holding_of(c6)
    qty = int(h.get("qty") or 0) or 10000
    cost = float(h.get("avg") or h.get("cost") or 0) or float(snaps[-1].get("close") or 0)
    closes = [float(r.get("close") or 0) for r in snaps]
    amts = [float(r.get("volume") or 0) * float(r.get("close") or 0) for r in snaps]
    cur = closes[-1]
    a5, a20, a60 = _ma(amts, 5), _ma(amts, 20), _ma(amts, 60)
    pct20 = round(100.0 * sum(1 for x in amts[-250:] if x <= amts[-1]) / max(1, len(amts[-250:])), 1)
    trend_amt = "缩量" if a20 < a60 * 0.85 else ("放量" if a20 > a60 * 1.15 else "平量")
    ma5, ma10, ma20, ma60 = _ma(closes, 5), _ma(closes, 10), _ma(closes, 20), _ma(closes, 60)
    hi60 = max(float(r.get("high") or 0) for r in snaps[-60:])
    hi_all = max(float(r.get("high") or 0) for r in snaps)
    pos60 = round((cur - min(closes[-60:])) / max(1e-9, hi60 - min(closes[-60:])) * 100, 1)
    sse_cur = float(sse[-1].get("close") or 0) if sse else 3550.0
    sse_zone = ("<3200" if sse_cur < 3200 else "3200~3400" if sse_cur < 3400
                else "3400~3600" if sse_cur < 3600 else ">=3600")

    # ① 做T参数：588170 用已定稿口径，其余票重算
    if c6 == "588170" and os.path.isfile(SCHEME_588170):
        sch = _load(SCHEME_588170, {}) or {}
        bt = {"source": "QMT 1m | A 单档固定（§279/§280 定稿）", "entry": sch["rule"]["entry"],
              "tgt": sch["rule"]["tgt"], "qty": sch["rule"]["qty"],
              "n": sch["backtest"]["n"], "net": sch["backtest"]["net"],
              "win": sch["backtest"]["win_rate"], "pf": sch["backtest"]["pf"],
              "max_dd": sch["backtest"]["max_dd"], "days": 246}
    else:
        t_qty = _r100(min(40000, max(1000, qty * 0.09)))
        bt = _1m_grid(c6, t_qty)
        if bt is None:
            try:
                from t import stock_t_profile as STP
                r = STP.backtest_best(c6, lot=t_qty)
                if not r.get("error"):
                    bt = {"source": "日线回测（无QMT 1m，置信度较低）", "entry": round(r["spread"] / 4.0, 4),
                          "tgt": round(r["spread"] / 2.0, 4), "qty": t_qty,
                          "n": int(r.get("days") or 0), "net": r["profit_120d"],
                          "win": r["hit_rate_pct"], "pf": 0.0, "max_dd": 0.0, "days": int(r.get("days") or 0)}
            except Exception:  # noqa: BLE001
                pass
        if bt is None:
            bt = {"source": "保守默认", "entry": 0.003, "tgt": 0.006, "qty": t_qty,
                  "n": 0, "net": 0, "win": 0, "pf": 0, "max_dd": 0, "days": 0}

    avail = int(h.get("can_use") or qty)
    t_qty = int(bt["qty"])
    # 小仓位约束：做T股数不得超过可用/总持仓；不足1000股或可用不足1000股判定为不适合做T
    t_eligible = (qty >= 1000 and avail >= 1000)
    if t_eligible:
        t_qty = max(100, min(t_qty, qty, avail))
        t_note = ""
    else:
        t_qty = 0
        t_note = "持仓过小（%d股/可用%d股<1000），不适合做T" % (qty, avail)
        bt["source"] = bt["source"] + "｜仅统计参考"
    entry, tgt = float(bt["entry"]), float(bt["tgt"])
    # 挂单偏移按 entry 取整到 tick（ETF 0.001 / 个股 0.01）
    tick = 0.001 if cur < 2 else 0.01
    off = max(tick, round(entry * cur / tick) * tick)
    base_ratio = 60 if not (cur > ma20 and sse_cur >= 3600) else 70
    if pos60 > 85 and sse_zone == ">=3600":
        base_ratio = 50
    add1 = _r100(qty * 0.22)
    add2 = _r100(qty * 0.30)
    per_t_loss = int(round(5000.0 * t_qty / 40000.0)) if t_qty else 500
    sse_stat = (_load(SSE_STATS, {}) or {}).get("sse_events", {})
    ev60 = (sse_stat.get("into_3200_3400", {}).get("fwd") or {}).get("60", {})
    ev_hi = (sse_stat.get("into_3400_3600", {}).get("fwd") or {}).get("60", {})
    basis = (
        "成交额 %.2f亿（5日 %.2f亿 / 20日 %.2f亿，%s；250日分位 %.1f%%）｜价 %.3f（MA5 %.3f / MA20 %.3f / MA60 %.3f，60日位置 %.0f%%）\n"
        "上证 %.2f（%s）｜首次跌入3200~3400 60日中位 %+.1f%% 胜%.0f%%｜跌入3400~3600 60日中位 %+.1f%% 回撤>5%% %.0f%%\n"
        "做T源：%s（%d日，n=%d 胜%.1f%% PF=%.2f 净%+0.0f 回撤%.0f）；日均增厚约 +%.0f 元%s\n"
        "仓位纪律（2026-12-29 用户口径）：减仓要快——跌破MA20且MA20下行即底仓 %d%%→%d%% 并暂停加仓；"
        "加仓要慢——须低位(60日位置≤%.0f%%) + 大盘冰点/三类买点确认 + 连续%d日不新低，分%d批，不因单日站上均线立即满仓"
        % (amts[-1] / 1e8, a5 / 1e8, a20 / 1e8, trend_amt, pct20, cur, ma5, ma20, ma60, pos60,
           sse_cur, sse_zone, ev60.get("ret_med", 0), ev60.get("win", 0),
           ev_hi.get("ret_med", 0), ev_hi.get("dip5_prob", 0),
           bt["source"], bt["days"], bt["n"], bt["win"], bt["pf"], bt["net"], bt["max_dd"],
           float(bt["net"]) / max(1, bt["days"]), ("\n⚠ " + t_note) if t_note else "",
           base_ratio, 30, 35.0, 2, 3))
    doc = {
        "_ts": time.time(), "code": c6, "name": h.get("name") or "",
        "qty": qty, "cost": cost, "close": cur, "available": int(h.get("can_use") or qty),
        "stats": {"amount": round(amts[-1]), "amount_ma5": round(a5), "amount_ma20": round(a20),
                  "amount_ma60": round(a60), "amount_trend": trend_amt, "amount_pct250": pct20,
                  "amount_vs_ma20": round(amts[-1] / max(1.0, a20), 2),
                  "ma5": round(ma5, 4), "ma10": round(ma10, 4), "ma20": round(ma20, 4),
                  "ma60": round(ma60, 4), "pos60": pos60,
                  "drawdown_hi60": round((cur / hi60 - 1) * 100, 2),
                  "drawdown_hi_all": round((cur / hi_all - 1) * 100, 2),
                  "sse_close": sse_cur, "sse_zone": sse_zone,
                  "sse_into_3200_3400_60d": ev60, "sse_into_3400_3600_60d": ev_hi},
        "plan": {
            "base_ratio": base_ratio,                       # 长期底仓 %
            "t_enabled": bool(t_eligible),                  # 持仓/可用不足1000股 => 不适合做T
            "t_note": t_note,
            "t_qty": t_qty,                                 # 每日做T股数
            "t_gap": 0.002,                                 # 缺口阈值 ±0.2%
            "t_offset": round(off, 4),                      # 挂单偏移 open*(1±offset/cur)
            "t_offset_pct": round(off / max(0.001, cur) * 100, 3),
            "t_target_pct": round(tgt * 100, 3),            # 目标差价 %
            "t_max_rounds": 1, "t_cutoff": "14:45",
            "t_eod_flat": True, "t_profit_to_add_pool": True,
            "add1_qty": add1, "add1_sse_lo": 3200, "add1_sse_hi": 3400,
            "add1_no_new_low_days": 2, "add1_ma": "MA5/MA10",
            "add1_batches": 3, "add1_per_batch": _r100(add1 / 3.0),
            "add2_qty": add2, "add2_sse_below": 3200,
            "add2_daily_cap": t_qty if t_qty else add2,
            "def_sse_rebound": 3700, "def_breakeven": cost,
            "def_week_gain_pct": 15.0, "def_t_loss_streak": 3,
            "def_t_month_loss": per_t_loss, "def_pause_days": 7,
            "vol_pause_ratio": 0.5, "vol_pause_days": 3,
            # 2026-12-29 用户口径：减仓要快、加仓要慢
            "derisk_ma20_down": True, "derisk_ratio": 30, "derisk_pause_add": True,
            "recover_days": 2, "recover_pos60_max": 35.0,
            "recover_need_buy_point": True, "recover_batches": 3,
        },
        "basis": basis,
    }
    cache[c6] = doc
    _save(CACHE, cache)
    return doc


def main():
    ap = argparse.ArgumentParser(description="按票统计持仓管理默认参数")
    ap.add_argument("--code", default="588170")
    ap.add_argument("--all", action="store_true", help="当前全部持仓")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    codes = [str(h.get("code"))[-6:] for h in (_load(HOLDINGS, []) or [])] if a.all else [str(a.code)[-6:]]
    for c in codes:
        d = compute(c, force=a.refresh)
        if d.get("error"):
            print(c, "ERROR", d["error"])
            continue
        p = d["plan"]
        t_txt = ("T%d股(%.2f%%/%.2f%%)" % (p["t_qty"], p["t_offset_pct"], p["t_target_pct"])
                 if p["t_enabled"] else "T不适合(%d股)" % d["qty"])
        print("%s %s qty=%d @%.3f | 底仓%d%% %s 加仓%d/%d | %s"
              % (c, d["name"], d["qty"], d["cost"], p["base_ratio"], t_txt,
                 p["add1_qty"], p["add2_qty"], d["stats"]["amount_trend"]))
        if len(codes) == 1:
            print(d["basis"])
    print("saved:", CACHE)


if __name__ == "__main__":
    main()
