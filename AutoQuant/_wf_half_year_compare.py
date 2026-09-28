# -*- coding: utf-8 -*-
"""
半年回溯对比：APK/EXE XML pipeline(DAG) vs smalltools 引擎。

同数据(data/kline_store.json)、同窗口、同卖出规则(sell_rule_for)、同 topN
(APK generate_orders maxHoldings 对齐)，逐日跑 超短/短线/中线/长线 选股 +
simulate_trade 模拟交易，按整体与大盘状态(牛/震荡/熊)对比
两套引擎的 胜率/平均收益/累计收益/样本量。

注意：本脚本是"引擎对比"，不是净值回测——每笔信号独立按该周期卖出规则
模拟到出场，所有信号累计相加（与 _wf_pipeline_vs_smalltools.py 口径一致，
保证两引擎完全同规则可比）。

用法:
  python -X utf8 _wf_half_year_compare.py                     # 全量 2026-02-01 ~ end
  python -X utf8 _wf_half_year_compare.py --limit 12          # 只跑前 12 个交易日测速
  python -X utf8 _wf_half_year_compare.py --period short      # 只看某周期
  python -X utf8 _wf_half_year_compare.py --start 2025-12-01  # 自定义起点
"""
import argparse
import json
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "smalltools"))
sys.path.insert(0, os.path.join(HERE, "..", "app", "src", "main", "assets", "usecases"))  # usecase_pipeline 引擎

from _full_cycle_backtest import load_cache, market_state, simulate_trade, sell_rule_for
from _pool_filters import build_sector_ret_table
from usecase_pipeline import UseCaseRunner
from screen_smalltools import screen_asof

DEFAULT_START = "2026-02-01"
DEFAULT_END = "2026-09-04"
# pkey -> (screen_asof 周期键, XML 中文卖出键, APK generate_orders maxHoldings topN)
# 注意: screen_asof 周期键用「超短」而非「超短线」(PERIOD_LABEL 键)，原
# _wf_pipeline_vs_smalltools.py 传错导致 smalltools 侧一直无样本(被 except 吞掉)。
PERIODS = [
    ("ultra_short", "超短", "超短线", 3),
    ("short", "短线", "短线", 5),
    ("mid", "中线", "中线", 5),
    ("long", "长线", "长线", 5),
]
STATE_CN = {"BULLISH": "牛市", "OSCILLATION": "震荡", "BEARISH": "熊市", "CRASH": "暴跌", "UNKNOWN": "未知"}

_TRADE_MEMO = {}


def _sim(cache, all_dates, sig, rule):
    """确定性 simulate_trade 缓存（同 sig+rule 结果恒定），大幅提速。"""
    key = (sig[0], sig[2], tuple(sorted((k, rule[k]) for k in sorted(rule))))
    t = _TRADE_MEMO.get(key)
    if t is None:
        t = simulate_trade(cache, all_dates, sig, rule)
        _TRADE_MEMO[key] = t
    return t


def _stats(trades, label, out):
    if not trades:
        out.append("  %-14s 无样本" % label)
        return
    rets = [t["ret"] for t in trades if isinstance(t, dict) and t.get("ret") is not None]
    n = len(rets)
    if not n:
        out.append("  %-14s 无有效收益" % label)
        return
    wins = sum(1 for r in rets if r > 0)
    out.append("  %-14s n=%3d  胜率=%5.1f%%  平均=%+6.2f%%  累计=%+9.2f%%" % (
        label, n, wins / n * 100, sum(rets) / n, sum(rets)))


def main():
    ap = argparse.ArgumentParser(description="半年回溯对比 XML pipeline vs smalltools")
    ap.add_argument("--start", default=DEFAULT_START)
    ap.add_argument("--end", default=DEFAULT_END)
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 个交易日(测速)")
    ap.add_argument("--period", default="all", help="all/ultra_short/short/mid/long")
    ap.add_argument("--out", default=None, help="结果 json 输出路径")
    args = ap.parse_args()

    cache = load_cache()
    if not cache:
        print("缓存为空", file=sys.stderr)
        return 2
    print("股票池 %d 只" % len(cache))
    build_sector_ret_table(cache)  # 预计算板块涨幅表 → extra_filter O(1)

    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in ("sh000001", "sz399001", "sz399006")}
    scan_dates = [d for d in all_dates if args.start <= d <= args.end]
    if args.limit:
        scan_dates = scan_dates[: args.limit]
    print("窗口 %s ~ %s 共 %d 交易日" % (scan_dates[0], scan_dates[-1], len(scan_dates)))

    periods = [p for p in PERIODS if args.period == "all" or p[0] == args.period]
    acc = {}  # pkey -> {engine: [(state, trade), ...]}
    for pkey, _, _, _ in periods:
        acc[pkey] = {"xml": [], "small": []}

    t0 = time.time()
    for i, asof in enumerate(scan_dates):
        if i % 10 == 0:
            print("  处理 %d/%d (%s)… 已用 %.0fs" % (i + 1, len(scan_dates), asof, time.time() - t0))
        state = market_state(idx_snaps, asof, all_dates, date_to_idx)
        for pkey, small_key, sell_key, topn in periods:
            rule = sell_rule_for(sell_key, state)
            # ── smalltools 引擎：screen_asof + topN 对齐 ──
            try:
                hits, _ = screen_asof(cache, asof, periods=[small_key])
                ranked = sorted(hits.get(small_key, []),
                                key=lambda x: -x.get("passed_count", 0))[:topn]
                for h in ranked:
                    code = h["code"]
                    sig = (code, h.get("name", ""), asof, date_to_idx.get(asof, 0) + 1, state)
                    t = _sim(cache, all_dates, sig, rule)
                    if t:
                        acc[pkey]["small"].append((state, t))
            except Exception:
                pass
            # ── XML pipeline 引擎：DAG 订单（generate_orders ≤ maxHoldings）──
            try:
                runner = UseCaseRunner(pkey, cache=cache, asof=asof, period=pkey)
                res = runner.run()
                for o in res["orders"]:
                    code = o["secid"]
                    sig = (code, cache.get(code, {}).get("name", ""), asof,
                           date_to_idx.get(asof, 0) + 1, state)
                    t = _sim(cache, all_dates, sig, rule)
                    if t:
                        acc[pkey]["xml"].append((state, t))
            except Exception:
                pass

    # ── 汇总 ──
    lines = []
    lines.append("=" * 60)
    lines.append("半年回溯对比：XML pipeline vs smalltools")
    lines.append("窗口 %s ~ %s（%d 交易日）" % (scan_dates[0], scan_dates[-1], len(scan_dates)))
    lines.append("口径：同数据/同卖出规则/同 topN，逐日信号 simulate_trade 累计")
    lines.append("=" * 60)
    summary = {"window": [scan_dates[0], scan_dates[-1]], "days": len(scan_dates), "periods": {}}
    for pkey, small_key, sell_key, topn in periods:
        lines.append("\n◆ %s (topN=%d)" % (small_key, topn))
        _stats([t for _, t in acc[pkey]["xml"]], "XML pipeline", lines)
        _stats([t for _, t in acc[pkey]["small"]], "smalltools", lines)
        # 分大盘状态
        for state in ("BULLISH", "OSCILLATION", "BEARISH", "CRASH"):
            x = [t for st, t in acc[pkey]["xml"] if st == state]
            s = [t for st, t in acc[pkey]["small"] if st == state]
            if not x and not s:
                continue
            lines.append("    · %s：" % STATE_CN.get(state, state))
            _stats(x, "XML", lines)
            _stats(s, "small", lines)
        summary["periods"][pkey] = {
            "xml": [t["ret"] for _, t in acc[pkey]["xml"]],
            "small": [t["ret"] for _, t in acc[pkey]["small"]],
        }
    text = "\n".join(lines)
    print(text)

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)
        print("\n[已写入 %s]" % args.out)
    print("\n耗时 %.1fs" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
