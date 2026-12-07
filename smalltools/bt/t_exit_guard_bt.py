# -*- coding: utf-8 -*-
"""短T出场「防误卖」A/B 回测（2026-12-08 用户需求）。

## 问题
`smalltools/live/short_t_exit.py` 现在对短线持仓执行：
  +1% 卖 1/3 → +3% 再卖 1/3 → -3% 硬止损 → 卖过之后自高点回撤 1.5% 清剩余。
用户担心：「龙头 / 明显向上趋势 / wave 刚启动的票可能还有一整个波段，怕被误卖」。

## 做法
入场 = 生产同口径 WBO 主战场买点（`_mb_buy` 严格按信号日切片，无未来函数）
        + 振幅≥3% + 买点共振充要条件（`WBO_RES_REQUIRE=1` 同口径）。
        entry 价 = 信号次日开盘（涨停开盘无法买入 → 跳过）。
       （共振埋伏 +20 走 PC 下发文件，离线不可复现 → 本回测不含，只作方向性结论。）
出场 = 逐日 OHLC 模拟，判定顺序与 `short_t_exit.decide()` 一致：
        硬止损 → 回撤清仓 → 第二档 → 第一档。
对照臂 = 「豁免卖」：命中守护条件时不做分档兑现，改为「浮盈≥5% 才启动 3% 回撤清」，
         硬止损 -3% 一律保留（防误卖不能变成不设止损）。

## 用法
  python smalltools/bt/t_exit_guard_bt.py                    # 全池
  python smalltools/bt/t_exit_guard_bt.py --limit 60 --days 250   # 冒烟
"""
from __future__ import print_function

import argparse
import json
import os
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

STOP = -0.03
TAKE1, TAKE2 = 0.01, 0.03
TRAIL_BASE = 0.015
STEP = 1.0 / 3.0

# 臂：partials=是否做 +1%/+3% 分档；trail_act=启动回撤清仓所需最大浮盈；trail=回撤宽度
ARMS = {
    "A0_baseline":   dict(guard=None),
    "A1_trend_up":   dict(guard="trend_up"),
    "A2_wave_start": dict(guard="wave_start"),
    "A3_leader":     dict(guard="leader"),
    "A4_any":        dict(guard="any"),
    "A5_trend_t2":   dict(guard="trend_up", take1=False),
    "A6_hold_all":   dict(guard="all"),
    # 2026-12-08 持仓管理对照：纯持有到 N 日（无止损/无分档），检验「10日清仓闸/短T分档」是否划算
    "A7_hold5":      dict(hold_only=5),
    "A8_hold10":     dict(hold_only=10),
    "A9_hold15":     dict(hold_only=15),
    # 灾难止损版：持有到 N 日 + 只留 -6% 硬止损（不设分档/回撤），检验「宽止损」是否够用
    "A10_hold5_s6":  dict(hold_only=5, hold_stop=-0.06),
    "A11_hold10_s6": dict(hold_only=10, hold_stop=-0.06),
}


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _ma(vals, n, i):
    if i < n - 1:
        return None
    return sum(vals[i - n + 1:i + 1]) / float(n)


def _idx_flags(closes):
    """预计算 MA20/MA60 与 MA20 五日斜率（因果，只用 ≤i 数据）。"""
    n = len(closes)
    ma20 = [None] * n
    ma60 = [None] * n
    for i in range(n):
        ma20[i] = _ma(closes, 20, i)
        ma60[i] = _ma(closes, 60, i)
    return ma20, ma60


def _guards(row, i):
    """守护条件（全部因果，只用 ≤i 的 K 线）。同一 (trade,i) 只算一次（各臂共享）。"""
    cache = row.setdefault("gc", {})
    if i in cache:
        return cache[i]
    o, h, l, c = row["o"], row["h"], row["l"], row["c"]
    ma20, ma60 = row["ma20"], row["ma60"]
    g = {}
    if ma20[i] and ma60[i] and i >= 5 and ma20[i - 5]:
        g["trend_up"] = (c[i] > ma20[i] and ma20[i] > ma60[i] and ma20[i] > ma20[i - 5])
    else:
        g["trend_up"] = False
    g["wave_fresh"] = (i - row["sig_idx"]) <= 3
    # wave 刚启动（严格版）：收盘仍在 60 日低点上方 ≤8% 的底部区域
    lo60 = min(l[max(0, i - 59):i + 1]) if i >= 1 else l[i]
    g["wave_start"] = bool(lo60 > 0 and (c[i] / lo60 - 1) <= 0.08)
    # 龙头代理：近10日曾涨停，或近20日涨幅>15%且贴60日高
    up_lim = False
    for k in range(max(1, i - 9), i + 1):
        if c[k - 1] > 0 and c[k] / c[k - 1] - 1 >= 0.095:
            up_lim = True
            break
    ret20 = (c[i] / c[max(0, i - 20)] - 1) if c[max(0, i - 20)] > 0 else 0.0
    hi60 = max(h[max(0, i - 59):i + 1]) if i >= 1 else c[i]
    pos60 = (c[i] / hi60 - 1) if hi60 else 0.0
    g["leader"] = bool(up_lim or (ret20 > 0.15 and pos60 >= -0.05))
    g["any"] = g["trend_up"] or g["wave_start"] or g["leader"]
    g["all"] = True      # 对照臂：完全不分档（只留止损 + 5% 启动的 3% 回撤）
    cache[i] = g
    return g


def _simulate(row, e, arm, max_hold=15):
    """从 entry 索引 e 起逐日模拟一条臂。返回 dict(ret/exit_idx/exit_px/flags)。"""
    o, h, l, c = row["o"], row["h"], row["l"], row["c"]
    n = len(c)
    cost = o[e] or c[e]
    if cost <= 0:
        return None
    stop_px = cost * (1 + STOP)
    # 纯持有臂：信号次日买入后不动，第 N 日收盘卖出（持仓管理里「不设闸门」的对照）
    # 可叠加 hold_stop（如 -0.06）：只留灾难止损，不做分档/回撤
    if arm.get("hold_only"):
        hold_stop = arm.get("hold_stop")
        j_end = min(e + int(arm["hold_only"]), n) - 1
        j = j_end
        kind = "hold"
        if hold_stop:
            sp = cost * (1 + hold_stop)
            for k in range(e, j_end + 1):
                if l[k] <= sp:
                    j, kind = k, "stop"
                    break
        px = (min(o[j], cost * (1 + hold_stop)) if kind == "stop" else c[j])
        post_hi0 = 0.0
        for k in range(j + 1, min(j + 6, n)):
            post_hi0 = max(post_hi0, h[k])
        return {"ret": px / cost - 1, "days": j - e + 1, "exit_idx": j, "exit_px": px,
                "max_gain": max(h[e:j + 1]) / cost - 1,
                "miss5": (post_hi0 / px - 1) if post_hi0 else 0.0,
                "kinds": [kind]}
    peak = cost
    max_gain = 0.0
    stage = 0
    left = 1.0
    realized = 0.0
    exits = []
    exit_idx = None
    for i in range(e, min(e + max_hold, n)):
        # 1) 硬止损（跳空按开盘；两条臂一律保留）
        if l[i] <= stop_px:
            fill = min(o[i], stop_px) if o[i] > 0 else stop_px
            realized += left * fill
            exits.append(("stop", i, fill, left))
            left = 0.0
            exit_idx = i
            break
        g = _guards(row, i)
        guarded = bool(arm.get("guard")) and g.get(arm["guard"], False)
        if guarded:
            # 守护：不分档兑现，浮盈≥5% 才启动 3% 回撤清（让波段跑完）
            trail_act, trail, allow1, allow2 = 0.05, 0.03, False, False
        else:
            trail_act, trail = None, TRAIL_BASE
            allow1, allow2 = arm.get("take1", True), arm.get("take2", True)
        # 2) 回撤清仓（peak 只用「昨日及以前」的高点，避免「当日既算高点又算回撤」的日内错序）
        trail_on = (max_gain >= trail_act) if trail_act is not None else (stage >= 1)
        if trail_on and left > 0:
            trail_px = peak * (1 - trail)
            if l[i] <= trail_px:
                fill = min(o[i], trail_px) if o[i] > 0 else trail_px
                realized += left * fill
                exits.append(("trail", i, fill, left))
                left = 0.0
                exit_idx = i
                break
        # 3) 分档兑现
        if allow2 and stage < 2 and h[i] >= cost * (1 + TAKE2):
            px = max(cost * (1 + TAKE2), o[i])
            realized += left * STEP * px
            exits.append(("take2", i, px, left * STEP))
            left -= left * STEP
            stage = 2
        elif allow1 and stage < 1 and h[i] >= cost * (1 + TAKE1):
            px = max(cost * (1 + TAKE1), o[i])
            realized += left * STEP * px
            exits.append(("take1", i, px, left * STEP))
            left -= left * STEP
            stage = 1
        # 4) 收盘后更新日内高（供次日回撤判定）
        if h[i] > peak:
            peak = h[i]
        max_gain = max(max_gain, h[i] / cost - 1)
    if left > 0:
        j = min(e + max_hold, n) - 1
        realized += left * c[j]
        exits.append(("forced", j, c[j], left))
        exit_idx = j
        left = 0.0
    ret = realized / cost - 1
    avg_exit = realized / max(1e-9, sum(x[3] for x in exits)) if exits else cost
    post_hi = 0.0
    for k in range(exit_idx + 1, min(exit_idx + 6, n)):
        post_hi = max(post_hi, h[k])
    miss5 = (post_hi / avg_exit - 1) if (avg_exit > 0 and post_hi) else 0.0
    return {"ret": ret, "days": exit_idx - e + 1, "exit_idx": exit_idx,
            "exit_px": avg_exit, "max_gain": max_gain, "miss5": miss5,
            "kinds": [x[0] for x in exits]}


def _agg(rows):
    if not rows:
        return {"n": 0}
    rs = [r["ret"] for r in rows]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else float("inf")
    return {
        "n": len(rs),
        "avg": round(statistics.mean(rs) * 100, 3),
        "median": round(statistics.median(rs) * 100, 3),
        "win": round(len(wins) / float(len(rs)) * 100, 1),
        "pf": round(pf, 2) if pf != float("inf") else 99.0,
        "avg_days": round(statistics.mean([r["days"] for r in rows]), 1),
        "avg_max_gain": round(statistics.mean([r["max_gain"] for r in rows]) * 100, 2),
        "miss5_mean": round(statistics.mean([r["miss5"] for r in rows]) * 100, 2),
        "miss5_rate": round(len([r for r in rows if r["miss5"] >= 0.05]) / float(len(rows)) * 100, 1),
        "stop_rate": round(len([r for r in rows if "stop" in r["kinds"]]) / float(len(rows)) * 100, 1),
        "trail_rate": round(len([r for r in rows if "trail" in r["kinds"]]) / float(len(rows)) * 100, 1),
        "forced_rate": round(len([r for r in rows if "forced" in r["kinds"]]) / float(len(rows)) * 100, 1),
        # 涨幅捕获率：实际收益 / 持有期最大浮盈（衡量「是不是卖飞了」）
        "capture": round(statistics.mean([
            (r["ret"] / r["max_gain"] if r["max_gain"] > 0.02 else 1.0) for r in rows]) * 100, 1),
    }


def _entries_for(store, code, lo_date, hi_date):
    """返回该股在窗口内的 WBO 买点信号日索引（严格因果，snaps 逐日切片）。"""
    ent = store.get(code) or {}
    snaps = [s for s in (ent.get("snaps") or []) if _f(s.get("close")) > 0]
    if len(snaps) < 250:
        return None
    from wave.wave_main_battle import is_buy
    from wave.wave_system_bt import build_turn_maps
    import wbo.wbo_short as W

    try:
        buy_t, _ = build_turn_maps(snaps)
    except Exception:  # noqa: BLE001
        return None
    dates = [str(s.get("date") or "") for s in snaps]
    n = len(snaps)
    start = max(90, _bisect(dates, lo_date))
    end = min(n - 1, _bisect(dates, hi_date) + 1)
    out = []
    for i in range(start, end):
        if i not in buy_t:
            continue
        if not W._amp_ge3(snaps, i):
            continue
        try:
            if not is_buy(snaps[:i + 1], i):
                continue
        except Exception:  # noqa: BLE001
            continue
        out.append(i)
    return out, snaps


def _bisect(dates, target):
    """dates 升序，返回第一个 >= target 的下标。"""
    lo, hi = 0, len(dates)
    while lo < hi:
        mid = (lo + hi) // 2
        if dates[mid] < target:
            lo = mid + 1
        else:
            hi = mid
    return lo


def run(limit=0, days=500, max_hold=15, min_gap_free=True, offset=0, log=print):
    from bt.regime.full_cycle_backtest import load_cache
    try:
        from resonance.resonance_executor import is_main_board
    except Exception:  # noqa: BLE001
        is_main_board = lambda c: c[2:5] in ("600", "601", "603", "605", "000", "001", "002", "003")  # noqa: E731

    store = load_cache()
    all_dates = sorted({d for e in store.values() for s in e.get("snaps", []) for d in [s.get("date")]})
    hi = len(all_dates) - 1 - max(0, offset)
    hi_date = all_dates[hi]
    lo = max(0, hi - days)
    lo_date = all_dates[lo]
    log("池 %d 只  窗口 %s ~ %s（%d 交易日，offset=%d）" % (
        len(store), lo_date, hi_date, hi - lo, offset))

    codes = [c for c in store if not c.startswith(("sh000", "sz399")) and is_main_board(c)]
    codes.sort()
    if limit:
        codes = codes[:limit]

    per_arm = {k: [] for k in ARMS}
    n_sig = 0
    t0 = time.time()
    for ci, code in enumerate(codes):
        try:
            got = _entries_for(store, code, lo_date, hi_date)
        except Exception:  # noqa: BLE001
            continue
        if not got:
            continue
        sig_idx, snaps = got
        dates = [s.get("date") for s in snaps]
        # 日期 → 全池索引（窗口内）
        o = [_f(s.get("open")) or _f(s.get("close")) for s in snaps]
        h = [_f(s.get("high")) or _f(s.get("close")) for s in snaps]
        l = [_f(s.get("low")) or _f(s.get("close")) for s in snaps]
        c = [_f(s.get("close")) for s in snaps]
        ma20, ma60 = _idx_flags(c)
        for i in sig_idx:
            e = i + 1
            if e >= len(c) or dates[e] > hi_date:
                continue
            if min_gap_free and c[i] > 0 and o[e] / c[i] - 1 >= 0.095:
                continue      # 次日涨停开盘买不到
            row = {"o": o, "h": h, "l": l, "c": c, "ma20": ma20, "ma60": ma60, "sig_idx": i}
            n_sig += 1
            gentry = _guards(row, e)
            for name, arm in ARMS.items():
                r = _simulate(row, e, arm, max_hold=max_hold)
                if r:
                    r["code"] = code
                    r["sig_date"] = dates[i]
                    r["gentry"] = gentry
                    per_arm[name].append(r)
        if (ci + 1) % 100 == 0:
            log("  … %d/%d 只  信号 %d  用时 %.0fs" % (ci + 1, len(codes), n_sig, time.time() - t0))

    summary = {k: _agg(v) for k, v in per_arm.items()}
    base = summary.get("A0_baseline") or {}
    for k, s in summary.items():
        if k != "A0_baseline" and s.get("n"):
            s["delta_avg"] = round(s["avg"] - base.get("avg", 0), 3)
            s["delta_win"] = round(s["win"] - base.get("win", 0), 1)
            s["delta_miss5"] = round(s["miss5_mean"] - base.get("miss5_mean", 0), 2)

    # 条件 A/B（更贴近实际问题）：只在「守护条件成立」的那批交易上比较 基线 vs 豁免
    base_map = {(r["code"], r["sig_date"]): r["ret"] for r in per_arm["A0_baseline"]}
    paired = {}
    for name, arm in ARMS.items():
        gk = arm.get("guard")
        if not gk:
            continue
        sel = [r for r in per_arm[name] if r["gentry"].get(gk)]
        if not sel:
            continue
        ds = [r["ret"] - base_map.get((r["code"], r["sig_date"]), 0.0) for r in sel]
        bs = [base_map.get((r["code"], r["sig_date"]), 0.0) for r in sel]
        as_ = [r["ret"] for r in sel]
        paired[name] = {
            "guard": gk,
            "n": len(sel),
            "share": round(len(sel) / float(max(1, len(per_arm["A0_baseline"]))) * 100, 1),
            "base_avg": round(statistics.mean(bs) * 100, 3),
            "arm_avg": round(statistics.mean(as_) * 100, 3),
            "delta_avg": round(statistics.mean(ds) * 100, 3),
            "delta_median": round(statistics.median(ds) * 100, 3),
            "improve_rate": round(len([d for d in ds if d > 0]) / float(len(ds)) * 100, 1),
        }

    out = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"from": lo_date, "to": hi_date, "days": hi - lo,
                   "stocks": len(codes), "offset": offset},
        "entry": "WBO主战场买点(_mb_buy 严格切片) + 振幅≥3% + 信号次日开盘入场（涨停开盘跳过）",
        "rules": {"stop": STOP, "take1": TAKE1, "take2": TAKE2,
                  "trail_base": TRAIL_BASE, "max_hold": max_hold},
        "n_signals": n_sig,
        "arms": ARMS,
        "summary": summary,
        "paired": paired,
    }
    return out


def main():
    ap = argparse.ArgumentParser(description="短T出场防误卖 A/B 回测")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--days", type=int, default=500)
    ap.add_argument("--hold", type=int, default=15)
    ap.add_argument("--offset", type=int, default=0, help="窗口整体往前挪 N 个交易日（样本外验证）")
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "stats", "t_exit_guard_bt.json"))
    a = ap.parse_args()
    res = run(limit=a.limit, days=a.days, max_hold=a.hold, offset=a.offset)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("\n信号 %d 笔  窗口 %s" % (res["n_signals"], res["window"]))
    print("%-16s %5s %7s %6s %6s %6s %7s %8s %7s %7s" % (
        "arm", "n", "avg%", "med%", "win%", "PF", "days", "miss5%", "stop%", "捕获%"))
    for k, s in res["summary"].items():
        if not s.get("n"):
            continue
        print("%-16s %5d %7.3f %6.3f %6.1f %6.2f %7.1f %8.2f %7.1f %7.1f" % (
            k, s["n"], s["avg"], s["median"], s["win"], s["pf"],
            s["avg_days"], s["miss5_mean"], s["stop_rate"], s["capture"]))
    if res.get("paired"):
        print("\n条件 A/B（只在守护条件成立的那批交易上比，n=命中数）")
        print("%-16s %6s %6s %8s %8s %9s %9s %8s" % (
            "arm", "n", "占比%", "基线avg", "豁免avg", "Δavg", "Δ中位", "改善率%"))
        for k, p in res["paired"].items():
            print("%-16s %6d %6.1f %8.3f %8.3f %9.3f %9.3f %8.1f" % (
                k, p["n"], p["share"], p["base_avg"], p["arm_avg"],
                p["delta_avg"], p["delta_median"], p["improve_rate"]))
    print("\n→ %s" % a.out)


if __name__ == "__main__":
    main()
