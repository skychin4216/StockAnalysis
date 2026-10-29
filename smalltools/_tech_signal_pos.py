"""技术指标评分 x 价格位置 交叉验证（判定 6 信号评分到底能不能用）

背景：_tech_signal_bt.py 全池 10.5 万样本显示「满分 120」前向反而弱于基线，
「0 分」反而略强 —— 疑似低分=超跌反弹。本脚本把 总分 x pos60（距 60 日高低位置）
做交叉，并给出分年度稳定性，用于决定：
  ① 能否正向接入选股（高分买入）
  ② 是否只能反向用（低分 + 低位 = 超跌低吸）
  ③ 是否只能当展示、不进 pipeline

用法：python smalltools/_tech_signal_pos.py --start 2019-01-01 --step 10
输出：data/_tech_signal_pos.json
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
OUT = os.path.join(ROOT, "data", "_tech_signal_pos.json")
FORWARDS = (5, 10, 20)


def _stats(vals):
    if not vals:
        return None
    wins = [v for v in vals if v > 0]
    losses = [v for v in vals if v <= 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    pl = (avg_win / abs(avg_loss)) if avg_loss else (999.0 if wins else 0.0)
    return {
        "n": len(vals),
        "mean": round(sum(vals) / len(vals), 3),
        "median": round(statistics.median(vals), 3),
        "win": round(len(wins) / len(vals) * 100, 1),
        "pl": round(pl, 2),
    }


def bucket_total(t):
    if t == 0:
        return "0"
    if t <= 20:
        return "20"
    if t <= 60:
        return "40-60"
    if t <= 100:
        return "80-100"
    return "120"


def bucket_pos(p):
    if p <= 0.3:
        return "低位"
    if p >= 0.7:
        return "高位"
    return "中位"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--window", type=int, default=120)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--forwards", default="5,10,20", help="前向日数，逗号分隔，如 1,2,3")
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()

    global FORWARDS
    FORWARDS = tuple(int(x) for x in args.forwards.split(",") if x.strip())

    store = load_store()
    codes = sorted(store.keys())
    if args.limit:
        codes = codes[: args.limit]

    maxF = max(FORWARDS)
    grid = {}    # (total_bucket, pos_bucket) -> {N: [..]}
    by_year = {}  # (total_bucket, year) -> {N: [..]}
    allv = {N: [] for N in FORWARDS}
    t0 = time.time()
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
        close = [b[4] for b in bars]
        for i in range(args.window - 1, n_len - maxF, args.step):
            d = bars[i][0]
            if d < args.start:
                continue
            res = TS.evaluate(bars[i - args.window + 1: i + 1])
            if res is None:
                continue
            total = res["total"]
            tb = bucket_total(total)
            win60 = close[i - 59: i + 1]
            hi, lo = max(win60), min(win60)
            pos = (close[i] - lo) / (hi - lo) if hi > lo else 0.5
            pb = bucket_pos(pos)
            samples += 1
            key = (tb, pb)
            cell = grid.setdefault(key, {N: [] for N in FORWARDS})
            ycell = by_year.setdefault((tb, d[:4]), {N: [] for N in FORWARDS})
            for N in FORWARDS:
                r = (close[i + N] / close[i] - 1) * 100
                cell[N].append(r)
                ycell[N].append(r)
                allv[N].append(r)
        if (ci + 1) % 100 == 0:
            print("  进度 %d/%d 样本=%d 用时 %.0fs" % (ci + 1, len(codes), samples, time.time() - t0))

    result = {
        "meta": {
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "samples": samples,
            "step": args.step,
            "window": args.window,
            "start": args.start,
            "engine": "_tech_signal.py（6 信号 x 20 分）",
            "cost_sec": round(time.time() - t0, 1),
        },
        "baseline": {str(N): _stats(allv[N]) for N in FORWARDS},
        "grid": {"%s|%s" % k: {str(N): _stats(v[N]) for N in FORWARDS} for k, v in sorted(grid.items())},
        "by_year": {"%s|%s" % k: {str(N): _stats(v[N]) for N in FORWARDS} for k, v in sorted(by_year.items())},
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    print("\n=== 基线 n=%d ===" % samples)
    for N in FORWARDS:
        s = result["baseline"][str(N)]
        print("  fwd%-2d 均%+.2f%% 中%+.2f%% 胜%4.1f%% 盈亏比%.2f" % (N, s["mean"], s["median"], s["win"], s["pl"]))

    print("\n=== 评分 x 位置 交叉（fwd5 / fwd10 / fwd20 均值·胜率·盈亏比 / n）===")
    hdr = "%-8s %-5s" % ("评分", "位置")
    print(hdr + "".join("   fwd%-2d" % N for N in FORWARDS) + "        n")
    for tb in ("0", "20", "40-60", "80-100", "120"):
        for pb in ("低位", "中位", "高位"):
            k = "%s|%s" % (tb, pb)
            if k not in result["grid"]:
                continue
            cells = []
            for N in FORWARDS:
                s = result["grid"][k][str(N)]
                cells.append("%+.2f%%/%4.1f%%/%.2f" % (s["mean"], s["win"], s["pl"]))
            print("%-8s %-5s %s   %d" % (tb, pb, "  ".join(cells), result["grid"][k][str(FORWARDS[0])]["n"]))

    NK = str(FORWARDS[-1])
    print("\n=== 分年度：0 分 vs 120 分（fwd%s）===" % NK)
    years = sorted({k.split("|")[1] for k in result["by_year"]})
    print("  %-5s %-16s %-16s" % ("年", "0分 fwd%s" % NK, "120分 fwd%s" % NK))
    for y in years:
        a = result["by_year"].get("0|%s" % y)
        b = result["by_year"].get("120|%s" % y)
        fa = "%+.2f%%/胜%4.1f%%/n%d" % (a[NK]["mean"], a[NK]["win"], a[NK]["n"]) if a else "-"
        fb = "%+.2f%%/胜%4.1f%%/n%d" % (b[NK]["mean"], b[NK]["win"], b[NK]["n"]) if b else "-"
        print("  %-5s %-16s %-16s" % (y, fa, fb))

    print("\n  -> %s (用时 %.0fs)" % (args.out, time.time() - t0))


if __name__ == "__main__":
    main()
