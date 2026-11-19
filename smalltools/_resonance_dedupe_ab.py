# -*- coding: utf-8 -*-
"""同族摆动指标去重 A/B 回测（2026-11-20，参考外部文档「多指标共振买卖点体系」）。

文档核心：WR/RSI/SKDJ 底层同源，同日出信号是重复采样，应只算1路（不是3路）。
本脚本对照：
  baseline   = 现状：8信号 raw 计数，min_strong=3
  dedupe_thr2 = WR/RSI/SKDJ 同族取max（算1路）+ 阈值2（信号数系统性下降后的等效阈值）
  dedupe_thr3 = 同族去重 + 阈值3
  rsi80_veto = 现状 + RSI6>80 当日否决（文档一票否决项）

不改生产代码，纯回测对照。复用 _resonance_short_bt 的账户口径（T+1开盘买、卖共振/到期卖、winsorize 5/95）。

用法：python -u smalltools/_resonance_dedupe_ab.py
输出：data/_stats/resonance_dedupe_ab.json
"""
from __future__ import print_function
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import _kline_store as K
import _resonance_signals as S
import _resonance_short_bt as BT
import _resonance_trade as RT

OUT = os.path.join(ROOT, "data", "_stats", "resonance_dedupe_ab.json")
START = "2024-01-01"
SWING_FAMILY = {"WR", "RSI", "SKDJ"}   # 文档定义的同族摆动指标（取max）


def count_signals(sig, dedupe=False):
    """返回 {idx: 共振数}。dedupe=True 时 WR/RSI/SKDJ 三选一（同族只算1）。"""
    buy = defaultdict(int)
    if dedupe:
        # 同族：把三路在每一天的买点合并成1个"SWING"信号
        fam_days = defaultdict(set)
        for name in SWING_FAMILY:
            for i in (sig.get(name) or ([], []))[0]:
                fam_days[i].add(name)
        for i, members in fam_days.items():
            buy[i] += 1 if members else 0
        for name, (bs, ss) in sig.items():
            if name in SWING_FAMILY:
                continue
            for i in bs:
                buy[i] += 1
        return dict(buy)
    for name, (bs, ss) in sig.items():
        for i in bs:
            buy[i] += 1
    return dict(buy)


def rsi6_series(c):
    """RSI6（与 _resonance_signals._rsi 同口径）。"""
    return S._rsi(c, 6)


def run_variant(store, codes, mode_name, dedupe, threshold, rsi_veto, cache=None):
    """cache = 预计算的 {code: (full, buy_raw, buy_dedup, sell_idx, rsi)}，避免5变体重复算信号。"""
    trades = []
    for code, src in sorted(codes.items()):
        item = store.get(code) or {}
        full = [s for s in (item.get("snaps") or []) if s.get("close")]
        if len(full) < BT.MIN_BARS + 5:
            continue
        if cache is not None and code in cache:
            buy_raw, buy_dedup, sell_idx, rsi = cache[code]
            buy = buy_dedup if dedupe else buy_raw
        else:
            sig = S._signal_points(full)
            buy_raw = count_signals(sig, dedupe=False)
            buy_dedup = count_signals(sig, dedupe=True)
            sell = defaultdict(int)
            for name, (bs, ss) in sig.items():
                for i in ss:
                    sell[i] += 1
            sell_idx = sorted(i for i, v in sell.items() if v >= 3)
            rsi = rsi6_series([s["close"] for s in full])
            buy = buy_dedup if dedupe else buy_raw
        if rsi is None:
            rsi = []   # rsi_veto=False 时不用
        n = len(full)
        i = BT.MIN_BARS
        while i < n - 2:
            d = full[i]["date"]
            if d < START:
                i += 1
                continue
            if buy.get(i, 0) < threshold:
                i += 1
                continue
            if rsi is not None and i < len(rsi) and rsi[i] is not None and rsi[i] > 80:
                i += 1
                continue
            if not BT.ma_ok(full, i, 30):   # 固定 MA30 档（基线最优档）
                i += 1
                continue
            ok, entry, _ = RT.plan_entry(full, i, code)
            if not ok or entry <= 0:
                i += 1
                continue
            exit_i = next((j for j in sell_idx if i < j <= i + 10), None)
            if exit_i is not None:
                exit_px, _, real_exit = RT.plan_exit(full, i, exit_i, code, use_trailing=True)
                if not exit_px:
                    i += 1
                    continue
                exit_i = real_exit if real_exit is not None else exit_i + 1
                exit_d = full[min(exit_i, n - 1)]["date"]
            else:
                exit_i = min(i + 10, n - 1)
                exit_px = float(full[exit_i]["close"])
                exit_d = full[exit_i]["date"]
            ret = (exit_px - entry) / entry * 100.0
            trades.append(ret)
            i = max(exit_i + 1, i + 2)
    if not trades:
        return {"mode": mode_name, "n": 0}
    rets = sorted(trades)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r < 0]
    lo_q, hi_q = rets[int(len(rets) * 0.05)], rets[min(len(rets) - 1, int(len(rets) * 0.95))]
    clipped = [max(lo_q, min(hi_q, r)) for r in rets]
    return {
        "mode": mode_name,
        "threshold": threshold,
        "dedupe": dedupe,
        "rsi80_veto": rsi_veto,
        "n": len(trades),
        "win_rate": round(len(wins) * 100.0 / len(trades), 2),
        "avg_ret": round(sum(trades) / len(trades), 3),
        "median_ret": round(rets[len(rets) // 2], 3),
        "pl_ratio": round((sum(wins) / len(wins)) / (abs(sum(losses) / len(losses))), 2)
        if wins and losses else None,
        "avg_ret_clipped": round(sum(clipped) / len(clipped), 3),
    }


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-codes", type=int, default=200)
    a = ap.parse_args()
    store = K.load_store()
    all_codes = [c for c in store if len(store[c].get("snaps") or []) >= 120]
    codes = {c: "all" for c in all_codes[:a.max_codes]}
    print("预计算信号 %d 只（一次，5变体共享）…" % len(codes))
    cache = {}
    for code in codes:
        full = [s for s in (store[code].get("snaps") or []) if s.get("close")]
        sig = S._signal_points(full)
        from collections import defaultdict as _dd
        _sell = _dd(int)
        for _name, (_bs, _ss) in sig.items():
            for _i in _ss:
                _sell[_i] += 1
        cache[code] = (
            count_signals(sig, dedupe=False),
            count_signals(sig, dedupe=True),
            sorted(i for i, v in _sell.items() if v >= 3),
            rsi6_series([s["close"] for s in full]),
        )
    variants = [
        ("baseline_thr3", False, 3, False),
        ("dedupe_thr2", True, 2, False),
        ("dedupe_thr3", True, 3, False),
        ("rsi80_veto", False, 3, True),
        ("dedupe_thr2_rsi80", True, 2, True),
    ]
    results = []
    for name, dedupe, thr, rsi_veto in variants:
        r = run_variant(store, codes, name, dedupe, thr, rsi_veto, cache=cache)
        results.append(r)
        print("%-20s n=%-5d 胜率=%5.1f%% 均=%+.3f%% 稳健=%+.3f%% 盈亏比=%s" % (
            name, r["n"], r.get("win_rate", 0), r.get("avg_ret", 0),
            r.get("avg_ret_clipped", 0), r.get("pl_ratio")))
    doc = {
        "note": "参考文档同族去重(WR/RSI/SKDJ取max)+RSI6>80否决; MA30档; 2024起; T+1开盘买/卖共振或10日到期; winsorize5/95",
        "baseline_note": "baseline=现状raw计数阈值3; dedupe使信号数系统性下降,故同时测阈值2",
        "variants": results,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
