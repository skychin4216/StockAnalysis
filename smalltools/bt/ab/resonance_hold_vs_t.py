# -*- coding: utf-8 -*-
"""指标共振「做T vs 持有」回测（2026-11-16 用户需求）。

问题：个股出现「买点共振 ≥N 档」后，同样一笔资金
  (a) 买入并持有 N 日  vs  (b) 买入 + 期间按 T-1 预测区间低吸高抛做 T
哪个更赚？并叠加该股对应基准指数（688→科创50 / 300·301→创业板 / 其余→上证）同期收益。

口径（与 APK TechChartKit / smalltools/_watch_resonance_buy 完全一致）：
  * 信号：_resonance_signals._resonance()（7 信号 MACD/WR/RSI/OBV/SKDJ/BIAS/BOLL，±2 日聚类）
  * 事件：买点共振强度 >= --min-strong（默认 2）
  * 持有：事件日**收盘**买入，持有 N 个交易日收盘卖出（N=5/10/20）
  * 做T：逐日 t（事件日+1 .. +N）用 t-1 及之前数据估区间（无未来函数）
        t_low  = prev_close * (1 - 0.5*amp20)
        t_high = prev_close * (1 + 0.5*amp20)
        amp20  = 近 20 日 (high-low)/close 中位数
        当日 low<=t_low 且 high>=t_high 记「完成一次 T」，单次价差=(t_high-t_low)/t_low
        只算「完成」的，未完成（单边）单独统计（代表被套/踏空成本）
  * T 仓位比例 --t-ratio（默认 0.3，即三成仓滚动做 T）
  * 大盘：同一区间基准指数收益，用于算超额

输出：data/stats/resonance_hold_vs_t.json + 控制台表格。

用法：
  python smalltools/resonance_hold_vs_t.py                 # 全池全历史
  python smalltools/resonance_hold_vs_t.py --min-strong 3
  python smalltools/resonance_hold_vs_t.py --since 2019-01-01 --max-events 120
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import json
import os
import statistics
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

ROOT = _ROOT
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "smalltools"))

from kline.kline_store import load_store                     # noqa: E402
from resonance.resonance_signals import _signal_points, _bench_code_of, BENCH_OF_CODE  # noqa: E402

HOLDS = (5, 10, 20)
OUT = os.path.join(ROOT, "data", "stats", "resonance_hold_vs_t.json")


def _resonance_asof(sig, n, tol=2):
    """**无未来函数**的共振强度：day d 只统计 idx ∈ [d-tol, d] 的信号（信号出现后 tol 日内有效）。

    原 `_resonance()` 是 ±tol 双向扩散，回测里会把「未来 2 天才出现的信号」算进今天
    （lookahead bias，5 日收益会被虚抬到 +4~6%）。回测必须用本函数。
    """
    sets = [set() for _ in range(n)]
    for name, (bb, _ss) in sig.items():
        for idx in bb:
            for d in range(idx, min(n - 1, idx + tol) + 1):
                sets[d].add(name)
    return {d: len(s) for d, s in enumerate(sets) if len(s) >= 2}


def _amp20(highs, lows, closes, i, w=20):
    """i 及之前 w 根 (high-low)/close 的中位数（不含 i 之后，无未来函数）。"""
    from_i = max(0, i - w + 1)
    vals = []
    for k in range(from_i, i + 1):
        c = closes[k]
        if c > 0:
            vals.append((highs[k] - lows[k]) / c)
    if not vals:
        return 0.0
    vals.sort()
    return vals[len(vals) // 2]


def _ma20(closes, i, w=20):
    if i + 1 < w:
        return None
    return sum(closes[i - w + 1:i + 1]) / float(w)


def _bucket_strength(s):
    return "2" if s == 2 else ("3" if s == 3 else ">=4")


def _stat(xs):
    if not xs:
        return {"n": 0}
    xs2 = sorted(xs)
    return {
        "n": len(xs),
        "mean": sum(xs) / len(xs),
        "median": xs2[len(xs2) // 2],
        "win": sum(1 for x in xs if x > 0) / float(len(xs)),
    }


def run(since="2000-01-01", min_strong=2, t_ratio=0.3, max_events=200, max_codes=0):
    store = load_store()
    codes = [c for c in store.keys()]
    codes.sort()
    if max_codes:
        codes = codes[:max_codes]

    # 基准先行：每个基准的日期→收盘/MA20 状态
    bench_cache = {}
    for bc in ("sh000001", "sz399006", "sh000688"):
        d = store.get(bc) or {}
        snaps = d.get("snaps") or []
        closes = [x["close"] for x in snaps]
        date_idx = {x.get("date"): k for k, x in enumerate(snaps)}
        bench_cache[bc] = {"snaps": snaps, "closes": closes, "idx": date_idx}

    events = []          # 每个事件一行原始数据
    skipped = {"short": 0, "no_signal": 0}

    for code in codes:
        if code.startswith(("sh000", "sz399")):
            continue
        d = store.get(code) or {}
        snaps = d.get("snaps") or []
        n = len(snaps)
        if n < 80:
            skipped["short"] += 1
            continue
        # 日期裁剪（since）
        if snaps[-1].get("date", "") < since:
            continue
        name = d.get("name") or ""
        try:
            sig = _signal_points(snaps)
            buy = _resonance_asof(sig, n)
        except Exception:
            skipped["no_signal"] += 1
            continue
        if not buy:
            continue
        highs = [x["high"] for x in snaps]
        lows = [x["low"] for x in snaps]
        closes = [x["close"] for x in snaps]
        opens = [x["open"] for x in snaps]
        dates = [x.get("date", "") for x in snaps]
        # 事件去重：同一簇（间隔 <=2 日）只取第一天，避免把一段共振拆成多次开仓
        ev_idx, last_ev = [], -99
        for i in sorted(buy):
            if buy[i] < min_strong or i < 60 or i + 1 >= n:
                continue
            if i - last_ev <= 2:
                continue
            ev_idx.append(i)
            last_ev = i
        if not ev_idx:
            continue
        # 控制事件数（均匀抽样，避免老年代密集事件淹没近期）
        if len(ev_idx) > max_events:
            step = len(ev_idx) / float(max_events)
            ev_idx = [ev_idx[int(k * step)] for k in range(max_events)]
        bc = _bench_code_of(code, name)
        bdata = bench_cache.get(bc) or {}
        for i in ev_idx:
            if dates[i] < since:
                continue
            entry = closes[i]
            if entry <= 0:
                continue
            row = {"code": code, "date": dates[i], "strength": buy[i], "entry": entry,
                   "bench": bc, "name": name}
            # 大盘状态：事件日基准是否站上 MA20
            bi = bdata.get("idx", {}).get(dates[i])
            bcl = bdata.get("closes") or []
            if bi is not None:
                bma = _ma20(bcl, bi)
                if bma:
                    row["bench_above"] = bcl[bi] >= bma
                    row["bench_ma20"] = bma
                    row["bench_close"] = bcl[bi]
            # 逐持有期
            for N in HOLDS:
                j = i + N
                if j >= n:
                    row["h%d" % N] = None
                    continue
                row["h%d" % N] = closes[j] / entry - 1.0
                # 基准同期收益
                if bi is not None and bi + N < len(bcl) and bcl[bi] > 0:
                    row["b%d" % N] = bcl[bi + N] / bcl[bi] - 1.0
                # 做T：状态机记账（含「卖飞」「被套」的真实成本，不是只算成功的差价）
                #   pos = 持仓份数（初始 1.0），cash = 现金（=卖出所得，按 0 息）
                #   触发：high >= 高抛档 → 卖 T_LOT 份；low <= 低吸档 且 有现金 → 全现金买入
                #   期末：value = pos*close_end + cash，与纯持有对比即为做T净贡献
                pos = 1.0
                cash = 0.0
                t_sell = 0
                t_buy = 0
                for k in range(i + 1, j + 1):
                    pc = closes[k - 1]
                    if pc <= 0:
                        continue
                    amp = _amp20(highs, lows, closes, k - 1)
                    if amp <= 0:
                        continue
                    lo = pc * (1.0 - 0.5 * amp)
                    hi = pc * (1.0 + 0.5 * amp)
                    if pos >= t_ratio and highs[k] >= hi:
                        pos -= t_ratio
                        cash += t_ratio * hi
                        t_sell += 1
                    if cash > 0 and lows[k] <= lo:
                        pos += cash / lo
                        cash = 0.0
                        t_buy += 1
                value = pos * closes[j] + cash
                row["t%d" % N] = value / entry - 1.0
                row["tsell%d" % N] = t_sell
                row["tbuy%d" % N] = t_buy
                # 期末仍持现金 = 卖飞（少赚/多亏），期末无现金但 pos>1 = 被套多买
                row["t_cash%d" % N] = cash / entry
                row["t_pos%d" % N] = pos
            events.append(row)

    # ── 汇总 ──
    def agg(rows, N):
        ok = [r for r in rows if r.get("h%d" % N) is not None]
        h = [r["h%d" % N] for r in ok]
        t = [r["t%d" % N] for r in ok]
        b = [r["b%d" % N] for r in rows if r.get("b%d" % N) is not None]
        diff = [r["t%d" % N] - r["h%d" % N] for r in ok]
        sell = [r.get("tsell%d" % N, 0) for r in ok]
        buy_ = [r.get("tbuy%d" % N, 0) for r in ok]
        dry = [1 for r in ok if r.get("t_cash%d" % N, 0) > 0.01]   # 期末还拿着现金=卖飞
        out = {
            "hold": _stat(h), "with_t": _stat(t), "t_net_gain": _stat(diff), "bench": _stat(b),
            "t_sell_per_event": (sum(sell) / float(len(sell))) if sell else 0.0,
            "t_buy_per_event": (sum(buy_) / float(len(buy_))) if buy_ else 0.0,
            "dry_ratio": (sum(dry) / float(len(ok))) if ok else 0.0,
            "excess": _stat([r["h%d" % N] - r["b%d" % N] for r in rows
                             if r.get("h%d" % N) is not None and r.get("b%d" % N) is not None]),
        }
        return out

    def show(title, rows):
        print("\n### %s  (n=%d)" % (title, len(rows)))
        print("| 持有期 | 纯持有 均/中位/胜率 | 做T后 均/胜率 | 做T净增益 | 基准同期 | 持有超额 | 卖出/买回(次) | 期末卖飞率 |")
        print("|---|---|---|---|---|---|---|---|")
        res = {}
        for N in HOLDS:
            a = agg(rows, N)
            res[str(N)] = a
            if not a["hold"]["n"]:
                continue
            print("| %d日 | %+.2f%% / %+.2f%% / %.0f%% | %+.2f%% / %.0f%% | %+.2f%% | %+.2f%% | %+.2f%% | %.1f/%.1f | %.0f%% |"
                  % (N, a["hold"]["mean"] * 100, a["hold"]["median"] * 100, a["hold"]["win"] * 100,
                     a["with_t"]["mean"] * 100, a["with_t"]["win"] * 100,
                     a["t_net_gain"]["mean"] * 100,
                     a["bench"]["mean"] * 100 if a["bench"]["n"] else 0.0,
                     a["excess"]["mean"] * 100 if a["excess"]["n"] else 0.0,
                     a["t_sell_per_event"], a["t_buy_per_event"], a["dry_ratio"] * 100))
        return res

    print("== 指标共振「做T vs 持有」回测 ==")
    print("事件数 %d ｜ 起始 %s ｜ 共振门槛 >=%d ｜ T 仓 %.0f%% ｜ 池 %d 只" %
          (len(events), since, min_strong, t_ratio * 100, len(codes)))
    print("跳过：日线不足 %d / 信号计算失败 %d" % (skipped["short"], skipped["no_signal"]))

    report = {"meta": {"since": since, "min_strong": min_strong, "t_ratio": t_ratio,
                       "events": len(events), "codes": len(codes), "generated": __import__("datetime").datetime.now().isoformat(timespec="seconds")}}
    report["all"] = show("全部事件", events)
    for s in ("2", "3", ">=4"):
        rows = [r for r in events if _bucket_strength(r["strength"]) == s]
        if rows:
            report["strength_" + s] = show("共振强度 %s" % s, rows)
    for above in (True, False):
        rows = [r for r in events if r.get("bench_above") is above]
        if rows:
            report["bench_" + ("above" if above else "below")] = show(
                "基准%s MA20" % ("站上" if above else "跌破"), rows)
    # 交叉：强度 × 大盘
    for above in (True, False):
        rows = [r for r in events if r.get("bench_above") is above and r["strength"] >= 3]
        if rows:
            report["s3_bench_" + ("above" if above else "below")] = show(
                "共振>=3 且基准%sMA20" % ("站上" if above else "跌破"), rows)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print("\n结果已落盘 %s" % OUT)
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2000-01-01")
    ap.add_argument("--min-strong", type=int, default=2)
    ap.add_argument("--t-ratio", type=float, default=0.3)
    ap.add_argument("--max-events", type=int, default=200)
    ap.add_argument("--max-codes", type=int, default=0)
    a = ap.parse_args()
    run(a.since, a.min_strong, a.t_ratio, a.max_events, a.max_codes)


if __name__ == "__main__":
    main()
