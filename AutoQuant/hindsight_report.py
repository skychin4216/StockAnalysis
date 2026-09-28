# -*- coding: utf-8 -*-
"""事后诸葛亮分析（hindsight）—— 四周期每季度一次
========================================================================
迁移自 smalltools/_hindsight_report.py，数据层统一改为 AutoQuant：
- 数据源：data/cache/*.csv（backtest_selection.load_backtest_data，akshare）
- 信号：  backtest_selection.precompute_signals + simulate_trades（四大周期 pipeline）
- 漏选归因：autoquant.period_selector.PeriodSelector.check_stock（与 app 同口径）
- 大盘状态：autoquant.period_selector.analyze_market

对每个季度窗口做两层复盘：
1) 收益对照：实际（当前 HOLD_DAYS/STEP_DAYS 参数） vs 事后最优（hold×step 网格全搜）
2) 漏选归因：季度末交易日全池扫描，
   - 找出「事后 LOOKBACK 日涨幅 ≥ GAIN_TH」的牛股
   - 看它们是否被当前选股参数选中；未选中的 → 统计被哪些检查项挡掉
   - 结论：若漏选率高，建议放宽哪几项（如距高点回撤 / 粘合持续 / 年线）

用法：
  python hindsight_report.py              # 全部分析
  python hindsight_report.py --quarter 1  # 只分析第 1 个季度
  python hindsight_report.py --years 2    # 回看 2 年（默认 1.5 年）
产出：
  backtest_logs/hindsight_Q1.json / Q2 ... （含文本摘要）
"""
import argparse
import json
import os
import sys
from collections import Counter

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backtest_selection import (load_backtest_data, precompute_signals,
                                simulate_trades, HOLD_DAYS, STEP_DAYS)
from autoquant.period_selector import (PeriodSelector, get_period_params,
                                       build_adaptive_profile, analyze_market)

RECORD_DIR = os.path.join("backtest_logs")
SIGNAL_CACHE = os.path.join(RECORD_DIR, "signal_cache_hindsight.pkl")

# 事后持有交易日 & 事后牛股涨幅阈值（与 app 复盘口径一致）
LOOKBACK = {"mid": 15, "long": 30, "short": 5, "ultra_short": 2}
GAIN_TH = {"mid": 10.0, "long": 15.0, "short": 6.0, "ultra_short": 4.0}
SCAN_DAYS = 5                            # 季度末扫描的交易日数
MIN_QDAYS = 30                           # 一个季度窗口最少交易日数

# 事后最优网格（hold×step）
GRID_HOLD = [1, 2, 3, 5, 8, 12, 15, 20, 30]
GRID_STEP = [2, 3, 5, 10]


def load_cache():
    """复用 AutoQuant 数据层：uni/names/sectors/indices/calendar"""
    data = load_backtest_data(fetch_start="2023-04-01", end=None)
    if "error" in data:
        raise RuntimeError(data["error"])
    return data


def split_quarters(calendar, years=1.5):
    """按自然季度切分日历（每个季度取该季度内的交易日）。"""
    end = calendar.max()
    start = end - pd.DateOffset(months=int(years * 12))
    days = calendar[(calendar >= start) & (calendar <= end)].tolist()
    groups = {}
    for d in days:
        qkey = (d.year, (d.month - 1) // 3)
        groups.setdefault(qkey, []).append(d)
    quarters = []
    for qkey in sorted(groups):
        dlist = groups[qkey]
        if len(dlist) >= MIN_QDAYS:
            quarters.append((qkey, dlist[0], dlist[-1]))
    return quarters


def precompute(data):
    """信号预计算（point-in-time，一次缓存供多季度/多参数复用）。"""
    if os.path.exists(SIGNAL_CACHE):
        import pickle
        with open(SIGNAL_CACHE, "rb") as f:
            cache = pickle.load(f)
        print(f"[缓存] 读取信号缓存 {SIGNAL_CACHE}")
        return cache
    calendar = data["calendar"]
    start = calendar.min()
    end = calendar.max()
    days = calendar[(calendar >= start) & (calendar <= end)].tolist()
    print(f"[信号] 预计算 {len(days)} 个交易日（首跑较慢，之后自动复用缓存）...")
    cache = precompute_signals(data, days)
    os.makedirs(RECORD_DIR, exist_ok=True)
    import pickle
    with open(SIGNAL_CACHE, "wb") as f:
        pickle.dump(cache, f)
    print(f"[缓存] 已保存 {SIGNAL_CACHE}")
    return cache


def run_actual(data, signal_cache, q_start, q_end):
    """当前参数在该季度窗口的实际交易统计。"""
    res = simulate_trades(data, signal_cache, q_start, q_end)
    if "error" in res:
        return {}, None
    out = {}
    for p, pdata in res["periods"].items():
        out[p] = {"trades": len(pdata["trades"]), "summary": pdata["summary"]}
    return out, res["all_trades"]


def hindsight_best(data, signal_cache, q_start, q_end, periods):
    """网格全搜该季度窗口的最优 hold/step（事后诸葛亮口径）。"""
    best = {}
    for p in periods:
        top = None
        for h in GRID_HOLD:
            for s in GRID_STEP:
                res = simulate_trades(data, signal_cache, q_start, q_end,
                                      periods=[p], hold_days={p: h},
                                      step_days={p: s})
                if "error" in res or p not in res["periods"]:
                    continue
                summ = res["periods"][p]["summary"]
                if not summ:
                    continue
                key = (summ["avg_ret"], summ["win_rate"])
                if top is None or key > (top[0], top[1]):
                    top = (summ["avg_ret"], summ["win_rate"],
                           dict(hold=h, step=s), summ, len(res["periods"][p]["trades"]))
        if top:
            best[p] = {"avg": top[0], "wr": top[1], "rule": top[2],
                       "summary": top[3], "n": top[4]}
    return best


def miss_analysis(data, q_end, periods):
    """扫描季度末 SCAN_DAYS 个交易日：全池「事后牛股」中被选参数漏掉的，及挡掉的检查项"""
    uni, names, sh = data["uni"], data["names"], data["sh"]
    calendar = data["calendar"]
    scan_dates = calendar[calendar <= q_end].tolist()[-SCAN_DAYS:]
    if not scan_dates:
        return {}, {}
    misses_by_p = {p: [] for p in periods}
    total_bulls = {p: 0 for p in periods}

    for asof in scan_dates:
        market = analyze_market(sh[sh["date"] <= asof])
        selector = PeriodSelector(names=names, index_df=sh[sh["date"] <= asof])
        for p in periods:
            params = get_period_params(p)
            profile = build_adaptive_profile(market.direction, market.strength)
            look = LOOKBACK[p]
            th = GAIN_TH[p]
            idx_pos = calendar.searchsorted(asof)
            if idx_pos >= len(calendar) or idx_pos + look >= len(calendar):
                continue
            day = calendar[idx_pos + look]
            for code, df in uni.items():
                if df is None or df.empty:
                    continue
                sub = df[df["date"] <= asof]
                if sub.empty:
                    continue
                base = float(sub["close"].iloc[-1])
                fut = df[df["date"] == day]
                if fut.empty or base <= 0:
                    continue
                fwd = (float(fut["close"].iloc[0]) / base - 1) * 100
                if fwd < th:
                    continue
                total_bulls[p] += 1
                try:
                    r = selector.check_stock(code, sub, params, profile)
                except Exception:
                    continue
                if r.passed:
                    continue
                misses_by_p[p].append(dict(code=code, name=names.get(code, code),
                                           asof=str(asof.date()), fwd=round(fwd, 2),
                                           fail=r.failed_checks))
    return misses_by_p, total_bulls


def analyze(data, signal_cache, qkey, q_start, q_end):
    print("\n" + "=" * 90)
    print(f"季度 {qkey}  窗口 {q_start.date()} ~ {q_end.date()}")
    print("=" * 90)
    result = {"quarter": f"{qkey[0]}Q{qkey[1] + 1}",
              "window": [str(q_start.date()), str(q_end.date())]}
    periods = [p for p in ("ultra_short", "short", "mid", "long")
               if (q_end - q_start).days >= {"long": 180, "mid": 60,
                                             "short": 20, "ultra_short": 0}[p]]

    actual, all_trades = run_actual(data, signal_cache, q_start, q_end)
    best = hindsight_best(data, signal_cache, q_start, q_end, periods)
    misses, total_bulls = miss_analysis(data, q_end, periods)

    for p in periods:
        act = actual.get(p, {})
        a_sum = act.get("summary")
        b = best.get(p)
        print(f"\n【{p}】实际成交 {act.get('trades', 0)} 笔")
        if a_sum:
            print(f"  实际(walk-forward) : 平均 {a_sum['avg_ret']:+.2f}% "
                  f"胜率 {a_sum['win_rate']:.1f}% 累计 {a_sum['total_ret']:+.2f}%")
        if b:
            print(f"  事后最优            : 平均 {b['avg']:+.2f}% 胜率 {b['wr']:.1f}% "
                  f"累计 {b['summary']['total_ret']:+.2f}% 规则 hold={b['rule']['hold']} "
                  f"step={b['rule']['step']}")
            if a_sum:
                print(f"  拟合提升空间        : {b['summary']['total_ret'] - a_sum['total_ret']:+.2f}% "
                      f"（事后最优-实际）")
        m = misses.get(p, [])
        print(f"  漏选归因(季度末 {SCAN_DAYS} 日): 事后牛股(涨幅≥{GAIN_TH[p]:.0f}%) "
              f"共 {total_bulls.get(p, 0)} 只/日，被选股参数漏掉 {len({x['code'] for x in m})} 只")
        if m:
            fail_cnt = Counter()
            for x in m:
                for k in x["fail"]:
                    fail_cnt[k] += 1
            print(f"    主要挡掉牛股的检查项: {dict(fail_cnt.most_common(5))}")
            for x in sorted(m, key=lambda t: -t["fwd"])[:5]:
                print(f"      {x['name']} {x['asof']} 事后{x['fwd']:+.1f}% 未过: {x['fail']}")
        result[p] = dict(
            n_trades=act.get("trades", 0),
            actual=dict(summary=a_sum),
            best=best.get(p),
            miss_n=len({x["code"] for x in m}),
            miss_total_bulls=total_bulls.get(p, 0),
            top_fail=dict(fail_cnt.most_common(5)) if m else {},
        )
    result["n_all_trades"] = len(all_trades or [])
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quarter", type=int, default=0, help="只分析第 N 个季度（0=全部）")
    ap.add_argument("--years", type=float, default=1.5, help="回看年数（默认1.5）")
    ap.add_argument("--refresh", action="store_true", help="强制重新预计算信号缓存")
    args = ap.parse_args()

    data = load_cache()
    calendar = data["calendar"]
    print(f"股票池 {len(data['uni'])} 只 | 指数日历 {calendar.min().date()} ~ {calendar.max().date()}")

    if args.refresh and os.path.exists(SIGNAL_CACHE):
        os.remove(SIGNAL_CACHE)
    signal_cache = precompute(data)

    quarters = split_quarters(calendar, years=args.years)
    print(f"共 {len(quarters)} 个季度窗口")
    for qi, (qkey, q_start, q_end) in enumerate(quarters, 1):
        if args.quarter and qi != args.quarter:
            continue
        r = analyze(data, signal_cache, qkey, q_start, q_end)
        os.makedirs(RECORD_DIR, exist_ok=True)
        path = os.path.join(RECORD_DIR, f"hindsight_Q{qi}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
    print(f"\n报告已写入 {RECORD_DIR}/hindsight_Q*.json")


if __name__ == "__main__":
    main()
