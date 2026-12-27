# -*- coding: utf-8 -*-
"""588170 斜率窗口 / 分桶粒度 / 卖单改价幅度 实证 A/B（2026-12-27）。

回答用户三问：
  1) 分桶 3min 还是 5min？斜率窗口 3min 还是 5min？会不会错过 0.938 这种尖峰？
  2) 买单/卖单未成交时价格如何变化，四个方向各应该怎么处理？
  3) 卖单斜率向下时改价 cur-0.001（1tick）还是 cur*0.995（0.5%）？

口径：QMT 60s DAT 243 完整交易日 1m，无未来函数（信号只用信号时刻及之前收盘价）。
产物：data/stats_archive/t_588170_slope_window_ab.json
用法：python smalltools/bt/t_slope_window_ab.py
"""
from __future__ import print_function

import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for p in (TOOLS, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from bt import t_time_opt_588170 as BASE  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_slope_window_ab.json")
TICK = 0.001
WINDOWS = (2, 3, 5, 10)
THRESHOLDS = (0.20, 0.30, 0.50)
CONSISTENCY = 0.70
LOT = 20000   # 588170 稳健档单轮股数


def wall_min(hm):
    return (hm // 100) * 60 + (hm % 100)


def detect_slope(closes, idx, win_min, thr_pct, consistency=CONSISTENCY):
    """只用 idx 及之前 win_min 分钟的 1m 收盘价（无未来），返回 (dir, pct, consistency) 或 None。

    win_min 分钟跨度 = win_min+1 根 1m 收盘价；至少 3 根以计算方向一致性。
    """
    n = max(3, int(win_min) + 1)
    lo = max(0, idx - n + 1)
    seg = closes[lo:idx + 1]
    if len(seg) < 3:
        return None
    p0, p1 = seg[0], seg[-1]
    if p0 <= 0:
        return None
    pct = (p1 / p0 - 1.0) * 100.0
    if abs(pct) < 1e-9:
        return None
    up = pct > 0
    diffs = [seg[i] - seg[i - 1] for i in range(1, len(seg))]
    same = sum(1 for d in diffs if (d > 0) == up and abs(d) > 1e-9)
    cons = same / max(1, len(diffs))
    if abs(pct) < thr_pct or cons < consistency:
        return None
    return ("up" if up else "down", pct, cons)


def peak_events(days):
    """尖峰回落事件：前 5 分钟上涨 >=0.8%，随后 3 分钟内从峰值回落 >=0.5%。"""
    out = []
    for d, bs in days:
        cl = [b["c"] for b in bs]
        for i in range(6, len(bs) - 3):
            pre = cl[i - 5]
            peak = max(cl[i - 2:i + 3])
            if peak <= 0 or (peak / pre - 1) * 100 < 0.80:
                continue
            pi = i - 2 + cl[i - 2:i + 3].index(peak)
            fut = cl[pi + 1:pi + 4]
            if not fut or (min(fut) / peak - 1) * 100 > -0.50:
                continue
            out.append({"date": d, "peak_i": pi, "peak_hm": bs[pi]["hm"],
                        "peak_px": peak, "drop3_pct": round((min(fut) / peak - 1) * 100, 3),
                        "day": d, "i": pi})
    # 去重：同一波峰 15 分钟内只保留最早一次
    dedup, last = [], {}
    for e in sorted(out, key=lambda x: (x["date"], x["peak_i"])):
        prev = last.get(e["date"])
        if prev is not None and wall_min(e["peak_hm"]) - wall_min(prev["peak_hm"]) < 15:
            continue
        dedup.append(e)
        last[e["date"]] = e
    return dedup


def window_ab(days, events):
    """不同斜率窗口对尖峰回落的探测延迟与误报率。"""
    day_map = dict(days)
    res = []
    for win in WINDOWS:
        for thr in THRESHOLDS:
            delays, caught, hit, total = [], 0, 0, 0
            for e in events:
                bs = day_map[e["day"]]
                cl = [b["c"] for b in bs]
                pi = e["peak_i"]
                # 从峰值当分钟起，看多久出现「down」斜率信号
                hit_ev = None
                for k in range(pi, min(pi + 8, len(bs))):
                    s = detect_slope(cl, k, win, thr)
                    if s and s[0] == "down":
                        hit_ev = (wall_min(bs[k]["hm"]) - wall_min(e["peak_hm"]), cl[k])
                        break
                if hit_ev is not None:
                    caught += 1
                    delays.append(hit_ev[0])
                # 全样本抽样（每 20 分钟）统计 down 信号后 10 分钟继续下跌 >=0.3% 的命中率
                for k in range(10, len(bs) - 11, 20):
                    s = detect_slope(cl, k, win, thr)
                    if s and s[0] == "down":
                        total += 1
                        if (min(cl[k + 1:k + 11]) / cl[k] - 1) * 100 <= -0.30:
                            hit += 1
            res.append({"window_min": win, "threshold_pct": thr,
                        "events": len(events), "caught": caught,
                        "catch_pct": round(caught * 100.0 / max(1, len(events)), 1),
                        "median_delay_min": round(statistics.median(delays), 1) if delays else None,
                        "mean_delay_min": round(statistics.mean(delays), 2) if delays else None,
                        "down_hit_n": total,
                        "down_hit_pct": round(hit * 100.0 / max(1, total), 1)})
    return res


def sell_replace_ab(days):
    """卖单未成交且斜率向下：撤改到 cur-0.001 / cur-0.002 / cur*0.997 / cur*0.995 的成交与价格。"""
    modes = [("cur-0.001", lambda p: round(p - 0.001, 3)),
             ("cur-0.002", lambda p: round(p - 0.002, 3)),
             ("cur*0.997", lambda p: round(p * 0.997, 3)),
             ("cur*0.995", lambda p: round(p * 0.995, 3))]
    sig_list = []
    for d, bs in days:
        cl = [b["c"] for b in bs]
        for i in range(10, len(bs) - 11):
            s = detect_slope(cl, i, 3, 0.30)
            if s and s[0] == "down":
                sig_list.append((bs, i, cl[i]))
    out = []
    for name, fn in modes:
        fills, prices, slippage, fill_mins = 0, [], [], []
        for bs, i, cur in sig_list:
            ask = fn(cur)
            if ask <= 0:
                continue
            fut = bs[i + 1:i + 11]
            hit = next((j for j, b in enumerate(fut) if b["h"] >= ask), None)
            if hit is not None:
                fills += 1
                prices.append(ask)
                slippage.append((cur - ask) / TICK)
                fill_mins.append(hit + 1)
        avg_ticks = statistics.mean(slippage) if slippage else 0.0
        out.append({"mode": name, "signals": len(sig_list),
                    "fill_10min": fills,
                    "fill_pct": round(fills * 100.0 / max(1, len(sig_list)), 1),
                    "avg_giveup_ticks": round(avg_ticks, 2),
                    "avg_giveup_yuan_per_round": round(avg_ticks * TICK * LOT, 2),
                    "avg_fill_min": round(statistics.mean(fill_mins), 2) if fill_mins else None,
                    "avg_sell_px": round(statistics.mean(prices), 4) if prices else None})
    return out


def main():
    t0 = time.time()
    days = BASE.load_minute_days()
    events = peak_events(days)
    wa = window_ab(days, events)
    sr = sell_replace_ab(days)
    peak_days = sorted({e["date"] for e in events})
    res = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"),
           "days": len(days), "window": [days[0][0], days[-1][0]],
           "peak_drop_events": len(events), "peak_event_days": len(peak_days),
           "examples": [e for e in events if e["peak_hm"] in (1019, 1055)][:6],
           "slope_window_ab": wa, "sell_replace_ab": sr,
           "elapsed_s": round(time.time() - t0, 1)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("=== 尖峰回落事件 %d 次 / %d 日 ===" % (len(events), len(peak_days)))
    print("窗口  阈值%  捕获率  中位延迟  平均延迟  跌0.3%命中率")
    for r in wa:
        print("  %2d   %.2f   %5.1f%%   %5s分    %5s分   %5.1f%%"
              % (r["window_min"], r["threshold_pct"], r["catch_pct"],
                 r["median_delay_min"], r["mean_delay_min"], r["down_hit_pct"]))
    print("\n=== 卖单斜率向下·改价幅度 A/B（20000份/轮）===")
    for r in sr:
        print("  %-10s 成交 %5.1f%%  让价 %4.2f tick(%6.1f元/轮)  平均 %4.2f 分成交  均价 %.4f"
              % (r["mode"], r["fill_pct"], r["avg_giveup_ticks"],
                 r["avg_giveup_yuan_per_round"], r["avg_fill_min"] or 0, r["avg_sell_px"] or 0))
    print("\n报告 ->", OUT)


if __name__ == "__main__":
    main()
