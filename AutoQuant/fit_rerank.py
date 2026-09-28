# -*- coding: utf-8 -*-
"""fit_rerank.py — 候选股重排序拟合（针对选股评分排序短板）。

流程：
 1. 数据集：1年信号缓存里每个(信号日,周期,候选)提取信号日可得特征
    （pre5/pre20动量、距60日高点、量比、MA20上方幅度、板块20日动量、
     放宽标记、沪深300/中证红利成分标记）+ 固定持有期未来收益
 2. IS 相关性：分周期 Spearman(特征, 未来收益)，按 |ρ| 选每周期前2特征做重排规则
 3. 组合验证：simulate_trades(rerank_fn) IS寻优 → OOS验证（超额>0且≥IS一半
    且≥基线OOS 才采纳）
 4. 全窗口复算 + 100万资金模拟对比基线

用法: python fit_rerank.py
"""
import os
import pickle
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtest_selection import (load_backtest_data, simulate_trades,
                                HOLD_DAYS, STEP_DAYS, COST)
from auto_fit_backtest import simulate_capital, split_window
from autoquant.period_selector import PERIOD_NAMES

START, END = "2025-08-15", "2026-08-15"
CACHE = os.path.join("backtest_logs", "signal_cache_2025-08-15_2026-08-15.pkl")
POOL = os.path.join("data", "cache", "reference_pools.pkl")
PERIODS = ["ultra_short", "short", "mid", "long"]
CAPITAL = 1_000_000

FEATS = ["pre5", "pre20", "dist_high60", "vol_ratio", "above_ma20",
         "sector_mom20", "relaxed", "in300", "in_div"]


def build_pos_maps(uni):
    return {s: {ts: i for i, ts in enumerate(df["date"])}
            for s, df in uni.items()}


def feat_row(df, pos_map, sym, d, hold):
    """单候选的特征 + 未来固定持有收益；数据不足返回 None。"""
    pm = pos_map.get(sym)
    if not pm:
        return None
    i = pm.get(d)
    if i is None or i < 60:
        return None
    c = df["close"].values
    v = df["volume"].values
    j = i + 1
    x = j + hold - 1
    if x >= len(df):
        return None
    entry = float(df["open"].iloc[j])
    if entry <= 0:
        return None
    fwd = float(df["close"].iloc[x]) / entry - 1 - COST
    return {"pre5": c[i] / c[i - 5] - 1,
            "pre20": c[i] / c[i - 20] - 1,
            "dist_high60": c[i] / c[i - 59:i + 1].max() - 1,
            "vol_ratio": v[i - 4:i + 1].mean() / max(v[i - 59:i + 1].mean(), 1e-9),
            "above_ma20": c[i] / c[i - 19:i + 1].mean() - 1,
            "fwd": fwd}


def sector_momentum(uni, pos_map, sectors, d):
    """当日各板块平均20日动量（信号日可得）。"""
    acc = {}
    for sym, df in uni.items():
        i = pos_map.get(sym, {}).get(d)
        if i is None or i < 20:
            continue
        r = df["close"].values[i] / df["close"].values[i - 20] - 1
        acc.setdefault(sectors.get(sym, ""), []).append(r)
    return {s: float(np.mean(v)) for s, v in acc.items()}


def spearman(x, y):
    rx, ry = pd.Series(x).rank(), pd.Series(y).rank()
    if rx.std() == 0 or ry.std() == 0:
        return 0.0
    return float(np.corrcoef(rx, ry)[0, 1])


class LiveRerank:
    """按 {period: (特征,方向,ρ)} 规则实时重排（只用信号日可得数据）。"""

    def __init__(self, rule_map, uni, pos_map, sectors, pool):
        self.rule_map = rule_map
        self.uni = uni
        self.pos_map = pos_map
        self.sectors = sectors
        self.pool = pool
        self.sec_cache = {}

    def __call__(self, period, d_ts, lst):
        rule = self.rule_map.get(period)
        if not rule or len(lst) < 2:
            return lst
        f, direction, _ = rule
        scored = []
        for idx, item in enumerate(lst):
            sym, rel = item
            if f == "relaxed":
                val = 1.0 if rel else 0.0
            elif f == "in300":
                val = 1.0 if (self.pool and sym in self.pool["hs300"]) else 0.0
            elif f == "in_div":
                val = 1.0 if (self.pool and sym in self.pool["dividend"]) else 0.0
            elif f == "sector_mom20":
                if d_ts not in self.sec_cache:
                    self.sec_cache[d_ts] = sector_momentum(
                        self.uni, self.pos_map, self.sectors, d_ts)
                val = self.sec_cache[d_ts].get(self.sectors.get(sym, ""), 0.0)
            else:
                fr = (feat_row(self.uni[sym], self.pos_map, sym, d_ts,
                               HOLD_DAYS[period])
                      if sym in self.uni else None)
                if fr is None:
                    scored.append((9e9, idx, item))
                    continue
                val = fr[f]
            scored.append((-direction * val, idx, item))
        scored.sort(key=lambda t: (t[0], t[1]))
        return [t[2] for t in scored]


def main():
    print("加载数据...")
    data = load_backtest_data()
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)
    uni, sectors = data["uni"], data["sectors"]
    pool = None
    if os.path.exists(POOL):
        with open(POOL, "rb") as f:
            pool = pickle.load(f)
        print(f"参考池: 沪深300 {len(pool['hs300'])}只 / "
              f"中证红利 {len(pool['dividend'])}只")
    else:
        print("参考池未就绪（fetch_reference_pools.py），跳过 in300/in_div")

    _, is_end, oos_start = split_window(data, START, END)
    is_end_ts = pd.Timestamp(is_end)
    print(f"IS {START}~{is_end} | OOS {oos_start}~{END}")

    pos_map = build_pos_maps(uni)
    days_all = sorted(pd.Timestamp(k) for k in cache["days"].keys())

    # ── 1) 数据集（IS）──
    rows = []
    for di, d in enumerate(days_all):
        if d > is_end_ts:
            break
        sec_mom = sector_momentum(uni, pos_map, sectors, d)
        dstr = str(d.date())
        for p in PERIODS:
            if di % STEP_DAYS[p]:
                continue
            for sym, rel in cache["days"][dstr].get(p, []):
                fr = (feat_row(uni[sym], pos_map, sym, d, HOLD_DAYS[p])
                      if sym in uni else None)
                if fr is None:
                    continue
                fr.update({"date": d, "period": p, "symbol": sym,
                           "relaxed": 1 if rel else 0,
                           "sector_mom20": sec_mom.get(sectors.get(sym, ""), 0.0),
                           "in300": 1 if (pool and sym in pool["hs300"]) else 0,
                           "in_div": 1 if (pool and sym in pool["dividend"]) else 0})
                rows.append(fr)
    ds = pd.DataFrame(rows)
    print(f"数据集: {len(ds)} 条候选样本（IS）")

    # ── 2) IS 相关性 ──
    print("\nSpearman 相关性（特征 vs 未来持有收益，IS）:")
    print(f"{'周期':<10}" + "".join(f"{f:>13}" for f in FEATS))
    rules = {}
    for p in PERIODS:
        sub = ds[ds["period"] == p]
        if len(sub) < 20:
            rules[p] = []
            print(f"{PERIOD_NAMES[p]:<8} 样本不足({len(sub)})")
            continue
        corrs = {f: spearman(sub[f], sub["fwd"]) for f in FEATS}
        print(f"{PERIOD_NAMES[p]:<8}" +
              "".join(f"{corrs[f]:>13.3f}" for f in FEATS))
        top2 = sorted(FEATS, key=lambda f: -abs(corrs[f]))[:2]
        rules[p] = [(f, 1 if corrs[f] > 0 else -1, round(corrs[f], 3))
                    for f in top2]
    print("\n每周期候选规则（特征,方向,ρ）:")
    for p in PERIODS:
        print(f"  {PERIOD_NAMES[p]}: {rules[p]}")

    # ── 3) simulate 验证 ──
    base_is_r = simulate_trades(data, cache, START, is_end, pick_rank=0)
    base_oos_r = simulate_trades(data, cache, oos_start, END, pick_rank=0)
    b_is = (base_is_r.get("total") or {}).get("excess", -99)
    b_oos = (base_oos_r.get("total") or {}).get("excess", -99)

    print("\n组合验证（单周期规则逐一测试）:")
    print(f"{'规则':<28}{'IS超额%':>9}{'OOS超额%':>10}{'IS笔':>6}{'OOS笔':>6}")
    print(f"{'基线(强度排序)':<26}{b_is:>9.2f}{b_oos:>10.2f}"
          f"{base_is_r['total']['n']:>6}{base_oos_r['total']['n']:>6}")

    best = None
    for p in PERIODS:
        for rule in rules.get(p, []):
            name = f"{PERIOD_NAMES[p]}:{rule[0]}{'↑' if rule[1] > 0 else '↓'}"
            rerank = LiveRerank({p: rule}, uni, pos_map, sectors, pool)
            r_is = simulate_trades(data, cache, START, is_end, rerank_fn=rerank, pick_rank=0)
            r_oos = simulate_trades(data, cache, oos_start, END, rerank_fn=rerank, pick_rank=0)
            e_is = (r_is.get("total") or {}).get("excess", -99)
            e_oos = (r_oos.get("total") or {}).get("excess", -99)
            n_is = (r_is.get("total") or {}).get("n", 0)
            n_oos = (r_oos.get("total") or {}).get("n", 0)
            ok = (e_is > b_is and e_oos > 0 and e_oos >= 0.5 * e_is
                  and e_oos >= b_oos)
            print(f"{name:<26}{e_is:>9.2f}{e_oos:>10.2f}{n_is:>6}{n_oos:>6}"
                  f"  {'✓采纳' if ok else ''}")
            if ok and (best is None or e_is > best[1]):
                best = (name, e_is, e_oos, {p: rule})

    if best is None:
        print("\n无重排规则通过 OOS 验证，维持强度排序")
        final_rerank, final_name = None, "基线(强度排序)"
    else:
        print(f"\n胜出: {best[0]} (IS {best[1]:+.2f}% / OOS {best[2]:+.2f}%)")
        final_rerank = LiveRerank(best[3], uni, pos_map, sectors, pool)
        final_name = best[0]

    # ── 4) 全窗口 + 资金 ──
    r_full = simulate_trades(data, cache, START, END, rerank_fn=final_rerank, pick_rank=0)
    t = r_full.get("total") or {}
    print(f"\n全窗口({final_name}): {t.get('n', 0)}笔 胜率{t.get('win_rate', '—')}% "
          f"超额{t.get('excess', 0):+.2f}%")
    trades_by_period = {p: r_full["periods"][p]["trades"] for p in PERIODS}
    for wname, w in [("等权", {p: 0.25 for p in PERIODS}),
                     ("短中线倾斜25/50/25/0",
                      {"ultra_short": .25, "short": .5, "mid": .25, "long": 0.0})]:
        final_v, _, sk = simulate_capital(trades_by_period, CAPITAL, w,
                                          HOLD_DAYS, STEP_DAYS)
        print(f"[资金] {wname}: {CAPITAL:,.0f} → {final_v:,.0f} "
              f"({(final_v / CAPITAL - 1) * 100:+.2f}%) 跳过{sum(sk.values())}")

    with open(os.path.join("backtest_logs", "rerank_fit_result.pkl"), "wb") as f:
        pickle.dump({"rules": rules, "best": best and best[0],
                     "dataset_n": len(ds)}, f)
    print("\n[完成] 规则明细已存 backtest_logs/rerank_fit_result.pkl")


if __name__ == "__main__":
    main()
