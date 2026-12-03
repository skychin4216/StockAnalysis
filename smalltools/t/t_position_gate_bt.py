# -*- coding: utf-8 -*-
"""位置拐点闸 A/B 对照回测（2026-12-01）。

对照：基线 T_BUY 全做 vs 位置闸 on（超买否决低吸）。
  · 被位置闸拦下的 T_BUY 日，前向 5/10 日收益是否显著更差？→ 闸在提精准才保留；
  · 朴素做T 全做 vs 只做放行，每笔期望盈亏/胜率/盈亏比对比。

无未来函数：asof 用截至 t 的日K；前向 entry=open[t+1] → open[t+1+H]。
用法：
  python smalltools/t/t_position_gate_bt.py --step 5 --max-stocks 0
  python smalltools/t/t_position_gate_bt.py --max-stocks 40 --step 10   # 抽样快验
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

# 2026-12-02：搬到 t/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

from t.t_decision import decide, T_BUY, COST_PCT          # noqa: E402
from t.t_position_gate import evaluate, block_buy          # noqa: E402
from t.t_replay_bt import norm_bars, idx_state, load_universe  # noqa: E402
import kline_store as KS                                  # noqa: E402

COST = COST_PCT / 100.0


def _acc():
    return {"n": 0, "wins": 0, "tpnl": 0.0, "fwd": defaultdict(lambda: [0.0, 0, 0])}


def _up(d, intraday, tpnl, fwds):
    d["n"] += 1
    d["tpnl"] += tpnl
    if tpnl > 0:
        d["wins"] += 1
    for h, r in fwds.items():
        if r is None:
            continue
        sl = d["fwd"][h]
        sl[0] += r
        sl[1] += 1
        if r > 0:
            sl[2] += 1


def _fmt(d, holds):
    n = d["n"]
    if not n:
        return "n=0"
    parts = ["n=%d 胜%.0f%% T盈亏均%.3f%%" % (n, 100 * d["wins"] / n, 100 * d["tpnl"] / n)]
    for h in holds:
        sl = d["fwd"].get(h)
        if sl and sl[1]:
            parts.append("fwd%d均%.2f%%胜%.0f%%" % (h, 100 * sl[0] / sl[1], 100 * sl[2] / sl[1]))
    return " | ".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--holds", default="5,10")
    ap.add_argument("--min-bars", type=int, default=250)
    ap.add_argument("--max-stocks", type=int, default=0)
    ap.add_argument("--start", default="2020-01-01")
    a = ap.parse_args()
    holds = [int(x) for x in a.holds.split(",") if x]
    step = max(1, a.step)
    t0 = time.time()

    print("⏳ 加载 kline_store ...")
    store = KS.load_store() or {}
    uni = load_universe(store, a.min_bars, a.max_stocks)
    print("   宇宙 %d 只 | step=%d | holds=%s | 起点%s" % (len(uni), step, holds, a.start))

    # 基线 T_BUY 分桶：放行 / 拦截
    passed, blocked = _acc(), _acc()
    naive_all, naive_gated = _acc(), _acc()
    total = 0

    for ci, (code, name, bars) in enumerate(uni):
        n = len(bars)
        idx_bars = norm_bars((store.get("sh000001") or {}).get("snaps") or [])
        for i in range(1, n):
            if i % step != 0 or i + 1 + max(holds) >= n:
                continue
            d0 = bars[i]["date"]
            if d0 is None or str(d0) < a.start:
                continue
            total += 1
            asof = bars[:i + 1]
            prev_close = bars[i - 1]["close"]
            open_t = bars[i]["open"]
            idx_asof = [s for s in idx_bars if s["date"] and s["date"] <= d0]
            state, _ = idx_state(idx_asof) if len(idx_asof) >= 20 else ("OSCILLATION", "中线")

            base = decide(prev_close, open_t, state, snaps=asof,
                          apply_position_gate=False)["action"]
            if base != T_BUY:
                continue

            pos = evaluate(asof)
            is_block = block_buy(pos)

            entry = bars[i + 1]["open"]
            intraday = bars[i]["close"] / open_t - 1.0 if open_t > 0 else 0.0
            if abs(intraday) > 0.21:
                intraday = 0.0
            fwds = {}
            for h in holds:
                j = i + 1 + h
                fwds[h] = (bars[j]["open"] / entry - 1.0) if j < n and entry > 0 else None
                if fwds[h] is not None and abs(fwds[h]) >= 0.5:
                    fwds[h] = None
            tpnl = intraday - COST

            _up(naive_all, intraday, tpnl, fwds)
            if is_block:
                _up(blocked, intraday, tpnl, fwds)
            else:
                _up(passed, intraday, tpnl, fwds)
                _up(naive_gated, intraday, tpnl, fwds)

        if (ci + 1) % 50 == 0:
            print("   …%d/%d 只 | %d 天 | %.1fs" % (ci + 1, len(uni), total, time.time() - t0))

    print("\n" + "=" * 78)
    print("位置拐点闸 A/B（评估 %d 天，无未来函数）" % total)
    print("=" * 78)
    print("\n【① 拦截 vs 放行（基线 T_BUY）】")
    print("  · 拦截(超买) %s" % _fmt(blocked, holds))
    print("  · 放行(非超买) %s" % _fmt(passed, holds))
    if blocked["n"] and passed["n"]:
        df = (blocked["tpnl"] / blocked["n"] - passed["tpnl"] / passed["n"]) * 100
        print("  → 被拦组每笔T盈亏比放行组 %+.3f%%（负=拦掉了更差的，闸有效）" % df)

    print("\n【② 朴素做T：全做 vs 只做放行】")
    print("  · 全做   %s" % _fmt(naive_all, holds))
    print("  · 只放行 %s" % _fmt(naive_gated, holds))
    if naive_all["n"] and naive_gated["n"]:
        d = (naive_gated["tpnl"] / naive_gated["n"] - naive_all["tpnl"] / naive_all["n"]) * 100
        print("  → 每笔T期望盈亏 改 %+.3f%%；笔数 %d → %d（减频 %.0f%%）"
              % (d, naive_all["n"], naive_gated["n"],
                 100 * (1 - naive_gated["n"] / naive_all["n"])))

    summary = {
        "total_days": total, "holds": holds, "step": step, "start": a.start,
        "blocked": {"n": blocked["n"], "wins": blocked["wins"],
                    "tpnl_mean": blocked["tpnl"] / blocked["n"] if blocked["n"] else None},
        "passed": {"n": passed["n"], "wins": passed["wins"],
                   "tpnl_mean": passed["tpnl"] / passed["n"] if passed["n"] else None},
        "naive_all": {"n": naive_all["n"], "tpnl_mean": naive_all["tpnl"] / naive_all["n"] if naive_all["n"] else None},
        "naive_gated": {"n": naive_gated["n"], "tpnl_mean": naive_gated["tpnl"] / naive_gated["n"] if naive_gated["n"] else None},
    }
    out = os.path.join(HERE, "_records", "t_position_gate_bt.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fp:
        json.dump(summary, fp, ensure_ascii=False, indent=1)
    print("\n✅ 汇总已写 %s（%.1fs）" % (out, time.time() - t0))


if __name__ == "__main__":
    main()
