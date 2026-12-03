# -*- coding: utf-8 -*-
"""共振买点「下跌趋势过滤」A/B 回测（2026-11-20）。

用户质疑：江化微/剑桥科技明明下跌趋势却出买点共振。根因 = resonance_executor.py:227-237
的 wave_allow 例外（趋势向下+共振≥3+挂单折价≥1.5% 就放行）。本脚本量化：
  all          = 所有共振买点（宽松，近似 wave_allow=on）
  not_downtrend= 排除明确下跌趋势的买点（≈关掉 wave_allow）
  uptrend_only = 只要趋势闸通过的买点（最严，MA10上行/站上）

复用 _resonance_short_bt 账户口径（T+1开盘买、卖共振/10日到期、winsorize5/95），
趋势判定用生产同款 _trend_gate.evaluate（PC 单一事实源）。
不改生产代码，纯对照。

用法：python -u smalltools/resonance/resonance_trend_filter_ab.py [--max-codes 300]
输出：data/_stats/resonance_trend_filter_ab.json
"""
from __future__ import print_function
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from kline import kline_store as K 
from resonance import resonance_signals as S 
from resonance import resonance_trade as RT 
from screen import trend_gate as T 

OUT = os.path.join(ROOT, "data", "_stats", "resonance_trend_filter_ab.json")
START = "2024-01-01"
MIN_BARS = 70


def run_variant(store, codes, mode, cache):
    trades = []
    for code in codes:
        full, buy, sell_idx = cache[code]
        n = len(full)
        i = MIN_BARS
        while i < n - 2:
            d = full[i]["date"]
            if d < START or buy.get(i, 0) < 3:
                i += 1
                continue
            # 趋势过滤（三档）
            ok_t, label, ma20_up, above = T.evaluate(full[:i + 1])
            trend_down = "下跌" in label or "破MA10" in label
            if mode == "not_downtrend" and trend_down:
                i += 1
                continue
            if mode == "uptrend_only" and not ok_t:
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
            else:
                exit_i = min(i + 10, n - 1)
                exit_px = float(full[exit_i]["close"])
            ret = (exit_px - entry) / entry * 100.0
            trades.append((ret, d, trend_down))
            i = max(exit_i + 1, i + 2)
    if not trades:
        return {"mode": mode, "n": 0}
    rets = sorted(t[0] for t in trades)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r < 0]
    lo_q, hi_q = rets[int(len(rets) * .05)], rets[min(len(rets) - 1, int(len(rets) * .95))]
    clipped = [max(lo_q, min(hi_q, r)) for r in rets]
    down_n = sum(1 for t in trades if t[2])
    return {
        "mode": mode, "n": len(trades),
        "down_trend_n": down_n,
        "down_trend_pct": round(100.0 * down_n / len(trades), 1),
        "win_rate": round(len(wins) * 100.0 / len(trades), 2),
        "avg_ret": round(sum(rets) / len(rets), 3),
        "median_ret": round(rets[len(rets) // 2], 3),
        "pl_ratio": round((sum(wins) / len(wins)) / (abs(sum(losses) / len(losses))), 2)
        if wins and losses else None,
        "avg_ret_clipped": round(sum(clipped) / len(clipped), 3),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-codes", type=int, default=300)
    a = ap.parse_args()
    store = K.load_store_sanitized()[0]
    codes = [c for c in store if len(store[c].get("snaps") or []) >= MIN_BARS + 30][:a.max_codes]
    print("预计算 %d 只…" % len(codes))
    cache = {}
    for code in codes:
        full = [s for s in (store[code].get("snaps") or []) if s.get("close")]
        sig = S._signal_points(full)
        from collections import defaultdict as dd
        buy, sell = dd(int), dd(int)
        for nm, (bs, ss) in sig.items():
            for i in bs: buy[i] += 1
            for i in ss: sell[i] += 1
        cache[code] = (full, dict(buy), sorted(i for i, v in sell.items() if v >= 3))
    results = []
    for mode in ("all", "not_downtrend", "uptrend_only"):
        r = run_variant(store, codes, mode, cache)
        results.append(r)
        print("%-16s n=%-6d 下跌占比=%5.1f%% 胜率=%5.1f%% 均=%+.3f%% 稳健=%+.3f%% 盈亏比=%s" % (
            mode, r["n"], r.get("down_trend_pct", 0), r.get("win_rate", 0),
            r.get("avg_ret", 0), r.get("avg_ret_clipped", 0), r.get("pl_ratio")))
    doc = {
        "note": "共振买点下跌趋势过滤A/B; T+1开盘买/卖共振或10日到期; winsorize5/95; 2024起; MA30未额外限制",
        "wave_allow_root": "resonance_executor.py:227-237 wave_allow=True时下跌趋势+折价≥1.5%放行",
        "variants": results,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print("落盘:", OUT)


if __name__ == "__main__":
    main()
