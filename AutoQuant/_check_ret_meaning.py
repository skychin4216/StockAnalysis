# -*- coding: utf-8 -*-
"""核实「累计+27534%」的真实资金含义：
4496 笔交易是否时间重叠？累计收益 = 每笔独立等额本金的收益率之和，
真实资金收益需要按「资金池 + 同时持仓份数」折算。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import walk_forward as runner  # noqa: E402


def main():
    # 复用 run_walk_forward 的样本外交易（拟合后）
    result = runner.run_walk_forward(step="month", start=None,
                                     progress_cb=lambda t: None)
    agg = result["aggregate"]["after"]
    trades = []
    for r in result["windows"]:
        trades.extend(r["after"]["trades"])
    print(f"样本外交易 {len(trades)} 笔 | 胜率 {agg['win_rate']:.1f}% | 平均每笔 {agg['avg_ret']:+.2f}% | 累计 {agg['total_ret']:+.2f}%")

    buys = sorted(t["buy"] for t in trades)
    sells = sorted(t["sell"] for t in trades)
    print(f"时间跨度: {buys[0]} ~ {sells[-1]}")

    # 日级持仓：统计每日同时持仓数
    all_dates = sorted({t["buy"] for t in trades} | {t["sell"] for t in trades})
    # 重建完整交易日列表（用缓存里的）
    from _full_cycle_backtest import load_cache
    cache = load_cache()
    cal = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    di = {d: i for i, d in enumerate(cal)}

    pos = {}  # date -> 持仓笔数
    for t in trades:
        i0 = di.get(t["buy"])
        i1 = di.get(t["sell"])
        if i0 is None or i1 is None:
            continue
        for i in range(i0, i1 + 1):
            d = cal[i]
            pos[d] = pos.get(d, 0) + 1
    days = sorted(pos)
    avg_hold = sum(pos.values()) / len(days)
    print(f"覆盖交易日 {len(days)} 天 | 每日平均同时持仓 {avg_hold:.1f} 笔 | 峰值 {max(pos.values())} 笔")

    # 关键折算：累计 = Σ单笔收益率。若资金池 P、同时持仓 K 份，每份 P/K
    # 真实收益 = P/K × Σ(ret/100) = P × (Σret/100) / K
    total_ratio = agg["total_ret"] / 100.0          # 275.34 倍（单笔本金）
    P = 1_000_000
    print("\n--- 100万资金池 × 不同同时持仓份数 K（每笔投入 P/K）---")
    for K in (5, 10, 20, round(avg_hold), 50):
        per_share = P / K
        gain = per_share * total_ratio
        print(f"K={K:<3} 每笔 {per_share/10000:.1f}万 | 累计盈利 {gain/10000:.0f} 万 | 相对本金 +{gain/P*100:.0f}%")

    # 最严谨：日级净值模拟（每笔收益按持仓天数分摊到每日，逐日累计）
    print("\n--- 日级净值模拟（资金池 100 万，每笔收益按持仓天数分摊）---")
    for K in (round(avg_hold), 20, 10):
        P = 1_000_000
        share = P / K
        daily = {}
        for t in trades:
            i0 = di.get(t["buy"])
            i1 = di.get(t["sell"])
            if i0 is None or i1 is None:
                continue
            n = max(1, i1 - i0)
            gain = share * (t["ret"] / 100.0)
            per_day = gain / n
            for i in range(i0, i1 + 1):
                daily[cal[i]] = daily.get(cal[i], 0.0) + per_day
        nav, peak, mdd, cum = 0.0, 0.0, 0.0, 0.0
        for d in cal:
            if d in daily:
                nav += daily[d]
                peak = max(peak, nav)
                mdd = min(mdd, nav - peak)
        print(f"K={K:<3} 期末净值 {P+nav:,.0f} 元（+{nav/P*100:+.1f}%）| 最大回撤 {abs(mdd)/P*100:.1f}%")

    # 亏损单明细（用户关心：错误情况）
    losses = sorted([t for t in trades if t["ret"] < 0], key=lambda t: t["ret"])
    print(f"\n亏损单 {len(losses)} 笔 ({len(losses)/len(trades)*100:.1f}%)，最差 5 笔:")
    for t in losses[:5]:
        print(f"  {t['name']} 买{t['buy']}@{t['entry']:.2f} 卖{t['sell']}@{t['exit']:.2f} {t['ret']:+.1f}% [{t['reason']}]")
    avg_loss = sum(t["ret"] for t in losses) / len(losses)
    wins = [t for t in trades if t["ret"] > 0]
    avg_win = sum(t["ret"] for t in wins) / len(wins)
    print(f"平均盈利单 +{avg_win:.2f}% | 平均亏损单 {avg_loss:.2f}% | 盈亏比 {abs(avg_win/avg_loss):.2f}")


if __name__ == "__main__":
    main()
