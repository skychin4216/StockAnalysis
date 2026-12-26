# -*- coding: utf-8 -*-
"""分时量价四象限闸接入做T的 A/B 回测（2026-12-24）。

口径（全池 1 分钟线，30 分钟窗，ETF/个股统一）：
  · 每个 30 分钟窗模拟一次「高抛 → 下个窗低吸买回」的反T（卖在窗内高点×0.999、
    买在下窗低点×1.001，按 100 股整数倍，扣双边费 0.06% 或最低 6 元）；
  · 基线 A：所有高抛都允许下窗低吸；
  · 处理 B：若**下窗**四象限 = 放量下跌·高位/中位（统计上证样本 后30m -0.442%~-0.924%），
    则禁止下窗低吸买回，改为当日收盘价买回（避免接飞刀，代价是可能错过最低点）；
  · 对照指标：平均单笔净收益、胜率、盈亏比、总净收益、最大回撤（按窗累计）。

输出 data/stats_archive/vp_quadrant_t_ab.json。只读，不接生产；结论决定是否开启
data/qmt_order_monitor.json::vp_quadrant_gate。
"""
from __future__ import print_function

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from intraday_vp_quadrant import load_days, classify, WINDOWS  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "vp_quadrant_t_ab.json")
FEE_RATE = 0.0006
MIN_FEE = 6.0
QTY = 10000  # 统一 1 万股口径，便于绝对元比较


def summarize(trades):
    n = len(trades)
    if not n:
        return {"n": 0}
    wins = [x for x in trades if x > 0]
    losses = [x for x in trades if x < 0]
    tot = sum(trades)
    eq, peak, mdd = 0.0, 0.0, 0.0
    for x in trades:
        eq += x
        peak = max(peak, eq)
        mdd = min(mdd, eq - peak)
    return {
        "n": n, "total_yuan": round(tot, 1), "avg_yuan": round(tot / n, 2),
        "win_rate": round(100.0 * len(wins) / n, 1),
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "pf": round(sum(wins) / abs(sum(losses)), 3) if losses and sum(losses) else None,
        "max_dd_yuan": round(mdd, 1),
    }


def run():
    days = load_days()
    base, gated, focus_base, focus_gated = [], [], [], []
    blocked = 0
    for day, by_code in days:
        for code, bars in by_code.items():
            day_avg_v = sum(b["v"] for b in bars) / len(bars)
            hi = max(b["h"] for b in bars)
            lo = min(b["l"] for b in bars)
            close_day = bars[-1]["c"]
            if hi <= lo or day_avg_v <= 0:
                continue
            wins = []
            for ws, we in WINDOWS:
                wb = [b for b in bars if ws <= b["hhmm"] < we] if we < 1500 \
                    else [b for b in bars if ws <= b["hhmm"] <= 1500]
                if len(wb) >= 20:
                    wins.append((ws, wb))
            for i in range(len(wins) - 1):
                _, wb = wins[i]
                _, nb = wins[i + 1]
                sell_px = max(b["h"] for b in wb) * 0.999
                buy_low = min(b["l"] for b in nb) * 1.001
                n_avg_v = sum(b["v"] for b in nb) / len(nb)
                n_chg = (nb[-1]["c"] - nb[0]["c"]) / nb[0]["c"] * 100.0
                n_pos = (nb[-1]["c"] - lo) / (hi - lo)
                n_label = classify(n_avg_v / day_avg_v, n_chg)
                n_bucket = "高位" if n_pos >= 0.7 else ("低位" if n_pos <= 0.3 else "中位")
                fee = max(MIN_FEE, (sell_px + buy_low) * QTY * FEE_RATE / 2)
                pnl_a = (sell_px - buy_low) * QTY - fee
                # B：下窗放量下跌且非低位 → 禁低吸，改当日收盘买回
                skip = (n_label == "放量下跌" and n_bucket != "低位")
                buy_b = close_day if skip else buy_low
                fee_b = max(MIN_FEE, (sell_px + buy_b) * QTY * FEE_RATE / 2)
                pnl_b = (sell_px - buy_b) * QTY - fee_b
                base.append(pnl_a)
                gated.append(pnl_b)
                if skip:
                    blocked += 1
                if code == "588170.SH":
                    focus_base.append(pnl_a)
                    focus_gated.append(pnl_b)
    doc = {
        "asof": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "data/minute_history/*.json + data/qmt_bridge/minute_export.json",
        "rule": "高抛(窗高×0.999)→下窗低吸(低×1.001)；B 组在下窗放量下跌·高位/中位时改收盘买回",
        "qty": QTY, "fee_rate": FEE_RATE, "min_fee": MIN_FEE,
        "day_count": len(days), "blocked_count": blocked,
        "baseline": summarize(base), "vp_quadrant_gate": summarize(gated),
        "focus_588170": {"baseline": summarize(focus_base), "vp_quadrant_gate": summarize(focus_gated)},
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return doc


def main():
    doc = run()
    print("样本 %d 天，触发买回闸 %d 笔" % (doc["day_count"], doc["blocked_count"]))
    for k in ("baseline", "vp_quadrant_gate"):
        v = doc[k]
        print("  %-18s n=%-5d 总%s元 均%s元/笔 胜%s%% PF=%s 最大回撤%s元" % (
            k, v["n"], v["total_yuan"], v["avg_yuan"], v["win_rate"], v["pf"], v["max_dd_yuan"]))
    print("  588170: 基线 %s / 闸 %s" % (
        doc["focus_588170"]["baseline"]["avg_yuan"],
        doc["focus_588170"]["vp_quadrant_gate"]["avg_yuan"]))
    print("输出 →", OUT)


if __name__ == "__main__":
    main()
