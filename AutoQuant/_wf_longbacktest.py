# -*- coding: utf-8 -*-
"""
多年窗口回溯拟合评估器：XML pipeline(exe/APK DAG 引擎) vs smalltools 引擎。

- 同数据 data/kline_store.json、同卖出规则(backtest_params.json 9格矩阵，sell_rule_for)、同模拟 simulate_trade
- 支持任意窗口：全史(10年) / 近3年；全 4 周期 ultra_short/short/mid/long
- --overrides 'module.param=value;...'：拟合注入 XML node config，不改 XML 文件即可试参
- 输出分年 / 分大盘状态统计 + trades 落盘(可复用于下游分析)

用法：
  python -X utf8 _wf_longbacktest.py --window 2023-09-04:2026-09-04 --mode both --out wf_recent3y.json
  python -X utf8 _wf_longbacktest.py --window 2016-06-01:2026-09-04 --mode both --out wf_full10y.json
  python -X utf8 _wf_longbacktest.py --window 2023-09-04:2026-09-04 --mode xml \
      --overrides "strict_selection.convergenceThreshold=88;strict_selection.n_strict=5" --out fit.json
"""
import argparse
import faulthandler
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "smalltools"))
sys.path.insert(0, os.path.join(HERE, "..", "app", "src", "main", "assets", "usecases"))  # usecase_pipeline 引擎

from _full_cycle_backtest import (  # noqa: E402
    load_cache, market_state, simulate_trade, sell_rule_for, INDEXES,
)
from usecase_pipeline import UseCaseRunner  # noqa: E402
from screen_smalltools import screen_asof  # noqa: E402
from _pool_filters import build_sector_ret_table  # noqa: E402

# (usecase_id, 展示, smalltools 中文周期, 卖出规则名)
PERIODS = [
    ("ultra_short", "超短", "超短", "超短线"),
    ("short", "短线", "短线", "短线"),
    ("mid", "中线", "中线", "中线"),
    ("long", "长线", "长线", "长线"),
]
SELL_CN = {p[0]: p[3] for p in PERIODS}
SMALL_KEY = {p[0]: p[2] for p in PERIODS}


def parse_overrides(s):
    """'strict_selection.convergenceThreshold=90;signal_merge.x=1' → {mod:{k:v}}"""
    out = {}
    if not s:
        return out
    for item in s.split(";"):
        item = item.strip()
        if not item:
            continue
        mod, _, kv = item.partition(".")
        k, _, v = kv.partition("=")
        if mod and k:
            out.setdefault(mod, {})[k] = v
    return out


def _group_stats(trades):
    """{key: {n, wr, avg, cum}}"""
    out = {}
    for t in trades:
        if isinstance(t, dict) and "ret" in t:
            k = t["year"] if "year" in t else t["state"]
            g = out.setdefault(k, [])
            g.append(t["ret"])
    return {k: _basic_stats(g) for k, g in sorted(out.items())}


def _basic_stats(rets):
    if not rets:
        return (0, 0.0, 0.0, 0.0)
    n = len(rets)
    wins = sum(1 for r in rets if r > 0)
    return (n, wins / n * 100, sum(rets) / n, sum(rets))


def _decorate(trades):
    """给每笔补充 year / state 以便分维度统计。"""
    out = []
    for t in trades or []:
        d = dict(t)
        d["year"] = d["asof"][:4]
        out.append(d)
    return out


def _print_block(label, trades):
    trades = _decorate(trades)
    if not trades:
        print("  %-14s 无样本" % label)
        return
    n, wr, avg, cum = _basic_stats([t["ret"] for t in trades])
    print("  %-14s n=%5d  胜率=%5.1f%%  平均=%+6.2f%%  累计=%+9.2f%%"
          % (label, n, wr, avg, cum))
    by_year = _group_stats([dict(t, year=t["year"]) for t in trades])
    line = []
    for y, (yn, yw, ya, _) in by_year.items():
        line.append("%s n=%d 胜率%.0f%% 均%+.1f%%" % (y, yn, yw, ya))
    for i in range(0, len(line), 3):
        print("      " + " | ".join(line[i:i + 3]))
    by_state = {}
    for t in trades:
        g = by_state.setdefault(t["state"], [])
        g.append(t["ret"])
    if by_state:
        parts = ["%s: n=%d 胜率%.0f%%" % (s, *(_basic_stats(r)[0], _basic_stats(r)[1]))
                 for s, r in sorted(by_state.items())]
        print("      按状态 " + " ".join(parts))


def main():
    ap = argparse.ArgumentParser(description="XML pipeline vs smalltools 多年回放评估")
    ap.add_argument("--window", default=":",
                    help="BEGIN:END (YYYY-MM-DD)，缺省取全史")
    ap.add_argument("--mode", default="both", choices=["xml", "small", "both"])
    ap.add_argument("--periods", default="all",
                    help="all 或 ultra_short,short,mid,long")
    ap.add_argument("--overrides", default="",
                    help="module.param=value;... 拟合注入(不改 XML)")
    ap.add_argument("--out", default="", help="trades JSON 落盘路径")
    ap.add_argument("--topn", type=int, default=0,
                    help="smalltools 每期截断前 N（0=不截断；默认对齐用 XML 当日订单数）")
    ap.add_argument("--max-days", type=int, default=0, help="调试：最多跑 N 个交易日")
    ap.add_argument("--step", type=int, default=1,
                    help="采样步长：每 N 个交易日跑 1 个（调参加速，默认 1=全量）")
    ap.add_argument("--dip-skip", type=float, default=0.0,
                    help="回调抑制(概念验证)：三指数近3日(含当日)平均跌幅<=-PCT%%时当日跳过 xml 中线/长线产单")
    ap.add_argument("--dump-after", type=float, default=0.0,
                    help="启动后 N 秒 dump 主线程堆栈到 stderr（诊断卡死/慢日）")
    args = ap.parse_args()

    cache = load_cache()
    if not cache:
        print("缓存为空")
        return
    # 板块 20 日涨幅预计算表：sector_ret20 O(1) 查表（否则每候选全量兜底扫描，扩展后极慢）
    t0_build = time.time()
    try:
        build_sector_ret_table(cache, 20)
        print("板块涨幅表已构建 %.1fs" % (time.time() - t0_build), flush=True)
    except Exception as e:  # noqa: BLE001
        print("板块涨幅表构建失败(走兜底): %r" % e, flush=True)
    all_dates = sorted({d for e in cache.values()
                        for s in e.get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}

    beg, _, end = args.window.partition(":")
    beg = beg or all_dates[0]
    end = end or all_dates[-1]
    scan_dates = [d for d in all_dates if beg <= d <= end]
    if args.step > 1:
        scan_dates = scan_dates[::args.step]
    if args.max_days:
        scan_dates = scan_dates[:args.max_days]
    if args.dump_after > 0:
        faulthandler.dump_traceback_later(args.dump_after, repeat=False, file=sys.stderr)
    overrides = parse_overrides(args.overrides)
    if args.periods == "all":
        pkeys = [p[0] for p in PERIODS]
    else:
        pkeys = [p.strip() for p in args.periods.split(",")]

    print("窗口 %s ~ %s 共 %d 交易日 | 模式=%s | overrides=%s"
          % (beg, end, len(scan_dates), args.mode, overrides or "-"), flush=True)
    if not scan_dates:
        print("无交易日")
        return

    acc = {"xml": {p: [] for p in pkeys}, "small": {p: [] for p in pkeys}}
    small_hits_cache = {}
    t0 = time.time()
    for i, asof in enumerate(scan_dates):
        if i % 15 == 0:
            el = time.time() - t0
            print("  [%d/%d] %s (%.0fs, 均%.2fs/日)…" % (
                i + 1, len(scan_dates), asof, el, el / max(i, 1)), flush=True)
        state = market_state(idx_snaps, asof, all_dates, date_to_idx)
        buy_idx = date_to_idx.get(asof, 0) + 1
        if args.mode in ("xml", "both"):
            # 回调抑制：三指数近3日(含当日)平均跌幅 <= -PCT → 当日不做中线/长线
            dip3 = 0.0
            if args.dip_skip:
                idx_pos = date_to_idx.get(asof, 0)
                rec_dates = all_dates[max(0, idx_pos + 1 - 3): idx_pos + 1]
                drops = []
                for secid in INDEXES:
                    snaps = idx_snaps.get(secid, [])
                    by_date = {s["date"]: s["close"] for s in snaps}
                    closes = [by_date[d] for d in rec_dates if d in by_date]
                    if len(closes) >= 2:
                        drops.append((closes[-1] / closes[0] - 1) * 100)
                if drops:
                    dip3 = sum(drops) / len(drops)
            dip_blocked = args.dip_skip > 0 and dip3 <= -args.dip_skip
            if dip_blocked and i % 15 == 0:
                print("  [%s] 回调抑制日 dip3=%.2f%% 跳过中线/长线" % (asof, dip3), flush=True)
            for pkey in pkeys:
                if dip_blocked and pkey in ("mid", "long"):
                    continue
                try:
                    runner = UseCaseRunner(pkey, cache=cache, asof=asof,
                                           period=pkey, overrides=overrides)
                    res = runner.run()
                    for o in res["orders"]:
                        code = o["secid"]
                        sig = (code, cache.get(code, {}).get("name", ""),
                               asof, buy_idx, state)
                        t = simulate_trade(cache, all_dates, sig,
                                           sell_rule_for(SELL_CN[pkey], state))
                        if t:
                            t["asof"] = asof
                            t["state"] = state
                            acc["xml"][pkey].append(t)
                except Exception as e:  # noqa: BLE001
                    print("  [xml %s %s] ERR %r" % (pkey, asof, e), flush=True)
        if args.mode in ("small", "both"):
            if small_hits_cache is None:
                small_hits_cache = {}
            if asof not in small_hits_cache:
                try:
                    small_hits_cache[asof], _ = screen_asof(
                        cache, asof, [SMALL_KEY[p] for p in pkeys])
                except Exception as e:  # noqa: BLE001
                    small_hits_cache[asof] = None
                    print("  [small %s] ERR %r" % (asof, e), flush=True)
            for pkey in pkeys:
                hits = (small_hits_cache.get(asof) or {}).get(SMALL_KEY[pkey], [])
                if args.topn:
                    hits = hits[:args.topn]
                for h in hits:
                    code = h["code"]
                    sig = (code, h.get("name", ""), asof, buy_idx, state)
                    t = simulate_trade(cache, all_dates, sig,
                                       sell_rule_for(SELL_CN[pkey], state))
                    if t:
                        t["asof"] = asof
                        t["state"] = state
                        acc["small"][pkey].append(t)

    print("\n==================== 回溯评估结果 ====================", flush=True)
    for pkey in pkeys:
        label = dict((p[0], p[1]) for p in PERIODS)[pkey]
        print("\n◆ %s" % label, flush=True)
        if args.mode in ("xml", "both"):
            _print_block("XML pipeline", acc["xml"][pkey])
        if args.mode in ("small", "both"):
            _print_block("smalltools", acc["small"][pkey])

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"window": [beg, end], "mode": args.mode,
                       "overrides": overrides,
                       "trades": acc}, f, ensure_ascii=False, indent=1)
        print("\n[trades 已写入 %s]" % args.out, flush=True)
    print("\n耗时 %.1fs" % (time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
