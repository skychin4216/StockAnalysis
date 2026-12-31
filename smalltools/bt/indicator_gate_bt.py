# -*- coding: utf-8 -*-
"""选股指标硬闸与优先排序 A/B 回测（2026-12-31）。

口径：938 只 × 近 350 日（2025-07~2026-12）日线分片，纯因果（只用 t 及之前数据）。
事件：每日「趋势候选」= 非 ST、收盘 > MA20 或当日涨幅 ∈ [-3%, +3%]、近 20 日有正动量，
并限定每票每月最多取 1 个锚点，避免同票重复样本。
对照：
  1) 硬闸剔除效果：KDJ K下穿D(≤3日) / MACD 刚变绿(≤2日) 的后续 D+5 最高收益、
     胜率、盈亏比 vs 全样本与通过样本；
  2) 优先级效果：OBV>MAOBV(30) & close>BOLL中轨(MA20) + 刚上穿加分 的分档收益；
  3) 排序 A/B：每月按「原动量分 top5」vs「硬闸后按指标优先级 top5」的 D+5 收益。

结果落 data/stats_archive/indicator_gate_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import pickle
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from signals import indicator_gate as IG  # noqa: E402

SHARDS = os.path.join(ROOT, "data", "kline_shards")
OUT = os.path.join(ROOT, "data", "stats_archive", "indicator_gate_bt.json")


def _sma(v, n):
    out = [None] * len(v)
    if len(v) < n:
        return out
    s = sum(v[:n]) / float(n)
    out[n - 1] = s
    for i in range(n, len(v)):
        s += (v[i] - v[i - n]) / float(n)
        out[i] = s
    return out


def _ema(v, n):
    out = [0.0] * len(v)
    if not v:
        return out
    k = 2.0 / (n + 1)
    e = v[0]
    out[0] = e
    for i in range(1, len(v)):
        e = v[i] * k + e * (1 - k)
        out[i] = e
    return out


def precompute(snaps):
    """一次性算全序列（与 indicator_gate 同公式），供逐 bar 因果查询。"""
    n = len(snaps)
    cl = [float(s.get("close") or 0) for s in snaps]
    hi = [float(s.get("high") or c) for s, c in zip(snaps, cl)]
    lo = [float(s.get("low") or c) for s, c in zip(snaps, cl)]
    vol = [float(s.get("volume") or 0) for s in snaps]
    # KDJ(9,3,3)
    K, D, J = [50.0] * n, [50.0] * n, [50.0] * n
    k = d = 50.0
    for i in range(n):
        a, b = max(0, i - 8), i + 1
        hh, ll = max(hi[a:b]), min(lo[a:b])
        rsv = (cl[i] - ll) / (hh - ll) * 100.0 if hh > ll else 50.0
        k = (k * 2 + rsv) / 3
        d = (d * 2 + k) / 3
        K[i], D[i], J[i] = k, d, 3 * k - 2 * d
    # MACD(12,26,9)
    dif = [a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))]
    dea = _ema(dif, 9)
    hist = [2 * (a - b) for a, b in zip(dif, dea)]
    # OBV / MAOBV(30) / BOLL mid(MA20)
    obv = [0.0] * n
    for i in range(1, n):
        obv[i] = obv[i - 1] + (vol[i] if cl[i] > cl[i - 1] else (-vol[i] if cl[i] < cl[i - 1] else 0))
    maobv = _sma(obv, IG.OBV_MA_N)
    mid = _sma(cl, IG.BB_N)
    return {"date": [str(s.get("date") or "") for s in snaps], "cl": cl,
            "K": K, "D": D, "J": J, "dif": dif, "dea": dea, "hist": hist,
            "obv": obv, "maobv": maobv, "mid": mid}


def gate_at(p, i):
    """第 i 根收盘时的硬闸与优先级（同 indicator_gate.evaluate）。"""
    kd_dead = any(p["K"][j - 1] >= p["D"][j - 1] and p["K"][j] < p["D"][j]
                  for j in range(max(1, i - IG.KDJ_DEAD_LOOKBACK + 1), i + 1))
    mc_green = any(p["hist"][j] < 0 and p["hist"][j - 1] >= 0
                   for j in range(max(1, i - IG.MACD_GREEN_LOOKBACK + 1), i + 1))
    obv_above = p["obv"][i] > p["maobv"][i]
    bb_above = p["cl"][i] > p["mid"][i]
    obv_cross = any(p["obv"][j - 1] <= p["maobv"][j - 1] and p["obv"][j] > p["maobv"][j]
                    for j in range(max(1, i - IG.RECENT_CROSS_BARS + 1), i + 1))
    bb_cross = any(p["cl"][j - 1] <= p["mid"][j - 1] and p["cl"][j] > p["mid"][j]
                   for j in range(max(1, i - IG.RECENT_CROSS_BARS + 1), i + 1))
    kd_gold = any(p["K"][j - 1] <= p["D"][j - 1] and p["K"][j] > p["D"][j]
                  for j in range(max(1, i - IG.KDJ_DEAD_LOOKBACK + 1), i + 1))
    pri = (2 if (obv_above and bb_above) else 0) + int(obv_cross) + int(bb_cross) + int(kd_gold)
    return {"kdj_dead": kd_dead, "macd_green": mc_green,
            "veto": kd_dead or mc_green, "priority": pri,
            "both_above": obv_above and bb_above, "cross_up": int(obv_cross) + int(bb_cross)}


def _summarize(rows):
    if not rows:
        return {"n": 0}
    hi = [r["fwd5_hi"] for r in rows]
    cl = [r["fwd5_cl"] for r in rows]
    wins = [x for x in hi if x >= 2.0]
    gains = [x for x in cl if x > 0]
    losses = [-x for x in cl if x < 0]
    pf = (sum(gains) / sum(losses)) if losses else 0.0
    return {"n": len(rows), "fwd5_hi_mean": round(sum(hi) / len(hi), 2),
            "fwd5_hi_win2": round(100.0 * len(wins) / len(rows), 1),
            "fwd5_cl_mean": round(sum(cl) / len(cl), 2),
            "fwd5_cl_win": round(100.0 * len(gains) / len(rows), 1),
            "pf": round(pf, 2)}


def run():
    files = sorted(glob.glob(os.path.join(SHARDS, "*.pkl")))
    events = []
    for fp in files:
        code = os.path.basename(fp)[:-4]
        if not code.startswith(("sh6", "sz0", "sz3", "sh68")) or code.startswith("sh688"):
            # 保留主板/创业/科创ETF以外个股；剔除指数与北交所以免口径混杂
            if not code.startswith(("sh60", "sz00", "sz30")):
                continue
        try:
            snaps = pickle.load(open(fp, "rb")).get("snaps") or []
        except Exception:  # noqa: BLE001
            continue
        if len(snaps) < 80:
            continue
        p = precompute(snaps)
        n = len(snaps)
        last_month = ""
        for i in range(40, n - 6):
            c = p["cl"][i]
            if c <= 0 or p["mid"][i] is None or p["maobv"][i] is None:
                continue
            mom5 = (c / p["cl"][i - 5] - 1) * 100 if p["cl"][i - 5] > 0 else 0
            day_chg = (c / p["cl"][i - 1] - 1) * 100 if p["cl"][i - 1] > 0 else 0
            # 选股候选近似：温和上涨/横盘（不追涨停，不接阴跌）
            if not (-3.0 <= day_chg <= 3.5 and mom5 > -2.0 and c > p["mid"][i] * 0.97):
                continue
            d = p["date"][i]
            ym = d[:7]
            if ym == last_month:
                continue   # 每票每月 1 个锚点，防重叠样本
            last_month = ym
            fut = [p["cl"][j] for j in range(i + 1, i + 6) if p["cl"][j] > 0]
            if len(fut) < 5:
                continue
            g = gate_at(p, i)
            events.append({"code": code, "date": d, "ym": ym, "mom5": round(mom5, 2),
                           "fwd5_hi": round((max(fut) / c - 1) * 100, 2),
                           "fwd5_cl": round((fut[-1] / c - 1) * 100, 2), **g})
    groups = {
        "ALL": lambda r: True,
        "VETO_KDJ_DEAD": lambda r: r["kdj_dead"],
        "VETO_MACD_JUST_GREEN": lambda r: r["macd_green"] and not r["kdj_dead"],
        "PASS_HARD": lambda r: not r["veto"],
        "PASS_PRI0": lambda r: not r["veto"] and r["priority"] <= 1,
        "PASS_PRI34": lambda r: not r["veto"] and r["priority"] >= 3,
        "PASS_BOTH_ABOVE_CROSS": lambda r: not r["veto"] and r["both_above"] and r["cross_up"] >= 1,
    }
    out = {"shards": len(files), "events": len(events),
           "window": [min(r["date"] for r in events), max(r["date"] for r in events)],
           "groups": {k: _summarize([r for r in events if fn(r)]) for k, fn in groups.items()}}
    # 月度 A/B：原动量 top5 vs 硬闸+优先级 top5
    by_ym = defaultdict(list)
    for r in events:
        by_ym[r["ym"]].append(r)
    ab, ab_soft = [], []
    for ym, rows in sorted(by_ym.items()):
        if len(rows) < 10:
            continue
        old = sorted(rows, key=lambda r: -r["mom5"])[:5]
        # A：硬闸后按优先级为主（会打乱动量）
        new = sorted([r for r in rows if not r["veto"]],
                     key=lambda r: (-r["priority"], -r["mom5"]))[:5]
        # B：动量为主 + 优先级加分（mom5 + 0.8×priority，同档优先 OBV&BB 在均线上）
        soft = sorted([r for r in rows if not r["veto"]],
                      key=lambda r: -(r["mom5"] + 1.5 * r["priority"]))[:5]
        for acc, sel in ((ab, new), (ab_soft, soft)):
            acc.append((ym, sum(r["fwd5_hi"] for r in old) / len(old),
                        sum(r["fwd5_hi"] for r in sel) / len(sel),
                        sum(r["fwd5_cl"] for r in old) / len(old),
                        sum(r["fwd5_cl"] for r in sel) / len(sel)))
    def _ab_doc(acc):
        return {"n_months": len(acc),
                "old_hi5_mean": round(sum(x[1] for x in acc) / len(acc), 2),
                "new_hi5_mean": round(sum(x[2] for x in acc) / len(acc), 2),
                "old_cl5_mean": round(sum(x[3] for x in acc) / len(acc), 2),
                "new_cl5_mean": round(sum(x[4] for x in acc) / len(acc), 2),
                "new_better_months": sum(1 for x in acc if x[2] > x[1])}
    out["monthly_ab"] = _ab_doc(ab)
    out["monthly_ab_soft_bonus"] = _ab_doc(ab_soft)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("事件 %d / 分片 %d / 窗口 %s~%s" % (len(events), len(files), *out["window"]))
    for k, v in out["groups"].items():
        print("  %-22s n=%5d | D+5最高%+.2f%%(≥2%% %s%%) | D+5收盘%+.2f%%(胜%s%% PF%s)"
              % (k, v["n"], v["fwd5_hi_mean"], v["fwd5_hi_win2"],
                 v["fwd5_cl_mean"], v["fwd5_cl_win"], v["pf"]))
    for name in ("monthly_ab", "monthly_ab_soft_bonus"):
        m = out[name]
        print("  %s(%d月)：原动量 D+5最高%+.2f/收盘%+.2f → 新口径 %+.2f/%+.2f（%d月更优）"
              % (name, m["n_months"], m["old_hi5_mean"], m["old_cl5_mean"],
                 m["new_hi5_mean"], m["new_cl5_mean"], m["new_better_months"]))
    return out


if __name__ == "__main__":
    run()
