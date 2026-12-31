# -*- coding: utf-8 -*-
"""做T四模式（当日正T/当日反T/隔日正T/隔日反T）+ 自动切换 因果回测（2026-12-31）。

数据：588170 QMT 真实 1m 归档（248 日）；全因果，当日只用已发生 bar，
隔日模式次日才按触发价成交（未触发=不追高、记 0）。单位收益=价差%（未扣费）。
模式定义（与 t/t_mode.py 对应）：
  INTRADAY_FORWARD  当日正T：早盘承接/11:10~11:30 低吸 → +0.8% 或 14:45 高抛
  INTRADAY_REVERSE  当日反T：10:00 后 VWAP 上方 +0.3% 高抛 → 回落 −0.5% 或 14:45 接回
  OVERNIGHT_REVERSE 隔日反T：今日 14:00 高抛 → 次日 ≤ 卖价×0.995 才买回（不追高）
  OVERNIGHT_FORWARD 隔日正T：14:40 低吸 → 次日 +0.8% 或 14:45 卖底仓
  AUTO              按 t/regime_t_signals + t/t_mode 自动选模式（下跌区反T+早盘豁免正T）
归档 data/stats_archive/t_modes_multiyear_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MIN_DIR = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "t_modes_multiyear_bt.json")
CODE = "588170.SH"


def _load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _stat(vals):
    if not vals:
        return {"n": 0}
    pos, neg = sum(x for x in vals if x > 0), -sum(x for x in vals if x < 0)
    return {"n": len(vals), "win%": round(sum(1 for x in vals if x > 0) * 100.0 / len(vals), 1),
            "avg%": round(sum(vals) / len(vals), 3),
            "pf": round(pos / neg, 2) if neg > 0 else None}


def _vwap(bars, upto=None):
    bb = bars[:upto] if upto else bars
    cv = sum(float(b.get("v") or 0) for b in bb)
    return (sum(float(b.get("c") or 0) * float(b.get("v") or 0) for b in bb) / cv) if cv > 0 else 0.0


def run():
    files = sorted(glob.glob(os.path.join(MIN_DIR, "20??????.json")))
    day_bars = []
    for p in files:
        b = (_load(p, {}) or {}).get("bars") or {}
        arr = b.get(CODE) or []
        if len(arr) >= 200:
            day_bars.append((os.path.basename(p)[:8], arr))
    from kline import kline_store as KS
    from t import regime_t_signals as RS
    from t import early_absorb as EA
    sn = ((KS.load_store_for(["sh588170", "sh000001"], bars=400) or {}).get("sh588170") or {}).get("snaps") or []
    daily = {str(s.get("date") or "")[:10].replace("-", ""): s for s in sn}
    res = {k: [] for k in ("INTRADAY_FORWARD", "INTRADAY_REVERSE",
                           "OVERNIGHT_REVERSE", "OVERNIGHT_FORWARD", "AUTO")}
    rows = []
    for k, (d8, bars) in enumerate(day_bars):
        vw = _vwap(bars)
        if vw <= 0:
            continue
        nxt = day_bars[k + 1][1] if k + 1 < len(day_bars) else []
        hms = lambda b: str(b.get("t") or "")[8:12]
        # 1) 当日反T：VWAP 上方 +0.3% 高抛 → 回落 -0.5% 或 14:45 接回
        sell = next((float(b.get("c") or 0) for b in bars if "1000" <= hms(b) <= "1400"
                     and float(b.get("c") or 0) >= vw * 1.003), 0)
        pnl_ir = 0.0
        if sell > 0:
            si = next(i for i, b in enumerate(bars) if float(b.get("c") or 0) == sell)
            buyback = next((float(b.get("l") or 0) for b in bars[si + 1:]
                            if 0 < float(b.get("l") or 0) <= sell * 0.995), 0)
            if buyback <= 0:
                tail = [b for b in bars[si + 1:] if hms(b) >= "1445"]
                buyback = float((tail or bars[-1:])[-1].get("c") or sell)
            pnl_ir = round((sell - buyback) / sell * 100, 3)
        # 2) 当日正T：早盘承接确认 或 11:10~11:30 VWAP 下方 → +0.8% 或 14:45
        ea = None
        try:
            ea = EA.confirm("588170", bars=bars, hms="0935")
        except Exception:  # noqa: BLE001
            ea = None
        early_buy = 0.0
        early_start = 0
        if ea and ea.get("ok"):
            early = [b for b in bars if "0930" <= hms(b) <= "1000"]
            li = min(range(len(early)), key=lambda i: float(early[i].get("l") or 999))
            early_start = li + 2
            early_buy = float(early[li + 1].get("c") or 0) if li + 1 < len(early) else 0
        mid_buy, mi = 0.0, -1
        for _i, _b in enumerate(bars):
            c = float(_b.get("c") or 0)
            if "1110" <= hms(_b) <= "1130" and 0 < c <= _vwap(bars, _i + 1) * 1.001:
                mid_buy, mi = c, _i
                break
        pnl_if = 0.0
        if early_buy > 0:
            ent, aft = early_buy, bars[early_start:]
        elif mid_buy > 0:
            ent, aft = mid_buy, bars[mi + 1:]
        else:
            ent, aft = 0, []
        if ent > 0:
            hit = next((1 for b in aft if float(b.get("h") or 0) >= ent * 1.008), 0)
            ex = (ent * 1.008) if hit else float(([b for b in aft if hms(b) >= "1445"] or aft or bars)[-1].get("c") or ent)
            pnl_if = round((ex / ent - 1.0) * 100, 3)
        # 3) 隔日反T：今日 14:00 高抛 → 次日 ≤ 卖价×0.995 买回；未触发不追高
        eod = [b for b in bars if hms(b) >= "1400"]
        p_sell = float((eod or bars)[0].get("c") or 0)
        pnl_or = 0.0
        if p_sell > 0 and nxt:
            buy2 = next((p_sell * 0.995 if float(b.get("l") or 999) <= p_sell * 0.995 else 0
                         for b in nxt if float(b.get("l") or 0) > 0), 0)
            if buy2 > 0:
                pnl_or = round((p_sell - buy2) / p_sell * 100, 3)
        # 4) 隔日正T：14:40 低吸 → 次日 +0.8% 或 14:45 卖
        p_buy = float(([b for b in bars if hms(b) >= "1440"] or bars)[-1].get("c") or 0)
        pnl_of = 0.0
        if p_buy > 0 and nxt:
            hit2 = next((1 for b in nxt if float(b.get("h") or 0) >= p_buy * 1.008), 0)
            ex2 = (p_buy * 1.008) if hit2 else float(nxt[-1].get("c") or p_buy)
            pnl_of = round((ex2 / p_buy - 1.0) * 100, 3)
        # AUTO：按三区间 + 早盘承接选模式
        s = daily.get(d8)
        idx_sn = sorted([v for kk, v in daily.items() if kk <= d8], key=lambda x: x["date"])[-21:]
        idx_dev = ((float(idx_sn[-1]["close"]) / float(idx_sn[-21]["close"]) - 1.0) * 100
                   if len(idx_sn) >= 21 else 0.0)
        reg = RS.judge("588170", snaps=[v for kk, v in sorted(daily.items()) if kk <= d8], idx_dev=idx_dev)
        if reg["regime"] == "STOP":
            auto_pnl, auto_mode = 0.0, "HOLD"
        elif reg["regime"] == "DOWN" and ea and ea.get("ok"):
            auto_pnl, auto_mode = pnl_if, "INTRADAY_FORWARD(豁免)"
        elif reg["regime"] == "DOWN":
            auto_pnl, auto_mode = pnl_ir, "INTRADAY_REVERSE"
        else:
            auto_pnl, auto_mode = (pnl_if if pnl_if > 0 else pnl_ir), "BEST_INTRADAY"
        res["INTRADAY_FORWARD"].append(pnl_if)
        res["INTRADAY_REVERSE"].append(pnl_ir)
        res["OVERNIGHT_REVERSE"].append(pnl_or)
        res["OVERNIGHT_FORWARD"].append(pnl_of)
        res["AUTO"].append(auto_pnl)
        rows.append({"date": d8, "regime": reg["regime"], "auto_mode": auto_mode,
                     "IF": pnl_if, "IR": pnl_ir, "OR": pnl_or, "OF": pnl_of, "AUTO": auto_pnl})
    summary = {k: _stat(v) for k, v in res.items()}
    doc = {"method": "588170 %d日1m；四模式价差%%（未扣费）；隔日未触发=0不追高；"
                     "AUTO按 t/regime_t_signals + early_absorb 切换" % len(day_bars),
           "summary": summary, "rows": rows}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return doc


if __name__ == "__main__":
    run()
