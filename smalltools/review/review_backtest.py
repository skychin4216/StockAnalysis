# -*- coding: utf-8 -*-
"""A/B/C/D 节点的因子有效性回测（2026-09-25 新增）

用户要求「回测后再定参数」，所以这个脚本在**写 Kotlin 之前**先回答：
  B 主力阶段接入主链后，DUMP 否决 / BUILD·WASH 加分 是否真有区分度？
  C 逆势防御分数高的票，后续收益是否真的更好（尤其在 bearish/oscillation 环境）？
  A 周期反转判据（需财务历史，样本受 `_cycle_stats` 缓存限制）是否有正向贡献？

方法：横截面因子分组。在每个 asof（默认每 10 个交易日一个）对候选票算因子，
再看**前瞻 N 日**收益（`_cycle_stats` 里已确认 kline 为前复权 → 收益率含息，
但对几十年分红的老票早年价格会失真，故默认只跑 2021 年后）。

复用 `_full_cycle_backtest` 的 cache/filter_asof 等工具，不重复造轮子。

用法：
  python smalltools/review/review_backtest.py b --limit 300
  python smalltools/review/review_backtest.py c --limit 300
"""
import argparse
import bisect
import statistics as st
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
sys.path.insert(0, __file__.rsplit("\\", 1)[0] if "\\" in __file__ else __file__.rsplit("/", 1)[0])
from util import bootstrap as _bs_path 
_bs_path.ensure_path()

from review import review_nodes as R # noqa: E402
from signals.main_force import detect as mf_detect  # noqa: E402

BENCH = "sh000001"


def load():
    try:
        from bt.regime.full_cycle_backtest import load_cache
    except Exception:  # noqa: BLE001
        from kline.kline_store import load_store as load_cache
    return load_cache()


def dates_of(snaps):
    return [s.get("date") for s in snaps]


def cut(snaps, asof):
    """返回 asof（含）之前的 snaps。"""
    ds = dates_of(snaps)
    i = bisect.bisect_right(ds, asof)
    return snaps[:i]


def fwd(snaps, asof, n):
    """asof 后 第 n 个交易日的收益率%（前复权口径）。"""
    ds = dates_of(snaps)
    i = bisect.bisect_left(ds, asof)
    if i >= len(snaps) or i + n >= len(snaps):
        return None
    p0 = snaps[i].get("close")
    p1 = snaps[i + n].get("close")
    if not p0 or not p1 or p0 <= 0.5 or p1 <= 0.5:   # 同 _dividend_stats.MIN_PX 一样的保护
        return None
    return (p1 / p0 - 1) * 100


def env_of(bench_snaps, win=20, up=3.0, dn=-3.0):
    """用大盘近 win 日涨幅粗判当时环境（bullish/oscillation/bearish）。

    防御因子的意义在于「逆风时才看」，所以必须分层验，混合环境会被抵消掉。
    """
    vals = [float(s["close"]) for s in bench_snaps or [] if s.get("close") is not None]
    vals = [v for v in vals if v > 0.5]
    if len(vals) < win + 1:
        return "oscillation"
    r = (vals[-1] / vals[-1 - win] - 1) * 100
    if r >= up:
        return "bullish"
    if r <= dn:
        return "bearish"
    return "oscillation"


def qcut_groups(vals_pairs, ngroup=4):
    """把 (key, val) 按 val 分 ngroup 组，返回 {组号: [key...]}"""
    xs = sorted(vals_pairs, key=lambda kv: kv[1])
    out = defaultdict(list)
    step = max(1, len(xs) // ngroup)
    for g in range(ngroup):
        chunk = xs[g * step:(g + 1) * step] if g < ngroup - 1 else xs[(ngroup - 1) * step:]
        for k, _ in chunk:
            out[g].append(k)
    return out


def stat_line(label, rs):
    if not rs:
        return "%-22s n=0" % label
    win = sum(1 for v in rs if v > 0) / len(rs) * 100
    return "%-22s n=%-5d 胜率%5.1f%% 中位%7.2f%% 均值%7.2f%%" % (
        label, len(rs), win, st.median(rs), sum(rs) / len(rs))


def run_b(cache, limit=300, step=10, hold=(5, 10), start="2021-01-01"):
    """B：主力阶段的前瞻收益区分度"""
    bench = cache.get(BENCH, {}).get("snaps") or []
    if not bench:
        print("缺大盘 %s" % BENCH); return
    bdates = [d for d in dates_of(bench) if d and d >= start]
    asofs = bdates[::step]

    codes = [c for c in cache if c != BENCH][:limit]
    buckets = defaultdict(list)
    for code in codes:
        snaps = cache.get(code, {}).get("snaps") or []
        if len(snaps) < 60:
            continue
        for d in asofs:
            past = cut(snaps, d)
            if len(past) < 30:
                continue
            r = mf_detect(past[-120:])
            stage = r.get("stage", "NONE")
            if stage == "NONE":
                continue
            f5 = fwd(snaps, d, hold[0])
            f10 = fwd(snaps, d, hold[1])
            if f5 is None or f10 is None:
                continue
            buckets[stage].append((f5, f10))
    print("\n【B 主力阶段 → 前瞻收益】（%d 票 / %d 个 asof）" % (len(codes), len(asofs)))
    for stage in ("BUILD", "WASH", "PULL", "DUMP"):
        items = buckets.get(stage) or []
        if not items:
            continue
        print("  " + stat_line("%s T+%d" % (stage, hold[0]), [a for a, _ in items]))
        print("  " + stat_line("%s T+%d" % (stage, hold[1]), [b for _, b in items]))
    allv = [v for items in buckets.values() for a, b in items for v in (a, b)]
    print("  " + stat_line("全样本基准", allv))


def run_c(cache, limit=300, step=10, hold=(5, 10), start="2021-01-01", ngroup=4):
    """C：逆势防御分数的前瞻收益区分度"""
    bench = cache.get(BENCH, {}).get("snaps") or []
    if not bench:
        print("缺大盘"); return
    bdates = [d for d in dates_of(bench) if d and d >= start]
    asofs = bdates[::step]

    codes = [c for c in cache if c != BENCH][:limit]
    rows = []   # (score, f5, f10, env)
    for code in codes:
        snaps = cache.get(code, {}).get("snaps") or []
        if len(snaps) < 90:
            continue
        for d in asofs:
            past = cut(snaps, d)
            bpast = cut(bench, d)
            if len(past) < 60 or len(bpast) < 60:
                continue
            res = R.countertrend_defense(past, bpast, lookback=60)
            if not res.get("n_days"):
                continue
            f5 = fwd(snaps, d, hold[0])
            f10 = fwd(snaps, d, hold[1])
            if f5 is None or f10 is None:
                continue
            env = env_of(bpast)
            rows.append((res["defense_score"], f5, f10, env))

    print("\n【C 逆势防御分位 → 前瞻收益】（%d 票 / %d asof / %d 样本）"
          % (len(codes), len(asofs), len(rows)))

    def report(sub, title):
        if len(sub) < 40:
            print("  %s：样本不足(%d)，跳过" % (title, len(sub)))
            return
        groups = qcut_groups([(i, sub[i][0]) for i in range(len(sub))], ngroup)
        print("  ── %s（n=%d）" % (title, len(sub)))
        for g in sorted(groups):
            idxs = groups[g]
            tag = ("最低(高beta)" if g == 0 else
                   ("最高(抗跌)" if g == ngroup - 1 else "第%d组" % (g + 1)))
            print("     " + stat_line("defense %s T+%d" % (tag, hold[0]),
                                      [sub[i][1] for i in idxs]))
            print("     " + stat_line("defense %s T+%d" % (tag, hold[1]),
                                      [sub[i][2] for i in idxs]))

    report(rows, "混合环境")
    # 按环境分层：防御因子只有在逆风 environments 才有意义
    for env in ("bearish", "oscillation", "bullish"):
        report([r for r in rows if r[3] == env], "环境=%s" % env)


def run_a(mode="turn"):
    """A：周期反转判据是否真有效？

    用 `_cycle_stats` 缓存的真实年报序列（23 只周期票 × 2013-2025）。
    **严格避免未来函数**：在 y 年只用 ≤y 的财务判 decide，看 y→y+1 的持有收益。
    """
    from bt.regime import cycle_stats as CS 
    pairs = CS.all_pairs()
    buckets = {"CYCLICAL_TURN": [], "CYCLICAL_WATCH": [], "NONE": []}
    allret = []
    for code, nm in pairs:
        fin = CS.annual(code, offline=True)
        px = CS.yearly_prices(code)
        if len(fin) < 4:
            continue
        for y in sorted(fin)[:-1]:
            upto = {k: v for k, v in fin.items() if k <= y}
            res = R.cyclical_turn(upto, name=nm, mode=mode, this_year=y)
            ret = CS.fwd_return(px, y, 1)
            if ret is None:
                continue
            tags = res.get("tags") or []
            key = ("CYCLICAL_TURN" if "CYCLICAL_TURN" in tags else
                   ("CYCLICAL_WATCH" if "CYCLICAL_WATCH" in tags else "NONE"))
            buckets[key].append(ret)
            allret.append((res["turn_score"], ret))

    print("\n【A 周期反转 → 次年收益】 mode=%s（%d 只周期票 / %d 样本年）"
          % (mode, len(pairs), len(allret)))
    for k in ("CYCLICAL_TURN", "CYCLICAL_WATCH", "NONE"):
        print("  " + stat_line("%s" % k, buckets[k]))
    print("  " + stat_line("全样本基准", [r for _, r in allret]))
    # 按 turn_score 分位
    groups = qcut_groups([(i, allret[i][0]) for i in range(len(allret))], 4)
    print("  ── 按 turn_score 分位")
    for g in sorted(groups):
        print("     " + stat_line("score第%d组" % (g + 1), [allret[i][1] for i in groups[g]]))


def main():
    ap = argparse.ArgumentParser(description="A/B/C/D 节点因子回测")
    ap.add_argument("target", choices=["a", "b", "c", "all"])
    ap.add_argument("--mode", default="turn", choices=["turn", "exempt", "reverse"])
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--start", default="2021-01-01")
    a = ap.parse_args()
    if a.target in ("a", "all"):
        run_a(mode=a.mode)
    if a.target in ("b", "all"):
        cache = load()
        run_b(cache, limit=a.limit, step=a.step, start=a.start)
    if a.target in ("c", "all"):
        cache = load()
        run_c(cache, limit=a.limit, step=a.step, start=a.start)


if __name__ == "__main__":
    main()
