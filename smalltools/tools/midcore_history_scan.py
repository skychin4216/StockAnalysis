# -*- coding: utf-8 -*-
"""2008 起全历史扫描"某一个时期一直在增长的票"（不依赖板块成分）。

## 用户口径（2026-11-29，纠正版）
- 随口举例（芒果超媒/金健米业/中京电子/赤峰黄金）不是让我盯那几只查持仓，
  而是从 2008 年起在**全市场**找"历史上某一时期一直在增长"的票，分析它们的共同特征。
- 主线可以追涨 —— 关键是找出**"确认后还能继续涨"的特征**，不是一概说"追高就亏"。

## 扫描判据（一只票的"持续上涨段"）
起点 i 任意（2008 起），窗口 60 交易日：
  ① 段内涨幅 >= 50%（一直在增长的量级）
  ② 段内上涨天数占比 >= 60%（持续，非横盘脉冲）
  ③ 段内最大回撤 < 20%（不崩塌）
  ④ 最大单日涨幅 <= 段内总涨幅 45%（剔一日游）
  ⑤ 段末创 60 日新高（确认强势）
同一票 40 日内去重（取涨幅最大段）。

## 标签（段后收益，只做验证不进判据）
fwd5 / fwd20 / fwd60（段末后 5/20/60 交易日收益）+ 相对上证超额。

## 输出
`data/_midcore_history.jsonl` 每行一个持续上涨段（含段前特征 + 段内特征 + 段后标签）
`data/_stats/midcore_history_bt.json` 归因统计（特征分桶 → fwd20/60）
用法：python smalltools/midcore_history_scan.py
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import io
import json
import math
import os
import statistics
from collections import defaultdict

ROOT = _ROOT
STORE = os.path.join(ROOT, "data", "kline_store.json")
PERF = os.path.join(ROOT, "data", "_em_perf_hist.json")
OUT = os.path.join(ROOT, "data", "_midcore_history.jsonl")
STATS = os.path.join(ROOT, "data", "_stats", "midcore_history_bt.json")

START = "2008-01-01"
WIN = 60
MIN_RET = 0.50
MIN_UP = 0.60
MAX_DD = 0.20
MAX_PULSE = 0.45
DEDUP = 40
BENCH = "sh000001"


def load_json(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def clean(snaps):
    out = []
    prev = None
    for s in snaps or []:
        c = s.get("close")
        if not c or c <= 0 or s.get("date", "") < START:
            prev = None
            continue
        if prev and abs(c / prev - 1) > 0.21:
            prev = None
            continue
        out.append({"date": s["date"], "close": c, "volume": s.get("volume") or 0})
        prev = c
    return out


def max_dd(seq):
    peak = seq[0]
    m = 0.0
    for x in seq:
        peak = max(peak, x)
        m = max(m, (peak - x) / peak)
    return m


def perf_before(perf, code6, start):
    per = perf.get("perf", {})
    cs = sorted((p for p in per if p < start and code6 in per[p]), reverse=True)
    if not cs:
        return None, None
    r = per[cs[0]][code6]
    return (r[0], r[1]) if isinstance(r, (list, tuple)) and len(r) >= 2 else (None, None)


def scan_one(secid, v, bench_dates, bench_close, perf):
    rows = clean(v.get("snaps", []))
    if len(rows) < WIN + 65:
        return []
    name = v.get("name", "")
    closes = [r["close"] for r in rows]
    vols = [r["volume"] for r in rows]
    dates = [r["date"] for r in rows]
    out = []
    last_end = None
    bmap = {d: i for i, d in enumerate(bench_dates)}

    for i in range(WIN - 1, len(rows) - 1):
        seg = closes[i - WIN + 1:i + 1]
        d0, d1 = dates[i - WIN + 1], dates[i]
        ret = closes[i] / seg[0] - 1.0
        if ret < MIN_RET:
            continue
        rets = [seg[j] / seg[j - 1] - 1.0 for j in range(1, len(seg))]
        up = sum(1 for r in rets if r > 0) / len(rets)
        if up < MIN_UP:
            continue
        dd = max_dd(seg)
        if dd >= MAX_DD:
            continue
        pulse = max(rets) / ret if ret > 0 else 1.0
        if pulse > MAX_PULSE:
            continue
        if closes[i] < max(closes[max(0, i - 59):i + 1]) - 1e-9:
            continue
        if last_end and (date_diff(d1, last_end) < DEDUP):
            continue
        last_end = d1

        # 段前特征（无未来函数）
        p = i - WIN
        pre = {}
        if p >= 130:
            pre20 = closes[p] / closes[p - 20] - 1.0
            pre60 = closes[p] / closes[p - 60] - 1.0
            pre120 = closes[p] / closes[p - 120] - 1.0
            prs = [closes[j] / closes[j - 1] - 1.0 for j in range(p - 60, p)]
            vol60 = statistics.pstdev(prs)
            ma5 = sum(closes[p - 4:p + 1]) / 5
            ma20 = sum(closes[p - 19:p + 1]) / 20
            ma60 = sum(closes[p - 59:p + 1]) / 60
            pos60 = closes[p] / max(closes[p - 59:p + 1]) - 1.0
            v20 = sum(vols[p - 19:p + 1]) / 20
            v60 = sum(vols[p - 59:p + 1]) / 60
            pre = {
                "pre20": round(pre20, 4), "pre60": round(pre60, 4),
                "pre120": round(pre120, 4), "vol60": round(vol60, 4),
                "pos60": round(pos60, 4), "vr": round(v20 / v60, 3) if v60 else None,
                "bunch": round(max(abs(ma5 / ma20 - 1), abs(ma20 / ma60 - 1)), 4),
            }
        ystz, roe = perf_before(perf, "".join(ch for ch in secid if ch.isdigit())[-6:], d0)

        # 段后标签
        def fwd(k):
            j = i + k
            if j >= len(rows):
                return None
            r = closes[j] / closes[i] - 1.0
            ex = None
            bi = bmap.get(dates[j])
            bj = bmap.get(d1)
            if bi is not None and bj is not None and bj < len(bench_close) and bi < len(bench_close):
                ex = r - (bench_close[bi] / bench_close[bj] - 1.0)
            return round(r, 4), (round(ex, 4) if ex is not None else None)

        f5, f20, f60 = fwd(5), fwd(20), fwd(60)
        out.append({
            "code": secid, "name": name, "start": d0, "end": d1,
            "ret": round(ret, 4), "up": round(up, 3), "mdd": round(dd, 4),
            "pulse": round(pulse, 3),
            "fwd5": f5[0] if f5 else None, "fwd5_ex": f5[1] if f5 else None,
            "fwd20": f20[0] if f20 else None, "fwd20_ex": f20[1] if f20 else None,
            "fwd60": f60[0] if f60 else None, "fwd60_ex": f60[1] if f60 else None,
            "ystz": ystz, "roe": roe,
            **pre,
        })
    return out


def date_diff(a, b):
    ya, ma, da = map(int, a.split("-"))
    yb, mb, db = map(int, b.split("-"))
    return abs((ya * 365 + ma * 30 + da) - (yb * 365 + mb * 30 + db))


def median(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 4) if xs else None


def main():
    store = load_json(STORE)
    perf = load_json(PERF)
    bench = clean(store.get(BENCH, {}).get("snaps", []))
    bench_dates = [b["date"] for b in bench]
    bench_close = [b["close"] for b in bench]
    allrows = []
    for secid, v in store.items():
        if not isinstance(v, dict) or not secid[:2] in ("sh", "sz"):
            continue
        if secid.startswith(("sh000", "sz399", "sh5", "sz15")):
            continue
        allrows.extend(scan_one(secid, v, bench_dates, bench_close, perf))
    with io.open(OUT, "w", encoding="utf-8") as f:
        for r in allrows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("持续上涨段", len(allrows), "只票", len(set(r["code"] for r in allrows)), "→", OUT)

    # 归因：按段前/段内特征三分位看 fwd20/60
    buckets = []
    for field in ["ret", "pre20", "pre60", "pos60", "vol60", "vr", "bunch", "up", "mdd", "roe", "ystz"]:
        vals = [(r.get(field), r.get("fwd20"), r.get("fwd60")) for r in allrows
                if r.get(field) is not None and r.get("fwd20") is not None]
        if len(vals) < 60:
            continue
        vals.sort(key=lambda x: x[0])
        k = len(vals) // 3
        for bi, nm in enumerate(["低", "中", "高"]):
            ch = vals[bi * k:(bi + 1) * k] if bi < 2 else vals[2 * k:]
            f20 = [x[1] for x in ch]
            f60 = [x[2] for x in ch if x[2] is not None]
            buckets.append({
                "field": field, "bucket": nm, "n": len(ch),
                "range": [round(ch[0][0], 4), round(ch[-1][0], 4)],
                "fwd20_med": median(f20),
                "fwd20_win": round(sum(1 for x in f20 if x > 0) / len(f20), 4),
                "fwd60_med": median(f60),
                "fwd60_win": round(sum(1 for x in f60 if x > 0) / len(f60), 4) if f60 else None,
            })

    stat = {
        "name": "2008起持续上涨段全历史扫描",
        "cmd": "python smalltools/midcore_history_scan.py",
        "n": len(allrows), "n_stocks": len(set(r["code"] for r in allrows)),
        "caliber": "段内60日涨幅>=50% + 上涨天数>=60% + 回撤<20% + 单日脉冲<=45% + 段末创新高；40日去重；段后收益只做标签",
        "buckets": buckets,
        "conclusion": "见 docs/量化统计与算法手册.md §142",
    }
    os.makedirs(os.path.dirname(STATS), exist_ok=True)
    with io.open(STATS, "w", encoding="utf-8") as f:
        json.dump(stat, f, ensure_ascii=False, indent=2)
    print("=== 分桶 fwd20/fwd60 ===")
    for b in buckets:
        print("  %-7s %s n=%4d fwd20 %+.2f%%/%4.1f%% fwd60 %+.2f%%/%4.1f%%" % (
            b["field"], b["bucket"], b["n"],
            b["fwd20_med"] * 100, b["fwd20_win"] * 100,
            (b["fwd60_med"] or 0) * 100, (b["fwd60_win"] or 0) * 100))


if __name__ == "__main__":
    main()
