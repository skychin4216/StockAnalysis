# -*- coding: utf-8 -*-
"""回撤清仓阈值分析（临时，用完即删）。
建分批并行净值曲线（真实费率/100万/每只5万），测试不同清仓阈值后果，
并量化"回撤后反弹/主升浪"幅度，回答"回撤多少清仓最合适"。"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _full_cycle_backtest import (load_cache, collect_signals, simulate_trade,
                                  SELL_RULES, LOT_SIZE)

CR, CMIN, ST = 0.0001, 0.0, 0.001  # 真实费率（万1/免5）


def build_trades(period):
    cache = load_cache()
    dates = set()
    for code, ent in cache.items():
        for s in (ent.get("snaps") or []):
            dates.add(s["date"])
    all_dates = sorted(dates)
    d2i = {d: i for i, d in enumerate(all_dates)}
    sigs, _ = collect_signals(cache, all_dates, d2i, period)
    rule = SELL_RULES[period]
    trades = [simulate_trade(cache, all_dates, sig, rule) for sig in sigs]
    return [t for t in trades if t]


def batch_equity(trades, capital, batch_cap):
    days = sorted({t["buy"] for t in trades} | {t["sell"] for t in trades})
    by_day = {d: {"buy": [], "sell": []} for d in days}
    for t in trades:
        by_day[t["sell"]]["sell"].append(t)
        by_day[t["buy"]]["buy"].append(t)
    cash = float(capital)
    pos = {}
    net = [1.0]

    def bf(a):
        return max(CMIN, a * CR)

    def sf(a):
        return max(CMIN, a * CR) + a * ST

    for d in days:
        for t in by_day[d]["sell"]:
            e = pos.pop(t.get("code", ""), None)
            if e is None:
                continue
            fee = sf(e["exit"] * e["qty"])
            cash += e["exit"] * e["qty"] - fee
        for t in by_day[d]["buy"]:
            code = t.get("code", "")
            if code in pos:
                continue
            entry = t["entry"]
            if entry <= 0:
                continue
            avail = min(batch_cap, cash)
            qty = int(avail / entry / LOT_SIZE) * LOT_SIZE
            if qty < LOT_SIZE or cash < entry * qty + bf(entry * qty):
                continue
            fee = bf(entry * qty)
            cash -= entry * qty + fee
            pos[code] = {"qty": qty, "exit": t["exit"]}
        held = sum(e["exit"] * e["qty"] for e in pos.values())
        net.append((cash + held) / float(capital))
    # 期末平仓
    for e in list(pos.values()):
        fee = sf(e["exit"] * e["qty"])
        cash += e["exit"] * e["qty"] - fee
    net.append(cash / float(capital))
    return net


def dd_series(net):
    peak = 1.0
    dds = []
    for v in net:
        peak = max(peak, v)
        dds.append(v / peak - 1)
    return dds


def forward_rebound(dds, net, bucket):
    """每个回撤段（dd<=-bucket）从低点到达后续新高的反弹幅度。"""
    reb = []
    i = 0
    n = len(dds)
    while i < n:
        if dds[i] <= -bucket / 100.0:
            trough = net[i]
            trough_i = i
            j = i
            while j < n:
                if net[j] < trough:
                    trough = net[j]
                    trough_i = j
                if dds[j] >= 0:
                    break
                j += 1
            pk = trough
            k = trough_i
            while k < n:
                if net[k] > pk:
                    pk = net[k]
                if dds[k] <= -bucket / 100.0 and k > trough_i:
                    break
                k += 1
            reb.append(pk / trough - 1)
            i = j if j > i else i + 1
        else:
            i += 1
    return reb


def analyze(label, trades):
    net = batch_equity(trades, 1_000_000, 50_000)
    dds = dd_series(net)
    maxdd = min(dds) * 100
    print(f"\n=== {label} ===  成交 {len(trades)} 笔 | 最终净值 {net[-1]:.3f} ({ (net[-1]-1)*100:+.1f}%) | 最大回撤 {maxdd:.2f}%")
    print(f"  {'清仓阈值':>8} | {'触发点净值':>10} {'触发即收益':>10} | 说明")
    results = []
    for D in [3, 5, 8, 10, 12, 15, 20]:
        trig = None
        for i, v in enumerate(net):
            if dds[i] <= -D / 100.0:
                trig = i
                break
        if trig is None:
            final = net[-1]
            note = "全程未触发 → 拿到完整收益"
        else:
            final = net[trig]
            note = "在低点清仓，错失后续反弹"
        results.append((D, final, (final - 1) * 100, trig is not None))
        print(f"  {'-' + str(D) + '%':>8} | {final:>10.3f} {(final-1)*100:>+9.1f}% | {note}")
    print("  回撤后反弹/主升浪（从回撤低点 → 后续新高 的平均涨幅）：")
    for bucket in [5, 8, 10, 12, 15]:
        reb = forward_rebound(dds, net, bucket)
        if reb:
            avg = sum(reb) / len(reb)
            print(f"    回撤<=-{bucket}%: 段数 {len(reb)} | 反弹均值 {avg*100:+.1f}% (min {min(reb)*100:+.1f}% / max {max(reb)*100:+.1f}%)")
        else:
            print(f"    回撤<=-{bucket}%: 无样本")


if __name__ == "__main__":
    per = {}
    for p in ["超短线", "短线", "中线", "长线"]:
        per[p] = build_trades(p)
        analyze(p, per[p])
    combined = [t for v in per.values() for t in v]
    analyze("组合(四周期并行)", combined)
