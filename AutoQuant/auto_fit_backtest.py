# -*- coding: utf-8 -*-
"""AutoQuant 自动回测 + 分析 + 参数拟合一体化脚本。

流程（全部 walk-forward，无未来函数）：
  1. 数据加载        — 龙头股池 + 3 指数 + Guard 面板（复用 data/cache）
  2. 信号预计算      — 窗口内每个交易日跑一次四周期选股，缓存到
                       backtest_logs/signal_cache_*.pkl（一次性重成本，之后秒级复用）
  3. 自动回测        — 基线 + 消融（关 Guard / 关宏观），基于缓存快速模拟
  4. 分析            — 分周期胜率/超额/盈亏比/最大连亏/最佳最差交易
  5. 参数拟合        — 持有天数 × 信号采样步长网格，样本内(IS)前70%寻优、
                       样本外(OOS)后30%验证，OOS 不达标不采纳（防过拟合）
  6. 报告            — Markdown 写入 backtest_logs/auto_fit_report_*.md

用法:
    python auto_fit_backtest.py                        # 默认最近3个月
    python auto_fit_backtest.py --start 2026-02-24     # 自定义窗口
    python auto_fit_backtest.py --start 2025-08-15 --capital 1000000  # 近1年+100万资金模拟
    python auto_fit_backtest.py --skip-fit             # 只回测+分析
    python auto_fit_backtest.py --refresh              # 强制重建信号缓存
"""
import argparse
import math
import os
import pickle
import sys
from datetime import datetime

import pandas as pd

from backtest_selection import (load_backtest_data, precompute_signals,
                                simulate_trades, summarize, HOLD_DAYS, STEP_DAYS)
from autoquant.period_selector import PERIOD_NAMES

PERIODS = ["ultra_short", "short", "mid", "long"]
LOG_DIR = os.path.join("backtest_logs")

# ── 拟合网格 ──────────────────────────────────────────────────────────────
FIT_HOLD = {
    "ultra_short": [1, 2, 3, 4],
    "short": [6, 8, 10, 12, 15],
    "mid": [12, 16, 20, 24, 28],
    "long": [20, 25, 30, 35, 40],
}
FIT_STEP = {
    "ultra_short": [1, 2, 3],
    "short": [3, 5, 7],
    "mid": [5, 8, 12],
    "long": [8, 10, 15],
}
# IS 成交笔数下限（按周期：严选漏斗下中/长线成交天然稀少，分别放宽）
MIN_IS_TRADES = {"ultra_short": 8, "short": 5, "mid": 4, "long": 3}


def extended_summary(trades):
    """在 summarize 基础上补充盈亏比/最大连亏/最佳最差交易。"""
    s = summarize(trades) or {}
    if not trades:
        return s
    wins = [t["ret_pct"] for t in trades if t["ret_pct"] > 0]
    losses = [t["ret_pct"] for t in trades if t["ret_pct"] <= 0]
    s["profit_factor"] = round(sum(wins) / abs(sum(losses)), 2) if losses else float("inf")
    max_consec = cur = 0
    for t in trades:
        cur = cur + 1 if t["ret_pct"] <= 0 else 0
        max_consec = max(max_consec, cur)
    s["max_consec_loss"] = max_consec
    best = max(trades, key=lambda t: t["ret_pct"])
    worst = min(trades, key=lambda t: t["ret_pct"])
    s["best"] = f"{best['symbol']} {best['name']} {best['ret_pct']:+.1f}%"
    s["worst"] = f"{worst['symbol']} {worst['name']} {worst['ret_pct']:+.1f}%"
    return s


def cache_path(start, end):
    return os.path.join(LOG_DIR, f"signal_cache_{start}_{end}.pkl")


def ensure_signal_cache(data, start, end, refresh=False):
    """加载或构建信号缓存。"""
    os.makedirs(LOG_DIR, exist_ok=True)
    path = cache_path(start, end)
    if os.path.exists(path) and not refresh:
        print(f"[缓存] 加载已有信号缓存 {path}")
        with open(path, "rb") as f:
            return pickle.load(f)
    calendar = data["calendar"]
    days = calendar[(calendar >= pd.Timestamp(start)) &
                    (calendar <= pd.Timestamp(end))].tolist()
    if not days:
        raise SystemExit("窗口内无交易日")
    print(f"[缓存] 构建信号缓存: {len(days)} 个交易日 × 4 周期选股（一次性，可能需数十分钟）")
    cache = precompute_signals(data, days)
    cache["start"], cache["end"] = start, end
    with open(path, "wb") as f:
        pickle.dump(cache, f)
    print(f"[缓存] 已保存 {path}")
    return cache


def auto_backtest(data, cache, start, end):
    """基线 + 消融回测（基于信号缓存，秒级）。"""
    variants = {
        "基线(全开)": dict(use_guard=True, use_macro=True),
        "关大盘离场": dict(use_guard=False, use_macro=True),
        "关宏观过滤": dict(use_guard=True, use_macro=False),
        "全关": dict(use_guard=False, use_macro=False),
    }
    results = {}
    for name, kw in variants.items():
        r = simulate_trades(data, cache, start, end, **kw)
        results[name] = r
        t = r.get("total")
        if t:
            print(f"[回测] {name}: {t['n']}笔 胜率{t['win_rate']}% 超额{t['excess']:+.2f}%")
        else:
            print(f"[回测] {name}: 无成交")
    return results


def simulate_capital(trades_by_period, capital, weights, hold_days, step_days):
    """分槽资金模拟：每周期按 ceil(hold/step) 个仓位槽拆分资金，
    按时间顺序复利回放；入场时所有槽都被占用则放弃该笔（资金约束）。

    返回 (期末总值, {周期: 期末值}, {周期: 因资金不足跳过笔数})
    """
    total_final, per_final, skipped = 0.0, {}, {}
    for p in PERIODS:
        cp = capital * weights.get(p, 0.0)
        trades = sorted(trades_by_period.get(p, []), key=lambda t: t["entry"])
        slots = max(1, math.ceil(hold_days[p] / step_days[p]))
        finals = [cp / slots] * slots
        busy_until = [None] * slots
        skip = 0
        for t in trades:
            idx = next((i for i in range(slots)
                        if busy_until[i] is None or busy_until[i] < t["entry"]), None)
            if idx is None:
                skip += 1
                continue
            finals[idx] *= (1 + t["ret_pct"] / 100.0)
            busy_until[idx] = t["exit"]
        per_final[p] = sum(finals)
        skipped[p] = skip
        total_final += per_final[p]
    return total_final, per_final, skipped


def capital_allocations(baseline, capital, hold_days, step_days):
    """多种资金配置方案对比，返回行列表（方案/权重/期末总值/总收益%/跳过）。"""
    periods_map = baseline.get("periods") or {}
    trades_by_period = {p: periods_map.get(p, {}).get("trades", [])
                        for p in PERIODS}
    excess = {p: (periods_map.get(p, {}).get("summary") or {}).get("excess", 0.0)
              for p in PERIODS}

    pos = {p: max(e, 0.0) for p, e in excess.items()}
    tot = sum(pos.values())
    if tot > 0:
        excess_w = {p: v / tot for p, v in pos.items()}
    else:
        excess_w = {p: 0.25 for p in PERIODS}
    best_p = max(PERIODS, key=lambda p: (excess[p],
                 (baseline["periods"][p].get("summary") or {}).get("win_rate", 0)))
    best_w = {p: (1.0 if p == best_p else 0.0) for p in PERIODS}

    variants = [("等权 25/25/25/25", {p: 0.25 for p in PERIODS}),
                ("短中线倾斜 25/50/25/0",
                 {"ultra_short": 0.25, "short": 0.50, "mid": 0.25, "long": 0.0}),
                ("超额加权", excess_w),
                (f"全押{PERIOD_NAMES[best_p]}", best_w)]
    rows = []
    for name, w in variants:
        final, per, skipped = simulate_capital(trades_by_period, capital, w,
                                               hold_days, step_days)
        w_str = "/".join(f"{w[p]*100:.0f}" for p in PERIODS)
        skip_n = sum(skipped.values())
        rows.append((name, w_str, final, (final / capital - 1) * 100, skip_n))
    return rows, excess


def split_window(data, start, end, is_ratio=0.7):
    """按交易日切 IS/OOS，返回 (is_start, is_end, oos_start)。"""
    calendar = data["calendar"]
    days = calendar[(calendar >= pd.Timestamp(start)) &
                    (calendar <= pd.Timestamp(end))].tolist()
    n_is = max(1, int(len(days) * is_ratio))
    is_end = str(days[n_is - 1].date())
    oos_start = str(days[n_is].date()) if n_is < len(days) else None
    return start, is_end, oos_start


def fit_period(data, cache, start, is_end, oos_start, period):
    """对单周期做 hold×step 网格拟合，IS 寻优 + OOS 验证。

    返回 (best_params, is_res, oos_res, default_is, default_oos, adopted, note)
    """
    def sim(hold, step, s, e):
        hd = dict(HOLD_DAYS)
        sd = dict(STEP_DAYS)
        hd[period] = hold
        sd[period] = step
        r = simulate_trades(data, cache, s, e, hold_days=hd, step_days=sd)
        pdata = r["periods"].get(period, {})
        return pdata.get("summary"), pdata.get("trades", [])

    default_is, _ = sim(HOLD_DAYS[period], STEP_DAYS[period], start, is_end)
    default_oos, _ = (sim(HOLD_DAYS[period], STEP_DAYS[period], oos_start, None)
                      if oos_start else (None, []))

    best = None
    min_trades = MIN_IS_TRADES[period]
    for hold in FIT_HOLD[period]:
        for step in FIT_STEP[period]:
            s, trades = sim(hold, step, start, is_end)
            if not s or s["n"] < min_trades:
                continue
            if best is None or (s["excess"], s["win_rate"]) > \
                    (best[2]["excess"], best[2]["win_rate"]):
                best = (hold, step, s, trades)
    if best is None:
        return None, None, None, default_is, default_oos, False, \
            f"IS 成交<{min_trades}笔，不参与寻优，保持默认"

    hold, step, is_res, _ = best
    oos_res, _ = (sim(hold, step, oos_start, None) if oos_start else (None, []))

    adopted, note = False, "保持默认"
    if oos_start and oos_res and oos_res["n"] >= 3:
        if is_res["excess"] > 0:
            ok = (oos_res["excess"] > 0 and
                  oos_res["excess"] >= 0.5 * is_res["excess"])
        else:
            # IS 本身无超额：仅当 OOS 明显好于默认时才采纳
            ok = oos_res["excess"] > (default_oos or {}).get("excess", -99)
        if ok:
            adopted = True
            note = "OOS 验证通过，采纳"
        else:
            note = "OOS 不达标（疑似过拟合），保持默认"
    elif not oos_start:
        note = "窗口过短无法切 OOS，仅 IS 参考"
    return (hold, step), is_res, oos_res, default_is, default_oos, adopted, note


def fmt_s(s):
    if not s:
        return ["—"] * 6
    return [str(s["n"]), f"{s['win_rate']}", f"{s['avg_ret']:+.2f}",
            f"{s['total_ret']:+.1f}", f"{s['excess']:+.2f}",
            f"{s.get('profit_factor', '—')}"]


PARAMS_HISTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "params_history.json")


def record_param_decision(hold, step, window, source, reason,
                          metrics=None, report=None):
    """向 params_history.json 追加一条参数决策记录（改动参数前的快照+影响因素）。

    applied_at=None 表示仅为拟合提案；真正把参数写入 backtest_selection.py
    后应手动更新 applied_at / version / current_version。
    """
    import json
    try:
        with open(PARAMS_HISTORY, encoding="utf-8") as f:
            hist = json.load(f)
    except (OSError, ValueError):
        hist = {"description": "HOLD_DAYS/STEP_DAYS 参数版本历史", "versions": []}
    hist["versions"].append({
        "version": f"proposal-{datetime.now():%Y%m%d_%H%M}",
        "applied_at": None,
        "window": window,
        "hold_days": dict(hold), "step_days": dict(step),
        "source": source, "reason": reason,
        "metrics": metrics or {}, "report": report,
    })
    with open(PARAMS_HISTORY, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=2)
    print(f"[快照] 参数决策已记录 → {PARAMS_HISTORY}")


def write_report(path, window, results, analyses, fit_rows, recommended,
                 capital_info=None):
    L = []
    L.append(f"# 自动回测 + 拟合报告")
    L.append("")
    L.append(f"- 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    L.append(f"- 窗口: {window[0]} ~ {window[1]}")
    L.append(f"- 股票池: 龙头股约 100 只（hot_sector_config），基准=上证指数，成本 0.15%/笔")
    L.append("")
    L.append("## 一、基线与消融")
    L.append("")
    L.append("| 变体 | 笔数 | 胜率% | 平均% | 累计% | 超额% | Guard |")
    L.append("|------|------|-------|-------|-------|-------|-------|")
    for name, r in results.items():
        t = r.get("total")
        guard = (f"强平{r['guard_exits']}/拦截{r['guard_blocked']}"
                 if r["use_guard"] else "关")
        if t:
            L.append(f"| {name} | {t['n']} | {t['win_rate']} | {t['avg_ret']:+.2f} "
                     f"| {t['total_ret']:+.1f} | {t['excess']:+.2f} | {guard} |")
        else:
            L.append(f"| {name} | 0 | — | — | — | — | {guard} |")
    L.append("")
    L.append("## 二、分周期分析（基线）")
    L.append("")
    L.append("| 周期 | 笔数 | 胜率% | 平均% | 累计% | 超额% | 盈亏比 | 最大连亏 | 最佳 | 最差 |")
    L.append("|------|------|-------|-------|-------|-------|--------|----------|------|------|")
    for p in PERIODS:
        s = analyses.get(p) or {}
        if not s:
            L.append(f"| {PERIOD_NAMES[p]} | 0 | — | — | — | — | — | — | — | — |")
            continue
        L.append(f"| {PERIOD_NAMES[p]} | {s['n']} | {s['win_rate']} | {s['avg_ret']:+.2f} "
                 f"| {s['total_ret']:+.1f} | {s['excess']:+.2f} | {s.get('profit_factor','—')} "
                 f"| {s.get('max_consec_loss','—')} | {s.get('best','—')} | {s.get('worst','—')} |")
    L.append("")
    L.append("## 三、参数拟合（持有天数 × 采样步长）")
    L.append("")
    L.append("IS=窗口前70%交易日寻优，OOS=后30%验证；OOS 超额需>0且≥IS一半才采纳。")
    L.append("")
    L.append("| 周期 | 默认(hold/step) | IS超额% | 最佳(hold/step) | IS超额% | OOS超额% | 采纳 | 说明 |")
    L.append("|------|-----------------|---------|-----------------|---------|----------|------|------|")
    for row in fit_rows:
        L.append("| " + " | ".join(str(x) for x in row) + " |")
    L.append("")
    L.append("## 四、推荐参数")
    L.append("")
    if recommended:
        L.append("```python")
        L.append("HOLD_DAYS = " + repr(recommended["hold"]))
        L.append("STEP_DAYS = " + repr(recommended["step"]))
        L.append("```")
        L.append("")
        L.append("将上述参数替换 `backtest_selection.py` 中的常量后重跑基线验证。")
    else:
        L.append("无周期通过 OOS 验证，维持默认参数。")
    L.append("")
    if capital_info:
        capital, cap_rows, cap_params = capital_info
        L.append(f"## 五、资金配置模拟（本金 {capital/10000:.0f} 万，分槽复利）")
        L.append("")
        L.append(f"每周期资金按 ceil(hold/step) 个仓位槽拆分（参数: {cap_params}），"
                 "入场时槽被占用则放弃该笔；各方案对比：")
        L.append("")
        L.append("| 方案 | 权重(超短/短/中/长)% | 期末总值 | 总收益% | 资金不足跳过 |")
        L.append("|------|----------------------|----------|---------|--------------|")
        best_row = None
        for name, w_str, final, ret, skip_n in cap_rows:
            L.append(f"| {name} | {w_str} | {final:,.0f} | {ret:+.2f} | {skip_n} |")
            if best_row is None or final > best_row[2]:
                best_row = (name, w_str, final, ret, skip_n)
        L.append("")
        L.append(f"**最佳方案: {best_row[0]}，{capital/10000:.0f}万 → "
                 f"{best_row[2]:,.0f}（{best_row[3]:+.2f}%）**")
        L.append("")
        L.append("- 注意：分槽模拟假设闲置资金不留存收益；「全押」类方案为理论上限，"
                 "未考虑单周期样本波动与容量限制，仅供参考。")
        L.append("")
    L.append("## 六、注意")
    L.append("")
    L.append("- 拟合仅覆盖持有天数/采样步长（离场时机类参数）；选股阈值类参数拟合需重跑选股，未纳入。")
    L.append("- 单周期拟合时其余周期保持默认参数，跨周期去重的交互影响忽略。")
    L.append("- 样本量有限（约百只龙头股、数月窗口），OOS 通过也不代表稳定期望，建议滚动窗口复核。")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print(f"[报告] {path}")


def run_fit(start=None, end=None, skip_fit=False, refresh=False,
            capital=1_000_000):
    """拟合主流程（供 CLI 与 smalltools/auto_cloud_pipeline 复用）。

    Returns:
        dict: {start, end, results, analyses, fit_rows, recommended|None,
               report, capital_info}
    """
    data = load_backtest_data()
    if "error" in data:
        raise RuntimeError(data["error"])
    end = end or data["end"]
    start = start or str((pd.Timestamp(end) - pd.DateOffset(months=3)).date())

    cache = ensure_signal_cache(data, start, end, refresh=refresh)
    results = auto_backtest(data, cache, start, end)

    baseline = results["基线(全开)"]
    analyses = {p: extended_summary((baseline.get("periods") or {})
                                     .get(p, {}).get("trades", []))
                for p in PERIODS}

    fit_rows, recommended = [], None
    if not skip_fit:
        is_start, is_end, oos_start = split_window(data, start, end)
        print(f"[拟合] IS {is_start}~{is_end} | OOS {oos_start or '无'}~{end}")
        rec_hold, rec_step = dict(HOLD_DAYS), dict(STEP_DAYS)
        any_adopted = False
        for p in PERIODS:
            best, is_res, oos_res, d_is, d_oos, adopted, note = fit_period(
                data, cache, is_start, is_end, oos_start, p)
            d_str = f"{HOLD_DAYS[p]}/{STEP_DAYS[p]}"
            if best is None:
                fit_rows.append([PERIOD_NAMES[p], d_str,
                                 (d_is or {}).get("excess", "—"), "—", "—", "—",
                                 "否", note])
                print(f"[拟合] {PERIOD_NAMES[p]}: 跳过（{note}）")
                continue
            b_str = f"{best[0]}/{best[1]}"
            fit_rows.append([
                PERIOD_NAMES[p], d_str, f"{d_is['excess']:+.2f}",
                b_str + ("*" if adopted else ""), f"{is_res['excess']:+.2f}",
                f"{oos_res['excess']:+.2f}" if oos_res else "—",
                "是" if adopted else "否", note,
            ])
            print(f"[拟合] {PERIOD_NAMES[p]}: 默认{d_str} IS超额{d_is['excess']:+.2f}% → "
                  f"最佳{b_str} IS{is_res['excess']:+.2f}% "
                  f"OOS{(oos_res or {}).get('excess', 0):+.2f}% [{note}]")
            if adopted:
                rec_hold[p], rec_step[p] = best
                any_adopted = True
        if any_adopted:
            recommended = {"hold": rec_hold, "step": rec_step}
            record_param_decision(
                rec_hold, rec_step, f"{is_start} ~ {end}",
                "auto_fit_backtest.py 网格拟合(IS70/OOS30)",
                "；".join(f"{r[0]} {r[1]}→{r[3]} OOS{r[5]} {r[7]}"
                          for r in fit_rows if r[6] == "是"),
                metrics={f"{r[0]}": f"IS{r[4]} OOS{r[5]}" for r in fit_rows},
                report=None)

    capital_info = None
    if capital > 0:
        if recommended:
            cap_src = simulate_trades(data, cache, start, end,
                                      hold_days=recommended["hold"],
                                      step_days=recommended["step"])
            cap_hold, cap_step = recommended["hold"], recommended["step"]
            tag = "拟合推荐参数"
        else:
            cap_src, cap_hold, cap_step = baseline, dict(HOLD_DAYS), dict(STEP_DAYS)
            tag = "默认参数"
        cap_rows, _ = capital_allocations(cap_src, capital, cap_hold, cap_step)
        capital_info = (capital, cap_rows, tag)
        best = max(cap_rows, key=lambda x: x[2])
        print(f"[资金] {tag} 最佳配置「{best[0]}」: "
              f"{capital:,.0f} → {best[2]:,.0f} ({best[3]:+.2f}%)")

    os.makedirs(LOG_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    report = os.path.join(LOG_DIR, f"auto_fit_report_{ts}.md")
    write_report(report, (start, end), results, analyses, fit_rows, recommended,
                 capital_info)

    # 控制台总结
    t = baseline.get("total")
    print("\n" + "=" * 60)
    if t:
        print(f"基线: {t['n']}笔 胜率{t['win_rate']}% 平均{t['avg_ret']:+.2f}% "
              f"超额{t['excess']:+.2f}%")
    if recommended:
        print("推荐参数:")
        print(f"  HOLD_DAYS = {recommended['hold']}")
        print(f"  STEP_DAYS = {recommended['step']}")
    else:
        print("无周期通过 OOS 验证，维持默认参数")
    print("=" * 60)

    return {"start": start, "end": end, "results": results, "analyses": analyses,
            "fit_rows": fit_rows, "recommended": recommended,
            "report": report, "capital_info": capital_info}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认最近3个月")
    ap.add_argument("--end", default=None, help="默认今天")
    ap.add_argument("--skip-fit", action="store_true", help="只做回测+分析")
    ap.add_argument("--refresh", action="store_true", help="强制重建信号缓存")
    ap.add_argument("--capital", type=float, default=1_000_000,
                    help="资金配置模拟本金（元），<=0 关闭，默认100万")
    args = ap.parse_args()
    run_fit(start=args.start, end=args.end, skip_fit=args.skip_fit,
            refresh=args.refresh, capital=args.capital)


if __name__ == "__main__":
    main()
