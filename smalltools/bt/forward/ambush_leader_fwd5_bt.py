#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""短线龙头埋伏样本回放（用户点名 7 只，fwd5 only，2026-12-01）。

纠正被否决的旧口径：
- 不再做全池事件研究，也不再用 fwd10/fwd20 下结论；
- 样本 = 用户今晚点名的 7 只龙头候选：青山纸业 / 闽东电力 / 博敏电子 /
  常山北明 / 上海电影 / 瑞芯微 / 浙江荣泰；
- K 线：腾讯 qfq 日线（本地 kline_store 仅覆盖其中 2 只，其余 5 只必须联网补齐）；
- 热点：本地 `_sector_flow_hist.json` 的行业板块指数 5 日收益 > 0；
- R = APK 雷达 9 信号同日共振（b>=3 且 s==0，90 根）；
- C = 近 2~5 日涨停后良性震荡 / MA5 不下行；
- H = 所属行业板块 5 日向上；S = 个股 5 日收益 >= 板块 5 日收益（龙头相对强度代理）；
- 只统计 fwd5（收盘到收盘），并按「同一股票连续交易日命中」去重成一次事件。

用法：
    python smalltools/bt/forward/ambush_leader_fwd5_bt.py
    python smalltools/bt/forward/ambush_leader_fwd5_bt.py --out data/stats/ambush_leader_fwd5_bt.json
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]   # 仓库根（本脚本在 smalltools/bt/forward/）
TOOLS = Path(__file__).resolve().parents[2]   # smalltools 根
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT))

from kline.kline_dual_source import fetch_net  # noqa: E402
from kline.kline_store import load_store  # noqa: E402
from resonance.resonance_signals import _signal_points  # noqa: E402

BAD_CHG = 0.21
SECTOR_HIST = ROOT / "data" / "_sector_flow_hist.json"
SAMPLES = {
    "青山纸业": ("sh600103", "造纸"),
    "闽东电力": ("sz000993", "电力"),
    "博敏电子": ("sh603936", "元件"),
    "常山北明": ("sz000158", "IT服务Ⅱ"),
    "上海电影": ("sh601595", "影视院线"),
    "瑞芯微": ("sh603893", "半导体"),
    "浙江荣泰": ("sh603119", "汽车零部件"),
}
GROUPS = ["R", "C", "H", "S", "RC", "RH", "RS", "CH", "CS", "HS",
          "RCH", "RCS", "CHS", "RCHS"]


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def stat(xs):
    xs = [x for x in xs if isinstance(x, (int, float)) and math.isfinite(x) and abs(x) <= 300]
    n = len(xs)
    if not n:
        return None
    win = [x for x in xs if x > 0]
    loss = [x for x in xs if x <= 0]
    srt = sorted(xs)
    mw, ml = mean(win), mean(loss)
    pf = (mw / abs(ml)) if (win and loss and ml < 0) else (999.0 if win else 0.0)
    return {
        "n": n,
        "mean": round(mean(xs), 2),
        "med": round(srt[n // 2], 2),
        "win": round(len(win) * 100.0 / n, 1),
        "pf": round(min(pf, 999.0), 2),
        "good3": round(sum(1 for x in xs if x >= 3) * 100.0 / n, 1),
        "exc5": round(sum(1 for x in xs if x >= 5) * 100.0 / n, 1),
    }


def dirty_dates(bars):
    """坏点 + 下一根标脏，与 _usecase_bt_accuracy 同口径。"""
    bad, prev = [], None
    for i, s in enumerate(bars):
        c = float(s.get("close") or 0)
        o = float(s.get("open") or 0)
        h = float(s.get("high") or 0)
        l = float(s.get("low") or 0)
        dirty = min(c, o, h, l) <= 0
        if not dirty and prev and prev > 0:
            dirty = abs(c / prev - 1.0) > BAD_CHG
        if dirty:
            bad.append(s.get("date", ""))
            if i + 1 < len(bars):
                bad.append(bars[i + 1].get("date", ""))
        if c > 0:
            prev = c
    return sorted(set(bad))


def window_has_bad(bad, d0, d1):
    if not bad:
        return False
    i = bisect_left(bad, d0)
    return i < len(bad) and bad[i] <= d1


def forward(bars, i, n, bad):
    if i + n >= len(bars):
        return None
    entry, exit_px = float(bars[i]["close"]), float(bars[i + n]["close"])
    if entry < 1 or exit_px <= 0:
        return None
    for k in range(i + 1, i + n + 1):
        a, b = float(bars[k - 1]["close"]), float(bars[k]["close"])
        if a <= 0 or b <= 0 or abs(b / a - 1) > BAD_CHG:
            return None
    if window_has_bad(bad, bars[i]["date"], bars[i + n]["date"]):
        return None
    return (exit_px / entry - 1) * 100


def clean_volumes(snaps):
    out, vols = [], [float(s.get("volume") or 0) for s in snaps]
    for t, s in enumerate(snaps):
        w = [x for x in vols[max(0, t - 20):t + 1] if x > 0 and math.isfinite(x)]
        med = sorted(w)[len(w) // 2] if w else 0.0
        v = vols[t]
        if v <= 0:
            v2 = 0.0
        elif med <= 0:
            v2 = v
        else:
            v2 = med if v > med * 20 else v
        d = dict(s)
        d["volume"] = v2
        out.append(d)
    return out


def kdj_points(high, low, close, n=9):
    size = len(close)
    j = [None] * size
    k = d = 50.0
    for t in range(n - 1, size):
        hh, ll = max(high[t - n + 1:t + 1]), min(low[t - n + 1:t + 1])
        rsv = (close[t] - ll) / (hh - ll) * 100 if hh > ll else 50.0
        k = (2 * k + rsv) / 3
        d = (2 * d + k) / 3
        j[t] = 3 * k - 2 * d
    buys, sells = [], []
    for t in range(1, size):
        if j[t] is None or j[t - 1] is None:
            continue
        if j[t - 1] <= 0 < j[t]:
            buys.append(t)
        if j[t - 1] >= 100 > j[t]:
            sells.append(t)
    return buys, sells


def resonance_buy(snaps):
    """APK AmbushRank 同口径：9 信号、90 根、严格同日 b>=3 且 s==0。"""
    if len(snaps) < 35:
        return 0
    clean = clean_volumes(snaps)
    c = [float(s["close"]) for s in clean]
    h = [float(s["high"]) for s in clean]
    l = [float(s["low"]) for s in clean]
    sig = _signal_points(clean)
    kb, ks = kdj_points(h, l, c)
    sig["KDJ"] = (kb, ks)
    buys, sells = defaultdict(set), defaultdict(set)
    for name, (bs, ss) in sig.items():
        for i in bs:
            buys[i].add(name)
        for i in ss:
            sells[i].add(name)
    last = len(clean) - 1
    b, s = len(buys.get(last, ())), len(sells.get(last, ()))
    return b if (b >= 3 and s == 0) else 0


def limit_thr(code):
    c = code.lower()
    if c.startswith(("sz300", "sz301", "sh688", "sh689")):
        return 19.5
    if c.startswith("bj"):
        return 29.5
    return 9.7


def lu_flags(bars, code):
    th = limit_thr(code) - 0.3
    out = [False] * len(bars)
    for i in range(1, len(bars)):
        a, b = float(bars[i - 1]["close"]), float(bars[i]["close"])
        if a <= 0 or b <= 0:
            continue
        chg = (b / a - 1) * 100
        if -21 <= chg <= 21:
            out[i] = chg >= th
    return out


def ma_at(c, end, n):
    if n <= 0 or end < n or end > len(c):
        return float("nan")
    return sum(c[end - n:end]) / n


def consolidation(snaps, code):
    """AmbushRank.consolidationOf 的 Python 等价；返回 (age, score) 或 None。"""
    if len(snaps) < 30:
        return None
    c = [float(s["close"]) for s in snaps]
    if any(x <= 0 for x in c):
        return None
    lu = lu_flags(snaps, code)
    last = len(c) - 1
    start = max(5, last - 5)
    li = -1
    for i in range(start, last - 1):
        if lu[i]:
            li = i
    if li < 0:
        return None
    age = last - li
    if not 2 <= age <= 5:
        return None
    low0, close0 = float(snaps[li]["low"]), c[li]
    if low0 <= 0 or close0 <= 0:
        return None
    after = snaps[li + 1:last + 1]
    if any(float(x["low"]) <= 0 or float(x["low"]) < low0 * 0.98 for x in after):
        return None
    closes = [float(x["close"]) for x in after]
    if min(closes) < close0 * 0.94:
        return None
    center = mean(closes)
    if center < close0 * 0.96:
        return None
    m0, m1, ml = ma_at(c, last + 1, 5), ma_at(c, last, 5), ma_at(c, li + 1, 5)
    if not all(math.isfinite(x) for x in (m0, m1, ml)):
        return None
    if m0 < m1 * 0.998 or m0 < ml * 0.995:
        return None
    if c[last] < m0 * 0.96:
        return None
    first_high = float(after[0]["high"])
    if first_high > 0 and float(after[-1]["high"]) < first_high * 0.94:
        return None
    score = 10.0 + age * 2.0
    if m0 > ml:
        score += 4
    if c[last] >= m0:
        score += 3
    if all(x >= close0 * 0.98 for x in closes):
        score += 3
    hi = max(float(x["high"]) for x in after)
    lo = min(float(x["low"]) for x in after)
    rng = (hi / lo - 1) * 100 if lo > 0 else 99.0
    if rng <= 10:
        score += 4
    elif rng <= 15:
        score += 2
    elif rng > 20:
        score -= 6
    else:
        score -= 3
    avg_vol = mean([float(x.get("volume") or 0) for x in after])
    if float(snaps[li].get("volume") or 0) > 0 and avg_vol <= float(snaps[li]["volume"]) * 0.85:
        score += 2
    if c[last] >= closes[0]:
        score += 2
    return age, max(0.0, min(score, 34.0))


def load_bars(code):
    bars = fetch_net(code, 1600)
    if len(bars) >= 100:
        return bars, "NET-qfq"
    snaps = sorted((load_store().get(code, {}).get("snaps") or []), key=lambda x: x["date"])
    return snaps, "STORE"


def load_sector_close(sector):
    d = json.loads(SECTOR_HIST.read_text(encoding="utf-8"))
    rows = ((d.get(sector) or {}).get("rows") or [])
    return {r["date"]: float(r["close"]) for r in rows if r.get("close")}


def dedup_events(rows):
    """同一股票连续交易日命中算一次事件，取首日。"""
    out = []
    for name in SAMPLES:
        seq = sorted((r for r in rows if r["name"] == name), key=lambda r: r["i"])
        prev = None
        for r in seq:
            if prev is None or r["i"] > prev + 1:
                out.append(r)
            prev = r["i"]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="", help="起始日期，默认取板块历史首日")
    ap.add_argument("--end", default="", help="结束日期，默认取板块历史末日")
    ap.add_argument("--out", default="data/stats/ambush_leader_fwd5_bt.json")
    args = ap.parse_args()

    raw = defaultdict(list)
    sources = {}
    first_dates, last_dates = [], []
    for name, (code, sector) in SAMPLES.items():
        bars, src = load_bars(code)
        sources[name] = {"code": code, "sector": sector, "source": src, "bars": len(bars)}
        if len(bars) < 100:
            continue
        bd = load_sector_close(sector)
        bds = sorted(bd)
        if len(bds) < 10:
            continue
        bi = {d: j for j, d in enumerate(bds)}
        first_dates.append(bds[0])
        last_dates.append(bds[-1])
        bad = dirty_dates(bars)
        ds = [s["date"] for s in bars]
        for i in range(90, len(bars) - 5):
            d = ds[i]
            if d not in bi or bi[d] < 5:
                continue
            if args.start and d < args.start:
                continue
            if args.end and d > args.end:
                continue
            win = bars[i - 89:i + 1]
            cons = consolidation(win, code)
            rb = resonance_buy(win)
            ret = forward(bars, i, 5, bad)
            if ret is None:
                continue
            c0, c5 = float(bars[i]["close"]), float(bars[i - 5]["close"])
            b0, b5 = bd[d], bd[bds[bi[d] - 5]]
            if min(c0, c5, b0, b5) <= 0:
                continue
            sr5 = (c0 / c5 - 1) * 100
            br5 = (b0 / b5 - 1) * 100
            flags = {
                "R": rb >= 3,
                "C": bool(cons),
                "H": br5 > 0,
                "S": sr5 >= br5,
            }
            base = {
                "name": name, "code": code, "i": i, "date": d, "res": rb,
                "cons": round(cons[1], 1) if cons else 0,
                "sector": sector, "sector_r5": round(br5, 2),
                "stock_r5": round(sr5, 2), "fwd5": round(ret, 2),
            }
            for g in GROUPS:
                if all(flags[x] for x in g):
                    raw[g].append(base)

    rows = []
    for g in GROUPS:
        ded = dedup_events(raw[g])
        rows.append({
            "group": g,
            "raw": stat([r["fwd5"] for r in raw[g]]),
            "dedup": stat([r["fwd5"] for r in ded]),
            "examples": sorted(ded, key=lambda r: r["date"], reverse=True)[:5],
        })
    sm = {r["group"]: r["dedup"] or {} for r in rows}
    rh, r, ch, c, rch = sm["RH"], sm["R"], sm["CH"], sm["C"], sm["RCHS"]

    def delta(a, b):
        dw = round(a.get("win", 0) - b.get("win", 0), 1)
        dp = round(a.get("pf", 0) - b.get("pf", 0), 2)
        return "胜率%+.1fpp / PF%+.2f" % (dw, dp)

    concl = (
        "用户点名 7 只龙头候选的 fwd5 回放：共振+板块热点(RH) n=%d 胜率%s%% PF%s，"
        "对比仅共振(R) n=%d 胜率%s%% PF%s → %s；"
        "涨停震荡+板块热点(CH) n=%d 胜率%s%% PF%s，对比仅震荡(C) n=%d 胜率%s%% PF%s → %s。"
        % (rh.get("n", 0), rh.get("win", "-"), rh.get("pf", "-"),
           r.get("n", 0), r.get("win", "-"), r.get("pf", "-"), delta(rh, r),
           ch.get("n", 0), ch.get("win", "-"), ch.get("pf", "-"),
           c.get("n", 0), c.get("win", "-"), c.get("pf", "-"), delta(ch, c))
    )
    if rh.get("n", 0) < 8:
        concl += " RH 样本不足 8，只能参考。"
    if ch.get("n", 0) < 8:
        concl += " CH 样本不足 8，只能参考。"
    if rch.get("n", 0) < 8:
        concl += " 四项叠加 RCHS 仅 n=%d，不能作为最高级；新闻热点无历史回放，不加级。" % rch.get("n", 0)

    out = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "短线龙头埋伏样本回放（用户点名 7 只，fwd5 only）",
        "cmd": "python smalltools/bt/forward/ambush_leader_fwd5_bt.py" + (
            " --out %s" % args.out if args.out != "data/stats/ambush_leader_fwd5_bt.json" else ""),
        "window": {
            "start": args.start or (min(first_dates) if first_dates else ""),
            "end": args.end or (max(last_dates) if last_dates else ""),
            "forward": 5,
            "dedup": "同一股票连续交易日命中算一次事件",
        },
        "sources": sources,
        "definition": {
            "R": "9 信号同日共振买 b>=3 且 s==0（90 根，APK 同口径）",
            "C": "近 2~5 日涨停后良性震荡 + MA5 不下行",
            "H": "所属行业板块指数 5 日收益 > 0（本地 _sector_flow_hist.json）",
            "S": "个股 5 日收益 >= 板块 5 日收益（龙头相对强度代理）",
            "fwd5": "收盘到收盘 5 个交易日，未扣交易成本",
        },
        "rows": rows,
        "n": sum(len(dedup_events(raw[g])) for g in GROUPS),
        "conclusion": concl,
    }
    out_path = ROOT / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"window": out["window"], "rows": [
        {"group": r0["group"], "dedup": r0["dedup"]} for r0 in rows],
        "conclusion": concl}, ensure_ascii=False, indent=1))
    print("saved:", out_path)


if __name__ == "__main__":
    main()
