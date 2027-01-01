# -*- coding: utf-8 -*-
"""588170 做T信号 249日 1m 回放 A/B（2026-12-31 定稿口径）。

对照三套规则（全部因果、无未来函数，10分钟轮询节流模拟守护 cooldown）：
  · OLD：静态触发价（开盘下浮0.3%）+ 3m斜率≥−0.30% → 只发 ETF_FWD 低吸；
  · NEW_FWD：1m 方向分流 + 量能确认的 ETF_FWD（只低吸）；
  · NEW_BOTH：NEW_FWD + 放量上冲独立 ETF_REV 高抛（vr≥1.2 或 阳/阴量比≥1.5）。
闭环：低吸挂 px−0.002（成交需后30min最低≤挂价），目标 +0.6%/止损 −0.4%/60min或尾盘平；
      高抛挂 px（直接成交），买回 −0.4%/60min或尾盘按收盘价接回（评估「不买回」另列）。
结果落 data/stats_archive/t_588170_signal_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from t import t_timing_split as TS  # noqa: E402

CODE = "588170"
KEY = CODE + ".SH"
HIST = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_signal_bt.json")
COOLDOWN_MIN = 10
HOLD_MIN = 60


def _pn(rows):
    if not rows:
        return {"n": 0, "net_yuan_per_20k": 0, "win": 0, "pf": 0}
    net = sum(r["pnl"] for r in rows)
    g = sum(r["pnl"] for r in rows if r["pnl"] > 0)
    l = -sum(r["pnl"] for r in rows if r["pnl"] < 0)
    return {"n": len(rows), "net_yuan_per_20k": round(net, 1),
            "win": round(100.0 * sum(1 for r in rows if r["pnl"] > 0) / len(rows), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def replay(mode, files, day_filter=None, detail=False, bars_by_day=None, adaptive=False):
    trades, today_trades = [], []
    if bars_by_day is not None:
        items = [(d, bars_by_day[d]) for d in sorted(bars_by_day)]
    else:
        items = [(os.path.basename(fp)[:8], fp) for fp in files]
    for day, src in items:
        if day_filter and day != day_filter:
            continue
        if bars_by_day is not None:
            bars = src
        else:
            try:
                bars = json.load(open(src, encoding="utf-8"))["bars"][KEY]
            except Exception:  # noqa: BLE001
                continue
        if len(bars) < 70:
            continue
        day_open = float(bars[0].get("o") or bars[0].get("c") or 0)
        last_act_ts = {}
        for i in range(13, len(bars)):
            t = str(bars[i].get("t") or "")[-6:]
            if not ("094000" <= t <= "143000"):
                continue
            # 10 分钟节流（模拟守护 cooldown）
            hm = int(t[:4])
            bucket = hm // 10
            if bucket == getattr(replay, "_b", None) and getattr(replay, "_d", None) == day:
                continue
            replay._b, replay._d = bucket, day
            px = float(bars[i].get("c") or 0)
            win = bars[:i + 1]
            f = TS.features(CODE, bars=win, price=px)
            jd = TS.judge(CODE, bars=win, price=px)
            if not f:
                continue
            fut = bars[i + 1:i + 1 + HOLD_MIN]
            if len(fut) < 5:
                continue
            old_fwd = day_open > 0 and px < day_open * 0.997 and f["slope_3m_pct"] >= -0.30
            act = None
            if mode == "OLD":
                if old_fwd:
                    act = "ETF_FWD"
            elif mode == "NEW_FWD":
                if jd["action"] == "ETF_FWD":
                    act = "ETF_FWD"
            else:
                if jd["action"] == "ETF_FWD":
                    act = "ETF_FWD"
                elif jd["action"] == "ETF_REV" and (
                        float(jd.get("vr") or 0) >= 1.2
                        or float((jd.get("volume_confirm") or {}).get("up_down_vr") or 0) >= 1.5):
                    act = "ETF_REV"
            if not act:
                continue
            # cooldown 按动作计
            if i - last_act_ts.get(act, -999) < COOLDOWN_MIN:
                continue
            last_act_ts[act] = i
            tick = 0.001 if px < 1 else 0.01
            nd = 3 if px < 1 else 2
            if adaptive:
                # 按价格/tick/费率自适应：与 0.70元 ETF 的 20000股×0.70≈14000元 同等资金
                qty = max(100, int(14000.0 / px // 100) * 100)
                lim_off = max(tick, round(px * 0.002 / tick) * tick)
                tp_d = max(2 * tick, round(px * 0.006 / tick) * tick)
                sl_d = max(2 * tick, round(px * 0.004 / tick) * tick)
            else:
                qty = 20000
                lim_off, tp_d, sl_d = 0.002, 0.006, 0.004
            if act == "ETF_FWD":
                buy = round(px - lim_off, nd)
                if min(float(b.get("l") or b.get("c") or px) for b in fut[:30]) > buy:
                    continue   # 限价未成交
                pnl = 0.0
                for b in fut:
                    h, l = float(b.get("h") or b.get("c") or px), float(b.get("l") or b.get("c") or px)
                    if l <= round(buy - sl_d, nd):
                        pnl = (round(buy - sl_d, nd) - buy) * qty
                        break
                    if h >= round(buy + tp_d, nd):
                        pnl = (round(buy + tp_d, nd) - buy) * qty
                        break
                else:
                    pnl = (float(fut[-1].get("c") or px) - buy) * qty
            else:
                sell = px
                pnl = 0.0
                for b in fut:
                    h, l = float(b.get("h") or b.get("c") or px), float(b.get("l") or b.get("c") or px)
                    if l <= round(sell - sl_d, nd):
                        pnl = (sell - round(sell - sl_d, nd)) * qty
                        break
                    if h >= round(sell + tp_d, nd):
                        pnl = 0.0   # 卖飞认错：平价接回
                        break
                else:
                    pnl = (sell - float(fut[-1].get("c") or px)) * qty
            rec = {"date": day, "t": t, "action": act, "px": px, "pnl": round(pnl, 1),
                   "slope3": f["slope_3m_pct"], "dev": f["vwap_dev_pct"], "vr": f["vr"]}
            trades.append(rec)
            if day_filter:
                today_trades.append(rec)
    return (trades if detail else _pn(trades)), today_trades


def run():
    files = sorted(glob.glob(os.path.join(HIST, "20??????.json")))
    out = {"code": CODE, "files": len(files), "cooldown_min": COOLDOWN_MIN,
           "hold_min": HOLD_MIN, "qty": 20000, "ab": {}}
    for mode in ("OLD", "NEW_FWD", "NEW_BOTH"):
        st, td = replay(mode, files)
        out["ab"][mode] = st
        if mode == "NEW_BOTH":
            out["today_20261231"] = replay(mode, files, day_filter="20261231")[1]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("588170 %d日 1m 回放（每次 20000 股，10min 节流，60min 闭环）" % len(files))
    for k, v in out["ab"].items():
        print("  %-9s 笔数=%3d 净利=%+8.1f元 胜率=%4.1f%% PF=%s"
              % (k, v["n"], v["net_yuan_per_20k"], v["win"], v["pf"]))
    print("  今日(12-31) NEW_BOTH 信号:")
    for r in out["today_20261231"]:
        print("    %s %s px=%.3f slope3=%+.2f dev=%+.2f vr=%.2f pnl=%+.1f元"
              % (r["t"], r["action"], r["px"], r["slope3"], r["dev"], r["vr"], r["pnl"]))
    return out


if __name__ == "__main__":
    run()
