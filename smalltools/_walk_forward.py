# -*- coding: utf-8 -*-
"""
三年期 walk-forward 月度滚动回溯 + 拟合（2023-08-15 ~ 2026-08-15）
========================================================================
方法论（对齐 AutoQuant walk-forward + IS/OOS，无未来函数）：
- 月度窗口 [每月15日 ~ 次月15日)，共 36 个窗口
- 每个窗口：
    1) 回溯(样本外验证)：用【上个月拟合】的卖出参数，模拟本月信号完整持仓
    2) 拟合(样本内优化)：用本月(及之前)信号网格搜索最优卖出参数 → 保存，应用到下月
- 拟合数据范围（用户要求）：
    超短线 = 最近 1 个月信号；短线 = 最近 3 个月信号；中/长线 = 全部至今信号
- 增量：已跑过的窗口记录持久化在 _records/selected_YYYY-MM.json，跳过不重跑
- 选中记录持久化：每窗口记录四周期全部信号（code/name/signal_date/大盘状态）
- 中/长线每满 3 个月自动生成 hindsight 报告（实际 vs 事后最优 + 漏选归因）

产出：
- _records/selected_YYYY-MM.json  每窗口：signals/trades/params_used/fitted
- _records/summary.json           全局样本外汇总
- _records/hindsight_<季度>.json  每季度中/长线事后分析

用法：
  python _walk_forward.py             # 全量三年
  python _walk_forward.py --months 3  # 只跑前 3 个月（小规模验证）
"""
import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from backtest_guangmo import analyze_snaps, PARAMS, compute_hotness, ensure_sector_context
from _full_cycle_backtest import load_cache, market_state, simulate_trade, stats, SELL_RULES, sell_rule_for, APK_PARAMS_JSON
from _pool_filters import extra_filter
import _market_db  # noqa: E402  公共数据库：拟合参数归档

# ── 选股矩阵参数：从 backtest_params.json 的 select_params 加载（与卖出参数同款单一事实源）──
# 之前 collect_signals_window 只用硬编码 PARAMS，导致 JSON 里拟合的
# bullishConvergenceMul / bearishConvergenceMul / hotSectorRelax 等从未生效，
# 这正是「拟合没有作用 / 选股矩阵从未被真正拟合」的根因。
# 现在统一：运行时把 JSON select_params[period] 合并进 PARAMS 参与 analyze_snaps。
_SELECT_CACHE = {}


def load_select_params_from_json():
    """读取 backtest_params.json 的 select_params（牛市/熊市收敛倍率 + 热门板块松弛）。
    缺失/损坏时返回 {}，安全回退硬编码 PARAMS。"""
    try:
        with open(APK_PARAMS_JSON, "r", encoding="utf-8") as f:
            root = json.load(f)
        sp = root.get("select_params")
        if isinstance(sp, dict):
            return sp
    except Exception:
        pass
    return {}


def select_params_for(period):
    """该周期生效的选股参数：代码默认 PARAMS[period] 被 JSON select_params[period] 覆盖。"""
    if period not in _SELECT_CACHE:
        base = dict(PARAMS.get(period, {}))
        try:
            sp = load_select_params_from_json().get(period, {})
            if isinstance(sp, dict):
                base.update(sp)
        except Exception:
            pass
        _SELECT_CACHE[period] = base
    return _SELECT_CACHE[period]


def clear_select_params_cache():
    _SELECT_CACHE.clear()


def save_select_params_to_json(period, params):
    """把该周期拟合出的选股矩阵参数写回 backtest_params.json 的 select_params[period]，
    并清缓存让后续窗口的 collect_signals_window 立即生效（滚动拟合关键点）。"""
    try:
        with open(APK_PARAMS_JSON, "r", encoding="utf-8") as f:
            root = json.load(f)
        root.setdefault("select_params", {})[period].update(params)
        with open(APK_PARAMS_JSON, "w", encoding="utf-8") as f:
            json.dump(root, f, ensure_ascii=False, indent=2)
        clear_select_params_cache()
    except Exception as e:
        print(f"    [warn] 写回 select_params 失败: {e}")


# ── 选股矩阵滚动拟合（与 fit_sell 同款月度滚动）──
# 选股参数只影响「收敛阈值」这一道闸门（牛市放宽/熊市收紧/热门板块再放宽），
# 其余 12 项检查与参数无关。因此用 conv_threshold=极大值 的探针把「其余检查是否通过」
# + convergence_degree / 每日粘合度序列 / 大盘状态 / hotness 一次性算出来，
# 再对每个候选参数只重算 effective_convergence 决定该 (code,asof) 是否入选——
# 成本≈1 次全扫描/月（而非 grid×扫描），且结果与逐候选重跑 analyze_snaps 完全一致。
SELECT_FIT_DAYS = {"超短": 180, "短线": 180, "中线": 250, "长线": 365}
# 选股矩阵拟合只在子集上扫描（拟合在子集、部署在全量缓存），控运行时间
SELECT_FIT_SUBSET = 6


def _sel_trend_of(st):
    if st == "BULLISH":
        return "BULLISH"
    if st in ("BEARISH", "CRASH"):
        return "BEARISH"
    return "OSCILLATION"


def _effective_conv(sel_trend, conv_base, bull, bear, hot_relax, hotness, hot_thr):
    if sel_trend == "BULLISH":
        ec = conv_base * bull
    elif sel_trend == "BEARISH":
        ec = max(conv_base * bear, 1.0)
    else:
        ec = conv_base
    if hotness is not None and hot_relax and hotness >= hot_thr:
        ec += hot_relax
    return ec


def _probe_select(cache, all_dates, date_to_idx, period, w_start, w_end):
    """返回 in-sample 窗口内、除收敛闸门外其余检查全部通过的候选探针列表。
    元素: (code, name, asof, entry_idx, st, convergence_degree, conv_base, hotness, degree_series, required_days)"""
    p = select_params_for(period)
    conv_base = p.get("convergenceThreshold", PARAMS[period]["convergenceThreshold"])
    duration_days = p.get("convergenceDurationDays", PARAMS[period]["convergenceDurationDays"])
    duration_ratio = p.get("convergenceDurationRatio", PARAMS[period]["convergenceDurationRatio"])
    required_days = max(math.ceil(max(duration_days, 5) * duration_ratio), 1)
    p_probe = dict(p)
    p_probe["convergenceThreshold"] = 1e9   # 收敛闸门强制开启，仅验证其余检查
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    scan_dates = [d for d in all_dates if w_start <= d < w_end]
    sub_codes = list(cache.keys())[::SELECT_FIT_SUBSET]
    probes = []
    for asof in scan_dates:
        st = market_state(idx_snaps, asof, all_dates, date_to_idx)
        sel_trend = _sel_trend_of(st)
        for code in sub_codes:
            if code.startswith("sh000") or code.startswith("sz399"):
                continue
            ent = cache.get(code)
            if not ent:
                continue
            snaps = ent.get("snaps") or []
            sub = [s for s in snaps if s["date"] <= asof]
            if len(sub) < 20:
                continue
            name = ent.get("name") or code
            sub = [dict(s) for s in sub]
            sub[-1]["name"] = name
            try:
                hot = compute_hotness(sub, code=code)
                r = analyze_snaps(sub, p_probe, sel_trend, hotness=hot)
            except Exception:
                continue
            if not r.get("passed"):            # 其余检查未过 → 任何候选参数都选不中
                continue
            if not extra_filter(code, name, r, period, cache, all_dates, date_to_idx, asof):
                continue
            cd = r.get("convergenceDegree")
            ds = r.get("degreeSeries")
            if cd is None or not ds:
                continue
            probes.append((code, name, asof, date_to_idx.get(asof, 0) + 1, st,
                           cd, conv_base, hot, ds, required_days))
    return probes


def fit_select(cache, all_dates, date_to_idx, period, w_start, w_end, min_samples=8):
    """滚动拟合选股矩阵参数（大盘牛熊倍率 + 热门板块松弛）。
    返回最优参数 dict（含 bullishConvergenceMul/bearishConvergenceMul/hotSectorRelax/hotSectorThreshold）；
    若相对基线无正向增益则返回 {}（不写入，避免噪声过拟合）。"""
    probes = _probe_select(cache, all_dates, date_to_idx, period, w_start, w_end)
    if len(probes) < min_samples:
        return {}
    key = RULES_KEY[period]
    base = select_params_for(period)
    bull0 = base.get("bullishConvergenceMul", 1.0)
    bear0 = base.get("bearishConvergenceMul", 0.8)
    hot0 = base.get("hotSectorRelax", 0.0)
    hot_thr = base.get("hotSectorThreshold", 5.0)
    grid = [(b, e, h) for b in sorted({bull0, 1.3, 1.6})
                     for e in sorted({bear0, 0.7})
                     for h in sorted({hot0, 0.5, 1.0, 1.5})]

    def evaluate(bull, bear, hot):
        rets = []
        for (code, name, asof, ei, st, cd, cb, hotness, ds, rd) in probes:
            sel_trend = _sel_trend_of(st)
            ec = _effective_conv(sel_trend, cb, bull, bear, hot, hotness, hot_thr)
            if cd > ec:
                continue
            if sum(1 for d in ds if d <= ec + 0.5) < rd:   # 粘合需持续满足
                continue
            t = simulate_trade(cache, all_dates, (code, name, asof, ei, st), sell_rule_for(key, st))
            if t:
                rets.append(t["ret"])
        return stats(rets) if rets else (0, 0.0, 0.0, 0.0, 0.0, 0.0)

    dn, davg, dwr, _, _, _ = evaluate(bull0, bear0, hot0)
    best = None
    for b, e, h in grid:
        n, avg, wr, cum, pf, mdd = evaluate(b, e, h)
        if best is None or avg > best[4]:
            best = (b, e, h, n, avg, wr)
    bbest, ebest, hbest, bn, bavg, bwr = best
    if (bbest, ebest, hbest) != (bull0, bear0, hot0) and bn >= min_samples and (bavg - davg) >= 0.2:
        return {"bullishConvergenceMul": bbest, "bearishConvergenceMul": ebest,
                "hotSectorRelax": hbest, "hotSectorThreshold": hot_thr}
    return {}

# 2026-09-19 用户需求：支持「从 2008 年起」全历史回溯拟合。
# data/kline_store.json 本就含 688 只、2008-01-02 起全历史，故只需放开窗口——
# 用**环境变量**覆盖（零侵入、不动 CLI 语义、默认行为完全不变）：
#     WF_START=2008-08-15 WF_END=2026-08-15 python -u _walk_forward.py
_ENV_S = (os.environ.get("WF_START") or "").strip()
_ENV_E = (os.environ.get("WF_END") or "").strip()


def _env_date(s, dflt):
    try:
        y, m, d = (int(x) for x in s.split("-"))
        return date(y, m, d)
    except Exception:  # noqa: BLE001
        return dflt


START = _env_date(_ENV_S, date(2023, 8, 15))
END = _env_date(_ENV_E, date(2026, 8, 15))
MONTH_DAY = 15
RECORD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_records")

PERIODS = ["超短", "短线", "中线", "长线"]
RULES_KEY = {"超短": "超短线", "短线": "短线", "中线": "中线", "长线": "长线"}
INDEXES = ["sh000001", "sz399001", "sz399006"]
STATES = ["BULLISH", "OSCILLATION", "BEARISH", "CRASH"]

# 拟合窗口（月）：由 _refit_experiment.py 三年对比实验确定 —— 全量历史拟合最优
# （短线样本外收益 +295% vs 1/3月 +254%、胜率 42.9% vs 39.9%、参数抖动 36.6% vs 38.4%；
#  超短收益持平但抖动更低），故四周期均用全部至今信号拟合
# 可用 --fit-lookback 覆盖（如 超短:3,短线:6 / 超短:all,短线:all），None=全部
FIT_LOOKBACK = {"超短": None, "短线": None, "中线": None, "长线": None}

# 拟合网格（卖出参数）
HOLD_GRIDS = {
    "中线": dict(holds=[8, 10, 12, 15, 20], tps=[15, 20, 25], sls=[-6, -8, -10]),
    "长线": dict(holds=[15, 20, 25, 30, 40], tps=[25, 30, 40, 50], sls=[-8, -10, -12]),
}
# 2026-09-20 用户需求：按口径B「命中时点分布」扩展候选网格。
#
# 此前：NEXTDAY_GRID holds=[1,2]（**没有 3**）、STREAK_GRID mas=[5,8]（**没有 13/20**）
# ⇒ 拟合**结构性地选不到**「持 3 天」「破 13 日线」这类更优解（无论数据怎么说）。
#
# 实测依据（口径B，345 笔样本，baostock 分钟数据）：
#   T+1 命中 15.1%  →  T+1~3 命中 29.2%  →  T+1~5 命中 38.5%
# 即**空间主要在 T+3~T+5 兑现**；而旧网格最强只能"隔日卖"(maxHold=1)
# 与"破 8 日线"（T+1~T+3 正常回踩就触发），必然与信号节奏错配
# （实证：中京电子 09-08 同价 17.74，超短隔日卖 -5.69% vs 短线程持有到期 +10.77%）。
STREAK_GRID = dict(streaks=[2, 3, 4], mas=[5, 8, 13], holds=[5, 6, 8, 10])
NEXTDAY_GRID = dict(holds=[1, 2, 3])


def month_windows(cache_last=None):
    """月度窗口（每月 15 日，[15日, 次月15日)）。

    默认到 END；传入 cache_last（缓存最新交易日）且晚于 END 时，
    自动向后扩展窗口 —— 保证「默认拉取最新数据再选股」时，
    最新行情也被纳入最近一个滚动窗口。
    """
    end = END
    if cache_last:
        last15 = date(cache_last.year, cache_last.month, MONTH_DAY)
        if cache_last.day >= MONTH_DAY:  # 末端在 15 日之后 → 进入下一窗口
            ny = cache_last.year + (1 if cache_last.month == 12 else 0)
            nm = 1 if cache_last.month == 12 else cache_last.month + 1
            last15 = date(ny, nm, MONTH_DAY)
        end = max(end, last15)
    wins, cur = [], START
    while cur < end:
        ny = cur.year + (1 if cur.month == 12 else 0)
        nm = 1 if cur.month == 12 else cur.month + 1
        nxt = date(ny, nm, MONTH_DAY)
        wins.append((cur.isoformat(), nxt.isoformat()))
        cur = nxt
    return wins


def collect_signals_window(cache, all_dates, date_to_idx, period, w_start, w_end, verbose=False, params_override=None):
    """扫描 [w_start, w_end) 内的四周期选股信号。

    params_override: 拟合脚本传候选参数用；为 None 时走 select_params_for(period)
    （代码默认 + backtest_params.json select_params 合并），使线上拟合的选股矩阵真正生效。
    """
    p = params_override if params_override is not None else select_params_for(period)
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    scan_dates = [d for d in all_dates if w_start <= d < w_end]
    sigs, state_counter = [], Counter()
    for asof in scan_dates:
        st = market_state(idx_snaps, asof, all_dates, date_to_idx)
        state_counter[st] += 1
        for code, ent in cache.items():
            if code.startswith("sh000") or code.startswith("sz399"):
                continue
            snaps = ent.get("snaps") or []
            sub = [s for s in snaps if s["date"] <= asof]
            if len(sub) < 20:
                continue
            name = ent.get("name") or code
            sub = [dict(s) for s in sub]
            sub[-1]["name"] = name
            sel_trend = st if st in ("BULLISH", "BEARISH") else ("BEARISH" if st == "CRASH" else "OSCILLATION")
            try:
                hot = compute_hotness(sub, code=code)
                r = analyze_snaps(sub, p, sel_trend, hotness=hot)
                ok = bool(r.get("passed"))
            except Exception:
                continue
            if not ok:
                continue
            # 股票池/信号硬过滤（ST、主板开关、粘合持续、短线关键项、板块代理）
            if not extra_filter(code, name, r, period, cache, all_dates, date_to_idx, asof):
                continue
            sigs.append([code, name, asof, date_to_idx.get(asof, 0) + 1, st])
        if verbose and sigs and len(state_counter) and (asof == scan_dates[-1]):
            print(f"    末交易日 {asof} 大盘 {st} 累计信号 {len(sigs)}")
    return sigs, state_counter


def load_prev_fitted():
    """加载最近一个已跑窗口的 fitted，作为本窗口参数起点（增量续跑的关键）"""
    if not os.path.isdir(RECORD_DIR):
        return {}
    months = sorted(f for f in os.listdir(RECORD_DIR)
                    if f.startswith("selected_") and f.endswith(".json"))
    if not months:
        return {}
    rec = json.load(open(os.path.join(RECORD_DIR, months[-1]), encoding="utf-8"))
    return rec.get("fitted") or {}


def rule_for(period, fitted_prev, state):
    """取该周期该状态的应用规则：上月拟合优先 → 9 格矩阵（backtest_params.json）→ 代码默认"""
    if fitted_prev:
        st_rule = fitted_prev.get(period, {}).get(state)
        if isinstance(st_rule, dict) and "rule" in st_rule:
            return st_rule["rule"]
    return sell_rule_for(RULES_KEY[period], state)


def load_hist_signals(period, lookback_months=None):
    """加载历史窗口信号：lookback_months 限制最近 N 个月，None 表示全部至今"""
    if not os.path.isdir(RECORD_DIR):
        return []
    months = sorted(f for f in os.listdir(RECORD_DIR)
                    if f.startswith("selected_") and f.endswith(".json"))
    if lookback_months is not None:
        months = months[-lookback_months:]
    sigs = []
    for f in months:
        rec = json.load(open(os.path.join(RECORD_DIR, f), encoding="utf-8"))
        sigs.extend(rec.get("signals", {}).get(period, []))
    return sigs


def fit_sell(cache, all_dates, sigs, period, min_samples=3):
    """按大盘状态分组网格搜索最优卖出参数（平均收益优先、胜率次之）"""
    if not sigs:
        return {}
    by_state = defaultdict(list)
    for sig in sigs:
        by_state[sig[4]].append(sig)
    out = {}
    for st in STATES:
        sub = by_state.get(st)
        if not sub or len(sub) < min_samples:
            continue
        if period == "超短":
            cands = [dict(style="nextday", maxHold=h, tp=0.0, sl=0.0)
                     for h in NEXTDAY_GRID["holds"]]
        elif period == "短线":
            cands = [dict(style="streak", streakDays=s, maBreak=m, maxHold=h, tp=0.0, sl=0.0)
                     for s in STREAK_GRID["streaks"]
                     for m in STREAK_GRID["mas"]
                     for h in STREAK_GRID["holds"]]
        else:
            g = HOLD_GRIDS[period]
            cands = [dict(style="hold", maxHold=h, tp=tp, sl=sl, tRatio=0.4)
                     for h in g["holds"] for tp in g["tps"] for sl in g["sls"]]
        rows = []
        for rule in cands:
            rets = []
            for sig in sub:
                t = simulate_trade(cache, all_dates, tuple(sig), rule)
                if t:
                    rets.append(t["ret"])
            if not rets:
                continue
            n, avg, wr, cum, pf, mdd = stats(rets)
            rows.append((avg, wr, rule, n))
        if not rows:
            continue
        rows.sort(key=lambda r: (-r[0], -r[1]))
        best = rows[0]
        out[st] = dict(rule=best[2], avg=best[0], wr=best[1], n=best[3])
    return out


def summarize():
    print("\n" + "=" * 90)
    print("三年 walk-forward 汇总（样本外逐月滚动，固定本金口径）")
    print("=" * 90)
    if not os.path.isdir(RECORD_DIR):
        return {}
    files = sorted(f for f in os.listdir(RECORD_DIR)
                   if f.startswith("selected_") and f.endswith(".json"))
    out = {}
    for period in PERIODS:
        all_trades = []
        for f in files:
            rec = json.load(open(os.path.join(RECORD_DIR, f), encoding="utf-8"))
            all_trades.extend(rec.get("trades", {}).get(period, []))
        rets = [t["ret"] for t in all_trades]
        n, avg, wr, cum, pf, mdd = stats(rets)
        print(f"\n【{period}】样本外合计 {n} 笔 | 平均 {avg:+.2f}% 胜率 {wr:.1f}% "
              f"固定本金累计 {cum:+.2f}% 盈亏因子 {'∞' if pf == float('inf') else f'{pf:.2f}'} "
              f"最大回撤 {mdd:.2f}%")
        by_state = defaultdict(list)
        for t in all_trades:
            by_state[t["state"]].append(t["ret"])
        for st in STATES:
            sub = by_state.get(st)
            if not sub:
                continue
            sn, savg, swr, scum, spf, _ = stats(sub)
            print(f"    {st:<12} {sn} 笔  平均 {savg:+.2f}%  胜率 {swr:.1f}%  累计 {scum:+.2f}%")
        out[period] = dict(n=n, avg=avg, wr=wr, cum=cum,
                           pf=None if pf == float('inf') else pf, mdd=mdd)
    with open(os.path.join(RECORD_DIR, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=0, help="只跑前 N 个月（0=全部）")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--fit-lookback", default="",
                    help="拟合窗口覆盖，如 超短:3,短线:6；值 all/none=全部至今")
    args = ap.parse_args()

    global FIT_LOOKBACK
    if args.fit_lookback:
        for kv in args.fit_lookback.split(","):
            k, v = kv.split(":")
            if k not in FIT_LOOKBACK:
                print(f"[警告] 未知周期 {k}，忽略")
                continue
            FIT_LOOKBACK[k] = None if v.strip().lower() in ("all", "none") else int(v.strip())
        print(f"拟合窗口(月): {FIT_LOOKBACK}")

    cache = load_cache()
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    # 注入板块热度上下文（compute_hotness 优先返回个股所属行业在 asof 当日的近20日动量中位数）
    ensure_sector_context(cache, all_dates)
    print(f"缓存 {len(cache)} 只 | 交易日 {all_dates[0]} ~ {all_dates[-1]} 共 {len(all_dates)} 根")

    cache_last = date.fromisoformat(all_dates[-1])
    wins = month_windows(cache_last)
    if args.months > 0:
        wins = wins[:args.months]
    os.makedirs(RECORD_DIR, exist_ok=True)

    fitted_prev = load_prev_fitted()
    if fitted_prev:
        print("检测到历史拟合参数，将从其之后的窗口继续（增量）")

    done = 0
    for i, (ws, we) in enumerate(wins):
        tag = ws[:7]
        path = os.path.join(RECORD_DIR, f"selected_{tag}.json")
        if os.path.exists(path):
            rec = json.load(open(path, encoding="utf-8"))
            print(f"[增量跳过] {ws} ~ {we}（{tag}）")
            fitted_prev = rec.get("fitted") or fitted_prev
            done += 1
            continue
        print(f"\n{'#' * 92}\n# [{tag}] 窗口 {ws} ~ {we}  ({i + 1}/{len(wins)})\n{'#' * 92}")
        rec = {"window": [ws, we], "signals": {}, "trades": {}, "state_dist": {},
               "params_used": {}, "fitted": {}, "fitted_select": {}}
        for period in PERIODS:
            sigs, dist = collect_signals_window(cache, all_dates, date_to_idx,
                                                period, ws, we, args.verbose)
            rec["signals"][period] = sigs
            rec["state_dist"][period] = dict(dist)
            print(f"\n【{period}】信号 {len(sigs)} | 状态分布 {dict(dist)}")
            # 1) 样本外回溯：用上月拟合参数模拟完整持仓
            trades = []
            used = {}
            for sig in sigs:
                rule = rule_for(period, fitted_prev, sig[4])
                used[sig[4]] = rule
                t = simulate_trade(cache, all_dates, tuple(sig), rule)
                if t:
                    trades.append(t)
            rec["trades"][period] = trades
            rec["params_used"][period] = used
            rets = [t["ret"] for t in trades]
            n, avg, wr, cum, pf, mdd = stats(rets)
            print(f"    已实现 {n} 笔 | 平均 {avg:+.2f}% 胜率 {wr:.1f}% "
                  f"固定本金累计 {cum:+.2f}% 因子 {'∞' if pf == float('inf') else f'{pf:.2f}'}")
            # 2) 样本内拟合：窗口由 FIT_LOOKBACK 决定（可配置）
            lb = FIT_LOOKBACK[period]
            fit_sigs = load_hist_signals(period, lb) + sigs
            fitted = fit_sell(cache, all_dates, fit_sigs, period)
            rec["fitted"][period] = fitted
            brief = {st: r["rule"] for st, r in fitted.items()}
            print(f"    拟合矩阵 {json.dumps(brief, ensure_ascii=False)}")
            # 2b) 选股矩阵滚动拟合（大盘牛熊倍率 + 热门板块松弛），写回 backtest_params.json
            fw = SELECT_FIT_DAYS[period]
            fit_w_start = all_dates[max(0, len(all_dates) - 1 - fw)]
            fitted_sel = fit_select(cache, all_dates, date_to_idx, period, fit_w_start, we)
            rec["fitted_select"][period] = fitted_sel
            if fitted_sel:
                save_select_params_to_json(period, fitted_sel)
                print(f"    选股矩阵拟合 {json.dumps(fitted_sel, ensure_ascii=False)}")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=1)
        fitted_prev = rec["fitted"]
        done += 1
    print(f"\n完成 {done} 个窗口。")

    # 归档全部窗口拟合参数到公共数据库 params 表（幂等，含历史增量窗口）
    conn = _market_db.get_conn()
    archived = 0
    for fn in sorted(os.listdir(RECORD_DIR)):
        if not fn.startswith("selected_") or not fn.endswith(".json"):
            continue
        tag = fn[len("selected_"):-len(".json")]
        rec = json.load(open(os.path.join(RECORD_DIR, fn), encoding="utf-8"))
        if rec.get("fitted"):
            _market_db.save_params(
                conn, "walk_forward", tag,
                {"window": rec.get("window"), "fitted": rec["fitted"],
                 "fitted_select": rec.get("fitted_select", {}),
                 "params_used": rec.get("params_used", {})})
            archived += 1
    conn.close()
    print(f"拟合参数已归档公共数据库 params 表：{archived} 个窗口")

    summarize()


if __name__ == "__main__":
    main()
