# -*- coding: utf-8 -*-
"""按星期(周一~周五)分组回溯拟合：四周期 + 豆包完全交易系统。

用途：
- 用户反馈 APK 选股效果不满意 → 需要知道哪一天(星期几)选出来的股票
  在买入后表现差，从而优化（如周一生效日、周五周末避险等）。
- 信号预计算落盘缓存 data/signals_cache.json：同一交易日收盘后只算一次，
  当天再次运行直接读缓存，不再重复拉取/重算。

用法:
    python backtest_by_weekday.py [--start 2026-03-01] [--end 2026-08-28]
                                  [--periods ultra_short,short,mid,long]
                                  [--no-cache] [--verbose]

输出:
    1) 全部交易日按星期分组：各周期 胜率/平均/中位/累计/超额
    2) 最近 N 个交易日(默认7)逐日明细：选了什么股、买入后表现
"""
import argparse
import json
import os
import sys
from datetime import datetime

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtest_selection import (  # noqa: E402
    load_backtest_data, precompute_signals, simulate_trades,
    HOLD_DAYS, STEP_DAYS, run_backtest,
)

SIGNALS_CACHE = os.path.join("data", "signals_cache.json")
WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _load_signal_cache():
    if os.path.exists(SIGNALS_CACHE):
        try:
            with open(SIGNALS_CACHE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            return raw
        except (OSError, ValueError):
            pass
    return None


def _save_signal_cache(cache):
    os.makedirs(os.path.dirname(SIGNALS_CACHE), exist_ok=True)
    with open(SIGNALS_CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=1)


def _fetch_signals(data, days, periods, use_macro, use_cache=True):
    """预计算信号；命中磁盘缓存直接复用（收盘刷新当天只算一次）。"""
    if use_cache:
        cached = _load_signal_cache()
        if cached is not None and cached.get("days"):
            print("信号缓存命中: %s（%d 个交易日，跳过重算/拉取）"
                  % (SIGNALS_CACHE, len(cached["days"])))
            return {"days": cached["days"], "bias": cached.get("bias") or {}}
    print("未命中缓存，开始预计算信号（首次较慢）...")
    picks = precompute_signals(data, days, periods=periods, use_macro=use_macro)
    if use_cache and picks.get("days"):
        _save_signal_cache(picks)
        print("信号缓存已保存: %s" % SIGNALS_CACHE)
    return picks


def _stats(trades):
    if not trades:
        return {"n": 0, "win_rate": 0.0, "avg": 0.0, "median": 0.0,
                "total": 0.0, "excess": 0.0}
    df = pd.DataFrame(trades)
    n = len(df)
    return {
        "n": n,
        "win_rate": round(float((df["ret_pct"] > 0).sum()) / n * 100, 1),
        "avg": round(float(df["ret_pct"].mean()), 2),
        "median": round(float(df["ret_pct"].median()), 2),
        "total": round(float(df["ret_pct"].sum()), 2),
        "excess": round(float(df["ret_pct"].mean() - df["bench_pct"].mean()), 2),
    }


def group_by_weekday(trades):
    """按买入日(entry)的星期几分组。"""
    groups = {i: [] for i in range(7)}
    for t in trades:
        wd = pd.Timestamp(t["entry"]).weekday()
        groups[wd].append(t)
    return groups


def main():
    ap = argparse.ArgumentParser(description="按星期分组回溯拟合(四周期+豆包体系)")
    ap.add_argument("--start", default="2026-03-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--periods", default="ultra_short,short,mid,long")
    ap.add_argument("--no-cache", action="store_true", help="强制重算信号")
    ap.add_argument("--verbose", action="store_true", help="打印最近交易日逐笔明细")
    ap.add_argument("--recent", type=int, default=7, help="最近N个交易日逐日明细")
    args = ap.parse_args()

    periods = [p.strip() for p in args.periods.split(",")]
    end = args.end or datetime.now().strftime("%Y-%m-%d")
    print("=" * 74)
    print("按星期分组回溯 | %s ~ %s | 周期: %s" % (args.start, end, ",".join(periods)))
    print("豆包体系参数: HOLD_DAYS=%s STEP_DAYS=%s"
          % (json.dumps(HOLD_DAYS, ensure_ascii=False),
             json.dumps(STEP_DAYS, ensure_ascii=False)))

    # 1) 加载数据 + 预计算信号（缓存复用，收盘刷新当天不重复拉取）
    data = load_backtest_data(fetch_start="2025-04-01", end=end)
    if "error" in data:
        print("数据加载失败:", data["error"])
        return 1
    calendar = data["calendar"]
    mask = (calendar >= pd.Timestamp(args.start)) & (calendar <= pd.Timestamp(end))
    days = calendar[mask].tolist()
    signals = _fetch_signals(data, days, periods, use_macro=True,
                             use_cache=not args.no_cache)

    # 2) 快速模拟（秒级）
    result = simulate_trades(
        data, signals, start=args.start, end=end, periods=periods,
        use_guard=True, use_macro=True, hold_days=HOLD_DAYS, step_days=STEP_DAYS,
    )
    if "error" in result:
        print("回测失败:", result["error"])
        return 1

    all_trades = result["all_trades"]
    print("总计 %d 笔成交" % len(all_trades))
    if not all_trades:
        print("无成交，尝试扩大窗口(更长 start 历史)后重试")
        return 0

    # 3) 按星期分组统计
    print("\n" + "─" * 74)
    print("按买入日星期几分组（四周期合计）:")
    print("%-4s %6s %8s %8s %8s %10s %10s" % ("星期", "笔数", "胜率%", "平均%", "中位%", "累计%", "超额%"))
    total_by_wd = group_by_weekday(all_trades)
    for wd in range(5):  # 周一~周五
        s = _stats(total_by_wd[wd])
        print("%-4s %6d %7.1f%% %7.2f %7.2f %9.2f %9.2f"
              % (WEEKDAYS[wd], s["n"], s["win_rate"], s["avg"],
                 s["median"], s["total"], s["excess"]))
    s_all = _stats(all_trades)
    print("%-4s %6d %7.1f%% %7.2f %7.2f %9.2f %9.2f"
          % ("全部", s_all["n"], s_all["win_rate"], s_all["avg"],
             s_all["median"], s_all["total"], s_all["excess"]))

    # 4) 分周期 × 星期交叉表（胜率）
    print("\n分周期 × 星期 胜率%(笔数):")
    pnames = {"ultra_short": "超短", "short": "短线", "mid": "中线", "long": "长线"}
    header = "周期   " + "".join("%8s" % w for w in WEEKDAYS[:5]) + "%10s" % "合计"
    print(header)
    for p in periods:
        pt = [t for t in all_trades if t["period"] == p]
        g = group_by_weekday(pt)
        row = "%-4s  " % pnames.get(p, p)
        for wd in range(5):
            s = _stats(g[wd])
            row += "%6.1f%%(%d)" % (s["win_rate"], s["n"]) if s["n"] else "%8s" % "-"
        row += "%8d" % len(pt)
        print(row)

    # 5) 最近 N 个交易日逐日明细
    print("\n" + "─" * 74)
    print("最近 %d 个交易日逐日明细（按买入日排序）:" % args.recent)
    recent_days = sorted({t["entry"] for t in all_trades})[-args.recent:]
    for d in recent_days:
        day_trades = [t for t in all_trades if str(t["entry"]) == d]
        if not day_trades:
            continue
        s = _stats(day_trades)
        print("\n[%s %s] 买入 %d 笔 胜率%.1f%% 平均%+.2f%% 超额%+.2f%%"
              % (d, WEEKDAYS[pd.Timestamp(d).weekday()], s["n"],
                 s["win_rate"], s["avg"], s["excess"]))
        for t in day_trades:
            print("   %-4s %-8s %-6s 持%2d天[%s] 收%+6.2f%% (指数%+6.2f%%)"
                  % (pnames.get(t["period"], t["period"]), t["symbol"],
                     t["name"][:6], t["days"], t["reason"],
                     t["ret_pct"], t["bench_pct"]))

    print("\n" + "=" * 74)
    return 0


if __name__ == "__main__":
    sys.exit(main())
