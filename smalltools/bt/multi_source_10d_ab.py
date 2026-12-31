# -*- coding: utf-8 -*-
"""多源接入 A/B + 最近 10 个交易日选股/做T回测（2026-12-31）。

对四种模式做严格同日同数据 A/B：
  · off    = 仅基线（共振伏击买≥3卖=0 & 涨幅≤3%）
  · union  = 基线 ∪ (多源过 indicator_pipeline)
  · input  = 仅多源过 indicator_pipeline（空则保基线）
多源 = 高息→中长线、ETF→基金、雷达TOP10+抄底→短线（真实本地名单 + 逐日因果指标闸）。
买入价=各信号日收盘；前向 D+1~D+3 最高价/收盘价。
做T部分用 t_588170_signal_bt.replay 跑最后 10 个交易日 1m。
结果落 data/stats_archive/multi_source_10d_ab.json。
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
from resonance import multi_source_usecase as MSU  # noqa: E402
from resonance import resonance_signals as RS  # noqa: E402
from bt import t_588170_signal_bt as TBT  # noqa: E402

SHARDS = os.path.join(ROOT, "data", "kline_shards")
HIST = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "multi_source_10d_ab.json")
DATES = ["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24",
         "2026-12-25", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"]


def _stat(rows):
    if not rows:
        return {"n": 0, "hi3_mean": 0, "hi3_win2": 0, "cl3_mean": 0, "cl3_win": 0, "pf": 0}
    hi = [r["hi3"] for r in rows]
    cl = [r["cl3"] for r in rows]
    g = sum(x for x in cl if x > 0)
    l = -sum(x for x in cl if x < 0)
    return {"n": len(rows), "hi3_mean": round(sum(hi) / len(hi), 2),
            "hi3_win2": round(100.0 * sum(1 for x in hi if x >= 2) / len(hi), 1),
            "cl3_mean": round(sum(cl) / len(cl), 2),
            "cl3_win": round(100.0 * sum(1 for x in cl if x > 0) / len(cl), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def _items_from_rows(rows, snaps):
    """把候选 dict 列表包成四周期 groups 结构，按 snaps 因果切片算指标闸。"""
    return {p: [dict(r, secid=r.get("secid") or r.get("code")) for r in rows[p]] for p in rows}


def run():
    sources = {p: MSU.collect(p) for p in ("短线", "中线", "长线", "基金")}
    snaps_by_code = {}
    for fp in sorted(glob.glob(os.path.join(SHARDS, "*.pkl"))):
        code = os.path.basename(fp)[:-4]
        if code.startswith(("sh60", "sz00", "sz30", "sh51", "sh58", "sz15")):
            try:
                snaps_by_code[code] = pickle.load(open(fp, "rb")).get("snaps") or []
            except Exception:  # noqa: BLE001
                pass
    daily = {p: [] for p in ("off", "union", "input")}
    by_period = {p: {m: [] for m in daily} for p in ("短线", "中线", "长线", "基金")}
    for day in DATES[:-1]:
        base = {"短线": [], "中线": [], "长线": [], "基金": []}
        cache = {}
        for code, sn in snaps_by_code.items():
            dates = [str(s.get("date") or "")[:10] for s in sn]
            if day not in dates:
                continue
            idx = dates.index(day)
            if idx + 3 >= len(sn):
                continue
            sl = sn[:idx + 1]
            c0 = float(sl[-1].get("close") or 0)
            pc = float(sl[-2].get("close") or 0) if idx >= 1 else c0
            gain = (c0 / pc - 1) * 100 if pc > 0 else 0
            if gain > 3.0:
                continue
            try:
                pts = RS._signal_points(sl)
            except Exception:  # noqa: BLE001
                continue
            buy = sell = 0
            for b, s in pts.values():
                if idx in b:
                    buy += 1
                if idx in s:
                    sell += 1
            if not (buy >= 3 and sell == 0):
                continue
            fut = sn[idx + 1:idx + 4]
            rec = {"code": code, "secid": code, "date": day,
                   "hi3": round((max(float(x.get("high") or x.get("close") or 0) for x in fut) / c0 - 1) * 100, 2),
                   "cl3": round((float(fut[-1].get("close") or 0) / c0 - 1) * 100, 2)}
            period = "基金" if code.startswith(("sh51", "sh58", "sz15")) else "短线"
            base[period].append(rec)
            cache[code] = {"snaps": sl}
        # 为多源构造相同因果 snaps 缓存与同一指标闸
        period_src = {}
        for p, items in sources.items():
            arr = []
            for it in items:
                sid = it["secid"]
                sn = snaps_by_code.get(sid) or snaps_by_code.get(sid[2:])
                if not sn:
                    continue
                dates = [str(s.get("date") or "")[:10] for s in sn]
                if day not in dates:
                    continue
                idx = dates.index(day)
                if idx + 3 >= len(sn):
                    continue
                sl = sn[:idx + 1]
                cache[sid] = {"snaps": sl}
                c0 = float(sl[-1].get("close") or 0)
                fut = sn[idx + 1:idx + 4]
                if c0 <= 0:
                    continue
                arr.append(dict(it, date=day,
                                hi3=round((max(float(x.get("high") or x.get("close") or 0) for x in fut) / c0 - 1) * 100, 2),
                                cl3=round((float(fut[-1].get("close") or 0) / c0 - 1) * 100, 2)))
            period_src[p] = arr
        for mode in ("off", "union", "input"):
            os.environ["MULTI_SOURCE_MODE"] = mode
            kept = _items_from_rows(base, cache)
            if mode != "off":
                # 用相同因果缓存跑 indicator_pipeline + 多源并集/输入
                for p, arr in period_src.items():
                    if not arr:
                        continue
                    g = IP.run(arr, lambda it: (cache.get(it["secid"]) or {}).get("snaps") or [])
                    ok = g[0]
                    if mode == "input":
                        kept[p] = ok
                    else:
                        have = {str(r.get("code"))[-6:] for r in kept[p]}
                        kept[p] = kept[p] + [r for r in ok if str(r.get("code"))[-6:] not in have]
            for p in ("短线", "中线", "长线", "基金"):
                daily[mode].extend(kept.get(p) or [])
                by_period[p][mode].extend(kept.get(p) or [])
    os.environ.pop("MULTI_SOURCE_MODE", None)
    tdays = [d.replace("-", "") for d in DATES]
    tfiles = [os.path.join(HIST, d + ".json") for d in tdays if os.path.isfile(os.path.join(HIST, d + ".json"))]
    t_ab = {}
    for mode in ("OLD", "NEW_BOTH"):
        tr, _ = TBT.replay(mode, tfiles, detail=True)
        t_ab[mode] = {"n": len(tr), "net_yuan": round(sum(r["pnl"] for r in tr), 1),
                      "win": round(100.0 * sum(1 for r in tr if r["pnl"] > 0) / len(tr), 1) if tr else 0}
    out = {"dates": DATES, "source_counts": {p: len(v) for p, v in sources.items()},
           "overall": {m: _stat(daily[m]) for m in daily},
           "by_period": {p: {m: _stat(by_period[p][m]) for m in daily}
                         for p in ("短线", "中线", "长线", "基金")},
           "t_588170_10d": t_ab}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("=== 多源 A/B（最近10日，逐日因果指标闸）===")
    print("各源条数", out["source_counts"])
    for m, v in out["overall"].items():
        print("  %-6s n=%4d | 3日最高%+.2f%%(≥2%% %s%%) | 3日收盘%+.2f%%(胜%s%% PF%s)"
              % (m, v["n"], v["hi3_mean"], v["hi3_win2"], v["cl3_mean"], v["cl3_win"], v["pf"]))
    for p, d in out["by_period"].items():
        print("  %s: off n=%d/%+.2f%% → union n=%d/%+.2f%% → input n=%d/%+.2f%%"
              % (p, d["off"]["n"], d["off"]["cl3_mean"],
                 d["union"]["n"], d["union"]["cl3_mean"],
                 d["input"]["n"], d["input"]["cl3_mean"]))
    print("=== 做T 588170 最近10日 ===", t_ab)
    return out


if __name__ == "__main__":
    run()
