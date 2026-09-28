# -*- coding: utf-8 -*-
"""
历史相似行情分析（deja-vu）：
把最近 N 个交易日大盘（上证+创业板）的走势形态，与 10 年数据中每个等长历史窗口做相似度匹配，
统计相似窗口之后 20/60/120 个交易日的指数表现，给出当前阶段的历史参照。

用法：
  python -X utf8 _market_deja_vu.py [--win 45] [--top 12]
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "smalltools"))

from _full_cycle_backtest import load_cache  # noqa: E402


def _norm(rets):
    """归一化收益向量：减去均值（形态相关系数用，免尺度影响）。"""
    m = sum(rets) / len(rets)
    return [r - m for r in rets]


def pearson(a, b):
    na, nb = _norm(a), _norm(b)
    sa = sum(x * x for x in na)
    sb = sum(x * x for x in nb)
    if sa == 0 or sb == 0:
        return 0.0
    return sum(x * y for x, y in zip(na, nb)) / (sa ** 0.5 * sb ** 0.5)


def returns(close, beg_i, n):
    if beg_i + n >= len(close):
        return None
    base = close[beg_i]
    if base <= 0:
        return None
    return [close[beg_i + k] / base - 1.0 for k in range(1, n + 1)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--win", type=int, default=45, help="形态窗口(交易日)")
    ap.add_argument("--top", type=int, default=12, help="展示前 N 相似窗口")
    args = ap.parse_args()
    cache = load_cache()
    sh = [(s["date"], s["close"]) for s in cache.get("sh000001", {}).get("snaps", [])]
    cy = [(s["date"], s["close"]) for s in cache.get("sz399006", {}).get("snaps", [])]
    dates = [d for d, _ in sh]
    c1 = [c for _, c in sh]
    c2 = [c for _, c in cy]
    n = len(dates)
    if n <= args.win:
        print("数据不足")
        return
    cur1 = c1[n - args.win:]
    cur2 = c2[n - args.win:]
    sims = []
    hist_end = n - 2 * args.win  # 历史窗口必须完整结束于当前窗口之前
    for i in range(hist_end):
        seg1 = c1[i:i + args.win]
        seg2 = c2[i:i + args.win]
        r1 = pearson(seg1, cur1)
        r2 = pearson(seg2, cur2)
        sims.append((dates[i], (r1 + r2) / 2))
    sims.sort(key=lambda x: x[1], reverse=True)
    print("当前形态窗口: %s ~ %s (共%d交易日)" % (dates[n - args.win], dates[-1], args.win))
    print("上证区间 %+.2f%% / 创业板区间 %+.2f%%" % (
        c1[-1] / c1[n - args.win] - 1, c2[-1] / c2[n - args.win] - 1))
    print("\n最相似历史窗口（形态相关度，归一化 Pearson）:\n")
    print("%-5s %-12s %8s %12s %10s %10s %10s" % (
        "rank", "起始日", "相关度", "该窗口区间涨幅", "→20d", "→60d", "→120d"))
    rows = []
    for rank, (d0, s) in enumerate(sims[:args.top], 1):
        i = dates.index(d0)
        # 该窗口自身涨跌
        seg_chg = c1[i + args.win - 1] / c1[i] - 1 if c1[i] else 0
        # 窗口结束后 20/60/120 日上证涨幅
        f20 = returns(c1, i + args.win, 20)
        f60 = returns(c1, i + args.win, 60)
        f120 = returns(c1, i + args.win, 120)
        rows.append((d0, s, seg_chg, f20, f60, f120))
        print("%-5d %-12s %8.3f %+12.2f%% %+9.2f%% %+9.2f%% %+9.2f%%" % (
            rank, d0, s, seg_chg * 100,
            (f20[-1] * 100 if f20 else float("nan")),
            (f60[-1] * 100 if f60 else float("nan")),
            (f120[-1] * 100 if f120 else float("nan"))))
    # 汇总：相似窗口后的统计（f20/f60/f120 位于 rows 的第 3/4/5 元）
    for col, lbl in ((3, "20日"), (4, "60日"), (5, "120日")):
        vals = [r[col][-1] for r in rows if r[col]]
        if vals:
            wins = sum(1 for v in vals if v > 0)
            print("\n相似窗口之后 %s: 平均 %+.2f%% | 上涨占比 %d/%d (%.0f%%)" % (
                lbl, sum(vals) / len(vals) * 100, wins, len(vals), wins / len(vals) * 100))


if __name__ == "__main__":
    main()
