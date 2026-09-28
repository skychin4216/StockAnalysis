# -*- coding: utf-8 -*-
"""analyze_selection.py — 一年窗口选股归因分析。

Part A 长线失利归因：漏斗各层损耗（候选→bias过滤→Guard拦截→成交）、
       全池一年涨幅榜（验证存储/稀有金属行情）、漏掉的牛股是否进过候选。
Part B 反事实换股：每周期第0/1/2名候选分别模拟；事后诸葛上限（每天挑
       未来表现最好的候选）；严选vs放宽通道对比；K线位置分析。

用法: python analyze_selection.py
输出: 控制台 + backtest_logs/analysis_1y.md
"""
import os
import pickle
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtest_selection import (load_backtest_data, simulate_trades,
                                HOLD_DAYS, STEP_DAYS, COST)
from autoquant.period_selector import PERIOD_NAMES

START, END = "2025-08-15", "2026-08-15"
CACHE = os.path.join("backtest_logs", "signal_cache_2025-08-15_2026-08-15.pkl")
PERIODS = ["ultra_short", "short", "mid", "long"]


def uni_year_ret(uni, names, sectors):
    """全池一年涨幅榜。"""
    rows = []
    for sym, df in uni.items():
        w = df[(df["date"] >= pd.Timestamp(START)) &
               (df["date"] <= pd.Timestamp("2026-08-14"))]
        if len(w) < 60:
            continue
        ret = w["close"].iloc[-1] / w["close"].iloc[0] - 1
        rows.append((sym, names.get(sym, ""), sectors.get(sym, ""), ret))
    rows.sort(key=lambda x: -x[3])
    return rows


def candle_context(df, date, lookback=20, fwd=30):
    """给定日期的K线位置：前lookback日涨幅、后fwd日最大涨幅/最大回撤。"""
    idxs = df.index[df["date"] == pd.Timestamp(date)]
    if len(idxs) == 0:
        return None
    i = int(idxs[0])
    ctx = {}
    if i >= lookback:
        ctx["pre_ret"] = df["close"].iloc[i] / df["close"].iloc[i - lookback] - 1
    else:
        ctx["pre_ret"] = None
    fut = df.iloc[i + 1: i + 1 + fwd]
    if len(fut):
        base = df["close"].iloc[i]
        ctx["max_up"] = fut["close"].max() / base - 1
        ctx["max_dn"] = fut["close"].min() / base - 1
    else:
        ctx["max_up"] = ctx["max_dn"] = None
    return ctx


def fixed_hold_ret(uni, calendar, sym, sig_day, hold):
    """信号日次日开盘买入、持有hold个交易日收盘卖出的收益（近似，不含卖出引擎）。"""
    df = uni.get(sym)
    if df is None:
        return None
    nxt = calendar[calendar > sig_day]
    if len(nxt) == 0:
        return None
    entry_date = nxt.iloc[0]
    rows = df.index[df["date"] == entry_date]
    if len(rows) == 0:
        return None
    ei = int(rows[0])
    xi = ei + hold - 1
    if xi >= len(df):
        return None
    entry = float(df["open"].iloc[ei])
    exit_ = float(df["close"].iloc[xi])
    if entry <= 0:
        return None
    return exit_ / entry - 1 - COST


def main():
    print("加载数据...")
    data = load_backtest_data()
    if "error" in data:
        raise SystemExit(data["error"])
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)
    uni, sh = data["uni"], data["sh"]
    names, sectors = data["names"], data["sectors"]
    guard, panel = data["guard"], data["panel"]
    calendar = data["calendar"]

    L = []  # markdown 行
    P = lambda s="": (print(s), L.append(s))

    P("# 一年窗口选股归因分析（2025-08-15 ~ 2026-08-15）")
    P("")

    # ═══════════ Part A1: 长线漏斗 ═══════════
    P("## A1. 长线为何只有2笔：漏斗逐层损耗")
    P("")
    days_all = sorted(cache["days"].keys())
    sig_days = days_all[::STEP_DAYS["long"]]
    n_cand_days = sum(1 for d in days_all if cache["days"][d].get("long"))
    P(f"- 全部交易日 {len(days_all)} 天，其中 {n_cand_days} 天长线有候选"
      f"（严选漏斗宁缺勿滥，空选率 {100*(1-n_cand_days/len(days_all)):.0f}%）")
    P(f"- 采样步长 step={STEP_DAYS['long']} → 实际信号日 {len(sig_days)} 天")

    stage_raw = stage_bias = stage_guard = 0
    bias_kills, guard_kills = [], []
    for dstr in sig_days:
        lst = cache["days"][dstr].get("long", [])
        if not lst:
            continue
        stage_raw += len(lst)
        bias = cache["bias"].get(dstr)
        kept = []
        for sym, rel in lst:
            if bias and bias.get(sectors.get(sym, ""), 0.0) <= -15:
                bias_kills.append((dstr, sym, names.get(sym, ""),
                                   sectors.get(sym, "")))
                continue
            kept.append((sym, rel))
        stage_bias += len(kept)
        d_ts = pd.Timestamp(dstr)
        for sym, rel in kept:
            gs = guard.state_for(panel, sym, d_ts)
            if guard.allows_new_entry(gs, "long"):
                stage_guard += 1
            else:
                guard_kills.append((dstr, sym, names.get(sym, ""), gs))
    P(f"- 候选累计 {stage_raw} 只次 → 宏观bias剔除后 {stage_bias} 只次"
      f"（剔除 {len(bias_kills)}）→ Guard放行 {stage_guard} 只次"
      f"（拦截 {len(guard_kills)}）")
    if bias_kills:
        P("- 宏观bias剔除明细: " + "; ".join(
            f"{d} {n}({s})" for d, _, n, s in bias_kills[:10]))
    if guard_kills:
        P("- Guard拦截明细: " + "; ".join(
            f"{d} {n}(状态{g})" for d, _, n, g in guard_kills[:10]))
    P("")

    base = simulate_trades(data, cache, START, END)
    lt = base["periods"]["long"]["trades"]
    P(f"最终成交 {len(lt)} 笔：")
    P("")
    P("| 股票 | 板块 | 买入 | 卖出 | 离场原因 | 收益% | 买前20日涨幅 | 买后30日最高 |")
    P("|------|------|------|------|----------|-------|--------------|--------------|")
    for t in lt:
        ctx = candle_context(uni[t["symbol"]], t["entry"])
        pre = f"{ctx['pre_ret']*100:+.1f}%" if ctx and ctx["pre_ret"] is not None else "—"
        up = f"{ctx['max_up']*100:+.1f}%" if ctx and ctx["max_up"] is not None else "—"
        P(f"| {t['name']} | {sectors.get(t['symbol'],'')} | {t['entry']} | {t['exit']} "
          f"| {t['reason']} | {t['ret_pct']:+.2f} | {pre} | {up} |")
    P("")

    # ═══════════ Part A2: 全池一年涨幅榜 ═══════════
    P("## A2. 全池一年涨幅榜（验证「买存储/稀有金属翻倍」）")
    P("")
    board = uni_year_ret(uni, names, sectors)
    P("| # | 股票 | 板块 | 一年涨幅 | 是否进过长线候选 |")
    P("|---|------|------|----------|------------------|")
    long_cand_syms = {}
    for dstr, picks in cache["days"].items():
        for sym, rel in picks.get("long", []):
            long_cand_syms.setdefault(sym, [0, 0])[0 if not rel else 1] += 1
    for i, (sym, nm, sec, r) in enumerate(board[:20]):
        lc = long_cand_syms.get(sym)
        lc_s = (f"严选{lc[0]}次" + (f"+放宽{lc[1]}次" if lc[1] else "")
                ) if lc else "从未"
        P(f"| {i+1} | {nm} | {sec} | {r*100:+.1f}% | {lc_s} |")
    P("")
    sec_avg = {}
    for sym, nm, sec, r in board:
        sec_avg.setdefault(sec, []).append(r)
    sec_rank = sorted(((s, sum(v)/len(v), len(v)) for s, v in sec_avg.items()),
                      key=lambda x: -x[1])
    P("板块平均涨幅榜：")
    P("")
    for s, avg, n in sec_rank[:8]:
        P(f"- {s}: 平均 {avg*100:+.1f}%（{n}只）")
    P("")

    # ═══════════ Part B: 反事实换股 ═══════════
    P("## B. 反事实：如果选了其他候选股")
    P("")
    P("### B1. 候选排名实验（walk-forward 无未来函数）")
    P("")
    P("每周期每天只买第N名候选（0=现状首选），全窗口模拟：")
    P("")
    P("| 周期 | 方案 | 笔数 | 胜率% | 平均% | 超额% |")
    P("|------|------|------|-------|-------|-------|")
    exp_rows = []
    for p in PERIODS:
        for label, kw in [("rank0(现状)", {}),
                          ("rank1", {"pick_rank": 1}),
                          ("rank2", {"pick_rank": 2}),
                          ("仅严选", {"strict_only": True})]:
            r = simulate_trades(data, cache, START, END, periods=[p], **kw)
            s = r["periods"][p]["summary"]
            if s:
                P(f"| {PERIOD_NAMES[p]} | {label} | {s['n']} | {s['win_rate']} "
                  f"| {s['avg_ret']:+.2f} | {s['excess']:+.2f} |")
                exp_rows.append((p, label, s))
            else:
                P(f"| {PERIOD_NAMES[p]} | {label} | 0 | — | — | — |")
    P("")

    P("### B2. 事后诸葛上限（每天挑未来hold日表现最好的候选，仅作上限参考）")
    P("")
    P("| 周期 | 信号日数 | 首选平均% | 事后最优平均% | 换股空间(pp) |")
    P("|------|----------|-----------|----------------|--------------|")
    for p in PERIODS:
        hold = HOLD_DAYS[p]
        step = STEP_DAYS[p]
        sel, bests, cnt = [], [], 0
        for di, dstr in enumerate(days_all):
            if di % step:
                continue
            lst = cache["days"][dstr].get(p, [])
            if not lst:
                continue
            d_ts = pd.Timestamp(dstr)
            rets = []
            for sym, rel in lst:
                r = fixed_hold_ret(uni, calendar, sym, d_ts, hold)
                if r is not None:
                    rets.append((r, sym))
            if not rets:
                continue
            cnt += 1
            sel.append(rets[0][0])
            bests.append(max(rets)[0])
        if cnt:
            P(f"| {PERIOD_NAMES[p]} | {cnt} | {sum(sel)/cnt*100:+.2f} "
              f"| {sum(bests)/cnt*100:+.2f} | {(sum(bests)-sum(sel))/cnt*100:+.2f} |")
        else:
            P(f"| {PERIOD_NAMES[p]} | 0 | — | — | — |")
    P("")

    P("### B3. 放宽通道 vs 严选通道（基线成交拆分）")
    P("")
    P("| 周期 | 通道 | 笔数 | 胜率% | 平均% |")
    P("|------|------|------|-------|-------|")
    for p in PERIODS:
        ts = base["periods"][p]["trades"]
        for ch in ("严选", "放宽"):
            sub = [t for t in ts if t["channel"] == ch]
            if not sub:
                P(f"| {PERIOD_NAMES[p]} | {ch} | 0 | — | — |")
                continue
            wr = 100 * sum(1 for t in sub if t["ret_pct"] > 0) / len(sub)
            avg = sum(t["ret_pct"] for t in sub) / len(sub)
            P(f"| {PERIOD_NAMES[p]} | {ch} | {len(sub)} | {wr:.1f} | {avg:+.2f} |")
    P("")

    out = os.path.join("backtest_logs", "analysis_1y.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print(f"\n[报告] {out}")


if __name__ == "__main__":
    main()
