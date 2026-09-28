# -*- coding: utf-8 -*-
"""
XML DAG 引擎 × 量价因子 历史对拍回放器（2015-01 起，单一事实源 assets/usecases）。

目的：
  1. 验证 2026-09-07 引入的 volume_price_factor 节点（n_merge→n_vp→n_boost，
     挂在 sector_boost 之前的加权）在长历史上对选股结果的影响：
        A. vp=on  （XML 默认启用，量价 delta 参与排序/强度）
        B. vp=off （overrides 注入 enabled=false → 纯透传 = 未加量价因子）
  2. 同引擎、同数据、同卖出规则下逐采样日跑 UseCaseRunner，产出 A/B 两组订单，
     复用 smalltools/_full_cycle_backtest 的 simulate_trade/sell_rule_for/stats 口径，
     报告胜率/平均/累计/盈亏因子/回撤，分大盘环境与年份。

数据：data/kline_store.json（2008-01-02→2026-09-07，162 只含 2015 前数据）
基准：_etf_cache.json 的 sh000300（2015-01-05 起，量价相对强度全覆盖）
口径：每月 15 日最近交易日采样（快速轮廓）；每单次日开盘买入、按周期×大盘状态卖出规则。
      end 默认 2026-08-20（保证短线 15 日 maxHold 完整走完）。

用法：
  python -X utf8 _wf_vp_hist.py --smoke                  # 2015-01~02 冒烟
  python -X utf8 _wf_vp_hist.py                          # 全量 2015-01~2026-08（8 worker）
  python -X utf8 _wf_vp_hist.py --start 2020-01-01 --workers 6 --periods short
"""
import argparse
import json
import os
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE,
           os.path.join(HERE, "..", "smalltools"),
           os.path.join(HERE, "..", "app", "src", "main", "assets", "usecases")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from _full_cycle_backtest import (  # noqa: E402
    load_cache, market_state, simulate_trade, sell_rule_for, stats)
import _kline_store  # noqa: E402
from usecase_pipeline import UseCaseRunner  # noqa: E402

CACHE_FILE = _kline_store.store_path()
OUT_DIR = os.path.join(HERE, "backtest_logs")
SELL_KEY = {"ultra_short": "超短线", "short": "短线", "mid": "中线", "long": "长线"}
INDEXES = ("sh000001", "sz399001", "sz399006")
_VP_OFF = {"volume_price_factor": {"enabled": "false"}}

# 每个 worker 进程的模块级状态（job 启动时初始化一次，整组日期复用）
_W = {}


def _worker_init(start, end, only_state=None):
    _W["cache"] = load_cache()
    ds = sorted({d for e in _W["cache"].values()
                 for s in e.get("snaps", []) for d in [s["date"]]})
    _W["all"] = ds                          # 全量日期（买卖寻址/market_state 用）
    _W["dates"] = [d for d in ds if start <= d <= end]   # 扫描窗口（asof 遍历）
    _W["d2i"] = {d: i for i, d in enumerate(ds)}
    _W["idx"] = {s: _W["cache"].get(s, {}).get("snaps", []) for s in INDEXES}
    _W["state"] = {}
    _W["allowed"] = set(only_state.split(",")) if only_state else None


def _state_of(asof):
    st = _W["state"].get(asof)
    if st is None:
        st = market_state(_W["idx"], asof, _W["all"], _W["d2i"])
        _W["state"][asof] = st
    return st


def _run_job(job):
    """job=(period, vp_on, extra_ov) → 该组全部采样日订单+交易。
    extra_ov: {module: {param: value}} 叠加注入（拟合实验，如 shrinkPenalty=0）。"""
    period, vp_on, extra_ov = job
    cn = SELL_KEY[period]
    overrides = {} if vp_on else dict(_VP_OFF)
    for mod, params in (extra_ov or {}).items():
        overrides.setdefault(mod, {}).update(params)
    trades, env = [], []
    for asof in _W["dates"]:
        st = _state_of(asof)
        if _W.get("allowed") is not None and st not in _W["allowed"]:
            continue
        runner = UseCaseRunner(period, cache=_W["cache"], asof=asof,
                               all_dates=_W["all"], date_to_idx=_W["d2i"],
                               period=period, overrides=overrides)
        try:
            res = runner.run()
        except Exception:
            continue
        for o in res.get("orders") or []:
            code = o["secid"]
            sig = (code, _W["cache"].get(code, {}).get("name", ""), asof,
                   _W["d2i"].get(asof, 0) + 1, st)
            t = simulate_trade(_W["cache"], _W["all"], sig, sell_rule_for(cn, st))
            if t:
                trades.append(t)
                env.append(st)
    return job, trades


def _month15_dates(start, end):
    """每月选与 15 日最近的交易日，返回 [asof,...]（升序）。"""
    cache = load_cache()
    ds = sorted({d for e in cache.values()
                 for s in e.get("snaps", []) for d in [s["date"]]})
    months = {}
    for d in ds:
        if start <= d <= end:
            months.setdefault(d[:7], []).append(d)
    out = []
    for key in sorted(months):
        pool = months[key]
        out.append(min(pool, key=lambda d: abs(int(d[8:10]) - 15)))
    return out, ds


def _report(lines, period, vp_on, trades):
    n, avg, wr, cum, pf, mdd = stats([t["ret"] for t in trades])
    tag = "量价ON " if vp_on else "量价OFF"
    lines.append("  [%s %s] n=%4d  胜率=%5.1f%%  平均=%+6.2f%%  累计=%+8.2f%%  "
                 "PF=%5.2f  回撤=%6.2f%%" % (period, tag, n, wr, avg, cum, pf, mdd))
    by_env = {}
    for t in trades:
        by_env.setdefault(t.get("state"), []).append(t["ret"])
    for st in ("BULLISH", "OSCILLATION", "BEARISH"):
        rs = by_env.get(st)
        if not rs:
            continue
        nn = len(rs)
        w = sum(1 for r in rs if r > 0)
        lines.append("      %-11s n=%4d 胜率=%5.1f%% 平均=%+6.2f%% 累计=%+8.2f%%"
                     % (st, nn, w / nn * 100, sum(rs) / nn, sum(rs)))
    by_year = {}
    for t in trades:
        by_year.setdefault(t["buy"][:4], []).append(t["ret"])
    parts = ["      "]
    for y in sorted(by_year):
        rs = by_year[y]
        nn = len(rs)
        w = sum(1 for r in rs if r > 0)
        parts.append("%s:%d/%d(%.0f%%)%.1f" % (y[2:], nn, w, w / nn * 100, sum(rs) / nn))
    if len(parts) > 1:
        lines.append("  ".join(parts))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true", help="2015-01~02 冒烟")
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--end", default="2026-08-20")
    ap.add_argument("--periods", default="ultra_short,short")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--only-state", help="只跑指定大盘状态子集，如 BULLISH 或 OSCILLATION,BEARISH")
    ap.add_argument("--extra-ov", default="{}",
                    help='参数实验注入 JSON，如 \'{"volume_price_factor":{"shrinkPenalty":"0.0"}}\'')
    a = ap.parse_args()

    if a.smoke:
        a.start, a.end = "2015-01-01", "2015-02-28"
        a.workers = 2
    periods = [p for p in a.periods.split(",") if p]
    sample, _ = _month15_dates(a.start, a.end)
    print("采样日 %d 个：%s ~ %s" % (len(sample), sample[0] if sample else "-",
                                    sample[-1] if sample else "-"))

    _env = os.environ.get("AQ_EXTRA_OV")   # 实验注入：优先环境变量（规避 shell 引号问题）
    extra_ov = (json.loads(_env) if _env else
                (json.loads(a.extra_ov) if a.extra_ov else {}))
    jobs = [(p, on, extra_ov) for p in periods for on in (True, False)]
    t0 = time.time()
    results = {}
    if a.workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=a.workers,
                                 initializer=_worker_init,
                                 initargs=(a.start, a.end, a.only_state)) as ex:
            for job, trades in ex.map(_run_job, jobs):
                results[(job[0], job[1])] = trades
    else:
        _worker_init(a.start, a.end, a.only_state)
        for job in jobs:
            results[(job[0], job[1])] = _run_job(job)[1]

    lines = []
    lines.append("XML DAG 历史对拍（数据 %s ~ %s，采样日 %d，耗时 %.0fs）"
                 % (a.start, a.end, len(sample), time.time() - t0))
    lines.append("口径：每月15日采样；次日开盘买入；量价 ON=当前XML(相对沪深300强度+缩量档+低价龙头) "
                 "OFF=同链透传(未加量价)")
    for p in periods:
        lines.append("")
        lines.append("◆ %s" % p)
        for on in (True, False):
            _report(lines, p, on, results[(p, on)])
    print("\n".join(lines))

    os.makedirs(OUT_DIR, exist_ok=True)
    tag = time.strftime("%Y%m%d_%H%M%S")
    out = {("on" if on else "off") + "_" + p: [dict(t) for t in ts]
           for (p, on), ts in results.items()}
    path = os.path.join(OUT_DIR, "wf_vp_hist_%s.json" % tag)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"meta": {"start": a.start, "end": a.end,
                            "sample_days": len(sample), "run_at": tag},
                   "trades": out}, f, ensure_ascii=False)
    print("\n结果已存:", path)


if __name__ == "__main__":
    main()
