# -*- coding: utf-8 -*-
"""通用建仓前分析（趋势 / 可能价格 / 做T参数 / 持仓参数 / 时段胜率）。

用法：
  python .codebuddy/skills/pre-position-analysis/scripts/pre_position_analysis.py --code 588170
  python ... --code 002123 --out data/records/pre_position_002123.json

复用单一事实源：kline_store、t_range.predict_range、stock_t_profile、t_auto_params、
holding_plan_params、market_env.state3、bt.t_window_patrol_bt。只读不写生产账户。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def full_code(c6):
    c6 = "".join(ch for ch in str(c6 or "") if ch.isdigit())[-6:]
    if len(c6) != 6:
        return ""
    return ("sh" if c6[0] in "569" else "bj" if c6[0] in "48" else "sz") + c6


def _safe(fn, default=None):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return {"error": "%s: %s" % (type(e).__name__, str(e)[:120])} if default is None else default


def analyse(code):
    c6 = "".join(ch for ch in str(code or "") if ch.isdigit())[-6:]
    full = full_code(c6)
    if not full:
        raise ValueError("无效代码：%s" % code)
    from kline import kline_store as KS
    store = KS.load_store_for([full, "sh000001"], bars=250) or {}
    snaps = (store.get(full) or {}).get("snaps") or []
    idx = (store.get("sh000001") or {}).get("snaps") or []
    if len(snaps) < 30:
        raise RuntimeError("%s 日线不足 30 根（%d 根），先补日线" % (full, len(snaps)))
    closes = [float(s.get("close") or 0) for s in snaps if float(s.get("close") or 0) > 0]
    last = snaps[-1]
    px = float(last.get("close") or 0)
    ma = lambda n: round(sum(closes[-n:]) / n, 4) if len(closes) >= n else None
    hi60 = max(float(s.get("high") or s.get("close") or 0) for s in snaps[-60:])
    trend = {
        "asof": str(last.get("date") or "")[:10], "close": px,
        "ma5": ma(5), "ma10": ma(10), "ma20": ma(20), "ma60": ma(60),
        "chg5_pct": round((px / closes[-6] - 1) * 100, 2) if len(closes) > 5 else None,
        "chg20_pct": round((px / closes[-21] - 1) * 100, 2) if len(closes) > 20 else None,
        "dist60_high_pct": round((px / hi60 - 1) * 100, 2) if hi60 > 0 else None,
    }
    from t import t_range as TR, stock_t_profile as STP
    rng = _safe(lambda: TR.predict_range(snaps), {})
    tiers = _safe(lambda: TR.tiers(rng), {}) if isinstance(rng, dict) and rng else {}
    price = {
        "predict_range": rng, "tiers": tiers,
        "next_open": _safe(lambda: STP.predict_next_open(c6), {}),
        "derive": _safe(lambda: STP.derive(c6), {}),
    }
    from t import stock_t_profile as STP2, t_auto_params as AP, holding_plan_params as HP
    from market import market_env as ME
    prof = _safe(lambda: STP2.profile(c6), {})
    auto = _safe(lambda: AP.compute(c6), {})
    plan = _safe(lambda: HP.effective_plan(c6), {})
    params = {
        "system_auto": auto,
        "user_profile": {k: prof.get(k) for k in (
            "spread", "lot", "lotMode", "rebuy", "min_sell_price", "sell_price_hi",
            "sell_qty_range", "daily_max_sell_qty", "fwd_buy_below", "fwd_sell_price",
            "fwd_qty", "window", "user_set")},
        "holding_plan": plan,
        "t_common_windows": {"fwd_open": "09:31~09:40", "fwd_midday": "11:10~11:30",
                             "stop_loss_pct": -0.5, "take_up_midday_yuan": 0.004},
    }
    market = {"state3": _safe(lambda: ME.state3(idx), {})}
    sector = _safe(lambda: _sector_of(c6), {})
    market["sector"] = sector
    window_stats = _safe(lambda: __import__("bt.t_window_patrol_bt", fromlist=["run"]).run(
        full, save=False, verbose=False), {})
    # 综合结论（无未来函数）
    notes = []
    st3 = (market.get("state3") or {}).get("label") or "未知"
    notes.append("大盘三态=%s" % st3)
    if isinstance(rng, dict) and rng.get("pred_low"):
        notes.append("预计区间 %.3f~%.3f（振幅 %.2f%%）" % (
            rng["pred_low"], rng["pred_high"], rng.get("amp_pct") or 0))
    if isinstance(window_stats, dict) and window_stats.get("rows"):
        mid = next((r for r in window_stats["rows"] if r["window"] == "11:10-11:30"), {})
        if mid.get("n"):
            notes.append("11:10~11:30 上午窗下午>买价 %.1f%%，+0.5%% %.1f%%" % (
                mid.get("aft_hi_gt0%", 0), mid.get("hit_0.5%", 0)))
    if isinstance(auto, dict) and (auto.get("params") or {}).get("chosen"):
        notes.append("做T系统自算方案=%s" % auto["params"]["chosen"])
    if (plan or {}).get("t_enabled"):
        notes.append("持仓参数：底仓%s%% / 做T %s股 / 截止%s" % (
            plan.get("base_ratio"), plan.get("t_qty"), plan.get("t_cutoff")))
    return {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "code": c6, "full": full,
            "trend": trend, "price": price, "params": params, "market": market,
            "window_stats": window_stats, "conclusion": "；".join(notes)}


def _sector_of(c6):
    doc = {}
    p = os.path.join(ROOT, "data", "etf_sector_trend.json")
    if os.path.isfile(p):
        doc = json.load(open(p, encoding="utf-8")) or {}
    return {"as_of": doc.get("as_of"), "sector_count": len(doc.get("sectors") or {})}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    res = analyse(a.code)
    if a.out:
        p = a.out if os.path.isabs(a.out) else os.path.join(ROOT, a.out)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2, default=str)
    print("=== 建仓前分析 %s @ %s ===" % (res["full"], res["trend"]["asof"]))
    print("趋势：", json.dumps(res["trend"], ensure_ascii=False))
    print("结论：", res["conclusion"])


if __name__ == "__main__":
    main()
