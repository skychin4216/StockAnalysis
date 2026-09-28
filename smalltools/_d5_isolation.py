# -*- coding: utf-8 -*-
"""D5 闸门干净隔离回测（2026-09-29，软/硬模式对照）。

目的：隔离 d5_gate 节点的「纯增量」。
  HARD（veto=true，旧/硬否决）：不符合水下+动量条件的候选被直接丢弃，下游 n_ai 看不到。
  SOFT（veto=false，只加分不硬否决）：全部保留，通过者 +bonus、未通过者 -penalty。
  OFF ：完全不过闸门（上游候选原样）。

干净隔离用「合格候选池 P」作为闸门前输入（与 n_smart/n_mf_consol 上游池同口径近似）。
前向收益直接用 kline_store（零网络、确定性）。

本脚本额外量化「硬否决是否丢了好票」：
  PASS = 闸门通过子集；FAIL = 被硬否决的子集；ALL = 全部。
  若 FAIL 前向收益 > PASS → 硬否决在丢好票 → 软模式（保留 FAIL）应能回升胜率。

再模拟 n_ai 的 top-N 精选（base=20日动量分，proxy）：
  OFF-topN  = 按 base 取前 N（无闸门）
  HARD-topN = 仅在 PASS 中按 base 取前 N（旧行为下游看到的）
  SOFT-topN = 按 base+(通过?+bonus:-penalty) 取前 N（软模式下游看到的）
"""
import argparse
import bisect
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "app", "src", "main", "assets", "usecases"))
sys.path.insert(0, _HERE)

from _kline_store import load_store  # noqa: E402
from usecase_pipeline import _d5_features, _d5_avg_cost  # noqa: E402

INDEX_PREFIX = ("sh000", "sz399")
STOP_WORDS = ("ST", "退", "PT")
GATE_CFG = dict(belowCost="main", amp20Min=2.46, gain5Min=0.30, volrMin=1.00,
                pull20Max=10.0, gain20Min=-11.0, gapMax=0.50, bonus=12, penalty=0.0)


def gate_eval(snaps, cfg=GATE_CFG):
    """返回 (passed:bool, f:dict|None)。与 usecase_pipeline._d5_gate 的判定一致。"""
    f = _d5_features(snaps)
    if f is None:
        return False, None
    bc = str(cfg.get("belowCost") or "").strip().lower()
    passed = True
    if bc in ("avg", "main"):
        ac, mc = _d5_avg_cost(snaps)
        if ac is None:
            passed = False
        else:
            cost = mc if bc == "main" else ac
            if float(snaps[-1].get("close") or 0) >= cost:
                passed = False
    if passed and (f["amp20"] < cfg["amp20Min"] or f["gain5"] < cfg["gain5Min"]
                   or f["volr"] < cfg["volrMin"] or f["pull20"] > cfg["pull20Max"]
                   or f["gain20"] < cfg["gain20Min"] or f["gap"] > cfg["gapMax"]):
        passed = False
    return passed, f


def fwd_return(snaps, asof_idx, hold):
    """买入 = asof 后第 1 个交易日开盘；卖出 = 之后 hold 个交易日收盘。"""
    ei = asof_idx + 1
    xi = asof_idx + hold
    if ei >= len(snaps) or xi >= len(snaps):
        return None
    entry = snaps[ei].get("open") or snaps[ei].get("close")
    exitp = snaps[xi].get("close")
    if not entry or not exitp or entry <= 0:
        return None
    return exitp / entry - 1.0


def stats(rets):
    if not rets:
        return dict(n=0, win=0.0, exp=0.0, pf=0.0)
    n = len(rets)
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    win = len(wins) / n * 100
    exp = sum(rets) / n * 100
    avg_w = sum(wins) / len(wins) if wins else 0.0
    avg_l = sum(losses) / len(losses) if losses else 0.0
    pf = (avg_w / -avg_l) if avg_l < 0 else (float("inf") if avg_w > 0 else 0.0)
    return dict(n=n, win=round(win, 1), exp=round(exp, 2), pf=round(pf, 2))


def main():
    ap = argparse.ArgumentParser(description="D5 闸门干净隔离回测（HARD/SOFT/OFF 对照）")
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default="2026-09-27")
    ap.add_argument("--step", type=int, default=5, help="每 N 个交易日取一个 asof（默认5≈周）")
    ap.add_argument("--min-price", type=float, default=3.0)
    ap.add_argument("--min-bars", type=int, default=60)
    ap.add_argument("--holds", default="3,5")
    ap.add_argument("--topn", type=int, default=10, help="模拟 n_ai 每 asof 取前 N")
    ap.add_argument("--bonus", type=float, default=12.0)
    ap.add_argument("--penalty", type=float, default=0.0)
    args = ap.parse_args()
    holds = [int(x) for x in args.holds.split(",")]
    bonus, penalty = args.bonus, args.penalty

    store = load_store()
    idx = store.get("sh000001", {}).get("snaps", [])
    dates = [s["date"] for s in idx]

    pool = {}
    for cid, ent in store.items():
        if cid.startswith(INDEX_PREFIX):
            continue
        name = ent.get("name") or ""
        if any(w in name for w in STOP_WORDS):
            continue
        snaps = sorted(ent.get("snaps", []), key=lambda s: s["date"])
        if len(snaps) < args.min_bars:
            continue
        if float(snaps[-1].get("close") or 0) < args.min_price:
            continue
        pool[cid] = (snaps, [s["date"] for s in snaps])
    print("合格候选池 P: %d 只" % len(pool))

    asofs = [d for d in dates if args.start <= d <= args.end]
    chosen = asofs[::args.step]
    print("asof 网格: %d 个（step=%d）" % (len(chosen), args.step))

    asof_rows = []
    t0 = time.time()
    for k, asof in enumerate(chosen):
        rows = []
        for cid, (snaps, ds) in pool.items():
            i = bisect.bisect_right(ds, asof) - 1
            if i < args.min_bars - 1:
                continue
            sub = snaps[:i + 1]
            passed, f = gate_eval(sub)
            base = 50.0 + (f["gain20"] if f else 0.0) * 2.0   # 20日动量 proxy（0-100）
            base = max(0.0, min(100.0, base))
            fwds = {}
            ok = False
            for h in holds:
                r = fwd_return(snaps, i, h)
                if r is not None:
                    fwds[h] = r
                    ok = True
            if not ok:
                continue
            rows.append((base, passed, fwds))
        asof_rows.append(rows)
        if (k + 1) % 50 == 0:
            print("  ...%d/%d asof (%.1fs)" % (k + 1, len(chosen), time.time() - t0))

    def collect(pred):
        out = {h: [] for h in holds}
        for rows in asof_rows:
            for base, passed, fwds in rows:
                if pred(passed):
                    for h in holds:
                        if h in fwds:
                            out[h].append(fwds[h])
        return out

    PASS = collect(lambda p: p)
    FAIL = collect(lambda p: not p)
    ALL = collect(lambda p: True)

    def topn(pred, score_fn):
        out = {h: [] for h in holds}
        for rows in asof_rows:
            sub = [r for r in rows if pred(r[1])]
            sub.sort(key=lambda r: -score_fn(r))
            for r in sub[:args.topn]:
                for h in holds:
                    if h in r[2]:
                        out[h].append(r[2][h])
        return out

    OFF_topN = topn(lambda p: True, lambda r: r[0])
    HARD_topN = topn(lambda p: p, lambda r: r[0])
    SOFT_topN = topn(lambda p: True, lambda r: r[0] + (bonus if r[1] else -penalty))

    print("\n===== D5 闸门干净隔离（同候选池 P；HARD=硬否决 / SOFT=只加分 / OFF=不过闸）=====")
    groups = [("ALL(不过闸)", ALL), ("PASS(闸门通过)", PASS), ("FAIL(被硬否决)", FAIL),
              ("OFF-top%d" % args.topn, OFF_topN), ("HARD-top%d" % args.topn, HARD_topN),
              ("SOFT-top%d" % args.topn, SOFT_topN)]
    res = {}
    for h in holds:
        print("-- T+%d --" % h)
        print("模式             | 样本 | 胜率%% | 期望%% | 盈亏比")
        for name, g in groups:
            s = stats(g[h])
            res[(name, h)] = s
            print("%-14s | n=%d | 胜率=%s | 期望=%s | 盈亏比=%s"
                  % (name, s["n"], s["win"], s["exp"], s["pf"]))
        hard = res[("HARD-top%d" % args.topn, h)]
        soft = res[("SOFT-top%d" % args.topn, h)]
        off = res[("OFF-top%d" % args.topn, h)]
        passw = res[("PASS(闸门通过)", h)]
        failw = res[("FAIL(被硬否决)", h)]
        print("  >> 硬否决丢票检验：FAIL胜率 %s vs PASS胜率 %s → %s"
              % (failw["win"], passw["win"],
                 "硬否决在丢好票 ❗" if failw["win"] > passw["win"] else "硬否决丢的是弱票 ✅"))
        print("  >> 软模式 vs 硬否决：SOFT胜率 %s vs HARD %s（%s）；SOFT vs OFF %s（%s）"
              % (soft["win"], hard["win"], "回升 ✅" if soft["win"] > hard["win"] else "未回升",
                 soft["win"], "优于无闸 ✅" if soft["win"] > off["win"] else "未优于无闸"))
        print()

    h0 = holds[-1]
    hard = res[("HARD-top%d" % args.topn, h0)]
    soft = res[("SOFT-top%d" % args.topn, h0)]
    print(">>> 主口径 T+%d：软模式(HARD→SOFT) 胜率 %s → %s = %s"
          % (h0, hard["win"], soft["win"], "回升 ✅" if soft["win"] > hard["win"] else "未回升 ❌"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
