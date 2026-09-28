# -*- coding: utf-8 -*-
"""
回溯拟合对比：APK XML pipeline 引擎 vs smalltools 现有引擎。

同数据（data/kline_store.json）、同窗口、同卖出规则，跑超短/短线选股 + 模拟交易，
对比两套引擎的胜率/收益/样本量，判断 APK 与 exe 同步后选股效果是否一致。

用法：python -X utf8 _wf_pipeline_vs_smalltools.py
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "smalltools"))
sys.path.insert(0, os.path.join(HERE, "..", "app", "src", "main", "assets", "usecases"))  # usecase_pipeline 引擎

from _full_cycle_backtest import load_cache, market_state, simulate_trade, sell_rule_for
import _kline_store  # noqa: E402
from usecase_pipeline import UseCaseRunner
from screen_smalltools import screen_asof

CACHE_FILE = _kline_store.store_path()
WINDOW = ("2026-06-01", "2026-08-20")
PERIOD_MAP = [("ultra_short", "超短线", "超短", 3),
              ("short", "短线", "短线", 5)]
# XML 周期 → (smalltools 中文周期, APK generate_orders maxHoldings)
SELL_KEY = {"ultra_short": "超短线", "short": "短线"}


def _summary(label, trades):
    if not trades:
        print("  %-16s 无样本" % label)
        return
    rets = [t["ret"] for t in trades if isinstance(t, dict) and "ret" in t]
    n = len(rets)
    if not n:
        print("  %-16s 无有效收益" % label)
        return
    wins = sum(1 for r in rets if r > 0)
    print("  %-16s n=%3d  胜率=%5.1f%%  平均=%+6.2f%%  累计=%+8.2f%%"
          % (label, n, wins / n * 100, sum(rets) / n, sum(rets)))


def main():
    print("加载缓存…")
    cache = load_cache()
    if not cache:
        print("缓存为空")
        return
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: cache.get(s, {}).get("snaps", [])
                 for s in ("sh000001", "sz399001", "sz399006")}
    scan_dates = [d for d in all_dates if WINDOW[0] <= d <= WINDOW[1]]
    print("窗口 %s ~ %s 共 %d 交易日\n" % (WINDOW[0], WINDOW[1], len(scan_dates)))

    acc = {"xml": {}, "small": {}}
    for pkey, label, small_key, topn in PERIOD_MAP:
        acc["xml"][pkey] = []
        acc["small"][pkey] = []

    for i, asof in enumerate(scan_dates):
        if i % 20 == 0:
            print("  处理 %d/%d (%s)…" % (i + 1, len(scan_dates), asof))
        state = market_state(idx_snaps, asof, all_dates, date_to_idx)
        for pkey, label, small_key, topn in PERIOD_MAP:
            # ── smalltools 引擎（复用 screen_asof；取与 APK maxHoldings 相同的 topN 对齐口径）──
            try:
                hits, _ = screen_asof(cache, asof, periods=[small_key])
                ranked = sorted(hits.get(small_key, []),
                                key=lambda x: -x.get("passed_count", 0))[:topn]
                for h in ranked:
                    code = h["code"]
                    sig = (code, h.get("name", ""), asof, date_to_idx.get(asof, 0) + 1, state)
                    t = simulate_trade(cache, all_dates, sig, sell_rule_for(SELL_KEY[pkey], state))
                    if t:
                        acc["small"][pkey].append(t)
            except Exception:
                pass
            # ── XML pipeline 引擎 ──
            try:
                runner = UseCaseRunner(pkey, cache=cache, asof=asof, period=pkey)
                res = runner.run()
                for o in res["orders"]:
                    code = o["secid"]
                    sig = (code, cache.get(code, {}).get("name", ""), asof,
                           date_to_idx.get(asof, 0) + 1, state)
                    t = simulate_trade(cache, all_dates, sig, sell_rule_for(SELL_KEY[pkey], state))
                    if t:
                        acc["xml"][pkey].append(t)
            except Exception:
                pass

    print("\n==================== 回溯对比结果 ====================")
    for pkey, label, _, _ in PERIOD_MAP:
        print("\n◆ %s" % label)
        _summary("XML pipeline", acc["xml"][pkey])
        _summary("smalltools", acc["small"][pkey])


if __name__ == "__main__":
    t0 = time.time()
    main()
    print("\n耗时 %.1fs" % (time.time() - t0))
