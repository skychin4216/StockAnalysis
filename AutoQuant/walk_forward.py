# -*- coding: utf-8 -*-
"""AutoQuant 滚动 walk-forward（桥接层：直接调用根 smalltools 引擎）。

设计目标：让「用户点击 AutoQuant exe 运行回溯拟合」与
「codebuddy 里 python smalltools/_walk_forward.py」得到的结果完全一致。
因此本模块不重复实现引擎，而是直接复用根目录 smalltools 的：

  - 数据源：data/kline_store.json（_full_cycle_backtest.load_cache，114 只龙头）
  - 选股：  backtest_guangmo.analyze_snaps（_walk_forward.collect_signals_window）
  - 交易：  _full_cycle_backtest.simulate_trade（连跌/破5日线/做T/止盈止损 同一套卖出规则）
  - 拟合：  _walk_forward.fit_sell（按大盘状态网格搜索卖出参数，全部至今信号）

窗口：
  - month = smalltools 月度窗口（每月15日，2023-08-15 起 36 个）——默认，与 codebuddy 完全一致
  - week  = 自然周粒度（同一引擎，供 GUI 周/月对比视图）

每窗口输出 before(默认卖出参数)/after(上窗口拟合参数) 对比，结构兼容 GUI：
  meta / windows[{window, fitted_hold, before{summary,trades,picks}, after{...}}] / aggregate

注意：本模块只在内存中累积历史信号，不写入 smalltools/_records，不污染 codebuddy 基准。

用法:
  python walk_forward.py --step month                          # 全量月度（等价 codebuddy 全量）
  python walk_forward.py --step month --start 2025-05-01       # 指定起点（前几窗口退化为默认参数）
  python walk_forward.py --step week  --start 2025-05-01       # 周粒度
  python walk_forward.py --list-only                           # 只打印窗口清单
"""
import argparse
import json
import os
import statistics
import sys
from datetime import date, timedelta
import _kline_store

HERE = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    # PyInstaller onefile：策略引擎顶层模块收集在 _MEIPASS 根
    SMALLTOOLS = HERE
else:
    SMALLTOOLS = os.path.normpath(os.path.join(HERE, "..", "smalltools"))
if SMALLTOOLS not in sys.path:
    sys.path.insert(0, SMALLTOOLS)

try:
    from _full_cycle_backtest import load_cache, simulate_trade, stats, SELL_RULES  # noqa: E402
    import _walk_forward as wf  # noqa: E402
except ImportError:  # 兜底：frozen 时若收集为 smalltools 包
    from smalltools._full_cycle_backtest import load_cache, simulate_trade, stats, SELL_RULES  # noqa: E402
    from smalltools import _walk_forward as wf  # noqa: E402

# AutoQuant 周期键 <-> smalltools 中文周期
PERIOD_MAP = [("ultra_short", "超短"), ("short", "短线"), ("mid", "中线"), ("long", "长线")]
INDEX = "sh000001"
DEFAULT_START = "2023-08-15"  # smalltools 起始窗口日
# 拟合数据范围（与 smalltools/_walk_forward.py 第 11 行的用户要求一致）：
#   超短 = 最近 1 个月信号；短线 = 最近 3 个月信号；中/长线 = 全部至今信号
# 实际拟合数据 = 最近 N 个「已持久化窗口」+ 当前窗口（即 N+1 个窗口）
LOOKBACK_WINDOWS = {"超短": 1, "短线": 3, "中线": None, "长线": None}

# ── 交易模拟 memo（纯缓存，不改 smalltools 引擎逻辑，仅提速）────────────────
# simulate_trade 是确定性函数：同一 (sig, rule) 结果恒定。全量滚动拟合时
# 各窗口反复对「全部历史信号 × 网格候选规则」模拟，缓存后总计算量从
# Σ窗口(历史×候选) 降为 全部信号×候选（约 800×60）。
_TRADE_MEMO = {}


def _memo_simulate_trade(cache, all_dates, sig, rule):
    key = (tuple(sig), tuple((k, rule[k]) for k in sorted(rule)))
    t = _TRADE_MEMO.get(key)
    if t is None:
        t = simulate_trade(cache, all_dates, sig, rule)
        _TRADE_MEMO[key] = t
    return t


# _walk_forward.py 以 from-import 方式绑定 simulate_trade，patch 其模块级引用后
# fit_sell 内部与 rule_for 之后的样本外模拟都会命中缓存（结果与原版逐笔一致）。
wf.simulate_trade = _memo_simulate_trade


def _to_jsonable(obj):
    """递归把 date/datetime/numpy 数值转 json 可序列化类型。"""
    if isinstance(obj, dict):
        return {k: _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(v) for v in obj]
    if hasattr(obj, "item"):  # numpy 标量
        return obj.item()
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return obj


def _index_ret(cache, ws, we):
    """窗口 [ws, we) 内上证指数涨跌幅%（前一日收盘为基准）。"""
    snaps = (cache.get(INDEX) or {}).get("snaps") or []
    rows = [s for s in snaps if ws <= s["date"] < we]
    if not rows:
        return 0.0
    prev = [s for s in snaps if s["date"] < ws]
    base = prev[-1]["close"] if prev else rows[0]["open"]
    if base <= 0:
        return 0.0
    return (rows[-1]["close"] / base - 1) * 100.0


def _summary(rets, index_ret):
    """与原版 stats 同口径的汇总（含 GUI 需要的 excess = 累计 - 指数）。"""
    if not rets:
        return {"n": 0, "win_rate": 0.0, "avg_ret": 0.0, "total_ret": 0.0,
                "excess": 0.0, "pf": None, "mdd": 0.0}
    n, avg, wr, cum, pf, mdd = stats(rets)
    return {"n": int(n), "win_rate": round(wr, 1), "avg_ret": round(avg, 2),
            "total_ret": round(cum, 2), "excess": round(cum - index_ret, 2),
            "pf": None if pf == float("inf") else (round(pf, 2) if pf is not None else None),
            "mdd": round(mdd, 2)}


def _window_result(trades, cache, ws, we):
    """窗口交易 → {summary, trades, picks}（GUI 兼容结构）。"""
    rets = [t["ret"] for t in trades]
    return {
        "summary": _summary(rets, _index_ret(cache, ws, we)),
        "trades": [_to_jsonable(t) for t in trades],
        "picks": {},
    }


def _make_windows(cache, step, start, end):
    """生成窗口列表 [(ws, we)]。month 对齐 smalltools 月度窗口，week 为自然周。

    起点晚于数据末端时自动回退到最近有数据的窗口，避免「窗口内无数据」。
    """
    if step == "month":
        # 默认拉取最新数据再选股：以缓存末端为准动态扩展窗口
        all_ds = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
        cache_last = date.fromisoformat(all_ds[-1]) if all_ds else None
        wins = wf.month_windows(cache_last)
        if start and start > wins[0][0]:
            wins = [w for w in wins if w[1] > start]
        if end:
            wins = [w for w in wins if w[0] < end]
        if not wins and start:
            # 起点晚于所有月度窗口：退回数据末端所在窗口
            wins = [wf.month_windows(cache_last)[-1]]
        return wins
    # week：从 start 所在周一起，每自然周 [周一, 下周一)
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    end_d = date.fromisoformat(end) if end else date.fromisoformat(all_dates[-1])
    d = date.fromisoformat(start or DEFAULT_START)
    if d >= end_d:
        d = end_d
    while d.weekday() != 0:
        d -= timedelta(days=1)
    if d >= end_d:  # end_d 恰好是周一（与回退后重合），再退一周
        d -= timedelta(days=7)
    wins = []
    while d < end_d:
        nxt = d + timedelta(days=7)
        wins.append((d.isoformat(), nxt.isoformat()))
        d = nxt
    if not wins:  # 极端兜底：至少一个窗口
        wins = [(d.isoformat(), end_d.isoformat())]
    return wins


def run_walk_forward(step="month", start=None, end=None, fit_windows=None,
                     use_guard=True, use_macro=True, progress_cb=None):
    """滚动回溯+拟合（桥接 smalltools 引擎），返回结构化 dict（可 json.dumps）。

    参数兼容旧版签名；fit_windows/use_guard/use_macro 在桥接模式下不生效
    （拟合固定为「全部至今信号」，大盘状态/卖出规则均沿用 smalltools 引擎）。
    """
    def _progress(text):
        if progress_cb is not None:
            progress_cb(text)
        print(text)

    _TRADE_MEMO.clear()  # 每次运行独立缓存（cache 内容可能变化）
    _progress("加载 smalltools K线缓存（%s）…" % _kline_store.store_path())
    cache = load_cache()
    if not cache:
        return {"error": "缓存为空，请先在 smalltools 生成 data/kline_store.json"}
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    _progress("缓存 %d 只 | 交易日 %s ~ %s 共 %d 根"
              % (len(cache), all_dates[0], all_dates[-1], len(all_dates)))

    if step == "month" and not start:
        start = DEFAULT_START
    windows = _make_windows(cache, step, start, end)
    if not windows:
        return {"error": "窗口内无数据"}
    _progress("生成 %d 个%s窗口: %s ~ %s"
              % (len(windows), "月" if step == "month" else "周", windows[0][0], windows[-1][1]))
    if fit_windows is not None:
        _progress("拟合范围：超短=最近1窗口、短线=最近3窗口、中/长=全部（与 codebuddy 一致；忽略旧参数 fit_windows=%d）" % fit_windows)
    if not (use_guard and use_macro):
        _progress("大盘状态/宏观开关已并入 smalltools 引擎，不再单独生效")

    hist_windows = {period: [] for _, period in PERIOD_MAP}  # 每周期按窗口累积信号
    fitted_prev = {}
    records = []
    for i, (ws, we) in enumerate(windows):
        _progress("窗口 %d/%d %s ~ %s" % (i + 1, len(windows), ws, we))
        rec = {"window": [ws, we], "fitted_hold": {}, "before": None, "after": None,
               "index_ret": round(_index_ret(cache, ws, we), 2)}
        cur_fitted = {}
        all_b, all_a, by_b, by_a, picks = [], [], {}, {}, {}
        for key, period in PERIOD_MAP:
            sigs, dist = wf.collect_signals_window(cache, all_dates, date_to_idx,
                                                   period, ws, we)
            n = len(sigs)
            picks[key] = n
            # before：默认卖出参数（对照）
            b_trades = []
            for sig in sigs:
                t = _memo_simulate_trade(cache, all_dates, tuple(sig),
                                         SELL_RULES[wf.RULES_KEY[period]])
                if t:
                    b_trades.append(t)
            # after：上窗口拟合参数（样本外，与 codebuddy _walk_forward 一致）
            a_trades = []
            for sig in sigs:
                rule = wf.rule_for(period, fitted_prev, sig[4])
                t = _memo_simulate_trade(cache, all_dates, tuple(sig), rule)
                if t:
                    a_trades.append(t)
            # 拟合（对齐 codebuddy _walk_forward 主循环）：
            #   fit_sigs = load_hist_signals(period, lb) + 当前窗口 sigs
            # 其中 load_hist_signals 取「已持久化窗口」中最近 lb 个（不含当前窗口），
            # 因此实际参与窗口数 = lb + 1（超短=2、短线=4、中/长=全部至今）。
            hist_windows[period].append(sigs)
            lb = LOOKBACK_WINDOWS[period]
            hist = hist_windows[period]
            pool = hist[:-1] if lb is None else hist[:-1][-lb:]
            fit_sigs = [s for win in pool for s in win] + sigs
            fitted = wf.fit_sell(cache, all_dates, fit_sigs, period)
            cur_fitted[period] = fitted
            # GUI 三维图 y 轴：各状态 maxHold 中位数
            holds = [st_r["rule"].get("maxHold", 0) for st_r in fitted.values()]
            rec["fitted_hold"][key] = int(statistics.median(holds)) if holds else 0
            all_b.extend(b_trades)
            all_a.extend(a_trades)
            by_b[key] = b_trades
            by_a[key] = a_trades
            _progress("  %s 信号 %d %s | 拟合前 %d笔 | 拟合后 %d笔"
                      % (period, n, dict(dist), len(b_trades), len(a_trades)))
        rec["before"] = _window_result(all_b, cache, ws, we)
        rec["after"] = _window_result(all_a, cache, ws, we)
        rec["before"]["picks"] = picks
        rec["after"]["picks"] = picks
        rec["before"]["by_period"] = by_b
        rec["after"]["by_period"] = by_a
        sb, sa = rec["before"]["summary"], rec["after"]["summary"]
        _progress("  合计 | 拟合前 %s | 拟合后 %s" % (_fmt(sb), _fmt(sa)))
        records.append(rec)
        fitted_prev = cur_fitted  # 本窗口拟合结果 → 下一窗口样本外

    agg_before = _aggregate(records, "before")
    agg_after = _aggregate(records, "after")
    result = {
        "meta": {"step": step, "start": windows[0][0], "end": windows[-1][1],
                 "engine": "smalltools._walk_forward", "fit_windows": None,
                 "use_guard": True, "use_macro": True, "n_windows": len(windows)},
        "windows": records,
        "aggregate": {"before": agg_before, "after": agg_after},
    }
    _progress("完成。拟合前 %s | 拟合后 %s" % (_fmt(agg_before), _fmt(agg_after)))
    return result


def export_recommended_hold(result):
    """从 walk_forward 结果提取推荐持有天数 {period_key: maxHold}。

    取最近一个「有拟合结果」的窗口（fitted_hold 非零），供云参数回流使用。
    """
    rows = result.get("windows") or []
    for row in reversed(rows):
        hold = {k: int(v) for k, v in row.get("fitted_hold", {}).items() if v}
        if hold:
            return hold, row["window"]
    return {}, (None, None)


def _fmt(s):
    if not s or not s.get("n"):
        return "0笔"
    return ("%d笔 胜率%.1f%% 均收%.2f%% 累计%.2f%% 超额%.2f%%"
            % (s["n"], s["win_rate"], s["avg_ret"], s["total_ret"], s["excess"]))


def _aggregate(records, key):
    """合并全部窗口交易重新统计（含 picks 计数）。"""
    trades = []
    picks = {}
    idx_ret = 0.0
    for r in records:
        trades.extend(r[key]["trades"])
        for p, n in r[key]["picks"].items():
            picks[p] = picks.get(p, 0) + n
        idx_ret += r.get("index_ret", 0.0)
    rets = [t["ret"] for t in trades]
    agg = _summary(rets, idx_ret)
    agg["picks"] = picks
    return agg


def main(argv=None):
    ap = argparse.ArgumentParser(description="AutoQuant 滚动 walk-forward（桥接 smalltools 引擎）")
    ap.add_argument("--step", choices=["month", "week"], default="month",
                    help="窗口粒度（默认 month = smalltools 月度窗口，结果与 codebuddy 一致）")
    ap.add_argument("--start", default=None, help="窗口起点 yyyy-mm-dd（默认 2023-08-15）")
    ap.add_argument("--end", default=None, help="窗口终点 yyyy-mm-dd（默认缓存末端）")
    ap.add_argument("--fit-windows", type=int, default=None,
                    help="兼容旧参数；桥接模式下忽略（始终全部历史拟合）")
    ap.add_argument("--no-guard", action="store_true", help="兼容旧参数；已并入 smalltools 引擎")
    ap.add_argument("--no-macro", action="store_true", help="兼容旧参数；已并入 smalltools 引擎")
    ap.add_argument("--list-only", action="store_true", help="只打印窗口清单")
    ap.add_argument("--out", default=None, help="结果 JSON 输出路径")
    args = ap.parse_args(argv)

    if args.list_only:
        cache = load_cache()
        all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
        wins = _make_windows(cache, args.step, args.start, args.end)
        for ws, we in wins:
            print("%s ~ %s" % (ws, we))
        print("共 %d 个窗口（数据 %s ~ %s）" % (len(wins), all_dates[0], all_dates[-1]))
        return 0

    result = run_walk_forward(step=args.step, start=args.start, end=args.end,
                              fit_windows=args.fit_windows,
                              use_guard=not args.no_guard,
                              use_macro=not args.no_macro)
    if "error" in result:
        print("error:", result["error"])
        return 1
    out = args.out or os.path.join(HERE, "data",
                                   "walk_forward_%s_%s.json" % (result["meta"]["step"],
                                                                result["meta"]["start"]))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(_to_jsonable(result), f, ensure_ascii=False, indent=1)
    print("已保存: %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
