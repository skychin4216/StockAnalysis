"""技术指标多信号打分（6 信号 × 20 分）全池前向回测

口径：
- 数据源 data/kline_store.json（全池，唯一 K 线源）
- 每个采样日 t：只用 bars[t-window+1 .. t]（window=120）计算 6 信号评分，无未来函数
- 买入基准 = close[t]，前向收益 = close[t+N]/close[t]-1（N=5/10/20）
- 分桶：total(0~120) / hit_count(0~6) / 单信号 bull 组 / 满分 vs 0 分
- 指标：样本数、均值、胜率(>0)、盈亏比(盈利均值/亏损均值绝对值)、中位数

用法：
  python smalltools/_tech_signal_bt.py --start 2019-01-01 --step 10
  python smalltools/_tech_signal_bt.py --limit 100 --step 20      # 快速试跑
输出：data/_tech_signal_bt.json
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _tech_signal as TS
from _kline_store import load_store

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data", "_tech_signal_bt.json")
FORWARDS = (5, 10, 20)


def _stats(vals):
    if not vals:
        return None
    wins = [v for v in vals if v > 0]
    losses = [v for v in vals if v <= 0]
    win_rate = len(wins) / len(vals) * 100
    avg = sum(vals) / len(vals)
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    pl = (avg_win / abs(avg_loss)) if avg_loss else (999.0 if wins else 0.0)
    return {
        "n": len(vals),
        "mean": round(avg, 3),
        "median": round(statistics.median(vals), 3),
        "win": round(win_rate, 1),
        "pl": round(pl, 2),
        "avg_win": round(avg_win, 3),
        "avg_loss": round(avg_loss, 3),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--window", type=int, default=120)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()

    store = load_store()
    codes = sorted(store.keys())
    if args.limit:
        codes = codes[: args.limit]
    print("[bt] 池=%d 只  step=%d  window=%d  start=%s" % (len(codes), args.step, args.window, args.start))

    maxF = max(FORWARDS)
    # bucket -> forward -> [returns]
    by_total = {}
    by_hit = {}
    by_signal = {}
    by_year = {}
    all_fwd = {n: [] for n in FORWARDS}
    # 满分桶 / 零分桶并行对照
    pair = {"full": {n: [] for n in FORWARDS}, "zero": {n: [] for n in FORWARDS}}

    t0 = time.time()
    used = 0
    samples = 0
    for ci, code in enumerate(codes):
        item = store.get(code) or {}
        if isinstance(item, dict) and str(item.get("industry", "")) == "指数":
            continue
        raw = (item.get("snaps") if isinstance(item, dict) else item) or []
        bars = TS.to_bars(raw)
        n_len = len(bars)
        if n_len < args.window + maxF + 5:
            continue
        used += 1
        close = [b[4] for b in bars]
        for i in range(args.window - 1, n_len - maxF, args.step):
            d = bars[i][0]
            if d < args.start:
                continue
            if args.end and d > args.end:
                continue
            res = TS.evaluate(bars[i - args.window + 1: i + 1])
            if res is None:
                continue
            samples += 1
            total = res["total"]
            hit = res["hit_count"]
            year = d[:4]
            fwds = {}
            for N in FORWARDS:
                fwds[N] = (close[i + N] / close[i] - 1) * 100
            for N in FORWARDS:
                all_fwd[N].append(fwds[N])
            bt = by_total.setdefault(total, {N: [] for N in FORWARDS})
            bh = by_hit.setdefault(hit, {N: [] for N in FORWARDS})
            by = by_year.setdefault(year, {N: [] for N in FORWARDS})
            for N in FORWARDS:
                bt[N].append(fwds[N])
                bh[N].append(fwds[N])
                by[N].append(fwds[N])
            for e in res["evals"]:
                if e["bullish"]:
                    bs = by_signal.setdefault(e["sig"], {N: [] for N in FORWARDS})
                    for N in FORWARDS:
                        bs[N].append(fwds[N])
            for N in FORWARDS:
                if total >= 100:
                    pair["full"][N].append(fwds[N])
                elif total == 0:
                    pair["zero"][N].append(fwds[N])
        if (ci + 1) % 50 == 0:
            print("  进度 %d/%d  样本=%d  用时 %.0fs" % (ci + 1, len(codes), samples, time.time() - t0))

    def pack(d):
        return {str(k): {str(N): _stats(v[N]) for N in FORWARDS} for k, v in sorted(d.items())}

    result = {
        "meta": {
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "codes_pool": len(codes),
            "codes_used": used,
            "samples": samples,
            "step": args.step,
            "window": args.window,
            "start": args.start,
            "end": args.end,
            "forwards": list(FORWARDS),
            "engine": "_tech_signal.py (镜像 APK TechSignalEngine.kt：6 信号 x 20 分)",
            "cost_sec": round(time.time() - t0, 1),
        },
        "baseline": {str(N): _stats(all_fwd[N]) for N in FORWARDS},
        "by_total": pack(by_total),
        "by_hit": pack(by_hit),
        "by_signal": pack(by_signal),
        "by_year": pack(by_year),
        "full_vs_zero": {k: {str(N): _stats(v[N]) for N in FORWARDS} for k, v in pair.items()},
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    # ── 控制台表格 ──
    print("\n=== 基线（全样本）===")
    for N in FORWARDS:
        s = result["baseline"][str(N)]
        print("  fwd%-2d  n=%-7d 均%+.2f%%  中%+.2f%%  胜%4.1f%%  盈亏比%.2f" %
              (N, s["n"], s["mean"], s["median"], s["win"], s["pl"]))

    print("\n=== 按总分分桶 ===")
    print("  %-5s %-9s %s" % ("total", "n", "  ".join("fwd%-2d均/胜/盈亏" % N for N in FORWARDS)))
    for k in sorted(by_total, key=lambda x: int(x)):
        row = []
        for N in FORWARDS:
            s = result["by_total"][str(k)][str(N)]
            row.append("%+.2f%%/%4.1f%%/%.2f" % (s["mean"], s["win"], s["pl"]))
        print("  %-5s %-9d %s" % (k, by_total[k][5].__len__(), "  ".join(row)))

    print("\n=== 满分(>=100) vs 零分 ===")
    for key, label in (("full", "满分≥100"), ("zero", "0 分")):
        for N in FORWARDS:
            s = result["full_vs_zero"][key][str(N)]
            if s:
                print("  %-8s fwd%-2d n=%-6d 均%+.2f%% 胜%4.1f%% 盈亏比%.2f" %
                      (label, N, s["n"], s["mean"], s["win"], s["pl"]))

    print("\n=== 单信号 bull 组 ===")
    for sig in TS.SIGS:
        v = by_signal.get(sig)
        if not v:
            continue
        s5 = result["by_signal"][sig]["5"]
        s10 = result["by_signal"][sig]["10"]
        print("  %-6s n=%-6d fwd5 %+.2f%%/胜%4.1f%%/盈亏%.2f   fwd10 %+.2f%%/胜%4.1f%%" %
              (sig, s5["n"], s5["mean"], s5["win"], s5["pl"], s10["mean"], s10["win"]))

    print("\n  -> %s  (用时 %.0fs)" % (args.out, time.time() - t0))


if __name__ == "__main__":
    main()
