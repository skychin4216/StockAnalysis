# -*- coding: utf-8 -*-
"""hindsight_agent.py — 事后诸葛亮自动化 agent：一条命令跑完
   缓存 → 归因 → 重排拟合 → 事后重设计 → 采纳决策 → 参数快照 → 汇总报告。

阶段:
 S0 数据 + 信号缓存确认（复用 auto_fit_backtest.ensure_signal_cache）
 S1 归因分析        analyze_selection.main()   → backtest_logs/analysis_1y.md
 S2 重排拟合+top1   fit_rerank.main()          → backtest_logs/rerank_fit_result.pkl
 S3 事后重设计      hindsight_design.main()    → backtest_logs/hindsight_result.pkl
 S4 采纳决策: 重排OOS关 / top1资金效率 / 防守仓权重 → params_history 快照 + 报告

用法:
 python hindsight_agent.py [--start 2025-08-15] [--end 2026-08-15]
                           [--capital 1000000] [--refresh] [--apply]
 --refresh  强制重建信号缓存
 --apply    决策通过后自动把 TOP1_ONLY 写入 backtest_selection.py（默认只记录）
"""
import argparse
import datetime as dt
import json
import os
import pickle
import re
import sys
import traceback

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtest_selection import (load_backtest_data, simulate_trades,
                                HOLD_DAYS, STEP_DAYS)
from auto_fit_backtest import ensure_signal_cache, simulate_capital

LOG_DIR = "backtest_logs"
PERIODS = ["ultra_short", "short", "mid", "long"]
W_ALLOC = {"ultra_short": .25, "short": .5, "mid": .25, "long": 0.0}


def log(msg):
    print(f"[agent] {msg}", flush=True)


def set_window(mod, start, end, capital=None):
    mod.START, mod.END = start, end
    mod.CACHE = os.path.join(LOG_DIR, f"signal_cache_{start}_{end}.pkl")
    if capital is not None and hasattr(mod, "CAPITAL"):
        mod.CAPITAL = capital


def run_stage(name, fn):
    log(f"━━ {name} 开始 ━━")
    try:
        fn()
        log(f"━━ {name} 完成 ━━")
        return True
    except Exception:
        log(f"!! {name} 失败:\n{traceback.format_exc()}")
        return False


def capital_of(data, cache, start, end, rerank_fn=None, pick_rank=None):
    r = simulate_trades(data, cache, start, end, rerank_fn=rerank_fn,
                        pick_rank=pick_rank)
    t = r.get("total") or {}
    final_v, _, sk = simulate_capital(
        {p: r["periods"][p]["trades"] for p in PERIODS},
        CAPITAL, W_ALLOC, HOLD_DAYS, STEP_DAYS)
    return {"n": t.get("n", 0), "win_rate": t.get("win_rate", 0),
            "excess": t.get("excess", 0), "final": final_v,
            "ret": (final_v / CAPITAL - 1) * 100, "skipped": sum(sk.values())}


def decide_top1(data, cache, start, end):
    """top1 vs 全候选资金效率对比（v3 采纳依据）。"""
    import backtest_selection as bs
    saved = bs.TOP1_ONLY
    try:
        bs.TOP1_ONLY = False
        c_all = capital_of(data, cache, start, end)
        bs.TOP1_ONLY = True
        c_top1 = capital_of(data, cache, start, end)
    finally:
        bs.TOP1_ONLY = saved
    adopt = c_top1["final"] > c_all["final"]
    return adopt, c_all, c_top1


def apply_top1_flag(value):
    """把 TOP1_ONLY 写入 backtest_selection.py（--apply 时）。"""
    path = "backtest_selection.py"
    src = open(path, encoding="utf-8").read()
    new = re.sub(r"TOP1_ONLY = (True|False)", f"TOP1_ONLY = {value}", src)
    if new != src:
        open(path, "w", encoding="utf-8").write(new)
        log(f"已写入 backtest_selection.py: TOP1_ONLY = {value}")
        return True
    log("TOP1_ONLY 已是目标值，无需修改")
    return False


def record_snapshot(start, end, decisions, metrics):
    path = "params_history.json"
    hist = json.load(open(path, encoding="utf-8"))
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M")
    entry = {
        "version": f"agent-{ts}",
        "applied_at": str(dt.date.today()),
        "window": f"{start} ~ {end}（hindsight_agent 自动轮）",
        "hold_days": HOLD_DAYS, "step_days": STEP_DAYS,
        "behavior": {
            "top1_only": decisions["top1"],
            "rerank": decisions["rerank"],
            "defensive_sleeve_w": decisions["sleeve_w"],
        },
        "source": "hindsight_agent.py 自动编排",
        "reason": decisions["reason"],
        "metrics": metrics,
        "report": decisions["report"],
    }
    hist["versions"].append(entry)
    json.dump(hist, open(path, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    log(f"参数快照已记录: {entry['version']}")
    return entry["version"]


def main():
    global CAPITAL
    ap = argparse.ArgumentParser()
    ap.add_argument("--end", default=str(dt.date.today()))
    ap.add_argument("--start", default=None, help="默认 end 往前一年")
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--apply", action="store_true",
                    help="决策通过后自动写回 TOP1_ONLY")
    args = ap.parse_args()

    end = args.end
    if args.start:
        start = args.start
    else:
        start = str(pd.Timestamp(end) - pd.DateOffset(years=1))[:10]
    CAPITAL = args.capital
    log(f"窗口 {start} ~ {end} | 资金 {CAPITAL:,.0f}")

    # ── S0 数据 + 缓存 ──
    data = load_backtest_data()
    if "error" in data:
        log("数据加载失败: " + data["error"])
        return 1
    cache = ensure_signal_cache(data, start, end, refresh=args.refresh)

    # ── S1~S3 各分析模块（进程内覆盖窗口常量后调用）──
    import analyze_selection, fit_rerank, hindsight_design
    stages = {}
    set_window(analyze_selection, start, end)
    stages["S1归因"] = run_stage("S1 归因分析", analyze_selection.main)
    set_window(fit_rerank, start, end, CAPITAL)
    stages["S2重排拟合"] = run_stage("S2 重排拟合", fit_rerank.main)
    set_window(hindsight_design, start, end, CAPITAL)
    stages["S3事后重设计"] = run_stage("S3 事后重设计", hindsight_design.main)

    # ── S4 采纳决策 ──
    log("━━ S4 采纳决策 ━━")
    decisions, metrics = {}, {}

    # 重排：fit_rerank 已按 OOS 关筛选，best=None 即无规则通过
    try:
        rr = pickle.load(open(os.path.join(LOG_DIR, "rerank_fit_result.pkl"),
                              "rb"))
        decisions["rerank"] = rr.get("best") or "无(维持强度排序)"
    except Exception:
        decisions["rerank"] = "无(S2失败)"

    # top1 资金效率
    adopt_top1, c_all, c_top1 = decide_top1(data, cache, start, end)
    decisions["top1"] = bool(adopt_top1)
    metrics["capital_all_candidates"] = (
        f"{c_all['n']}笔 超额{c_all['excess']:+.2f}% → {c_all['final']:,.0f} "
        f"({c_all['ret']:+.2f}%) 跳过{c_all['skipped']}")
    metrics["capital_top1"] = (
        f"{c_top1['n']}笔 超额{c_top1['excess']:+.2f}% → {c_top1['final']:,.0f} "
        f"({c_top1['ret']:+.2f}%) 跳过{c_top1['skipped']}")
    log(f"top1: {'采纳' if adopt_top1 else '拒绝'} "
        f"({c_all['ret']:+.2f}% → {c_top1['ret']:+.2f}%)")
    if args.apply and adopt_top1:
        apply_top1_flag(True)

    # 防守仓
    try:
        hs = pickle.load(open(os.path.join(LOG_DIR, "hindsight_result.pkl"),
                              "rb"))
        w, bl = hs.get("sleeve_best", (0.0, 1.0))
        decisions["sleeve_w"] = float(w)
        metrics["dividend_full_window"] = f"{hs.get('div_full', 0)*100:+.1f}%"
        metrics["hindsight_arms"] = {
            k: f"IS{v[0]:+.2f}/OOS{v[1]:+.2f}" for k, v in hs.get("arms", {}).items()}
        metrics["hindsight_upper_bound"] = hs.get("best", "—")
    except Exception:
        decisions["sleeve_w"] = 0.0

    decisions["reason"] = (
        f"自动轮决策: 重排={decisions['rerank']}; "
        f"top1={'采纳(资金效率)' if decisions['top1'] else '拒绝'}; "
        f"防守仓w={decisions['sleeve_w']}")
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M")
    report_path = os.path.join(LOG_DIR, f"hindsight_agent_report_{ts}.md")
    decisions["report"] = report_path
    ver = record_snapshot(start, end, decisions, metrics)

    # ── 汇总报告 ──
    lines = [
        f"# 事后诸葛亮 agent 报告（{start} ~ {end}）", "",
        f"- 生成时间: {dt.datetime.now():%Y-%m-%d %H:%M}",
        f"- 资金: {CAPITAL:,.0f} | 配置: 超短25/短50/中25/长0", "",
        "## 阶段状态", ""]
    for k, v in stages.items():
        lines.append(f"- {k}: {'✓' if v else '✗ 失败'}")
    lines += ["", "## 采纳决策", "",
              f"- 参数快照版本: **{ver}**",
              f"- 候选重排: {decisions['rerank']}",
              f"- TOP1_ONLY: {'采纳' if decisions['top1'] else '拒绝'}",
              f"- 防守仓权重 w: {decisions['sleeve_w']}", "",
              "## 资金对比（100万→）", "",
              f"- 全候选: {metrics['capital_all_candidates']}",
              f"- top1: {metrics['capital_top1']}", "",
              "## 事后参考（含未来信息，不可实盘）", ""]
    for k in ("hindsight_arms", "hindsight_upper_bound",
              "dividend_full_window"):
        if k in metrics:
            lines.append(f"- {k}: {metrics[k]}")
    lines += ["", "## 子报告",
              "- 归因: backtest_logs/analysis_1y.md",
              "- 重排: logs/fit_rerank2.log / backtest_logs/rerank_fit_result.pkl",
              "- 重设计: logs/hindsight.log / backtest_logs/hindsight_result.pkl"]
    open(report_path, "w", encoding="utf-8").write("\n".join(lines))
    log(f"汇总报告: {report_path}")

    log("══ 最终决策 ══")
    for k, v in decisions.items():
        if k != "reason":
            log(f"  {k}: {v}")
    return 0


CAPITAL = 1_000_000

if __name__ == "__main__":
    sys.exit(main())
