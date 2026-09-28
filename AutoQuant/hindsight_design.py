# -*- coding: utf-8 -*-
"""hindsight_design.py — 事后诸葛亮重设计（已知一年行情结构后重新设计策略）。

归因结论（analysis_1y.md）：
 - 长线逆势买跌与结构性板块牛市错配（光通信+178.8%/电网+129.4%/半导体+92.3%/存储+86.3%）
 - 换股空间在选股评分排序（短线事后上限+9.6pp/中线+12.8pp 每日）
 - 防守资产（中证红利）一年约+3%，可作为防守仓平滑回撤

重设计臂（arms）：
 H1 板块倾斜: 候选在 TOP5 牛市板块者优先（事后信息，明确标注作弊）
 H2 动量闸门: 只买 pre20>0 的候选（不接下跌刀）
 H3 组合:     H1+H2
 资金层: 最优配置 25/50/25/0（长线=0）+ 防守仓 w 比例跟踪中证红利指数

用法: python hindsight_design.py
"""
import os
import pickle
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtest_selection import (load_backtest_data, simulate_trades,
                                HOLD_DAYS, STEP_DAYS)
from auto_fit_backtest import simulate_capital, split_window
from autoquant.period_selector import PERIOD_NAMES

START, END = "2025-08-15", "2026-08-15"
CACHE = os.path.join("backtest_logs", "signal_cache_2025-08-15_2026-08-15.pkl")
POOL = os.path.join("data", "cache", "reference_pools.pkl")
DIV_CSV = os.path.join("data", "cache", "INDEX_DIV.csv")
PERIODS = ["ultra_short", "short", "mid", "long"]
CAPITAL = 1_000_000
# 事后板块倾斜目标（一年板块涨幅榜前5，analysis_1y.md A2）
TOP_SECTORS = {"光通信", "电网设备", "半导体", "存储", "PCB"}
W_ALLOC = {"ultra_short": .25, "short": .5, "mid": .25, "long": 0.0}


def build_pos_maps(uni):
    return {s: {ts: i for i, ts in enumerate(df["date"])}
            for s, df in uni.items()}


def pre20(uni, pos_map, sym, d):
    pm = pos_map.get(sym)
    if not pm:
        return None
    i = pm.get(d)
    if i is None or i < 20:
        return None
    c = uni[sym]["close"].values
    return c[i] / c[i - 20] - 1


def make_rerank(uni, pos_map, sectors, sector_tilt=False, mom_gate=False):
    def fn(period, d_ts, lst):
        out = list(lst)
        if mom_gate:
            kept = [it for it in out
                    if (pre20(uni, pos_map, it[0], d_ts) or -1) > 0]
            out = kept  # 全被过滤则当日该周期不建仓
        if sector_tilt and out:
            out = sorted(out, key=lambda it: 0
                         if sectors.get(it[0], "") in TOP_SECTORS else 1)
        return out
    return fn


def div_return(start, end):
    df = pd.read_csv(DIV_CSV, parse_dates=["date"])
    win = df[(df["date"] >= start) & (df["date"] <= end)]
    if len(win) < 2:
        return 0.0
    return float(win["close"].iloc[-1] / win["close"].iloc[0] - 1)


def main():
    print("加载数据...")
    data = load_backtest_data()
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)
    uni, sectors = data["uni"], data["sectors"]
    pos_map = build_pos_maps(uni)
    pool = pickle.load(open(POOL, "rb")) if os.path.exists(POOL) else None
    _, is_end, oos_start = split_window(data, START, END)
    d_full = div_return(START, END)
    d_is = div_return(START, is_end)
    d_oos = div_return(oos_start, END)
    print(f"中证红利: 全窗口{d_full*100:+.1f}% IS{d_is*100:+.1f}% "
          f"OOS{d_oos*100:+.1f}%")
    print(f"IS {START}~{is_end} | OOS {oos_start}~{END}\n")

    arms = {
        "基线(强度top1)": None,
        "H1板块倾斜(事后)": make_rerank(uni, pos_map, sectors, sector_tilt=True),
        "H2动量闸门": make_rerank(uni, pos_map, sectors, mom_gate=True),
        "H3倾斜+闸门": make_rerank(uni, pos_map, sectors,
                                   sector_tilt=True, mom_gate=True),
    }

    results = {}
    print(f"{'方案':<18}{'IS超额%':>9}{'OOS超额%':>10}{'IS笔':>6}{'OOS笔':>6}")
    for name, fn in arms.items():
        r_is = simulate_trades(data, cache, START, is_end, rerank_fn=fn, pick_rank=0)
        r_oos = simulate_trades(data, cache, oos_start, END, rerank_fn=fn, pick_rank=0)
        e_is = (r_is.get("total") or {}).get("excess", -99)
        e_oos = (r_oos.get("total") or {}).get("excess", -99)
        n_is = (r_is.get("total") or {}).get("n", 0)
        n_oos = (r_oos.get("total") or {}).get("n", 0)
        print(f"{name:<16}{e_is:>9.2f}{e_oos:>10.2f}{n_is:>6}{n_oos:>6}")
        results[name] = (e_is, e_oos, fn)

    # ── 全窗口 + 资金（含防守仓混合）──
    print("\n全窗口 100万资金模拟（配置25/50/25/0，长线=0）:")
    print(f"{'方案':<18}{'期末总值':>14}{'收益%':>9}{'防守仓20%混合%':>15}")
    # 参考：现状全候选（不限top1，即当前生产行为）
    r_ref = simulate_trades(data, cache, START, END)
    f_ref, _, _ = simulate_capital(
        {p: r_ref["periods"][p]["trades"] for p in PERIODS},
        CAPITAL, W_ALLOC, HOLD_DAYS, STEP_DAYS)
    print(f"{'参考:现状全候选':<16}{f_ref:>14,.0f}{(f_ref/CAPITAL-1)*100:>9.2f}"
          f"{((0.8*f_ref/CAPITAL+0.2*(1+d_full))-1)*100:>15.2f}")
    best = (None, -1e9)
    for name, fn in arms.items():
        r_full = simulate_trades(data, cache, START, END, rerank_fn=fn, pick_rank=0)
        t = r_full.get("total") or {}
        final_v, _, sk = simulate_capital(
            {p: r_full["periods"][p]["trades"] for p in PERIODS},
            CAPITAL, W_ALLOC, HOLD_DAYS, STEP_DAYS)
        active_ret = final_v / CAPITAL - 1
        blended = (1 - 0.2) * (1 + active_ret) + 0.2 * (1 + d_full)
        print(f"{name:<16}{final_v:>14,.0f}{active_ret*100:>9.2f}"
              f"{(blended-1)*100:>15.2f}")
        if final_v > best[1]:
            best = (name, final_v, active_ret, fn)

    print(f"\n最佳方案: {best[0]} → {best[1]:,.0f} ({best[2]*100:+.2f}%)")
    # 防守仓权重扫描（基于最佳方案）
    best_name, _, _, best_fn = best
    r_b = simulate_trades(data, cache, START, END, rerank_fn=best_fn,
                          pick_rank=0)
    act_final, _, _ = simulate_capital(
        {p: r_b["periods"][p]["trades"] for p in PERIODS},
        CAPITAL, W_ALLOC, HOLD_DAYS, STEP_DAYS)
    act_ret = act_final / CAPITAL - 1
    print(f"\n防守仓(中证红利 {d_full*100:+.1f}%)权重扫描 [{best_name}]:")
    sweep = []
    for w in (0.0, 0.1, 0.2, 0.3, 0.5):
        bl = (1 - w) * (1 + act_ret) + w * (1 + d_full)
        sweep.append((w, bl))
        print(f"  w={w:.1f}: {(bl-1)*100:+.2f}%")
    w_best = max(sweep, key=lambda x: x[1])
    print(f"  最优 w={w_best[0]:.1f} → {(w_best[1]-1)*100:+.2f}%")
    with open(os.path.join("backtest_logs", "hindsight_result.pkl"), "wb") as f:
        pickle.dump({"arms": {k: (v[0], v[1]) for k, v in results.items()},
                     "best": best[0], "div_full": d_full,
                     "sleeve_best": w_best}, f)
    print("[完成] backtest_logs/hindsight_result.pkl")


if __name__ == "__main__":
    main()
