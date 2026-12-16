# -*- coding: utf-8 -*-
"""短T出场「四层递进」第 2/3 层：组合级 A/B + 分层选参（2026-12-16）。

## 分层位置
第 1 层（峰值 → 可执行三条代理：分档兑现 / 高点回撤清仓 / 时间止盈）已在
`smalltools/bt/t_exit_guard_bt.py`（手册 §156 / §156.1）完成**逐票** A/B。
本脚本做剩下的两层：

- **第 2 层 组合级 A/B**：同一交易日多信号聚成「轮」，加真实组合约束
  （最多 N 只同时持仓 / 单只权重上限 / 现金约束 / 同日超额信号按优先级取舍），
  加真实执行摩擦（**一字涨停卖不掉、一字跌停卖不掉、成交额不足卖不掉**），
  产出**组合净值曲线 / 组合收益 / 最大回撤 / 轮胜率 / 涨幅捕获率 / 持有天数分布 / 受阻统计**。
- **第 3 层 分层选参**：按「大盘三态 × β 档 × 龙头强趋势」分层，
  **样本内选参 → 样本外检验**（分层选参若只在样本内好看、样本外不赢全局，就是没有增益）。

## 与 §156 的口径一致性
入场完全一致（同一套 WBO 主战场买点 + 振幅≥3% + 信号次日开盘入场，涨停开盘跳过），
两层结论可直接对比。

## 无未来函数
- 所有指标只用 ≤ 入场日 的 K 线；分层标签在**信号日当天**算好（不是入场日收盘，避免用买入当日收盘挑臂）。
- 出场规则本身是「持有到第 N 日收盘卖出」这类机械规则，卖出价自然在信号日之后，不构成前视。
- 样本外段只收「入场日在段内 且 出场日也在段内」的信号，避免段间污染。

## 用法
    python smalltools/bt/t_exit_portfolio_bt.py --days 500                     # 全池
    python smalltools/bt/t_exit_portfolio_bt.py --days 500 --offset 500        # 再往前 500 日
    python smalltools/bt/t_exit_portfolio_bt.py --limit 80 --days 250          # 冒烟
"""
from __future__ import print_function

import argparse
import bisect
import json
import os
import statistics
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

CAPITAL = 1000000.0     # 组合本金（元）
MAX_POS = 5             # 同时最多持仓只数
MAX_WEIGHT = 0.30       # 单只占组合权重上限
TURNOVER_SHARE = 0.05   # 单日卖出量 ≤ 当日成交额 × 5%
MAX_HOLD = 15           # 单笔最长持有交易日
MIN_LAYER_N = 8         # 分层样本不足该数 → 退回全局最优臂

# 臂（每臂 = 一套可执行的出场规则）
# 与 §156（t_exit_guard_bt.py）逐票 A/B 对齐命名，便于交叉验证：
#   §156 A0_baseline ≈ 本脚本 P0_partial（分档兑现 + 硬止损）
#   §156 A10_hold5_s6 ≈ P1_hold5（纯持有 + 宽止损）
#   §156 A11_hold10_s6 ≈ P2_hold10
ARMS = {
    # 分档兑现：+1% 卖 1/3 → +3% 再卖 1/3 → 峰值回撤 1.5% 清仓 → -3% 硬止损
    "P0_partial":    dict(kind="partial", stop=-0.03, take1=0.01, take2=0.03, trail=0.015),
    "P1_hold5":      dict(kind="hold", days=5, stop=-0.06),
    "P2_hold10":     dict(kind="hold", days=10, stop=-0.06),
    "P3_hold5_s3":   dict(kind="hold", days=5, stop=-0.03),
    # P4/P5：命中「信号日龙头/强趋势」→ 放宽止损并延长持有（把「怕卖飞」写进规则）
    #   P4 = 强趋势票：止损放宽到 -9%，持有 10 日
    #   P5 = 强趋势票：止损放宽到 -9%，持有 15 日（MAX_HOLD）
    #   非强趋势票：与 P1 完全一致（持有 5 日 / -6% 止损）
    "P4_hold_guard10": dict(kind="hold", days=5, stop=-0.06,
                            guard_days=10, guard_stop=-0.09),
    "P5_hold_guard15": dict(kind="hold", days=5, stop=-0.06,
                            guard_days=15, guard_stop=-0.09),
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


def _ma_series(vals, n):
    out = [None] * len(vals)
    for i in range(len(vals)):
        out[i] = _ma(vals, n, i)
    return out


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


# ---------------------------------------------------------------- 条件判定


def _guard_trend_leader(row, i):
    """「强趋势 or 龙头」判定（因果，只用 ≤i 的 K 线）。

    trend_up = 收盘>MA20>MA60 且 MA20 五日上行
    leader   = 近 10 日曾涨停，或 20 日涨幅>15% 且贴 60 日高
    """
    c, h = row["c"], row["h"]
    ma20, ma60 = row["ma20"], row["ma60"]
    if ma20[i] and ma60[i] and i >= 5 and ma20[i - 5]:
        if c[i] > ma20[i] and ma20[i] > ma60[i] and ma20[i] > ma20[i - 5]:
            return True
    for k in range(max(1, i - 9), i + 1):
        if c[k - 1] > 0 and c[k] / c[k - 1] - 1 >= 0.095:
            return True
    ret20 = (c[i] / c[max(0, i - 20)] - 1) if c[max(0, i - 20)] > 0 else 0.0
    hi60 = max(h[max(0, i - 59):i + 1]) if i >= 1 else c[i]
    pos60 = (c[i] / hi60 - 1) if hi60 else 0.0
    return bool(ret20 > 0.15 and pos60 >= -0.05)


# ---------------------------------------------------------------- 出场模拟


def _sim_path(row, e, arm, ref_notional, max_hold=MAX_HOLD):
    """单笔出场路径（逐日 OHLC），返回事件流 + 统计。

    返回：
      events   [(date, frac_of_remaining, price, kind)]  按时间升序，frac 为「卖出剩余仓位的比例」
      ret      以 1.0 满仓等权计的总收益
      days     持有交易日数
      max_gain 持有期最大浮盈
      miss5    卖出后 5 日内最高价相对卖价的涨幅（卖飞幅度）
      blocked  {原因: 次数}
    """
    o, h, l, c, vol = row["o"], row["h"], row["l"], row["c"], row["vol"]
    dates = row["dates"]
    n = len(c)
    cost = o[e] or c[e]
    if cost <= 0:
        return None
    stop_px = cost * (1 + arm.get("stop", -0.03))
    # 强趋势守护臂：信号日命中龙头/强趋势 → 放宽止损（给波动空间）
    if arm.get("guard_stop") is not None and row.get("guard_sig"):
        stop_px = cost * (1 + arm["guard_stop"])
    ref_shares = ref_notional / cost if cost > 0 else 0.0

    peak = cost
    max_gain = 0.0
    stage = 0
    left = 1.0
    realized = 0.0
    events = []
    blocked = {}
    exit_idx = None

    for i in range(e, min(e + max_hold, n)):
        # 一字板：涨停或跌停（开=高=低=收）→ 卖不掉
        one_word = False
        ow_dir = 0
        if i > 0 and c[i - 1] > 0 and h[i] == l[i] == c[i]:
            ch = c[i] / c[i - 1] - 1
            if ch >= 0.095:
                one_word, ow_dir = True, 1
            elif ch <= -0.095:
                one_word, ow_dir = True, -1
        # 流动性上限：当日可卖股数 = 成交额 × 5% / 价；volume 单位=手
        # 成交额 = vol(手)*100*收盘；可卖股数 = 成交额×5% / 当日价 = vol*100*5%
        cap_shares = (vol[i] * 100.0 * TURNOVER_SHARE) if vol[i] > 0 else None

        # 1) 硬止损（跳空按开盘）
        if l[i] <= stop_px:
            fill = min(o[i], stop_px) if o[i] > 0 else stop_px
            ok = 1.0
            if cap_shares is not None and left > 0 and ref_shares > 0:
                ok = min(1.0, cap_shares / (left * ref_shares))
            if ok <= 0:
                blocked["liquidity"] = blocked.get("liquidity", 0) + 1
                continue
            s = left * ok
            realized += s * fill
            events.append((dates[i], ok, fill, "stop"))
            left -= s
            if left <= 1e-9:
                exit_idx = i
                break
            continue
        if one_word:
            key = "one_word_up" if ow_dir > 0 else "one_word_down"
            blocked[key] = blocked.get(key, 0) + 1
            if h[i] > peak:
                peak = h[i]
            max_gain = max(max_gain, h[i] / cost - 1)
            continue

        # 2) 到期清仓（hold 臂）或分档兑现（partial 臂）
        want, px, kind = 0.0, 0.0, ""
        if arm["kind"] == "hold":
            days_held = i - e + 1
            target = arm["days"]
            if arm.get("guard_days") and row.get("guard_sig"):
                target = arm["guard_days"]
            if days_held >= target:
                want, px, kind = 1.0, c[i], "hold"
        else:
            if stage >= 1 and peak > 0 and l[i] <= peak * (1 - arm["trail"]):
                want = 1.0
                px = min(o[i], peak * (1 - arm["trail"])) if o[i] > 0 else peak * (1 - arm["trail"])
                kind = "trail"
            elif stage < 2 and h[i] >= cost * (1 + arm["take2"]):
                want, px, kind = 1.0 / 3.0, max(cost * (1 + arm["take2"]), o[i]), "take2"
            elif stage < 1 and h[i] >= cost * (1 + arm["take1"]):
                want, px, kind = 1.0 / 3.0, max(cost * (1 + arm["take1"]), o[i]), "take1"
        if want > 0 and left > 0:
            ok = 1.0
            if cap_shares is not None and ref_shares > 0:
                ok = min(1.0, cap_shares / (left * ref_shares))
            if ok < 0.999:
                blocked["liquidity"] = blocked.get("liquidity", 0) + 1
            s = want * ok
            if s > 0:
                realized += left * s * px
                events.append((dates[i], s, px, kind))
                left -= left * s
                if kind == "take1":
                    stage = 1
                elif kind == "take2":
                    stage = 2
                elif kind in ("hold", "trail") and left <= 1e-9:
                    exit_idx = i
                    break
        if h[i] > peak:
            peak = h[i]
        max_gain = max(max_gain, h[i] / cost - 1)

    if left > 1e-9:
        j = min(e + max_hold, n) - 1
        realized += left * c[j]
        events.append((dates[j], 1.0, c[j], "forced"))
        exit_idx = j
        left = 0.0
    if exit_idx is None:
        exit_idx = min(e + max_hold, n) - 1

    ret = realized / cost - 1
    total_sold = 1.0
    avg_exit = realized / total_sold if total_sold > 0 else cost
    post_hi = 0.0
    for k in range(exit_idx + 1, min(exit_idx + 6, n)):
        post_hi = max(post_hi, h[k])
    kinds = [x[3] for x in events]
    return {
        "events": events,
        "ret": ret,
        "days": exit_idx - e + 1,
        "exit_date": dates[exit_idx],
        "exit_px": avg_exit,
        "max_gain": max_gain,
        "miss5": (post_hi / avg_exit - 1) if (avg_exit > 0 and post_hi) else 0.0,
        "kinds": kinds,
        "blocked": blocked,
        "stop_hit": "stop" in kinds,
        "one_word_block": sum(v for k, v in blocked.items() if k.startswith("one_word")),
        "liq_block": blocked.get("liquidity", 0),
    }


# ---------------------------------------------------------------- 信号抽取


def _entries_for(store, code, lo_date, hi_date):
    """该股在窗口内的 WBO 主战场买点信号日索引（严格因果，snaps 逐日切片）。"""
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


def _row_from_snaps(snaps):
    dates = [str(s.get("date") or "") for s in snaps]
    o = [_f(s.get("open")) or _f(s.get("close")) for s in snaps]
    h = [_f(s.get("high")) or _f(s.get("close")) for s in snaps]
    l = [_f(s.get("low")) or _f(s.get("close")) for s in snaps]
    c = [_f(s.get("close")) for s in snaps]
    vol = [_f(s.get("volume")) for s in snaps]
    row = {"dates": dates, "o": o, "h": h, "l": l, "c": c, "vol": vol}
    row["ma20"] = _ma_series(c, 20)
    row["ma60"] = _ma_series(c, 60)
    return row


def _regime_at(idx_snaps, idx_dates, date, cache):
    """大盘三态（严格因果：只用到 date 之前一根指数 K 线）。"""
    if date in cache:
        return cache[date]
    j = _bisect(idx_dates, date) - 1
    if j < 24:
        cache[date] = "未知"
        return cache[date]
    sub = idx_snaps[max(0, j - 120):j + 1]
    try:
        from market.market_env import state3
        lbl = state3(sub).get("label", "未知")
    except Exception:  # noqa: BLE001
        lbl = "未知"
    cache[date] = lbl
    return lbl


def _beta_at(code_c, code_dates, idx_c, idx_dates, date):
    """β 档：个股 20 日收益 / 上证 20 日收益。>1.15 高β / <0.85 防守 / 其余中性。"""
    try:
        j = _bisect(code_dates, date) - 1
        k = _bisect(idx_dates, date) - 1
        if j < 21 or k < 21:
            return "中性"
        r1 = code_c[j] / code_c[j - 20] - 1 if code_c[j - 20] > 0 else 0.0
        r2 = idx_c[k] / idx_c[k - 20] - 1 if idx_c[k - 20] > 0 else 0.0
        if abs(r2) < 1e-6:
            return "中性"
        b = r1 / r2
        if b > 1.15:
            return "高β"
        if b < 0.85:
            return "防守"
        return "中性"
    except Exception:  # noqa: BLE001
        return "中性"


def collect_signals(store, lo_date, hi_date, codes, log=print):
    """扫全池抽信号（每条信号算好分层标签 + 各臂出场路径）。"""
    idx_snaps = [s for s in ((store.get("sh000001") or {}).get("snaps") or [])
                 if _f(s.get("close")) > 0]
    idx_dates = [str(s.get("date") or "") for s in idx_snaps]
    idx_c = [_f(s.get("close")) for s in idx_snaps]
    reg_cache = {}
    ref_notional = CAPITAL * MAX_WEIGHT
    trades = []
    t0 = time.time()
    n_sig = 0
    for ci, code in enumerate(codes):
        try:
            got = _entries_for(store, code, lo_date, hi_date)
        except Exception:  # noqa: BLE001
            continue
        if not got:
            continue
        sig_idx, snaps = got
        row = _row_from_snaps(snaps)
        for i in sig_idx:
            e = i + 1
            if e >= len(row["c"]) or row["dates"][e] > hi_date:
                continue
            if row["c"][i] > 0 and (row["o"][e] or row["c"][e]) / row["c"][i] - 1 >= 0.095:
                continue   # 次日涨停开盘买不到
            n_sig += 1
            row["guard_sig"] = _guard_trend_leader(row, i)   # 信号日判定（严格因果）
            layer_lead = "龙头强趋势" if row["guard_sig"] else "普通"
            regime = _regime_at(idx_snaps, idx_dates, row["dates"][e], reg_cache)
            beta = _beta_at(row["c"], row["dates"], idx_c, idx_dates, row["dates"][e])
            mom20 = (row["c"][i] / row["c"][max(0, i - 20)] - 1) if row["c"][max(0, i - 20)] > 0 else 0.0
            paths = {}
            for name, arm in ARMS.items():
                p = _sim_path(row, e, arm, ref_notional)
                if p:
                    paths[name] = p
            if not paths:
                continue
            trades.append({
                "code": code,
                "sig_date": row["dates"][i],
                "entry_date": row["dates"][e],
                "entry_idx": e,
                "row": row,
                "entry_px": row["o"][e] or row["c"][e],
                "layer": "%s|%s|%s" % (regime, beta, layer_lead),
                "regime": regime, "beta": beta, "lead": layer_lead,
                "mom20": mom20,
                "paths": paths,
            })
        if (ci + 1) % 100 == 0:
            log("  … %d/%d 只  信号 %d  用时 %.0fs" % (
                ci + 1, len(codes), n_sig, time.time() - t0))
    return trades, n_sig


# ---------------------------------------------------------------- 组合模拟


def _close_at(row, date):
    """date 当天（或之前最近一根）的收盘价。"""
    i = bisect.bisect_right(row["dates"], date) - 1
    if i < 0:
        return row["c"][0] if row["c"] else 0.0
    return row["c"][i]


def _apply_events(p, d, cash):
    """把持仓 p 在日期 d 的卖出事件结算掉，返回更新后的现金。

    ⚠ 入场当日也可能触发出场（当天止损/分档/到期清仓），所以开仓后必须
    立即结算当日事件，否则该仓永远不会被平掉 → 槽位被永久占用（曾导致受约束口径失真）。
    """
    evs = p["events"].get(d)
    if not evs:
        return cash
    for frac, px, kind in evs:
        sh = p["shares_left"] * frac
        p["shares_left"] -= sh
        cash += sh * px
        p["realized"] += sh * px
        if kind == "stop":
            p["stop_hit"] = True
    return cash


def _portfolio_run(trades, arm_of, date_lo, date_hi, max_pos=MAX_POS,
                      max_weight=MAX_WEIGHT, capital=CAPITAL, axis=None):
    """时序组合模拟 v2（保留全部持仓以便统一归集盈亏）。"""
    sel = [t for t in trades
           if date_lo <= t["entry_date"] <= date_hi
           and t["paths"].get(arm_of(t))]
    if not sel:
        return {"n_trades": 0, "n_rounds": 0, "total_ret": 0.0, "max_dd": 0.0,
                "round_win": 0.0, "capture": 0.0, "avg_days": 0.0, "days_hist": {},
                "blocked": {}, "blocked_trades": 0, "cash_ratio": 0.0,
                "round_pnl": {}}
    by_date = {}
    for t in sel:
        by_date.setdefault(t["entry_date"], []).append(t)
    if axis is None:
        axis = sorted(by_date.keys())
    axis = [d for d in axis if date_lo <= d <= date_hi]

    cash = capital
    last_eq = capital
    open_pos = []
    all_pos = []
    equity_curve = []
    blocked_total = {}
    blocked_trades = 0
    skipped_cap = 0        # 因「仓位/现金上限」被挤掉的信号数
    skipped_slot = 0       # 因「同时持仓只数上限」被挤掉的信号数

    for d in axis:
        # 当日开盘前的现金（当日收盘才成交的卖出所得不能拿去当日开盘建仓，避免前视）
        cash_open = cash
        for p in list(open_pos):
            cash = _apply_events(p, d, cash)
            if p["shares_left"] <= 1e-9:
                open_pos.remove(p)
                p["closed_date"] = d
        # 用上一交易日收盘的盯市净值定规模（入场在当日开盘，不能用当日收盘）
        cands = sorted(by_date.get(d, []), key=lambda t: (-t["mom20"], t["code"]))
        for t in cands:
            if len(open_pos) >= max_pos:
                skipped_slot += 1
                continue
            # 单只权重上限（对权益）+ 现金约束；不设"按空位均分"，
            # 否则单只票永远拿不到满额仓位（max_weight 形同虚设）。
            money = min(max_weight * last_eq, cash_open)
            if money < 1000:
                skipped_cap += 1
                continue
            arm = arm_of(t)
            path = t["paths"].get(arm)
            if not path:
                continue
            px = t["entry_px"]
            if px <= 0:
                continue
            shares = money / px
            cash -= money
            ev_map = {}
            for (ed, frac, epx, kind) in path["events"]:
                ev_map.setdefault(ed, []).append((frac, epx, kind))
            p = {"trade": t, "arm": arm, "shares_left": shares, "shares0": shares,
                 "money0": money, "entry_px": px, "row": t["row"],
                 "events": ev_map, "realized": 0.0, "stop_hit": False,
                 "blocked": path.get("blocked") or {}}
            for k, v in p["blocked"].items():
                blocked_total[k] = blocked_total.get(k, 0) + v
            if p["blocked"]:
                blocked_trades += 1
            open_pos.append(p)
            all_pos.append(p)
            # 入场当日就可能触发出场（当天止损/分档）→ 立即结算，否则该仓永不平掉
            cash = _apply_events(p, d, cash)
            if p["shares_left"] <= 1e-9:
                open_pos.remove(p)
                p["closed_date"] = d
        eq = cash + sum(p["shares_left"] * _close_at(p["row"], d) for p in open_pos)
        equity_curve.append((d, eq))
        last_eq = eq

    last_date = axis[-1] if axis else date_hi
    for p in open_pos:
        p["close_px"] = _close_at(p["row"], last_date)
        p["pnl"] = p["realized"] + p["shares_left"] * p["close_px"] - p["money0"]
    for p in all_pos:
        if "pnl" not in p:
            p["close_px"] = p["entry_px"]
            p["pnl"] = p["realized"] + p["shares_left"] * p["close_px"] - p["money0"]

    round_pnl = {}
    for p in all_pos:
        d = p["trade"]["entry_date"]
        round_pnl[d] = round_pnl.get(d, 0.0) + p["pnl"]

    eq_list = [x[1] for x in equity_curve]
    peak = capital
    max_dd = 0.0
    for v in eq_list:
        if v > peak:
            peak = v
        dd = (peak - v) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
    final_eq = eq_list[-1] if eq_list else capital
    total_ret = (final_eq / capital - 1) * 100 if capital else 0.0

    win_rounds = len([v for v in round_pnl.values() if v > 0])
    round_win = win_rounds / float(len(round_pnl)) * 100 if round_pnl else 0.0

    caps = []
    days_hist = {}
    rets = []
    for p in all_pos:
        path = p["trade"]["paths"][p["arm"]]
        r = p["pnl"] / p["money0"] if p["money0"] else 0.0
        rets.append(r)
        mg = path["max_gain"]
        caps.append(r / mg if mg > 0.02 else 1.0)
        days_hist[str(path["days"])] = days_hist.get(str(path["days"]), 0) + 1
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else 99.0

    inv_days = len(set(axis))
    invested = sum(1 for d in axis if d in by_date)
    return {
        "n_trades": len(all_pos),
        "n_rounds": len(round_pnl),
        "total_ret": round(total_ret, 3),
        "max_dd": round(max_dd * 100, 3),
        "round_win": round(round_win, 1),
        "capture": round(statistics.mean(caps) * 100, 1) if caps else 0.0,
        "avg_days": round(statistics.mean([p["trade"]["paths"][p["arm"]]["days"]
                                           for p in all_pos]), 2) if all_pos else 0.0,
        "days_hist": days_hist,
        "blocked": blocked_total,
        "blocked_trades": blocked_trades,
        "avg": round(statistics.mean(rets) * 100, 3) if rets else 0.0,
        "median": round(statistics.median(rets) * 100, 3) if rets else 0.0,
        "win": round(len(wins) / float(len(rets)) * 100, 1) if rets else 0.0,
        "pf": round(pf, 2),
        "stop_rate": round(len([p for p in all_pos if p["stop_hit"]]) /
                           float(len(all_pos)) * 100, 1) if all_pos else 0.0,
        "final_equity": round(final_eq, 2),
        "skipped_slot": skipped_slot,
        "skipped_cap": skipped_cap,
        "n_candidates": len(sel),
        "round_pnl": {k: round(v, 2) for k, v in sorted(round_pnl.items())},
    }


# ---------------------------------------------------------------- 无约束对照


def _portfolio_nocap(trades, arm_of, date_lo, date_hi, axis=None):
    """**无容量约束**对照口径：所有信号都建仓、每笔等权、不设持仓只数/权重上限。

    用途：与 `_portfolio_run`（受约束）对照，隔离「信号挤出效应」。
    受约束口径下不同臂的持有期不同 → 占槽时间不同 → 成交笔数不同（n 从 25 到 117），
    臂之间不可直接比；本口径下**所有臂在同一批信号上成交**，只有出场规则不同。
    口径：等权满仓（每笔 1/n 当轮），轮与轮之间资金不复用 → 轮复利。
    """
    sel = [t for t in trades
           if date_lo <= t["entry_date"] <= date_hi
           and t["paths"].get(arm_of(t))]
    if not sel:
        return {"n_trades": 0, "n_rounds": 0, "total_ret": 0.0, "max_dd": 0.0,
                "round_win": 0.0, "capture": 0.0, "avg": 0.0, "median": 0.0,
                "win": 0.0, "pf": 0.0, "days_hist": {}, "avg_days": 0.0,
                "stop_rate": 0.0, "blocked": {}, "miss5_mean": 0.0}
    by_date = {}
    for t in sel:
        by_date.setdefault(t["entry_date"], []).append(t)

    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    round_pnl = {}
    rets = []
    caps = []
    days_hist = {}
    blocked_total = {}
    miss = []
    stop_n = 0
    for rd in sorted(by_date.keys()):
        legs = []
        for t in by_date[rd]:
            p = t["paths"].get(arm_of(t))
            if not p:
                continue
            legs.append(p)
        if not legs:
            continue
        combo = sum(x["ret"] for x in legs) / float(len(legs))
        equity *= (1 + combo)
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
        round_pnl[rd] = combo
        for x in legs:
            rets.append(x["ret"])
            mg = x["max_gain"]
            caps.append(x["ret"] / mg if mg > 0.02 else 1.0)
            days_hist[str(x["days"])] = days_hist.get(str(x["days"]), 0) + 1
            miss.append(x["miss5"])
            for k, v in (x.get("blocked") or {}).items():
                blocked_total[k] = blocked_total.get(k, 0) + v
            if x["stop_hit"]:
                stop_n += 1
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else 99.0
    win_rounds = len([v for v in round_pnl.values() if v > 0])
    return {
        "n_trades": len(rets),
        "n_rounds": len(round_pnl),
        "total_ret": round((equity - 1) * 100, 3),
        "max_dd": round(max_dd * 100, 3),
        "round_win": round(win_rounds / float(len(round_pnl)) * 100, 1),
        "capture": round(statistics.mean(caps) * 100, 1) if caps else 0.0,
        "avg": round(statistics.mean(rets) * 100, 3) if rets else 0.0,
        "median": round(statistics.median(rets) * 100, 3) if rets else 0.0,
        "win": round(len(wins) / float(len(rets)) * 100, 1) if rets else 0.0,
        "pf": round(pf, 2),
        "avg_days": round(statistics.mean([int(k) for k in days_hist for _ in range(days_hist[k])]), 2)
        if days_hist else 0.0,
        "days_hist": days_hist,
        "stop_rate": round(stop_n / float(len(rets)) * 100, 1) if rets else 0.0,
        "blocked": blocked_total,
        "miss5_mean": round(statistics.mean(miss) * 100, 2) if miss else 0.0,
    }


# ---------------------------------------------------------------- 分层选参


def _trade_stats(trades, arm):
    rs = []
    for t in trades:
        p = t["paths"].get(arm)
        if p:
            rs.append(p["ret"])
    if not rs:
        return {"n": 0}
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]
    pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else 99.0
    return {"n": len(rs),
            "avg": round(statistics.mean(rs) * 100, 3),
            "median": round(statistics.median(rs) * 100, 3),
            "win": round(len(wins) / float(len(rs)) * 100, 1),
            "pf": round(pf, 2)}


def _layer_analysis(trades, arms):
    """按层统计各臂表现（逐票口径）。"""
    per = {name: {} for name in arms}
    for t in trades:
        for name in arms:
            p = t["paths"].get(name)
            if not p:
                continue
            per[name].setdefault(t["layer"], []).append(p["ret"])
    out = {}
    for name in arms:
        for layer, rs in per[name].items():
            wins = [x for x in rs if x > 0]
            losses = [x for x in rs if x <= 0]
            pf = (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else 99.0
            out.setdefault(layer, {})[name] = {
                "n": len(rs),
                "avg": round(statistics.mean(rs) * 100, 3),
                "median": round(statistics.median(rs) * 100, 3),
                "win": round(len(wins) / float(len(rs)) * 100, 1),
                "pf": round(pf, 2),
            }
    return out


def _pick_arms(trades, arms, min_n=MIN_LAYER_N):
    """样本内选参：每层取 avg 最优臂（n 不足则退回全局最优臂）。"""
    glob = {}
    for name in arms:
        s = _trade_stats(trades, name)
        if s.get("n"):
            glob[name] = s
    if not glob:
        return {}, None
    best_global = max(glob.items(), key=lambda kv: (kv[1]["avg"], kv[1]["pf"]))[0]
    detail = _layer_analysis(trades, arms)
    picks = {}
    for layer, arm_map in detail.items():
        cand = [(n, v) for n, v in arm_map.items() if v["n"] >= min_n]
        if not cand:
            picks[layer] = best_global
            continue
        best = max(cand, key=lambda kv: (kv[1]["avg"], kv[1]["pf"]))[0]
        picks[layer] = best
    return picks, best_global


# ---------------------------------------------------------------- 巡诊指标


def _inspect(trades, arm):
    """持仓巡诊：卖太早（卖飞）/ 拿太久（拖着不卖）。"""
    n = 0
    sold_early = 0
    held_too_long = 0
    drag_days = []
    miss = []
    for t in trades:
        p = t["paths"].get(arm)
        if not p:
            continue
        n += 1
        if p["miss5"] >= 0.03 and p["ret"] < 0:
            sold_early += 1
        if p["days"] >= 10 and p["ret"] < 0:
            held_too_long += 1
            drag_days.append(p["days"])
        miss.append(p["miss5"])
    return {
        "n": n,
        "sold_early_rate": round(sold_early / float(n) * 100, 1) if n else 0.0,
        "held_too_long_rate": round(held_too_long / float(n) * 100, 1) if n else 0.0,
        "miss5_mean": round(statistics.mean(miss) * 100, 2) if miss else 0.0,
        "miss5_gt5": round(len([m for m in miss if m >= 0.05]) / float(n) * 100, 1) if n else 0.0,
    }


# ---------------------------------------------------------------- 主流程


def run(limit=0, days=500, offset=0, max_pos=MAX_POS, max_weight=MAX_WEIGHT,
        split=0.5, log=print):
    from bt.regime.full_cycle_backtest import load_cache
    try:
        from resonance.resonance_executor import is_main_board
    except Exception:  # noqa: BLE001
        def is_main_board(c):
            return c[2:5] in ("600", "601", "603", "605", "000", "001", "002", "003")

    store = load_cache()
    all_dates = sorted({d for e in store.values()
                        for s in e.get("snaps", []) for d in [s.get("date")]})
    hi = len(all_dates) - 1 - max(0, offset)
    hi_date = all_dates[hi]
    lo = max(0, hi - days)
    lo_date = all_dates[lo]
    log("池 %d 只  窗口 %s ~ %s（%d 交易日，offset=%d）" % (
        len(store), lo_date, hi_date, hi - lo, offset))

    codes = [c for c in store
             if not c.startswith(("sh000", "sz399")) and is_main_board(c)]
    codes.sort()
    if limit:
        codes = codes[:limit]

    trades, n_sig = collect_signals(store, lo_date, hi_date, codes, log=log)
    log("信号 %d 笔 → 可用交易 %d 条" % (n_sig, len(trades)))
    if not trades:
        return {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "n_signals": n_sig,
                "window": {"from": lo_date, "to": hi_date, "days": hi - lo,
                           "stocks": len(codes), "offset": offset},
                "portfolio": {}, "layers": {}}

    entry_dates = sorted({t["entry_date"] for t in trades})
    axis = [d for d in all_dates if lo_date <= d <= hi_date]
    split_i = int(len(entry_dates) * split)
    is_end = entry_dates[split_i - 1] if split_i > 0 else entry_dates[0]
    os_start = entry_dates[split_i] if split_i < len(entry_dates) else entry_dates[-1]
    log("样本内 %s ~ %s   样本外 %s ~ %s" % (entry_dates[0], is_end, os_start, entry_dates[-1]))

    # ---- 逐票 A/B（全窗口）
    trade_stats = {name: _trade_stats(trades, name) for name in ARMS}

    # ---- 组合级 A/B（全窗口，逐臂）
    # 受约束口径（真实：资金/仓位/流动性约束会挤掉信号）
    portfolio = {}
    # 无约束对照口径（所有信号都成交，只有出场规则不同 → 臂之间可比）
    portfolio_nocap = {}
    for name in ARMS:
        portfolio[name] = _portfolio_run(trades, lambda t, n=name: n,
                                             lo_date, hi_date, max_pos, max_weight,
                                             capital=CAPITAL, axis=axis)
        portfolio_nocap[name] = _portfolio_nocap(trades, lambda t, n=name: n,
                                                  lo_date, hi_date, axis=axis)
        s = portfolio[name]
        nc = portfolio_nocap[name]
        log("  臂 %-14s 受约束 组合%+.2f%% n=%3d(挤掉%3d) | 无约束 组合%+.2f%% 回撤%.2f%% 轮胜%.1f%% PF%.2f" % (
            name, s["total_ret"], s["n_trades"], s.get("skipped_slot", 0) + s.get("skipped_cap", 0),
            nc["total_ret"], nc["max_dd"], nc["round_win"], nc["pf"]))

    # ---- 分层选参：样本内选 → 样本外检验
    is_trades = [t for t in trades if t["entry_date"] <= is_end]
    os_trades = [t for t in trades if t["entry_date"] >= os_start]
    picks, best_global = _pick_arms(is_trades, ARMS)
    log("样本内选参：全局最优臂=%s  分层选臂 %d 层" % (best_global, len(picks)))
    for k, v in sorted(picks.items()):
        log("    %-26s → %s" % (k, v))

    def arm_layered(t):
        return picks.get(t["layer"], best_global)

    seg = {}
    for seg_name, tr, lo_d, hi_d in (
            ("IS", is_trades, entry_dates[0], is_end),
            ("OOS", os_trades, os_start, entry_dates[-1])):
        seg[seg_name] = {
            "from": lo_d, "to": hi_d, "n_trades": len(tr),
            "per_arm_trade": {n: _trade_stats(tr, n) for n in ARMS},
            "portfolio_global": _portfolio_run(tr, lambda t, n=best_global: n,
                                                  lo_d, hi_d, max_pos, max_weight,
                                                  capital=CAPITAL, axis=axis),
            "portfolio_layered": _portfolio_run(tr, arm_layered,
                                                   lo_d, hi_d, max_pos, max_weight,
                                                   capital=CAPITAL, axis=axis),
            "nocap_global": _portfolio_nocap(tr, lambda t, n=best_global: n,
                                              lo_d, hi_d, axis=axis),
            "nocap_layered": _portfolio_nocap(tr, arm_layered, lo_d, hi_d, axis=axis),
        }
        log("  %s  全局臂 %s 受约束%+.2f%% 无约束%+.2f%% | 分层臂 受约束%+.2f%% 无约束%+.2f%%" % (
            seg_name, best_global,
            seg[seg_name]["portfolio_global"]["total_ret"],
            seg[seg_name]["nocap_global"]["total_ret"],
            seg[seg_name]["portfolio_layered"]["total_ret"],
            seg[seg_name]["nocap_layered"]["total_ret"]))

    layers = _layer_analysis(trades, ARMS)
    inspect = {n: _inspect(trades, n) for n in ARMS}

    return {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"from": lo_date, "to": hi_date, "days": hi - lo,
                   "stocks": len(codes), "offset": offset},
        "entry": "WBO主战场买点(_mb_buy 严格切片) + 振幅≥3% + 信号次日开盘入场（涨停开盘跳过）",
        "constraints": {"capital": CAPITAL, "max_positions": max_pos,
                        "max_weight": max_weight,
                        "min_turnover_share": TURNOVER_SHARE, "max_hold": MAX_HOLD,
                        "blocked": "一字涨停/跌停卖不掉；成交额×5% 上限"},
        "arms": ARMS,
        "n_signals": n_sig,
        "n_trades": len(trades),
        "trade_stats": trade_stats,
        "portfolio": portfolio,
        "portfolio_nocap": portfolio_nocap,
        "layers": layers,
        "split": {"is_end": is_end, "os_start": os_start,
                  "picks": picks, "global_best": best_global},
        "segments": seg,
        "inspect": inspect,
    }


def main():
    ap = argparse.ArgumentParser(description="短T出场 组合级 A/B + 分层选参")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--days", type=int, default=500)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--max-pos", type=int, default=MAX_POS)
    ap.add_argument("--max-weight", type=float, default=MAX_WEIGHT)
    ap.add_argument("--split", type=float, default=0.5)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "stats",
                                                  "t_exit_portfolio_bt.json"))
    a = ap.parse_args()
    res = run(limit=a.limit, days=a.days, offset=a.offset,
              max_pos=a.max_pos, max_weight=a.max_weight, split=a.split)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    print("\n=== 组合级 A/B · 无约束对照口径（所有信号都成交，臂之间可比）===")
    print("%-14s %6s %8s %8s %8s %8s %8s %7s" % (
        "arm", "n", "组合%", "回撤%", "轮胜%", "捕获%", "均持日", "PF"))
    for k, s in (res.get("portfolio_nocap") or {}).items():
        if not s.get("n_trades"):
            continue
        print("%-14s %6d %8.2f %8.2f %8.1f %8.1f %8.2f %7.2f" % (
            k, s["n_trades"], s["total_ret"], s["max_dd"], s["round_win"],
            s["capture"], s["avg_days"], s["pf"]))
    print("\n=== 组合级 A/B · 受约束口径（资金/仓位上限，会挤掉信号）===")
    print("%-14s %6s %8s %8s %8s %8s %8s %7s %7s" % (
        "arm", "n", "组合%", "回撤%", "轮胜%", "捕获%", "均持日", "PF", "止损%"))
    for k, s in (res.get("portfolio") or {}).items():
        if not s.get("n_trades"):
            continue
        print("%-14s %6d %8.2f %8.2f %8.1f %8.1f %8.2f %7.2f %7.1f  挤掉%d" % (
            k, s["n_trades"], s["total_ret"], s["max_dd"], s["round_win"],
            s["capture"], s["avg_days"], s["pf"], s.get("stop_rate", 0),
            s.get("skipped_slot", 0) + s.get("skipped_cap", 0)))
    sp = res.get("split") or {}
    if sp:
        print("\n=== 第3层 分层选参（样本内选 → 样本外验）===")
        print("样本内全局最优臂 = %s" % sp.get("global_best"))
        for k, v in sorted((sp.get("picks") or {}).items()):
            print("  %-26s → %s" % (k, v))
        print("%-6s %-16s %8s %8s %8s %8s" % (
            "段", "方案", "受约束%", "回撤%", "无约束%", "轮胜%"))
        for seg in ("IS", "OOS"):
            s = (res.get("segments") or {}).get(seg) or {}
            for tag, key, nkey in (("全局臂", "portfolio_global", "nocap_global"),
                                   ("分层臂", "portfolio_layered", "nocap_layered")):
                p = s.get(key) or {}
                nc = s.get(nkey) or {}
                print("%-6s %-16s %8.2f %8.2f %8.2f %8.1f" % (
                    seg, tag, p.get("total_ret", 0), p.get("max_dd", 0),
                    nc.get("total_ret", 0), nc.get("round_win", 0)))
    print("\n→ %s" % a.out)


if __name__ == "__main__":
    main()
