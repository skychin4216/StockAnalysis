"""左侧「低点买入」短期利差概率统计（2026-10-29）

回答的问题（用户原话）：
    「今天的低点买入，未来 5 个工作日上涨 0.5% 的概率有多少？
      统计日K 高点和低点，几个交易日之间的低点和高点是否有利差。」

给出两套口径（关键：只有第二套能落地）：
    A 日内利差（理想）：t 日最低价买 → t+1..t+N 任一日最高价卖
    B 持有到收盘（可执行）：t 日最低价买 → t+N 日收盘卖
并统计「破低率 / 中位最大浮亏（MAE）」衡量抄底风险。

无未来函数
    · 买入价 = t 日 **最低价 low[t]**（理想挂单；真实成交只会更差，故本统计是上限估计）
    · 达标 = 卖出基准 ≥ low[t]*(1+x)
    · 破低 = t+1..t+N 任一日 low < low[t]；MAE = min(low) / low[t] - 1
    · 样本 = data/kline_store.json 全池（剔除指数），需 ≥60 日历史 + 后 N 日数据

分组
    全样本 / 冰点(指数当日<=-1.5%) / 双杀(指数<=-1.5% 且 个股<=-3%) /
    个股恐慌(<=-5%) / 低位(pos60<=0.20) / 连跌>=3 / 冰点+低位 / 弱势期(指数5日<=-4%) /
    本月(2026-10)

用法
    python smalltools/left_low_bt.py                 # 2015 起全样本
    python smalltools/left_low_bt.py --start 2020-01-01
    python smalltools/left_low_bt.py --json          # 机器可读
"""
from __future__ import annotations
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from datetime import datetime

import numpy as np

sys.path.insert(0, TOOLS)
from kline import kline_store as K # noqa: E402

DATA_DIR = os.path.join(_ROOT, "data")
OUT_JSON = os.path.join(DATA_DIR, "stats", "_left_low_bt.json")

WINDOWS = (1, 2, 3, 5)
THRESHOLDS = (0.5, 1.0, 2.0, 3.0)
INDEX_CODE = "sh000001"
MONTH_PREFIX = "2026-10"

GROUPS = [
    ("全样本", "base"),
    ("冰点(指数<=-1.5%)", "panic"),
    ("双杀(指数<=-1.5%+个股<=-3%)", "dual"),
    ("个股恐慌(<=-5%)", "stock"),
    ("低位(pos60<=0.20)", "low"),
    ("连跌>=3日", "streak"),
    ("冰点+低位", "panic_low"),
    ("弱势期(指数5日<=-4%)", "weak"),
    ("本月(%s)" % MONTH_PREFIX, "month"),
]


def _snaps_of(store, code):
    v = store.get(code)
    if isinstance(v, dict):
        return v.get("snaps") or []
    return v or []


def build_index_ctx(store):
    """指数日期 -> (当日涨幅%, 近5日涨幅%)"""
    snaps = _snaps_of(store, INDEX_CODE)
    if not snaps:
        return {}, {}
    dates = [x.get("date") for x in snaps]
    closes = np.array([x.get("close") or np.nan for x in snaps], dtype=float)
    chg = np.full(len(closes), np.nan)
    chg[1:] = (closes[1:] / closes[:-1] - 1.0) * 100.0
    ret5 = np.full(len(closes), np.nan)
    if len(closes) > 5:
        ret5[5:] = (closes[5:] / closes[:-5] - 1.0) * 100.0
    return ({d: chg[i] for i, d in enumerate(dates)},
            {d: ret5[i] for i, d in enumerate(dates)})


def _roll_pos(c, win=60):
    """pos60 = (收盘 - 60日最低)/(60日最高 - 60日最低)"""
    n = len(c)
    pos = np.full(n, np.nan)
    if n < win + 1:
        return pos
    sw = np.lib.stride_tricks.sliding_window_view(c, win)
    lo = sw.min(axis=1)
    hi = sw.max(axis=1)
    rng = hi - lo
    with np.errstate(invalid="ignore", divide="ignore"):
        pos[win - 1:] = np.where(rng > 0, (c[win - 1:] - lo) / rng, np.nan)
    return pos


def _fwd_extreme(arr, n, fn):
    """fwd[i] = fn(arr[i+1 .. i+n])，尾部补 nan"""
    L = len(arr)
    out = np.full(L, np.nan)
    if L <= n:
        return out
    stack = np.vstack([arr[k:L - n + k] for k in range(1, n + 1)])
    with np.errstate(invalid="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            out[:L - n] = fn(stack, axis=0)
    return out


class Acc:
    """逐组累加（中位数用抽样，避免百万级样本占内存）"""

    def __init__(self):
        self.n = 0
        self.hits = {th: {w: 0 for w in WINDOWS} for th in THRESHOLDS}
        self.breach = {w: 0 for w in WINDOWS}
        self.sum = {w: 0.0 for w in WINDOWS}
        self.sample = {w: [] for w in WINDOWS}
        self.has_breach = False

    def add(self, mask, rets, breachs=None):
        if not mask.any():
            return
        first = True
        for w in WINDOWS:
            r = rets[w][mask]
            r = r[~np.isnan(r)]
            if not r.size:
                continue
            if first:
                self.n += len(r)
                first = False
            for th in THRESHOLDS:
                self.hits[th][w] += int((r >= th).sum())
            if breachs is not None:
                self.has_breach = True
                b = breachs[w][mask]
                self.breach[w] += int(np.nansum(b))
            self.sum[w] += float(r.sum())
            if len(self.sample[w]) < 40:
                self.sample[w].append(r[:: max(1, len(r) // 20000)].copy())

    def stat(self, w):
        vals = np.concatenate(self.sample[w]) if self.sample[w] else np.array([])
        if not vals.size:
            return None
        return {
            "n": self.n,
            "median": round(float(np.median(vals)), 3),
            "p25": round(float(np.percentile(vals, 25)), 3),
            "p75": round(float(np.percentile(vals, 75)), 3),
            "mean": round(self.sum[w] / self.n, 3) if self.n else None,
            "hit": {th: round(100.0 * self.hits[th][w] / self.n, 1) for th in THRESHOLDS},
            "breach": (round(100.0 * self.breach[w] / self.n, 1)
                       if self.has_breach else None),
        }


def run(start="2015-01-01"):
    store = K.load_store()
    m_chg, m_ret5 = build_index_ctx(store)
    accA = {k: Acc() for _, k in GROUPS}   # A 日内利差（到 t+1..N 最高价）
    accB = {k: Acc() for _, k in GROUPS}   # B 持有到 t+N 收盘
    accM = {k: Acc() for _, k in GROUPS}   # MAE（最低价相对买入价）
    codes = [c for c in store.keys()
             if not (c.startswith("sh000") or c.startswith("sz399"))]
    used = 0
    for code in codes:
        snaps = _snaps_of(store, code)
        if len(snaps) < 90:
            continue
        dates = [x.get("date") for x in snaps]
        if dates[-1] < start:
            continue
        n = len(snaps)
        c = np.array([x.get("close") or np.nan for x in snaps], dtype=float)
        hi = np.array([x.get("high") or np.nan for x in snaps], dtype=float)
        lo = np.array([x.get("low") or np.nan for x in snaps], dtype=float)
        pos60 = _roll_pos(c)
        chg = np.full(n, np.nan)
        chg[1:] = (c[1:] / c[:-1] - 1.0) * 100.0
        streak = np.zeros(n)
        for i in range(1, n):
            streak[i] = streak[i - 1] + 1 if (not np.isnan(chg[i]) and chg[i] < 0) else 0
        rA, rB, rM, brk = {}, {}, {}, {}
        for w in WINDOWS:
            fmax = _fwd_extreme(hi, w, np.nanmax)
            fmin = _fwd_extreme(lo, w, np.nanmin)
            with np.errstate(invalid="ignore", divide="ignore"):
                rA[w] = (fmax / lo - 1.0) * 100.0                 # 最高价利差
                rM[w] = (fmin / lo - 1.0) * 100.0                 # 最大浮亏（负数=跌破买入价）
                fc = np.full(n, np.nan)
                fc[:n - w] = c[w:]
                rB[w] = (fc / lo - 1.0) * 100.0                   # 持到 t+N 收盘
            brk[w] = np.where(np.isnan(fmin), np.nan, (fmin < lo).astype(float))
            rA[w][-w:] = np.nan
            rB[w][-w:] = np.nan
        base = (~np.isnan(rA[5])) & (~np.isnan(pos60)) & (~np.isnan(lo)) & (lo > 0)
        if not (dates[0] < start):
            base &= np.array([d >= start for d in dates])
        if not base.any():
            continue
        used += 1
        mk_chg = np.array([m_chg.get(d, np.nan) for d in dates], dtype=float)
        mk_r5 = np.array([m_ret5.get(d, np.nan) for d in dates], dtype=float)
        masks = {
            "base": base,
            "panic": base & (mk_chg <= -1.5),
            "dual": base & (mk_chg <= -1.5) & (chg <= -3.0),
            "stock": base & (chg <= -5.0),
            "low": base & (pos60 <= 0.20),
            "streak": base & (streak >= 3),
            "panic_low": base & (mk_chg <= -1.5) & (pos60 <= 0.20),
            "weak": base & (mk_r5 <= -4.0),
            "month": base & np.array([d.startswith(MONTH_PREFIX) for d in dates]),
        }
        for _, key in GROUPS:
            mk = masks[key]
            accA[key].add(mk, rA, brk)
            accB[key].add(mk, rB)
            accM[key].add(mk, rM)
    return {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "start": start, "n_stocks": used,
            "A_intraday": {k: {w: accA[k].stat(w) for w in WINDOWS} for _, k in GROUPS},
            "B_close": {k: {w: accB[k].stat(w) for w in WINDOWS} for _, k in GROUPS},
            "MAE": {k: {w: accM[k].stat(w) for w in WINDOWS} for _, k in GROUPS}}


def _row(label, s, cols):
    if not s:
        return "%-28s %8s" % (label, "—")
    vals = [label, "%d" % s["n"]]
    for key, fmt in cols:
        v = s.get(key)
        if isinstance(v, dict):
            v = v
        vals.append("—" if v is None else (fmt % v))
    return "%-28s %8s %8s %8s %9s %9s %7s" % tuple(vals)


def print_report(res):
    print("低点买入短期利差统计 ｜ 起始 %s ｜ 股票 %d 只 ｜ 生成 %s"
          % (res["start"], res["n_stocks"], res["generated_at"]))
    print("买入价 = 当日最低价（理想挂单，实盘只会更差）")

    print("\n【A 日内利差】买在当日低点 → 未来 N 日内最高价卖")
    for w in WINDOWS:
        print("  N=%d" % w)
        print("  %-26s %8s %7s %7s %7s %9s %9s %7s"
              % ("组别", "样本n", "≥0.5%", "≥1%", "≥2%", "中位%", "均值%", "破低%"))
        for label, key in GROUPS:
            s = res["A_intraday"][key][w]
            if not s:
                continue
            print("  %-26s %8d %6.1f%% %6.1f%% %6.1f%% %9.2f %9.2f %6.1f%%"
                  % (label, s["n"], s["hit"][0.5], s["hit"][1.0], s["hit"][2.0],
                     s["median"], s["mean"], s["breach"]))

    print("\n【B 持有到第 N 日收盘】买在当日低点 → t+N 收盘卖（可执行口径）")
    for w in WINDOWS:
        print("  N=%d" % w)
        print("  %-26s %8s %7s %7s %7s %9s %9s %7s"
              % ("组别", "样本n", "≥0.5%", "≥1%", "≥2%", "中位%", "均值%", "破低%"))
        for label, key in GROUPS:
            s = res["B_close"][key][w]
            if not s:
                continue
            print("  %-26s %8d %6.1f%% %6.1f%% %6.1f%% %9.2f %9.2f %6.1f%%"
                  % (label, s["n"], s["hit"][0.5], s["hit"][1.0], s["hit"][2.0],
                     s["median"], s["mean"], s["breach"]))

    print("\n【MAE 最大浮亏】未来 N 日最低价相对买入价（越负越差）")
    for w in WINDOWS:
        print("  N=%d" % w)
        print("  %-26s %8s %9s %9s %9s" % ("组别", "样本n", "中位%", "P25%", "P75%"))
        for label, key in GROUPS:
            s = res["MAE"][key][w]
            if not s:
                continue
            print("  %-26s %8d %9.2f %9.2f %9.2f"
                  % (label, s["n"], s["median"], s["p25"], s["p75"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description="左侧低点买入 短期利差概率统计")
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = run(a.start)
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    except OSError as e:
        print("落盘失败: %s" % e)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print_report(res)
        print("\n已落盘 %s" % OUT_JSON)
    return 0


if __name__ == "__main__":
    sys.exit(main())
