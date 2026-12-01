# -*- coding: utf-8 -*-
"""
ETF 选股 walk-forward 样本外验证（2023-08-15 ~ 2026-08-15）
========================================================================
方法论（与 _walk_forward.py 完全对齐：月度滚动 IS/OOS、无未来函数）：

- 候选池：data/_etf_holdings.json 的 27 只行业/主题 ETF（与 etf_ambush 同源）。
- 筛选规则（轻量、可解释，替代 etf_ambush 的复杂因子做验证用）：
    均线多头（close>MA5>MA20）+ 近20日动量>0 + 量能温和放大(量比>1)
- 每个窗口：① 用**上月拟合**的持有天数 N 做样本外回测；
            ② 用本月(及之前)信号网格搜索最优 N（[5,10,20]）。
- 拟合按大盘状态分组（BULLISH/OSCILLATION/BEARISH/CRASH）。

产出：
- _records/etf_wf_summary.json   样本外汇总（各状态/整体）
- stdout 打印

用法：
  python _etf_walk_forward.py            # 全量
  python _etf_walk_forward.py --months 3 # 小规模验证
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _full_cycle_backtest import load_cache, market_state, simulate_trade, stats  # noqa: E402
import _kline_store  # noqa: E402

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
HOLD_GRID = [5, 10, 20]
INDEXES = ["sh000001", "sz399001", "sz399006"]
STATES = ["BULLISH", "OSCILLATION", "BEARISH", "CRASH"]
ETF_POOL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "data", "_etf_holdings.json")
ETF_KLINE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "..", "data", "_etf_kline.json")


def load_etf_store():
    """ETF 历史 K 线：优先 data/_etf_kline.json（AKShare 抓取），
    否则回落 kline_store（通常不含 ETF，会漏）。"""
    if os.path.isfile(ETF_KLINE):
        with open(ETF_KLINE, encoding="utf-8") as f:
            return json.load(f)
    store = _kline_store.load_store()
    return {c: store[c] for c in etf_universe() if c in store}


def _prefix(code):
    """补市场前缀：5/6 开头→sh，其余→sz（与 kline_store 键一致）。"""
    return ("sh" + code) if code[0] in "56" else ("sz" + code)


def etf_universe():
    """从 _etf_holdings.json 取 ETF 代码清单（带市场前缀）。"""
    if not os.path.isfile(ETF_POOL):
        return []
    try:
        d = json.load(open(ETF_POOL, encoding="utf-8"))
        return [_prefix(f["code"]) for f in (d.get("funds") or []) if f.get("code")]
    except (OSError, ValueError):
        return []


def screen_etf(snaps, asof):
    """ETF 入选筛选（截至 asof）。返回动量% 或 None。"""
    sub = [s for s in snaps if s["date"] <= asof]
    if len(sub) < 60:
        return None
    closes = [s["close"] for s in sub[-60:]]
    vols = [s["volume"] for s in sub[-60:]]
    if closes[-1] <= 0 or vols[-1] <= 0:
        return None
    ma5 = sum(closes[-5:]) / 5.0
    ma20 = sum(closes[-20:]) / 20.0
    if not (closes[-1] > ma5 > ma20):
        return None  # 均线多头
    mom = (closes[-1] / closes[-20] - 1) * 100
    if mom <= 0:
        return None  # 动量为正
    vol_r = vols[-1] / (sum(vols[-5:]) / 5.0)
    if vol_r < 1.0:
        return None  # 量能放大
    return mom


def month_windows(cache_last=None):
    end = END
    if cache_last:
        last15 = date(cache_last.year, cache_last.month, MONTH_DAY)
        if cache_last.day >= MONTH_DAY:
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


def collect_signals(cache, all_dates, date_to_idx, codes, w_start, w_end):
    sigs = []
    for asof in [d for d in all_dates if w_start <= d < w_end]:
        idx = date_to_idx.get(asof, 0)
        st = market_state({c: cache.get(c, {}).get("snaps", []) for c in INDEXES},
                          asof, all_dates, date_to_idx)
        sel_trend = st if st in ("BULLISH", "BEARISH") else ("BEARISH" if st == "CRASH" else "OSCILLATION")
        for code in codes:
            ent = cache.get(code)
            if not ent:
                continue
            mom = screen_etf(ent.get("snaps") or [], asof)
            if mom is None:
                continue
            sigs.append([code, ent.get("name") or code, asof, idx + 1, st])
    return sigs


def fit_hold(sigs, cache, all_dates, min_samples=3):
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
        best_n, best_avg = HOLD_GRID[0], -1e9
        for n in HOLD_GRID:
            rets = []
            for sig in sub:
                t = simulate_trade(cache, all_dates, tuple(sig),
                                   {"style": "hold", "maxHold": n, "tp": 0.0, "sl": 0.0, "tRatio": 0.4})
                if t:
                    rets.append(t["ret"])
            if not rets:
                continue
            avg = sum(rets) / len(rets)
            if avg > best_avg:
                best_avg, best_n = avg, n
        out[st] = {"hold": best_n, "avg": round(best_avg, 2)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=0)
    args = ap.parse_args()

    store = load_etf_store()
    # 补三大指数（market_state 需要），仅取 snaps 不占 ETF 候选
    idx_full = _kline_store.load_store()
    for ix in INDEXES:
        if ix in idx_full:
            store[ix] = idx_full[ix]
    codes = [c for c in etf_universe() if c in store]
    print("ETF 池 %d 只，历史 K 线命中 %d 只" % (len(etf_universe()), len(codes)))
    if not codes:
        print("无 ETF 数据，退出")
        return

    all_dates = sorted({d for c in codes for s in store[c].get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    cache_last = date.fromisoformat(all_dates[-1])
    wins = month_windows(cache_last)
    if args.months > 0:
        wins = wins[:args.months]
    print("交易日 %s ~ %s | 窗口 %d 个" % (all_dates[0], all_dates[-1], len(wins)))

    fitted_prev = {}
    all_trades = []
    for ws, we in wins:
        sigs = collect_signals(store, all_dates, date_to_idx, codes, ws, we)
        trades = []
        for sig in sigs:
            rule = {"style": "hold", "maxHold": (fitted_prev.get(sig[4]) or {}).get("hold", HOLD_GRID[1]),
                    "tp": 0.0, "sl": 0.0, "tRatio": 0.4}
            t = simulate_trade(store, all_dates, tuple(sig), rule)
            if t:
                trades.append(t)
        all_trades.extend(trades)
        fitted_prev = fit_hold(sigs, store, all_dates)
        print("[%s~%s] 信号 %d | 样本外 %d 笔 均 %+.2f%%" % (
            ws, we, len(sigs), len(trades),
            (sum(x["ret"] for x in trades) / len(trades) if trades else 0.0)))

    rets = [t["ret"] for t in all_trades]
    n, avg, wr, cum, pf, mdd = stats(rets)
    print("\n══════ ETF walk-forward 样本外汇总 ══════")
    print("合计 %d 笔 | 平均 %+.2f%% 胜率 %.1f%% 累计 %+.2f%% 因子 %s 最大回撤 %.2f%%" % (
        n, avg, wr, cum, ("∞" if pf == float("inf") else "%.2f" % pf), mdd))
    by_state = defaultdict(list)
    for t in all_trades:
        by_state[t["state"]].append(t["ret"])
    for st in STATES:
        sub = by_state.get(st)
        if not sub:
            continue
        sn, savg, swr, scum, spf, _ = stats(sub)
        print("  %-12s %d 笔 均 %+.2f%% 胜率 %.1f%%" % (st, sn, savg, swr))
    os.makedirs(RECORD_DIR, exist_ok=True)
    with open(os.path.join(RECORD_DIR, "etf_wf_summary.json"), "w", encoding="utf-8") as f:
        json.dump({"n": n, "avg": avg, "wr": wr, "cum": cum,
                   "pf": None if pf == float("inf") else pf, "mdd": mdd}, f,
                  ensure_ascii=False, indent=1)
    print("已写 %s" % os.path.join(RECORD_DIR, "etf_wf_summary.json"))


if __name__ == "__main__":
    main()
