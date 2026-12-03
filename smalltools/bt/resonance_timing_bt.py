# -*- coding: utf-8 -*-
"""买点共振「买入时效 + 保鲜期」回测（2026-11-17，用户需求2第一步）。

回答两问：
  1) 买点共振出现后 delay 0/1/2/3/5 日内买入，前向收益衰减曲线（最优买入时效）；
  2) 「买共振后还没出现卖共振」的保鲜窗口长度（1-3 / 4-7 / 8-10 / >10 日）
     对收益的影响——验证「出现后还没有卖点共振」过滤是否有增益。
对照：全池交易日基线（每 5 日采样）。

用法：
  python smalltools/resonance_timing_bt.py --top 120   # 快速预览
  python smalltools/resonance_timing_bt.py             # 全样本（约 20~40 分钟）
输出：data/_stats/resonance_timing.json
"""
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

sys.path.insert(0, TOOLS)
from kline.kline_store import load_store, sanitize_snaps  # 2026-11-18 消费端消毒  # noqa: E402

FWD = (5, 10, 20)
DELAYS = (0, 1, 2, 3, 5)
MAXFWD = max(FWD)
LEVELS = (2, 3, 4)
BUCKETS = ("1-3", "4-7", "8-10", ">10")


def stat_of(rets):
    if not rets:
        return None
    wins = sum(1 for r in rets if r > 0)
    pos = [r for r in rets if r > 0]
    neg = [r for r in rets if r <= 0]
    aw = sum(pos) / len(pos) if pos else 0.0
    al = sum(neg) / len(neg) if neg else 0.0
    pf = round(aw / abs(al), 2) if al < 0 else None
    return {"n": len(rets), "win": round(100.0 * wins / len(rets), 1),
            "mean": round(sum(rets) / len(rets) * 100, 2),
            "avgWin": round(aw * 100, 2), "avgLoss": round(al * 100, 2), "pf": pf}


def bucket_of(d2s):
    if d2s is None:
        return ">10"      # 事件后到数据尾都没出现卖点共振
    if d2s <= 3:
        return "1-3"
    if d2s <= 7:
        return "4-7"
    return "8-10" if d2s <= 10 else ">10"


def collect(args):
    from resonance.resonance_gate import res_maps  # noqa: E402
    store = load_store()
    # 2026-11-18 审查修：消费端消毒假跳变（±21% 复权拼接点）
    store = {c: (dict(it, snaps=sanitize_snaps(it.get("snaps") or []))
                 if isinstance(it, dict) else it) for c, it in store.items()}
    codes = sorted(store.keys())
    if args.top:
        codes = codes[:args.top]
    # ev[k][delay][key][n]：key = no_sell(asof 买入时买共振后还没出卖共振) / sold(已出卖共振)
    ev = {k: {d: {"no_sell": {n: [] for n in FWD}, "sold": {n: [] for n in FWD}}
              for d in DELAYS} for k in LEVELS}
    frb = {k: {b: {n: [] for n in FWD} for b in BUCKETS} for k in LEVELS}
    baseline = {n: [] for n in FWD}
    n_ev = {k: 0 for k in LEVELS}
    for ci, code in enumerate(codes):
        d = store.get(code) or {}
        snaps = [s for s in (d.get("snaps") or [])
                 if s.get("close") is not None and float(s["close"]) > 0]
        if args.since:
            snaps = [s for s in snaps if s.get("date", "") >= args.since]
        if len(snaps) < 150 + MAXFWD:
            continue
        closes = [float(s["close"]) for s in snaps]
        n = len(snaps)
        try:
            buy_m, sell_m = res_maps(snaps)
        except Exception:  # noqa: BLE001
            continue
        for t in range(0, n - MAXFWD, 5):   # 基线每 5 日采样
            e = closes[t]
            for nn in FWD:
                baseline[nn].append(closes[t + nn] / e - 1.0)
        for t0, s in buy_m.items():
            for k in LEVELS:
                if s < k:
                    continue
                d2s = None
                for t in range(t0 + 1, n):
                    if sell_m.get(t, 0) >= k:
                        d2s = t - t0
                        break
                b = bucket_of(d2s)
                for delay in DELAYS:
                    ei = t0 + delay
                    if ei + MAXFWD >= n:
                        continue
                    # asof ei 可知（无未来函数）：买共振后是否已出现卖点共振
                    sold = any(sell_m.get(t, 0) >= k for t in range(t0 + 1, ei + 1))
                    key = "sold" if sold else "no_sell"
                    e = closes[ei]
                    for nn in FWD:
                        ev[k][delay][key][nn].append(closes[ei + nn] / e - 1.0)
                if t0 + MAXFWD < n:
                    e = closes[t0]
                    for nn in FWD:
                        frb[k][b][nn].append(closes[t0 + nn] / e - 1.0)
                n_ev[k] += 1
        if (ci + 1) % 50 == 0:
            print("... %d/%d" % (ci + 1, len(codes)), flush=True)
    return ev, frb, baseline, n_ev, len(codes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=0, help="仅前 N 只（快速预览）")
    ap.add_argument("--since", type=str, default="2018-01-01")
    args = ap.parse_args()

    ev, frb, baseline, n_ev, nstocks = collect(args)

    out = {
        "desc": "买点共振 时效(delay) x 保鲜期(卖点共振距离) 前向收益",
        "since": args.since, "stocks": nstocks, "fwd": FWD, "delays": DELAYS,
        "events": n_ev,
        "delay_curve": {str(k): {str(d): {key: {str(n): stat_of(v)
                        for n, v in ev[k][d][key].items()} for key in ("no_sell", "sold")}
                        for d in DELAYS}
                        for k in LEVELS},
        "fresh_buckets": {str(k): {b: {str(n): stat_of(v)
                          for n, v in frb[k][b].items()} for b in BUCKETS}
                          for k in LEVELS},
        "baseline": {str(n): stat_of(v) for n, v in baseline.items()},
    }
    _root = _ROOT
    os.makedirs(os.path.join(_root, "data", "_stats"), exist_ok=True)
    path = os.path.join(_root, "data", "_stats", "resonance_timing.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    # 摘要打印
    print("\n基线(全池每5日采样):")
    for n in FWD:
        print("  f%-2d %s" % (n, out["baseline"][str(n)]))
    for k in LEVELS:
        print("\n=== 买共振 >=%d 档 (事件 %d) ===" % (k, n_ev[k]))
        print("%-6s %s" % ("delay", "  ".join("f%-2d 均值/胜率/n" % n for n in FWD)))
        for d in DELAYS:
            row = []
            for key, tag in (("no_sell", "未卖"), ("sold", "已卖")):
                cell = []
                for n in FWD:
                    st = out["delay_curve"][str(k)][str(d)][key][str(n)]
                    cell.append("f%d %5.2f%%/%4.1f%%/n%-6d" % (n, st["mean"], st["win"], st["n"])
                                if st else "f%d -" % n)
                row.append("%s[%s]: %s" % (tag, key, "  ".join(cell)))
            print("delay=%d\n  %s\n  %s" % (d, row[0], row[1]))
        print("保鲜期(买共振当日买入, 距首次卖共振):")
        for b in BUCKETS:
            st = out["fresh_buckets"][str(k)][b]["5"]
            st20 = out["fresh_buckets"][str(k)][b]["20"]
            if st:
                print("  %-5s f5 %5.2f%%/%4.1f%%  f20 %5.2f%%/%4.1f%%  n=%-6d"
                      % (b, st["mean"], st["win"], st20["mean"], st20["win"], st["n"]))
    print("\n落盘:", path)


if __name__ == "__main__":
    main()
