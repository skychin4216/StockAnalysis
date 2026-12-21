# -*- coding: utf-8 -*-
"""中线选股回撤控制叠加回测（2026-12-21）：高位滞涨+大盘转弱 / 大阴线 / 移动止盈 / 破MA10。

背景：2024-01~2026-12 生产 XML 选股回测中「中线」固定本金口径回撤 -65%（`mdd` 为
等额固定本金的累加净值回撤，不是账户复利亏损）。本脚本在 44 笔中线已成交样本上，
用 K 线逐日路径检验四类「准备下跌时清仓」叠加规则（信号日收盘判定，次日开盘卖）：
  · big_bear    持仓峰值浮盈≥15% 后单日跌≤-5%（大阴线）→ 次日开盘清仓
  · stall_index 持仓峰值浮盈≥15% + 个股5日涨幅≤2%（走平）+ 上证5日跌≥2% → 次日开盘清仓
  · trail8      持仓峰值浮盈≥20% 后自峰值回撤≥8% → 次日开盘清仓
  · ma10        持仓峰值浮盈≥15% 后收盘跌破 MA10 → 次日开盘清仓
并对比「按大盘状态(CRASH/BEARISH)跳过或半仓」的轮级降仓效果。

用法：
  python smalltools/bt/mid_drawdown_guard_bt.py
产物：data/stats_archive/mid_drawdown_guard_2024.json
"""
from __future__ import print_function
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL = os.path.dirname(HERE)
ROOT = os.path.dirname(SMALL)
for _p in (SMALL, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

PARTIAL = os.path.join(ROOT, "data", "backtest", "accuracy", "_partial_2026-12-21_all-s2.jsonl")
OUT = os.path.join(ROOT, "data", "stats_archive", "mid_drawdown_guard_2024.json")
RULES = {
    "big_bear": {"big_bear"},
    "stall_index": {"stall_index"},
    "trail8": {"trail8"},
    "ma10": {"ma10"},
    "combo": {"big_bear", "stall_index", "trail8", "ma10"},
}


def _load_partial():
    rows = []
    with io.open(PARTIAL, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _stats(rets):
    if not rets:
        return {"n": 0, "avg": 0.0, "wr": 0.0, "cum": 0.0, "mdd": 0.0}
    nav, peak, mdd = 0.0, 0.0, 0.0
    for r in rets:
        nav += r / 100.0
        peak = max(peak, nav)
        mdd = min(mdd, nav - peak)
    return {"n": len(rets), "avg": round(sum(rets) / len(rets), 2),
            "wr": round(100.0 * sum(1 for r in rets if r > 0) / len(rets), 1),
            "cum": round(sum(rets), 1), "mdd": round(mdd * 100.0, 1)}


def main():
    from kline import kline_store as K
    doc = _load_partial()
    by_type = {}
    for typ in ("短线", "中线", "长线"):
        by_type[typ] = [dict(anchor=r["anchor"], state=r["state"], code=x["code"],
                             name=x["name"], ret=x["ret"], days=x["days"])
                        for r in doc for x in r["types"].get(typ, [])]
    store = K.load_store()
    idx = store.get("sh000001", {}).get("snaps") or []
    all_dates = [s["date"] for s in idx]
    dix = {d: i for i, d in enumerate(all_dates)}

    def simulate(t, rules):
        sn = [s for s in (store.get(t["code"], {}).get("snaps") or []) if s.get("close", 0) > 0]
        if len(sn) < 10:
            return None
        smap = {s["date"]: i for i, s in enumerate(sn)}
        bi = dix.get(t["anchor"], -1) + 1
        if bi <= 0 or bi >= len(all_dates):
            return None
        si0 = smap.get(all_dates[bi])
        if si0 is None or not sn[si0].get("open"):
            return None
        entry = float(sn[si0]["open"])
        end = min(bi + int(t["days"] or 1), len(all_dates) - 1)
        peak = entry
        ba = [float(s["close"]) for s in sn]
        exit_px, why = None, "到期"
        for k in range(bi + 1, end + 1):
            d = all_dates[k]
            si = smap.get(d)
            if si is None:
                continue
            c = float(sn[si]["close"])
            peak = max(peak, c)
            pcl = float(sn[si - 1]["close"]) if si > 0 and sn[si - 1].get("close") else c
            dayret = (c / pcl - 1.0) * 100.0 if pcl > 0 else 0.0
            peakg = (peak / entry - 1.0) * 100.0
            ii = dix.get(d)
            ic = [float(idx[j]["close"]) for j in range(max(0, ii - 5), ii + 1)] if ii is not None else []
            idx5 = (ic[-1] / ic[0] - 1.0) * 100.0 if len(ic) >= 6 and ic[0] > 0 else 0.0
            sc = [float(sn[j]["close"]) for j in range(max(0, si - 5), si + 1)]
            stk5 = (sc[-1] / sc[0] - 1.0) * 100.0 if len(sc) >= 6 and sc[0] > 0 else 0.0
            cond = {}
            if "big_bear" in rules:
                cond["big_bear"] = peakg >= 15 and dayret <= -5
            if "stall_index" in rules:
                cond["stall_index"] = peakg >= 15 and stk5 <= 2 and idx5 <= -2
            if "trail8" in rules:
                cond["trail8"] = peakg >= 20 and c <= peak * 0.92
            if "ma10" in rules and si >= 9:
                ma10 = sum(ba[si - 9:si + 1]) / 10.0
                cond["ma10"] = peakg >= 15 and c < ma10
            hit = [n for n, v in cond.items() if v]
            if hit:
                why = "+".join(hit)
                if k + 1 <= end:
                    nsi = smap.get(all_dates[k + 1])
                    exit_px = float(sn[nsi]["open"]) if nsi is not None and sn[nsi].get("open") else c
                else:
                    exit_px = c
                break
        if exit_px is None:
            exd = all_dates[end]
            cand = [s for s in sn if s["date"] <= exd]
            exit_px = float(cand[-1]["close"]) if cand else entry
        return round((exit_px / entry - 1.0) * 100.0, 2), why

    mid = by_type["中线"]
    base, trig = [], []
    base_sig, rest = {}, {}
    for t in mid:
        r0 = simulate(t, set())
        if not r0:
            continue
        base_sig[t["code"] + t["anchor"]] = r0[0]
        base.append(r0[0])
    overlay = {"base(close-path,无做T)": dict(_stats(base), triggered=0)}
    for name, rules in RULES.items():
        rets, ntrig = [], 0
        for t in mid:
            r = simulate(t, rules)
            if not r:
                continue
            rets.append(r[0])
            if r[1] != "到期":
                ntrig += 1
        overlay[name] = dict(_stats(rets), triggered=ntrig)

    state_stats = {}
    for typ, ts in by_type.items():
        st = {}
        for s in sorted({t["state"] for t in ts}):
            sub = [t["ret"] for t in ts if t["state"] == s]
            st[s] = dict(_stats(sub), n_win=sum(1 for x in sub if x > 0))
        state_stats[typ] = st
    gate_effect = {}
    for typ, ts in by_type.items():
        full = [t["ret"] for t in ts]
        no_crash = [t["ret"] for t in ts if t["state"] != "CRASH"]
        half = [(t["ret"] * 0.5 if t["state"] == "CRASH" else t["ret"]) for t in ts]
        gate_effect[typ] = {
            "official_all": _stats(full),
            "skip_CRASH": _stats(no_crash),
            "half_CRASH": _stats(half),
        }
    out = {
        "ts": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"start": "2024-01-01", "end": "2026-12-21",
                   "anchors": len(doc), "step": 2},
        "note": ("mdd 口径=固定本金逐笔收益累加净值回撤(非复利账户亏损)；"
                 "overlay 为纯收盘路径(不含官方做T收益)的基线对照，仅比较同一基线下规则差。"),
        "mid_n": len(mid),
        "overlay_base_matched_n": len(base),
        "mid_overlay": overlay,
        "state_stats": state_stats,
        "state_gate_effect": gate_effect,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("boundary/overlay archived ->", OUT)
    for k, v in overlay.items():
        print("  %-22s %s" % (k, json.dumps(v, ensure_ascii=False)))
    for k, v in gate_effect.items():
        print("  %s %s" % (k, json.dumps(v, ensure_ascii=False)))


if __name__ == "__main__":
    main()
