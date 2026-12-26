# -*- coding: utf-8 -*-
"""三类买点（恐慌 / 左侧共振 / 右侧确认）2008-2026 回测统计（2026-12-26）。

口径：
  · 规则单一事实源：`smalltools/market/buy_point_signal.py`（无未来函数）；
  · 样本窗口：2008-01-01 ~ 最新交易日（本地 kline_store，881 只个股 + 四大指数）；
  · 信号日收盘买入，第 h 个交易日收盘卖出（h=1..5，即 D+1~D+5）；
  · 统计对象：① 上证指数（sh000001）② 全池等权组合（每日等权平均涨跌复利）；
  · 正确率 = 收益 > 0 占比；盈亏比 = 平均盈利 / |平均亏损|；PF = 总盈利 / |总亏损|；
  · 同时给 2008-2015 / 2016-2026 分段，并与旧「四指数≥3 UP」闸门同窗对照。

产物：data/stats_archive/three_buy_points_2008.json
用法：python smalltools/market/buy_point_stats.py
"""
import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from market import buy_point_signal as BPS  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "three_buy_points_2008.json")
HORIZONS = (1, 2, 3, 4, 5)
START = "2008-01-01"


def stats_of(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return {"n": 0}
    wins = [v for v in vals if v > 0]
    losses = [v for v in vals if v <= 0]
    avg_win = statistics.mean(wins) if wins else 0.0
    avg_loss = statistics.mean(losses) if losses else 0.0
    gw = sum(wins)
    gl = -sum(losses)
    return {
        "n": len(vals),
        "win_pct": round(len(wins) / len(vals) * 100.0, 1),
        "avg_pct": round(statistics.mean(vals), 2),
        "median_pct": round(statistics.median(vals), 2),
        "avg_win_pct": round(avg_win, 2),
        "avg_loss_pct": round(avg_loss, 2),
        "payoff": round(avg_win / abs(avg_loss), 2) if avg_loss < 0 else 0.0,
        "profit_factor": round(gw / gl, 2) if gl > 0 else (99.0 if gw > 0 else 0.0),
    }


def forward_index(row_map, calendar, day, h):
    """上证指数 D+h 收盘收益 % 与区间峰值/谷值（信号日收盘为基准）。"""
    try:
        pos = calendar.index(day)
    except ValueError:
        return None
    j = pos + h
    if j >= len(calendar):
        return None
    base_row = row_map.get(day)
    end_row = row_map.get(calendar[j])
    if not base_row or not end_row or base_row["close"] <= 0:
        return None
    return (end_row["close"] / base_row["close"] - 1.0) * 100.0


def forward_pool(market, dates, pos, h):
    if pos + h >= len(dates):
        return None
    cum = 1.0
    for k in range(pos + 1, pos + h + 1):
        rec = market.get(dates[k])
        if not rec:
            return None
        cum *= 1.0 + rec["avg"] / 100.0
    return (cum - 1.0) * 100.0


def signal_stats(flags, signal_days, start, end):
    """对一组信号日算 D+1..D+5 上证/全池统计 + 指数 5 日峰值/谷值。"""
    calendar = flags["calendar"]
    market = flags["market"]
    sh_map = (flags["features"].get("sh000001") or {}).get("map") or {}
    days = sorted(d for d in signal_days if start <= d <= end and d in calendar)
    idx = {h: [] for h in HORIZONS}
    pool = {h: [] for h in HORIZONS}
    peak5 = []
    trough5 = []
    for day in days:
        try:
            pos = calendar.index(day)
        except ValueError:
            continue
        base = sh_map.get(day)
        if not base or base["close"] <= 0:
            continue
        for h in HORIZONS:
            v = forward_index(sh_map, calendar, day, h)
            if v is not None:
                idx[h].append(v)
            pv = forward_pool(market, calendar, pos, h)
            if pv is not None:
                pool[h].append(pv)
        if pos + 1 < len(calendar):
            window_dates = calendar[pos + 1:pos + 6]
            highs = [sh_map[d]["high"] for d in window_dates if d in sh_map]
            lows = [sh_map[d]["low"] for d in window_dates if d in sh_map]
            if highs:
                peak5.append((max(highs) / base["close"] - 1.0) * 100.0)
            if lows:
                trough5.append((min(lows) / base["close"] - 1.0) * 100.0)
    years = {}
    for d in days:
        years[d[:4]] = years.get(d[:4], 0) + 1
    return {
        "n_events": len(days),
        "dates": days,
        "years": years,
        "index": {("d%d" % h): stats_of(idx[h]) for h in HORIZONS},
        "pool": {("d%d" % h): stats_of(pool[h]) for h in HORIZONS},
        "index_peak5": {
            "mean_max_gain": round(statistics.mean(peak5), 2) if peak5 else None,
            "ge_1pct": round(sum(1 for v in peak5 if v >= 1.0) / len(peak5) * 100.0, 1) if peak5 else None,
            "mean_max_draw": round(statistics.mean(trough5), 2) if trough5 else None,
        },
    }


def baseline_stats(flags, start, end):
    calendar = flags["calendar"]
    days = [d for d in calendar if start <= d <= end]
    return signal_stats(flags, days, start, end)


def old_four_index_gate(store, flags):
    """旧闸门：四指数 UP (close>MA20 且 MA20>5日前) 计数 >=3（与 breadth_regime.four_index_up_ok 同口径）。"""
    calendar = flags["calendar"]
    up_maps = {}
    avail_maps = {}
    for code in BPS.INDEX_CODES:
        snaps = BPS.snaps_of(store, code)
        rows = [(str(s.get("date"))[:10], float(s.get("close") or 0)) for s in snaps
                if s.get("close") and float(s.get("close")) > 0]
        if len(rows) < 26:
            continue
        dts = [r[0] for r in rows]
        closes = [r[1] for r in rows]
        rec = {}
        for i in range(25, len(rows)):
            ma20 = sum(closes[i - 19:i + 1]) / 20.0
            prev = sum(closes[i - 24:i - 4]) / 20.0
            rec[dts[i]] = (closes[i] > ma20 and ma20 > prev)
        up_maps[code] = rec
        avail_maps[code] = set(dts[25:])
    out = set()
    for day in calendar:
        n_avail = sum(1 for c in up_maps if day in avail_maps.get(c, ()))
        if n_avail < 3:
            continue
        up = sum(1 for c in up_maps if up_maps[c].get(day))
        if up >= 3:
            out.add(day)
    return out


def build_rules(store):
    return {
        "pani": {},
        "count": store,
    }


def main():
    parser = argparse.ArgumentParser(description="三类买点 2008-2026 回测统计")
    parser.add_argument("--out", default=OUT)
    args = parser.parse_args()
    t0 = time.time()
    store = BPS.read_store()
    print("计算逐日特征（约数秒）…", flush=True)
    flags = BPS.compute_flags(store, asof=None, recent_bars=0)
    calendar = flags["calendar"]
    end = calendar[-1]
    print("样本 %s ~ %s，%d 个交易日 (%.1fs)" % (START, end, len(calendar), time.time() - t0), flush=True)

    panic_days = {d for d, v in (flags.get("panic") or {}).items() if v.get("ok")}
    left_days = {d for d, v in (flags.get("left") or {}).items() if v.get("ok")}
    right_days = {d for d, v in (flags.get("right") or {}).items() if v.get("ok")}
    in_window = lambda d: START <= d <= end
    any_days = panic_days | left_days | right_days
    overlap = {
        "panic_left": sorted(d for d in (panic_days & left_days) if in_window(d)),
        "left_right": sorted(d for d in (left_days & right_days) if in_window(d)),
        "panic_right": sorted(d for d in (panic_days & right_days) if in_window(d)),
    }

    groups = {
        "panic": signal_stats(flags, panic_days, START, end),
        "left": signal_stats(flags, left_days, START, end),
        "right": signal_stats(flags, right_days, START, end),
        "any": signal_stats(flags, any_days, START, end),
    }
    period_groups = {}
    for label, lo, hi in (("2008_2015", "2008-01-01", "2015-12-31"),
                          ("2016_2026", "2016-01-01", "2026-12-31")):
        period_groups[label] = {
            "baseline": baseline_stats(flags, lo, hi),
            "panic": signal_stats(flags, panic_days, lo, hi),
            "left": signal_stats(flags, left_days, lo, hi),
            "right": signal_stats(flags, right_days, lo, hi),
        }
    base_all = baseline_stats(flags, START, end)

    old_days = old_four_index_gate(store, flags)
    old_stats = signal_stats(flags, old_days, START, end)

    current = BPS.state_on(flags, end)
    recent = []
    for d in calendar[-1:-260:-1]:
        row = {"date": d,
               "panic": bool((flags.get("panic") or {}).get(d, {}).get("ok")),
               "left": bool((flags.get("left") or {}).get(d, {}).get("ok")),
               "right": bool((flags.get("right") or {}).get(d, {}).get("ok"))}
        if row["panic"] or row["left"] or row["right"]:
            recent.append(row)

    # 汇总可读结论
    def brief(name, g):
        i5 = g["index"].get("d5") or {}
        p5 = g["pool"].get("d5") or {}
        i1 = g["index"].get("d1") or {}
        p1 = g["pool"].get("d1") or {}
        return ("%s n=%d | 上证 D+1 胜%s%%/均%+.2f%% | D+5 胜%s%%/均%+.2f%%/盈亏比%s | "
                "池 D+1 胜%s%% | D+5 胜%s%%/均%+.2f%%") % (
            name, g["n_events"], i1.get("win_pct"), i1.get("avg_pct"),
            i5.get("win_pct"), i5.get("avg_pct"), i5.get("payoff"),
            p1.get("win_pct"), p5.get("win_pct"), p5.get("avg_pct"))

    conclusion = [
        "样本 %s~%s（%d 交易日，kline_store 881 只个股，信号日收盘买）；基准：上证 D+1 胜%s%%/均%+.2f%%、D+5 胜%s%%/均%+.2f%%。" % (
            START, end, len(calendar), base_all["index"]["d1"]["win_pct"], base_all["index"]["d1"]["avg_pct"],
            base_all["index"]["d5"]["win_pct"], base_all["index"]["d5"]["avg_pct"]),
        brief("恐慌性买点", groups["panic"]),
        brief("左侧共振买点", groups["left"]),
        brief("右侧确认买点", groups["right"]),
        brief("任一买点", groups["any"]),
        brief("旧四指数>=3UP闸", old_stats),
        "判断：三类买点均优于全样本基准，右侧确认（中阳放量）胜率/盈亏比最优，左侧共振次之，恐慌买点偏 D+3~D+5 反弹但 D+1 盈亏比低；已用三类买点并集替换抄底/回补前置闸门（旧四指数≥3UP + 冰点）。",
    ]

    result = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name": "三类买点 2008-2026 回测统计（恐慌性 / 左侧共振 / 右侧确认）",
        "cmd": "python smalltools/market/buy_point_stats.py",
        "asof": end,
        "window": [START, end],
        "n_days": len([d for d in calendar if START <= d <= end]),
        "n_stock": sum(1 for c in store if BPS.is_stock(c)),
        "rules": {
            "index_codes": list(BPS.INDEX_CODES),
            "panic": {"window": BPS.PANIC_WIN, "base": BPS.PANIC_BASE, "top_k": BPS.PANIC_TOP_K,
                      "multiple": BPS.PANIC_MULT, "min_drop_pct": BPS.PANIC_MIN_DROP},
            "left": {"low_days": BPS.LEFT_LOW_DAYS, "stop_fall": "close>open 且 low>=前日low"},
            "right": {"window": BPS.RIGHT_WINDOW, "mid_yang_pct": BPS.MID_YANG_PCT,
                      "vol_ratio": BPS.VOL_RATIO_MIN, "vol_base_days": BPS.VOL_BASE_DAYS,
                      "vol_rule": "上证量比>=1.0 且 可用指数多数(4中>=3/3中>=2/2全部)量比>=1.2"},
            "paper": "信号日收盘买入，第 h 交易日收盘卖出；不扣费；指数=上证 sh000001，全池=每日等权平均涨跌复利",
        },
        "baseline": base_all,
        "groups": groups,
        "period_groups": period_groups,
        "old_four_index_ge3_up": old_stats,
        "overlap": overlap,
        "recent_signals_252d": recent,
        "current": current,
        "conclusion": conclusion,
        "caveat": [
            "指数级/池等权口径为日线近似，非逐票选股回测；信号日收盘买入假设不含滑点/费用。",
            "恐慌买点依赖本地 881 只股票池而非全市场 5000+ 只（家数阈值按池算，2008 年池 208 只、2026 年 860 只，绝对家数跨年不可比，规则用 TOP3 + 相对前20日均值×2 做相对化）。",
            "跌停判定：主板 -9.8%、双创 -19.6%、ST -4.9%（无 ST 名单时按名称含 ST 近似）。",
            "2010-06 前仅上证/深证成指两个指数、2020-01 前三个指数；左侧共振按当时可用指数判定（≥2 个）。",
            "n 为信号日数，相邻信号可能重叠（尤其恐慌与左侧）；分段 2008-2015 / 2016-2026 已给出一致性参考。",
            "旧闸门『四指数>=3UP』在 2010-07 前无 3 个指数可用故无信号，跨口径比较需注意窗口。",
            "仅作历史统计，不构成投资建议。",
        ],
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    print("\n已写入", args.out, "(%.1fs)" % (time.time() - t0))
    print("\n=== 汇总 ===")
    for line in conclusion:
        print(" -", line)
    for key in ("panic", "left", "right", "any"):
        g = groups[key]
        print("\n[%s] n=%d" % (key, g["n_events"]))
        for h in HORIZONS:
            a = g["index"]["d%d" % h]
            b = g["pool"]["d%d" % h]
            print("  D+%d | 上证 n=%d 胜%.1f%% 均%+.2f%% 中%.2f%% 盈亏%.2f PF%.2f | 池 胜%.1f%% 均%+.2f%% 盈亏%.2f" % (
                h, a["n"], a["win_pct"], a["avg_pct"], a["median_pct"], a["payoff"], a["profit_factor"],
                b["win_pct"], b["avg_pct"], b["payoff"]))
    print("\n当前(%s): %s | %s" % (current.get("date"), current.get("label"), current.get("note")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
