# -*- coding: utf-8 -*-
"""多周期选股 walk-forward 自测（含大盘离场保护 + 宏观板块加减分 + 跨周期去重）。

默认用「前 6 个月」数据验证选股思路：
- 每个信号日只用「截至当日」的数据跑选股（无未来函数）
- 次日开盘买入，按 AutoSellEngine 卖出信号 / 持有上限离场
- MarketGuard：大盘转弱停止开仓，恶化时强平短/中持仓（次日开盘执行）
- MacroPipeline：宏观信号 -> 板块加减分，作用于候选强度并剔除中/长线逆风板块
- select_multi：同一股票只保留最长周期通道，避免跨周期逻辑冲突
- 计入交易成本，输出胜率/平均收益，并与上证指数基准对比

用法:
    python backtest_selection.py                       # 默认前6个月
    python backtest_selection.py --start 2026-07-01
    python backtest_selection.py --no-guard            # 关闭大盘离场(消融)
    python backtest_selection.py --no-macro            # 关闭宏观加减分(消融)
"""
import os
import json
import argparse
import pandas as pd

from autoquant.data import DataFeed
from autoquant.period_selector import PeriodSelector
from autoquant.sell_engine import AutoSellEngine, PositionSnapshot
from autoquant.hot_sector_config import get_all_leaders
from autoquant.pool_source import resolve_pool, POOL_LABELS  # 2026-09-16 股票池切换
from autoquant.market_guard import MarketGuard, index_for_symbol, NORMAL, STATE_NAMES
from autoquant.macro_pipeline import MacroPipeline, MacroDataCollector

CACHE_DIR = os.path.join("data", "cache")
COST = 0.0015  # 往返成本(佣金+印花税+滑点)

# 各周期持有上限(交易日)与信号日采样步长(交易日)
# 单一事实源：优先从 APK 共享 backtest_params.json 的 meta.pc_hold/pc_step 读取
# 豆包体系(2026-08): 超短3 / 短线15 / 中线45 / 长线180；步长保持 2/5/5/10
HOLD_DAYS = {"ultra_short": 3, "short": 15, "mid": 45, "long": 180}
STEP_DAYS = {"ultra_short": 2, "short": 5, "mid": 5, "long": 10}
_APK_PARAMS_JSON = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "app", "src", "main", "assets", "backtest_params.json"))


def _load_hold_step_from_json():
    """从 backtest_params.json 的 meta.pc_hold/pc_step 读取持有上限与采样步长；
    文件缺失/损坏时回退代码默认。"""
    try:
        with open(_APK_PARAMS_JSON, "r", encoding="utf-8") as f:
            root = json.load(f)
        meta = root.get("meta") or {}
        pc_hold, pc_step = meta.get("pc_hold"), meta.get("pc_step")
        if pc_hold and pc_step:
            return ({k: int(v) for k, v in pc_hold.items()},
                    {k: int(v) for k, v in pc_step.items()})
    except (OSError, ValueError, TypeError):
        pass
    return dict(HOLD_DAYS), dict(STEP_DAYS)


HOLD_DAYS, STEP_DAYS = _load_hold_step_from_json()
# 窗口长度决定参与回测的周期（窗口太短时长线样本不足、统计无意义）
PERIOD_MIN_DAYS = {"long": 180, "mid": 60, "short": 20, "ultra_short": 0}


def periods_for_window(start, end, periods=None):
    """按回测窗口长度过滤参与周期。

    规则: <6个月不考虑长线, <2个月不考虑中线, <20天不考虑短线。
    返回 (参与周期列表, 被排除周期列表)。
    """
    days = max(0, (pd.Timestamp(end) - pd.Timestamp(start)).days)
    base = list(periods) if periods else ["ultra_short", "short", "mid", "long"]
    active = [p for p in base if days >= PERIOD_MIN_DAYS.get(p, 0)]
    return active, [p for p in base if p not in active]


# v3 采纳(2026-08-15 事后重设计): 每周期每日只买强度第一。
# 1年回测: 全候选资金+20.39% → top1 +26.39%(槽位零浪费,112笔)。
# 注意: top1 的 OOS 超额为负,集中持仓回撤风险更高。
TOP1_ONLY = True

# 指数代号 -> (缓存名, akshare 代码)
INDEX_SOURCES = {
    "SH": ("INDEX_SH", "sh000001"),
    "KC50": ("INDEX_KC50", "sh000688"),
    "CYB": ("INDEX_CYB", "sz399006"),
}


def ensure_cache():
    os.makedirs(CACHE_DIR, exist_ok=True)


def load_cached(symbol, end):
    path = os.path.join(CACHE_DIR, symbol.replace(".", "_") + ".csv")
    if os.path.exists(path):
        df = pd.read_csv(path, parse_dates=["date"])
        if not df.empty:
            age = (pd.Timestamp(end) - df["date"].iloc[-1]).days
            if age <= 4:
                return df
    return None


def save_cached(symbol, df):
    path = os.path.join(CACHE_DIR, symbol.replace(".", "_") + ".csv")
    df.to_csv(path, index=False)


def fetch_universe(symbols, start, end):
    feed = DataFeed(source="akshare")
    uni = {}
    for i, sym in enumerate(symbols):
        df = load_cached(sym, end)
        if df is None:
            df = feed.get_price(sym, start, end)
            if df is not None and not df.empty:
                save_cached(sym, df)
        if df is not None and not df.empty:
            uni[sym] = df.reset_index(drop=True)
        if (i + 1) % 10 == 0:
            print(f"  数据进度 {i + 1}/{len(symbols)}")
    return uni


def fetch_index(key, start, end):
    cache_name, ak_code = INDEX_SOURCES[key]
    df = load_cached(cache_name, end)
    if df is not None:
        return df
    try:
        import akshare as ak
        raw = ak.stock_zh_index_daily(symbol=ak_code)
        raw = raw.rename(columns=str.lower)
        raw["date"] = pd.to_datetime(raw["date"])
        df = raw[["date", "open", "high", "low", "close", "volume"]]
        df["symbol"] = cache_name
        df = df[(df["date"] >= start) & (df["date"] <= end)]
        df = df.reset_index(drop=True)
        save_cached(cache_name, df)
        return df
    except Exception as e:
        print(f"指数 {key} 获取失败:", e)
        return pd.DataFrame()


def last_row_before(df, d):
    """返回 df 中 date<=d 的最后一行位置索引，没有则 None。"""
    pos = df.index[df["date"] <= d]
    return int(pos[-1]) if len(pos) else None


def first_row_after(df, d):
    pos = df.index[df["date"] > d]
    return int(pos[0]) if len(pos) else None


def bench_return(index_df, start_d, end_d):
    win = index_df[(index_df["date"] >= start_d) & (index_df["date"] <= end_d)]
    if len(win) >= 2:
        return float(win["close"].iloc[-1] / win["close"].iloc[0] - 1.0)
    return 0.0


def load_backtest_data(fetch_start="2025-04-01", end=None, progress_cb=None):
    """加载股票池 + 指数 + Guard 面板（一次加载，多次模拟复用）。

    返回 dict: uni/indices/sh/names/sectors/guard/panel/calendar/end
    数据不足时返回 {"error": msg}
    """
    def _progress(text):
        if progress_cb is not None:
            progress_cb(text)
        print(text)

    ensure_cache()
    end_ts = pd.Timestamp(end) if end else pd.Timestamp.today()
    end = end_ts.strftime("%Y-%m-%d")
    leaders = get_all_leaders()
    names = {c: i.get("name", "") for c, i in leaders.items()}
    sectors = {c: i.get("sector", "") for c, i in leaders.items()}
    symbols = list(leaders.keys())

    _progress(f"拉取/加载 {len(symbols)} 只股票 + 3 指数 ({fetch_start} ~ {end}) ...")
    uni = fetch_universe(symbols, fetch_start, end)
    indices = {k: fetch_index(k, fetch_start, end) for k in INDEX_SOURCES}
    sh = indices.get("SH")
    _progress(f"股票池有效 {len(uni)} 只")
    if sh is None or sh.empty:
        return {"error": "无上证指数数据"}

    guard = MarketGuard()
    panel = guard.build_panel({k: df for k, df in indices.items()
                               if df is not None and not df.empty})
    calendar = pd.to_datetime(sh["date"]).sort_values().reset_index(drop=True)
    return {"uni": uni, "indices": indices, "sh": sh, "names": names,
            "sectors": sectors, "guard": guard, "panel": panel,
            "calendar": calendar, "end": end}


def precompute_signals(data, days, periods=None, use_macro=True, progress_cb=None):
    """逐交易日预计算各周期选股（未加宏观 bias、未跨周期去重），供缓存。

    返回 {"days": {date_str: {period: [(symbol, relaxed), ...]}},
          "bias": {date_str: {sector: float} | None}}
    """
    def _progress(text):
        if progress_cb is not None:
            progress_cb(text)
        print(text)

    if periods is None:
        periods = ["ultra_short", "short", "mid", "long"]
    uni, sh = data["uni"], data["sh"]
    names = data["names"]

    macro = MacroPipeline(MacroDataCollector()) if use_macro else None
    if macro is not None:
        _progress("加载宏观数据(美股/油金/KOSPI/CPI/利率)...")
        macro.load()

    picks_by_day, bias_by_day = {}, {}
    n = len(days)
    for di, d in enumerate(days):
        if di % 10 == 0:
            _progress(f"信号预计算 {di}/{n} ({d.date()})")
        dstr = str(d.date())
        bias = None
        if macro is not None:
            kc = data["indices"].get("KC50")
            excess = None
            if kc is not None and not kc.empty:
                kc5 = _ret(kc, d, 5)
                sh5 = _ret(sh, d, 5)
                if kc5 is not None and sh5 is not None:
                    excess = kc5 - sh5
            report_macro = macro.evaluate(d, kc50_excess_5d=excess)
            if report_macro.sector_bias:
                bias = report_macro.sector_bias
        uni_slice = {s: df[df["date"] <= d] for s, df in uni.items()}
        selector = PeriodSelector(names=names, index_df=sh[sh["date"] <= d])
        picks = {}
        for p in periods:
            rep = selector.select(p, universe=uni_slice)
            picks[p] = [(r.symbol, r.relaxed) for r in rep.results if not r.is_probe]
        picks_by_day[dstr] = picks
        bias_by_day[dstr] = bias
    _progress(f"信号预计算完成: {n} 个交易日")
    return {"days": picks_by_day, "bias": bias_by_day}


def simulate_trades(data, signal_cache, start, end=None, periods=None,
                    use_guard=True, use_macro=True, hold_days=None,
                    step_days=None, cost=COST, pick_rank=None,
                    strict_only=False, max_candidates=None,
                    skip_long_in_bull=None, rerank_fn=None):
    """基于预计算信号缓存的快速模拟（参数拟合用，秒级）。

    语义与 run_backtest 一致：信号日截至当日数据选股（缓存）→ 次日开盘买 →
    Guard 强平 / 持有到期 / AutoSellEngine 离场；宏观 bias 剔除中/长线逆风板块，
    跨周期去重 long>mid>short>ultra。
    返回结构与 run_backtest 相同。

    反事实实验参数：
      pick_rank         — None=取全部候选（默认行为）；整数或{周期:int}=每周期
                          每天只取第N名候选（0-based，不足则该天空选）
      strict_only       — True=只保留严选通道候选（剔除放宽通道）
      max_candidates    — None=不限；整数=每周期每天最多取前N名候选
      skip_long_in_bull — None=关闭；阈值(如0.12)=上证60日涨幅超阈值时跳过
                          长线入场（信号日可得数据，无未来函数）
      rerank_fn         — None=保持强度排序；callable(period, d_ts, candidates)
                          返回重排后的 [(symbol, relaxed), ...]（只用信号日可得数据）
    """
    hold_days = dict(HOLD_DAYS if hold_days is None else hold_days)
    step_days = dict(STEP_DAYS if step_days is None else step_days)
    if pick_rank is None and TOP1_ONLY:
        pick_rank = 0  # v3: 每周期每日只买强度第一
    if periods is None:
        periods = ["ultra_short", "short", "mid", "long"]

    uni, sh = data["uni"], data["sh"]
    guard, panel = data["guard"], data["panel"]
    sectors, names = data["sectors"], data["names"]
    calendar = data["calendar"]
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) if end else pd.Timestamp(data["end"])

    mask = (calendar >= start_ts) & (calendar <= end_ts)
    days = calendar[mask].tolist()
    if not days:
        return {"error": "窗口内无交易日"}
    periods, excluded_periods = periods_for_window(days[0], days[-1], periods)
    if not periods:
        return {"error": "回测窗口过短，无可用周期"}
    signal_days = {p: set(days[::step_days[p]]) for p in periods}
    picks_by_day = signal_cache["days"]
    bias_by_day = signal_cache["bias"]

    trades = []
    open_positions = []
    pending_entries = []
    empty_signals = {p: 0 for p in periods}
    guard_exits = guard_blocked = macro_hits = bull_skipped = 0

    for d in days:
        # ---------- 1) 执行今日到期的买入 ----------
        still_pending = []
        for e in pending_entries:
            if e["entry_date"] != d:
                still_pending.append(e)
                continue
            df = uni.get(e["symbol"])
            if df is None:
                continue
            row = df.index[df["date"] == d]
            if len(row) == 0:
                continue  # 停牌
            if any(p["symbol"] == e["symbol"] for p in open_positions):
                continue
            idx = int(row[0])
            open_positions.append({
                "symbol": e["symbol"], "period": e["period"], "relaxed": e["relaxed"],
                "entry_date": d, "entry_idx": idx,
                "entry_price": float(df["open"].iloc[idx]),
            })
        pending_entries = still_pending

        # ---------- 2) 评估持仓离场 ----------
        kept = []
        for pos in open_positions:
            sym, period = pos["symbol"], pos["period"]
            df = uni[sym]
            i_last = last_row_before(df, d)
            if i_last is None or i_last < pos["entry_idx"]:
                kept.append(pos)
                continue
            window = df.iloc[: i_last + 1]
            hd = i_last - pos["entry_idx"]
            exit_price = None
            reason = None

            gstate = guard.state_for(panel, sym, d) if use_guard else NORMAL
            if guard.force_exit(gstate, period):
                nxt = first_row_after(df, d)
                if nxt is not None:
                    exit_price = float(df["open"].iloc[nxt])
                    exit_date = df["date"].iloc[nxt]
                    reason = "大盘转弱"
                else:
                    exit_price = float(df["close"].iloc[i_last])
                    exit_date = d
                    reason = "大盘转弱(末日)"
                guard_exits += 1
            elif hd >= hold_days[period] - 1:
                exit_price = float(df["close"].iloc[i_last])
                exit_date = d
                reason = "持有到期"
            else:
                engine = AutoSellEngine(period)
                snap = PositionSnapshot(symbol=sym, avg_cost=pos["entry_price"],
                                        quantity=100, holding_days=hd)
                decision = engine.evaluate(snap, window)
                if decision.action == "SELL":
                    exit_price = float(df["close"].iloc[i_last])
                    exit_date = d
                    reason = decision.rule

            if exit_price is not None:
                ret = exit_price / pos["entry_price"] - 1.0 - cost
                bench = bench_return(sh, pos["entry_date"], exit_date)
                trades.append({
                    "period": period, "symbol": sym, "name": names.get(sym, ""),
                    "entry": pos["entry_date"].date(), "exit": pd.Timestamp(exit_date).date(),
                    "days": hd + 1, "reason": reason,
                    "channel": "放宽" if pos["relaxed"] else "严选",
                    "ret_pct": round(ret * 100, 2), "bench_pct": round(bench * 100, 2),
                })
            else:
                kept.append(pos)
        open_positions = kept

        # ---------- 3) 信号日：从缓存取选股，bias 过滤 + 去重 ----------
        active = [p for p in periods if d in signal_days[p]]
        if not active:
            continue
        dstr = str(d.date())
        raw = picks_by_day.get(dstr, {})
        bias = bias_by_day.get(dstr) if use_macro else None
        if bias:
            macro_hits += 1
        filtered = {}
        for p in active:
            lst = raw.get(p, [])
            if bias and p in ("mid", "long"):
                lst = [it for it in lst
                       if bias.get(sectors.get(it[0], ""), 0.0) > -15]
            if rerank_fn is not None and lst:
                lst = rerank_fn(p, d, lst)
            if strict_only:
                lst = [it for it in lst if not it[1]]
            if pick_rank is not None:
                rank = (pick_rank.get(p) if isinstance(pick_rank, dict)
                        else pick_rank)
                if rank is not None:
                    lst = lst[rank:rank + 1]
            if max_candidates is not None:
                lst = lst[:max_candidates]
            filtered[p] = lst
        # 跨周期去重：长周期优先占用
        taken = set()
        picks = {}
        for p in ("long", "mid", "short", "ultra_short"):
            if p not in filtered:
                continue
            kk = []
            for sym, rel in filtered[p]:
                if sym in taken:
                    continue
                taken.add(sym)
                kk.append((sym, rel))
            picks[p] = kk

        nxt_days = calendar[calendar > d]
        entry_date = nxt_days.iloc[0] if len(nxt_days) else None
        bull60 = None
        if (skip_long_in_bull is not None and "long" in active
                and picks.get("long")):
            i_sh = last_row_before(sh, d)
            if i_sh is not None and i_sh >= 60:
                bull60 = (float(sh["close"].iloc[i_sh])
                          / float(sh["close"].iloc[i_sh - 60]) - 1)
        for p in active:
            if not picks[p]:
                empty_signals[p] += 1
            for sym, rel in picks[p]:
                if entry_date is None:
                    break
                if (p == "long" and bull60 is not None
                        and bull60 > skip_long_in_bull):
                    bull_skipped += 1
                    continue
                if use_guard:
                    gs = guard.state_for(panel, sym, d)
                    if not guard.allows_new_entry(gs, p):
                        guard_blocked += 1
                        continue
                pending_entries.append({
                    "symbol": sym, "period": p, "relaxed": rel,
                    "entry_date": entry_date,
                })

    result = {
        "start": str(days[0].date()), "end": str(days[-1].date()),
        "use_guard": use_guard, "use_macro": use_macro,
        "guard_exits": guard_exits, "guard_blocked": guard_blocked,
        "macro_hits": macro_hits, "bull_skipped": bull_skipped,
        "periods": {}, "all_trades": [],
        "excluded_periods": excluded_periods,
    }
    all_trades = []
    for p in periods:
        pt = [t for t in trades if t["period"] == p]
        result["periods"][p] = {
            "n_signals": len([d for d in days if d in signal_days[p]]),
            "empty": empty_signals[p],
            "summary": summarize(pt),
            "trades": pt,
        }
        all_trades.extend(pt)
    result["total"] = summarize(all_trades)
    result["all_trades"] = all_trades
    return result


def run_backtest(start=None, end=None, periods=None, use_guard=True,
                 use_macro=True, progress_cb=None, hold_days=None, step_days=None,
                 pool_source="leaders"):
    """执行四周期 walk-forward 回测，返回结构化结果 dict。

    参数:
        start: 回测窗口起始日(字符串)，None=前6个月
        end: 回测窗口结束日(字符串)，None=今天
        periods: 周期列表，None=全部四周期
        use_guard: 是否启用大盘离场保护
        use_macro: 是否启用宏观板块加减分
        progress_cb: 进度回调 progress_cb(text)
        pool_source: 股票池来源（2026-09-16 新增）
            "leaders" (默认)：旧 hot_sector_config 硬编码 ETF 重仓+机构池（~291 只主板龙头）
            "cybc"   ：新 _cybc_pool.json 双创核心池（~433 只双创主板）
            "union"  ：两者去重并集
    返回:
        {"start","end","use_guard","use_macro","guard_exits","guard_blocked",
         "macro_hits","periods": {p: {"n_signals","empty","summary","trades"}},
         "total","all_trades", "pool_source"}
        数据不足时返回 {"error": msg}
    """
    hold_days = dict(HOLD_DAYS if hold_days is None else hold_days)
    step_days = dict(STEP_DAYS if step_days is None else step_days)

    def _progress(text):
        if progress_cb is not None:
            progress_cb(text)
        print(text)

    ensure_cache()
    end_ts = pd.Timestamp(end) if end else pd.Timestamp.today()
    end = end_ts.strftime("%Y-%m-%d")
    start_ts = pd.Timestamp(start) if start else (end_ts - pd.DateOffset(months=6))
    fetch_start = "2025-04-01"  # 预留 MA250 回望

    # 股票池来源切换（2026-09-16）：默认 leaders 向后兼容；
    # 切换时 leaders 元数据用 get_all_leaders，缺失的从 hot_sector 补。
    pool_info = resolve_pool(pool_source)         # {code: {name, sector, sub_sector}}
    names = {c: i.get("name", "") for c, i in pool_info.items()}
    sectors = {c: i.get("sector", "") for c, i in pool_info.items()}
    symbols = list(pool_info.keys())
    _progress(f"拉取/加载 {len(symbols)} 只股票 + 3 指数 ({fetch_start} ~ {end}) ...")
    uni = fetch_universe(symbols, fetch_start, end)
    indices = {k: fetch_index(k, fetch_start, end) for k in INDEX_SOURCES}
    sh = indices.get("SH")
    _progress(f"股票池有效 {len(uni)} 只")
    if sh is None or sh.empty:
        return {"error": "无上证指数数据"}

    calendar = pd.to_datetime(sh["date"]).sort_values().reset_index(drop=True)
    if periods is None:
        periods = ["ultra_short", "short", "mid", "long"]

    # 大盘离场状态面板
    guard = MarketGuard()
    panel = guard.build_panel({k: df for k, df in indices.items() if df is not None and not df.empty})

    # 宏观 pipeline（容错，失败自动降级）
    macro = None if not use_macro else MacroPipeline(MacroDataCollector())
    if macro is not None:
        _progress("加载宏观数据(美股/油金/KOSPI/CPI/利率)...")
        macro.load()

    mask = (calendar >= start_ts) & (calendar <= end_ts)
    days = calendar[mask].tolist()
    if not days:
        return {"error": "窗口内无交易日"}
    periods, excluded = periods_for_window(days[0], days[-1], periods)
    if excluded:
        _names = {"ultra_short": "超短", "short": "短线",
                  "mid": "中线", "long": "长线"}
        _progress("窗口<门槛，自动排除周期: " +
                  "/".join(_names.get(p, p) for p in excluded))
    if not periods:
        return {"error": "回测窗口过短，无可用周期"}

    # 各周期信号日
    signal_days = {p: set(days[::step_days[p]]) for p in periods}

    trades = []
    open_positions = []   # 持仓
    pending_entries = []  # 待次日开盘买入
    empty_signals = {p: 0 for p in periods}
    guard_exits = 0
    guard_blocked = 0
    macro_hits = 0
    total_days = len(days)

    for di, d in enumerate(days):
        if di % 20 == 0:
            _progress(f"回测进度 {di}/{total_days} ({d.date()}) 成交{len(trades)}笔")
        # ---------- 1) 执行今日到期的买入（昨日信号，今日开盘） ----------
        still_pending = []
        for e in pending_entries:
            if e["entry_date"] != d:
                still_pending.append(e)
                continue
            df = uni.get(e["symbol"])
            if df is None:
                continue
            row = df.index[df["date"] == d]
            if len(row) == 0:
                continue  # 停牌
            # 持仓去重：同一股票已有持仓不再重复买入
            if any(p["symbol"] == e["symbol"] for p in open_positions):
                continue
            idx = int(row[0])
            open_positions.append({
                "symbol": e["symbol"], "period": e["period"], "relaxed": e["relaxed"],
                "entry_date": d, "entry_idx": idx,
                "entry_price": float(df["open"].iloc[idx]),
            })
        pending_entries = still_pending

        # ---------- 2) 评估持仓离场（截至今日收盘） ----------
        kept = []
        for pos in open_positions:
            sym, period = pos["symbol"], pos["period"]
            df = uni[sym]
            i_last = last_row_before(df, d)
            if i_last is None or i_last < pos["entry_idx"]:
                kept.append(pos)
                continue
            window = df.iloc[: i_last + 1]
            holding_days = i_last - pos["entry_idx"]
            exit_price = None
            reason = None

            # 大盘恶化强平（次日开盘）
            gstate = guard.state_for(panel, sym, d) if use_guard else NORMAL
            if guard.force_exit(gstate, period):
                nxt = first_row_after(df, d)
                if nxt is not None:
                    exit_price = float(df["open"].iloc[nxt])
                    exit_date = df["date"].iloc[nxt]
                    reason = "大盘转弱"
                    guard_exits += 1
                else:
                    exit_price = float(df["close"].iloc[i_last])
                    exit_date = d
                    reason = "大盘转弱(末日)"
                    guard_exits += 1
            elif holding_days >= hold_days[period] - 1:
                exit_price = float(df["close"].iloc[i_last])
                exit_date = d
                reason = "持有到期"
            else:
                engine = AutoSellEngine(period)
                snap = PositionSnapshot(symbol=sym, avg_cost=pos["entry_price"],
                                        quantity=100, holding_days=holding_days)
                decision = engine.evaluate(snap, window)
                if decision.action == "SELL":
                    exit_price = float(df["close"].iloc[i_last])
                    exit_date = d
                    reason = decision.rule

            if exit_price is not None:
                ret = exit_price / pos["entry_price"] - 1.0 - COST
                bench = bench_return(sh, pos["entry_date"], exit_date)
                trades.append({
                    "period": period, "symbol": sym, "name": names.get(sym, ""),
                    "entry": pos["entry_date"].date(), "exit": pd.Timestamp(exit_date).date(),
                    "days": holding_days + 1, "reason": reason,
                    "channel": "放宽" if pos["relaxed"] else "严选",
                    "ret_pct": round(ret * 100, 2), "bench_pct": round(bench * 100, 2),
                })
            else:
                kept.append(pos)
        open_positions = kept

        # ---------- 3) 信号日选股 ----------
        active = [p for p in periods if d in signal_days[p]]
        if not active:
            continue

        # 宏观板块加减分（point-in-time）
        sector_bias = None
        if macro is not None:
            kc = indices.get("KC50")
            excess = None
            if kc is not None and not kc.empty:
                kc5 = _ret(kc, d, 5)
                sh5 = _ret(sh, d, 5)
                if kc5 is not None and sh5 is not None:
                    excess = kc5 - sh5
            report_macro = macro.evaluate(d, kc50_excess_5d=excess)
            if report_macro.sector_bias:
                sector_bias = report_macro.sector_bias
                macro_hits += 1

        uni_slice = {s: df[df["date"] <= d] for s, df in uni.items()}
        selector = PeriodSelector(names=names, index_df=sh[sh["date"] <= d])
        reports = selector.select_multi(active, universe=uni_slice,
                                        sector_bias=sector_bias, sectors=sectors)

        nxt_days = calendar[calendar > d]
        entry_date = nxt_days.iloc[0] if len(nxt_days) else None
        for p in active:
            rep = reports[p]
            picks = [r for r in rep.results if not r.is_probe]
            if TOP1_ONLY:
                picks = picks[:1]  # v3: 每周期每日只买强度第一
            if not picks:
                empty_signals[p] += 1
            for r in picks:
                if entry_date is None:
                    break
                # 大盘离场：按个股所属指数判定是否允许新开仓
                if use_guard:
                    gs = guard.state_for(panel, r.symbol, d)
                    if not guard.allows_new_entry(gs, p):
                        guard_blocked += 1
                        continue
                pending_entries.append({
                    "symbol": r.symbol, "period": p, "relaxed": r.relaxed,
                    "entry_date": entry_date,
                })

    # ---------- 汇总 ----------
    result = {
        "start": str(days[0].date()), "end": str(days[-1].date()),
        "use_guard": use_guard, "use_macro": use_macro,
        "guard_exits": guard_exits, "guard_blocked": guard_blocked,
        "macro_hits": macro_hits, "periods": {}, "all_trades": [],
        "excluded_periods": excluded,
    }
    all_trades = []
    for p in periods:
        pt = [t for t in trades if t["period"] == p]
        result["periods"][p] = {
            "n_signals": len([d for d in days if d in signal_days[p]]),
            "empty": empty_signals[p],
            "summary": summarize(pt),
            "trades": pt,
        }
        all_trades.extend(pt)
    result["total"] = summarize(all_trades)
    result["all_trades"] = all_trades
    _progress(f"回测完成: {len(all_trades)} 笔")
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认前6个月")
    ap.add_argument("--periods", default="ultra_short,short,mid,long")
    ap.add_argument("--no-guard", action="store_true", help="关闭大盘离场保护(消融)")
    ap.add_argument("--no-macro", action="store_true", help="关闭宏观板块加减分(消融)")
    args = ap.parse_args()

    periods = [p.strip() for p in args.periods.split(",")]
    result = run_backtest(start=args.start, periods=periods,
                          use_guard=not args.no_guard, use_macro=not args.no_macro)
    if "error" in result:
        print(result["error"])
        return

    print("\n" + "=" * 70)
    print(f"窗口 {result['start']} ~ {result['end']} | 大盘离场:{'开' if result['use_guard'] else '关'} "
          f"| 宏观:{'开' if result['use_macro'] else '关'}")
    if result["use_guard"]:
        print(f"Guard: 强平 {result['guard_exits']} 笔 | 拦截开仓 {result['guard_blocked']} 次 "
              f"| 宏观信号命中 {result['macro_hits']} 个信号日")

    for p in periods:
        pdata = result["periods"][p]
        s = pdata["summary"]
        print(f"\n【{p}】信号日 {pdata['n_signals']} 个,空选 {pdata['empty']} 次,"
              f"成交 {len(pdata['trades'])} 笔")
        if s:
            print(f"  胜率 {s['win_rate']}% | 平均 {s['avg_ret']}% | 中位 {s['median_ret']}% "
                  f"| 累计 {s['total_ret']}%")
            print(f"  同期指数均值 {s['avg_bench']}% | 超额 {s['excess']}%")
        else:
            print("  无成交")
        for t in pdata["trades"]:
            mark = "宽" if t["channel"] == "放宽" else "  "
            print(f"    {t['entry']}买 {t['symbol']} {t['name'][:6]:<6}{mark} "
                  f"持{t['days']}天 [{t['reason']}] 收益{t['ret_pct']:+.2f}% "
                  f"(指数{t['bench_pct']:+.2f}%)")

    print("\n" + "=" * 70)
    total = result["total"]
    if total:
        print(f"总计 {total['n']} 笔 | 胜率 {total['win_rate']}% | 平均 {total['avg_ret']}% "
              f"| 超额 {total['excess']}%")
    else:
        print("全部周期均无成交")


def _ret(df, d, n):
    sub = df[df["date"] <= d]
    if len(sub) < n + 1:
        return None
    c = sub["close"].to_numpy()
    return float((c[-1] / c[-1 - n] - 1.0) * 100.0)


def summarize(trades):
    if not trades:
        return None
    df = pd.DataFrame(trades)
    n = len(df)
    wins = int((df["ret_pct"] > 0).sum())
    return {
        "n": n,
        "win_rate": round(wins / n * 100, 1),
        "avg_ret": round(df["ret_pct"].mean(), 2),
        "median_ret": round(df["ret_pct"].median(), 2),
        "total_ret": round(df["ret_pct"].sum(), 2),
        "avg_bench": round(df["bench_pct"].mean(), 2),
        "excess": round(df["ret_pct"].mean() - df["bench_pct"].mean(), 2),
    }


if __name__ == "__main__":
    main()
