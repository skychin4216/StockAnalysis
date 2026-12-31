# -*- coding: utf-8 -*-
"""最近 10 个交易日「选股 + 做T」最新代码回测（2026-12-18~2026-12-31）。

选股：逐日因果切片（只用当日及之前日线）跑共振伏击买点（买≥3且卖=0、信号日涨幅≤3%），
      再用最新 `signals/indicator_pipeline.py` 做硬剔(KDJ K下穿D / MACD刚变绿)与
      OBV+BB 软加分分档，评估次日与 D+1~D+3/D+5 最高价与收盘收益。
做T：588170 最近 10 日 1m，对比 OLD（静态低吸）与 NEW_BOTH（1m 量价分流+量能确认+放量高抛）。
结果落 data/stats_archive/last10_selection_t_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from signals import indicator_pipeline as IP  # noqa: E402
from resonance import resonance_signals as RS  # noqa: E402
from bt import t_588170_signal_bt as TBT  # noqa: E402

SHARDS = os.path.join(ROOT, "data", "kline_shards")
HIST = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "last10_selection_t_bt.json")
DATES = ["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24",
         "2026-12-25", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"]


def _stat(rows):
    if not rows:
        return {"n": 0}
    hi = [r["hi3"] for r in rows]
    cl = [r["cl3"] for r in rows]
    d1 = [r["d1"] for r in rows]
    g = sum(x for x in cl if x > 0)
    l = -sum(x for x in cl if x < 0)
    return {"n": len(rows), "d1_mean": round(sum(d1) / len(d1), 2),
            "hi3_mean": round(sum(hi) / len(hi), 2),
            "hi3_win2": round(100.0 * sum(1 for x in hi if x >= 2) / len(hi), 1),
            "cl3_mean": round(sum(cl) / len(cl), 2),
            "cl3_win": round(100.0 * sum(1 for x in cl if x > 0) / len(cl), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def selection():
    events = []
    for fp in sorted(glob.glob(os.path.join(SHARDS, "*.pkl"))):
        code = os.path.basename(fp)[:-4]
        if not code.startswith(("sh60", "sz00", "sz30")):
            continue
        try:
            snaps = pickle.load(open(fp, "rb")).get("snaps") or []
        except Exception:  # noqa: BLE001
            continue
        if len(snaps) < 60:
            continue
        dates = [str(s.get("date") or "")[:10] for s in snaps]
        for day in DATES[:-1]:   # 12-31 无未来日，仅作信号日不计收益
            try:
                idx = dates.index(day)
            except ValueError:
                continue
            if idx + 3 >= len(snaps):
                continue
            sl = snaps[:idx + 1]
            c0 = float(sl[-1].get("close") or 0)
            if c0 <= 0:
                continue
            pc = float(sl[-2].get("close") or 0) if idx >= 1 else c0
            gain = (c0 / pc - 1) * 100 if pc > 0 else 0
            if gain > 3.0:
                continue
            try:
                pts = RS._signal_points(sl)
            except Exception:  # noqa: BLE001
                continue
            buy = sell = 0
            t = idx
            for b, s in pts.values():
                if t in b:
                    buy += 1
                if t in s:
                    sell += 1
            if not (buy >= 3 and sell == 0):
                continue
            fut = snaps[idx + 1:idx + 4]
            hi3 = max(float(x.get("high") or x.get("close") or 0) for x in fut)
            cl3 = float(fut[-1].get("close") or 0)
            d1 = float(fut[0].get("close") or 0)
            g = IP.run_one(sl)
            events.append({"code": code, "date": day, "buy": buy, "gain": round(gain, 2),
                           "hi3": round((hi3 / c0 - 1) * 100, 2),
                           "cl3": round((cl3 / c0 - 1) * 100, 2),
                           "d1": round((d1 / c0 - 1) * 100, 2),
                           "veto": bool(g.get("hard_veto")),
                           "priority": int(g.get("priority") or 0),
                           "kdj": g.get("kdj_label") or "", "macd": g.get("macd_label") or "",
                           "obv_bb": g.get("obv_bb_label") or ""})
    groups = {
        "全部伏击命中（无指标闸）": lambda r: True,
        "硬剔后被排除": lambda r: r["veto"],
        "通过硬闸": lambda r: not r["veto"],
        "通过+OBV&BB高优先(pri>=3)": lambda r: not r["veto"] and r["priority"] >= 3,
        "通过+低优先(pri<=1)": lambda r: not r["veto"] and r["priority"] <= 1,
    }
    return events, {k: _stat([r for r in events if fn(r)]) for k, fn in groups.items()}


def t_backtest():
    days = [d.replace("-", "") for d in DATES]
    files = [os.path.join(HIST, d + ".json") for d in days if os.path.isfile(os.path.join(HIST, d + ".json"))]
    out = {"files": [os.path.basename(f)[:8] for f in files]}
    for mode in ("OLD", "NEW_BOTH"):
        tr, _ = TBT.replay(mode, files, detail=True)
        wins = [r["pnl"] for r in tr if r["pnl"] > 0]
        losses = [-r["pnl"] for r in tr if r["pnl"] < 0]
        out[mode] = {"n": len(tr), "net_yuan": round(sum(r["pnl"] for r in tr), 1),
                     "win": round(100.0 * len(wins) / len(tr), 1) if tr else 0,
                     "payoff": round((sum(wins) / len(wins)) / (sum(losses) / len(losses)), 2) if wins and losses else 0,
                     "pf": round(sum(wins) / sum(losses), 2) if losses else 0,
                     "signals": [{"t": r["t"], "date": r["date"], "action": r["action"],
                                  "px": r["px"], "pnl": r["pnl"]} for r in tr]}
    return out


def run():
    events, sel = selection()
    tbt = t_backtest()
    out = {"dates": DATES, "selection_n": len(events), "selection": sel, "t_588170": tbt}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("=== 选股（最近10日因果切片，共振伏击买≥3卖=0 + 通用指标pipeline）===")
    print("伏击命中 %d 条 / %d 日" % (len(events), len(DATES)))
    for k, v in sel.items():
        print("  %-28s n=%3d | D+1 %+.2f%% | D+1~3最高%+.2f%%(≥2%% %s%%) | 3日收盘%+.2f%%(胜%s%% PF%s)"
              % (k, v["n"], v["d1_mean"], v["hi3_mean"], v["hi3_win2"],
                 v["cl3_mean"], v["cl3_win"], v["pf"]))
    print("=== 做T（588170 最近%d日1m，20000股/笔）===" % len(tbt["files"]))
    for k in ("OLD", "NEW_BOTH"):
        v = tbt[k]
        print("  %-9s n=%2d 净%+7.1f元 胜%4.1f%% 盈亏比%.2f PF%.2f"
              % (k, v["n"], v["net_yuan"], v["win"], v["payoff"], v["pf"]))
    for s in tbt["NEW_BOTH"]["signals"]:
        print("    %s %s %s px=%.3f pnl=%+.1f" % (s["date"], s["t"], s["action"], s["px"], s["pnl"]))
    return out


if __name__ == "__main__":
    run()
