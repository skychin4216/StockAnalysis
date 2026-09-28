# -*- coding: utf-8 -*-
"""fit_experiments.py — 选股行为参数实验（基于1年信号缓存，秒级）。

实验维度（全程 walk-forward 无未来函数）：
  max_candidates    — 每周期每天最多买入前N名候选（仓位集中度）
  skip_long_in_bull — 上证60日涨幅>阈值时跳过长线入场（牛市不做逆势长线）

流程：IS(前70%)寻优 → OOS(后30%)验证（超额>0且≥IS一半才采纳）→
胜出配置全窗口复算 + 100万资金模拟。
用法: python fit_experiments.py
"""
import os
import pickle
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtest_selection import load_backtest_data, simulate_trades
from auto_fit_backtest import simulate_capital, split_window
from autoquant.period_selector import PERIOD_NAMES

START, END = "2025-08-15", "2026-08-15"
CACHE = os.path.join("backtest_logs", "signal_cache_2025-08-15_2026-08-15.pkl")
CAPITAL = 1_000_000
PERIODS = ["ultra_short", "short", "mid", "long"]


def variants():
    v = [("基线(全部候选)", {})]
    for mc in (1, 2):
        v.append((f"集中度top{mc}", {"max_candidates": mc}))
    for th in (0.10, 0.15, 0.20):
        v.append((f"牛市跳长线{th:.0%}", {"skip_long_in_bull": th}))
    for mc in (1, 2):
        for th in (0.10, 0.15, 0.20):
            v.append((f"top{mc}+跳长线{th:.0%}",
                      {"max_candidates": mc, "skip_long_in_bull": th}))
    return v


def fmt_total(r):
    t = r.get("total")
    if not t:
        return "无成交", 0, -999
    return f"{t['n']}笔 胜率{t['win_rate']}% 超额{t['excess']:+.2f}%", \
        t["n"], t["excess"]


def main():
    print("加载数据...")
    data = load_backtest_data()
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)

    _, is_end, oos_start = split_window(data, START, END)
    print(f"IS {START}~{is_end} | OOS {oos_start}~{END}\n")

    rows = []
    for name, kw in variants():
        r_is = simulate_trades(data, cache, START, is_end, **kw)
        r_oos = simulate_trades(data, cache, oos_start, END, **kw)
        s_is, n_is, e_is = fmt_total(r_is)
        s_oos, n_oos, e_oos = fmt_total(r_oos)
        base_is_excess = None
        rows.append({"name": name, "kw": kw, "is": (s_is, e_is),
                     "oos": (s_oos, e_oos),
                     "bull_skipped": r_is.get("bull_skipped", 0)
                     + r_oos.get("bull_skipped", 0)})
        print(f"{name:<18} IS: {s_is:<30} OOS: {s_oos}")

    base_is = rows[0]["is"][1]
    print(f"\n基线 IS 超额 {base_is:+.2f}%")

    # 采纳规则：IS 优于基线，OOS 超额>0 且 ≥ IS 一半，且 OOS 不差于基线OOS
    best = None
    for r in rows[1:]:
        e_is, e_oos = r["is"][1], r["oos"][1]
        ok = (e_is > base_is and e_oos > 0 and e_oos >= 0.5 * e_is
              and e_oos >= rows[0]["oos"][1])
        r["adopt"] = ok
        if ok and (best is None or e_is > best["is"][1]):
            best = r
    for r in rows:
        r.setdefault("adopt", False)

    if best is None:
        print("无变体通过 OOS 验证，维持现状")
        final_kw, final_name = {}, "基线(全部候选)"
    else:
        print(f"\n胜出: {best['name']}（IS {best['is'][1]:+.2f}% / "
              f"OOS {best['oos'][1]:+.2f}%，牛市跳过长线 "
              f"{best['bull_skipped']} 次）")
        final_kw, final_name = best["kw"], best["name"]

    # 全窗口复算 + 资金模拟
    r_full = simulate_trades(data, cache, START, END, **final_kw)
    s_full, _, _ = fmt_total(r_full)
    print(f"\n全窗口({final_name}): {s_full}")
    print(f"  长线成交 {r_full['periods']['long']['summary']['n'] if r_full['periods']['long']['summary'] else 0} 笔"
          f" | 牛市跳过 {r_full.get('bull_skipped', 0)}")

    from backtest_selection import HOLD_DAYS, STEP_DAYS
    trades_by_period = {p: r_full["periods"][p]["trades"] for p in PERIODS}
    for wname, w in [("等权", {p: 0.25 for p in PERIODS}),
                     ("超短25/短50/中25", {"ultra_short": .25, "short": .5,
                                          "mid": .25, "long": 0.0}),
                     ("超短20/短60/中20", {"ultra_short": .2, "short": .6,
                                          "mid": .2, "long": 0.0})]:
        final, per, skipped = simulate_capital(trades_by_period, CAPITAL, w,
                                               HOLD_DAYS, STEP_DAYS)
        print(f"[资金] {wname}: {CAPITAL:,.0f} → {final:,.0f} "
              f"({(final/CAPITAL-1)*100:+.2f}%) 跳过{sum(skipped.values())}")

    print(f"\n[结论] 推荐配置: {final_name}  参数={final_kw}")


if __name__ == "__main__":
    main()
