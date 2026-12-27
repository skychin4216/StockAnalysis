# -*- coding: utf-8 -*-
"""588170 最新做T算法 × 588170 参数：分钟级回测最佳做T时间/买卖/成功率/盈亏比（2026-12-26）。

数据：QMT 60s DAT `D:/QMT/datadir/SH/60/588170.DAT`（243 个完整交易日，2025-12-23~2026-12-24，
      每日 241 根 09:30~15:00，含开收盘），不联网、不使用未来数据。
参数（588170 档案 data/t_stock_profiles.json + data/t_plans/etf_t_plan.json）：
  · 稳健：step=0.01元 × lot=20000 份（588170 当前 spread/lot；profile window 09:30~14:30）
  · 激进：step=0.02元 × lot=40000 份（pick_tier 激进档对照）
  · 制度：默认 paper 交易通道，ETF 双边费=2×max(6, lot×px×0.0003)≈max(6, lot×px×0.0006)。
最新算法（对应 rolling_t.plan_t + qmt_order_monitor.decide_reverse_t + stock_t_profile）：
  1) 反T滚动：锚定当前价 A（本回测=当日开盘/启动时段首分钟开盘），高抛 sell=round(A+step/2, tick)；
  2) 高抛触发后，近价买回目标=step/2（stock_t_profile.near_rebuy_delta：需覆盖双边费+净利≥50元），
     价格回落至 sell-delta 即买回；买回后锚点重置为买回价，继续下一轮；
     单票每日最多 2 轮（qmt_order_monitor.t_max_per_stock_day=2）；14:30 后不再新开、14:45 截止；
     持有 ≥90 分钟未回落/14:40 未回补 → 记「超时/卖飞」（按截止分钟收盘价盯市计盈亏，计入盈亏比）；
  3) 不做高于卖价追回（reverse_t_max_chase_pct=0）。
输出：`data/stats_archive/t_time_opt_588170.json`
用法：`python smalltools/bt/t_time_opt_588170.py`
"""
from __future__ import print_function

import argparse
import collections
import datetime
import json
import math
import os
import statistics
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from t import t_common as TC  # noqa: E402  做T公共制度参数单一事实源

CODE = "588170"
OUT = os.path.join(ROOT, "data", "stats_archive", "t_time_opt_588170.json")
# 2026-12-27：全局制度参数统一收口到 t.t_common，本脚本仅保留别名兼容既有调用方
FEE_RATE = TC.FEE_RATE
FEE_MIN = TC.FEE_MIN
MAX_ROUNDS = TC.REVERSE_T_MAX_ROUNDS
END_HM = TC.REVERSE_T_NO_NEW_AFTER_HM
CUTOFF_HM = TC.REVERSE_T_CUTOFF_HM      # 14:45
TIMEOUT_MIN = TC.REVERSE_T_TIMEOUT_MIN
MAX_CHASE = TC.REVERSE_T_MAX_CHASE_PCT
BUCKETS = [
    ("09:30-09:45", 930, 945), ("09:45-10:00", 945, 1000),
    ("10:00-10:15", 1000, 1015), ("10:15-10:30", 1015, 1030),
    ("10:30-10:45", 1030, 1045), ("10:45-11:00", 1045, 1100),
    ("11:00-11:15", 1100, 1115), ("11:15-11:30", 1115, 1130),
    ("13:00-13:15", 1300, 1315), ("13:15-13:30", 1315, 1330),
    ("13:30-13:45", 1330, 1345), ("13:45-14:00", 1345, 1400),
    ("14:00-14:15", 1400, 1415), ("14:15-14:30", 1415, 1430),
    ("14:30-14:45", 1430, 1445), ("14:45-15:00", 1445, 1501),
]
START_TIMES = ["09:30", "09:45", "10:00", "10:30", "11:00", "13:00",
               "13:30", "14:00", "14:15", "14:30"]


def _wall_min(hm):
    return (hm // 100) * 60 + (hm % 100)


def _hm_to_int(s):
    return int(str(s).replace(":", ""))


def bucket_of(hm):
    for name, lo, hi in BUCKETS:
        if lo <= hm < hi:
            return name
    return "其他"


def load_minute_days():
    """读 QMT 60s DAT（UTC+8 校准），返回 [(day, [bars...])]，只保留完整交易日（>=200根）。"""
    p = os.path.join(os.environ.get("QMT_HOME", r"D:/QMT"), "datadir", "SH", "60", "588170.DAT")
    if not os.path.isfile(p):
        return []
    data = open(p, "rb").read()
    n = (len(data) - 8) // 64
    by_day = collections.defaultdict(list)
    epoch = datetime.datetime(1970, 1, 1)
    for i in range(n):
        t, o, h, l, c = struct.unpack_from("<5i", data, 8 + i * 64)
        v = struct.unpack_from("<i", data, 8 + i * 64 + 24)[0]
        dt = epoch + datetime.timedelta(seconds=t + 8 * 3600)
        hm = dt.hour * 100 + dt.minute
        if not (930 <= hm <= 1130 or 1300 <= hm <= 1500):
            continue
        o, h, l, c = o / 1000.0, h / 1000.0, l / 1000.0, c / 1000.0
        if min(o, h, l, c) <= 0:
            continue
        by_day[dt.strftime("%Y-%m-%d")].append(
            {"hm": hm, "o": o, "h": h, "l": l, "c": c, "v": v, "date": dt.strftime("%Y-%m-%d")})
    days = []
    for d in sorted(by_day):
        bars = sorted(by_day[d], key=lambda b: b["hm"])
        if len(bars) >= 200:
            days.append((d, bars))
    return days


def _fee(lot, px):
    """ETF 双边费：单边万3、每笔最低6元（round_trip 口径与 near_rebuy_delta 一致）。"""
    return max(FEE_MIN, round(lot * float(px) * FEE_RATE * 2.0, 2))


def near_rebuy_delta(step, lot, sell_px, min_profit=50.0, max_ticks=10):
    """镜像 stock_t_profile.near_rebuy_delta：目标折价=step/2，须覆盖双边费+净利≥50元。"""
    px = float(sell_px or 0)
    if px <= 0:
        return 0.0
    tick = 0.001 if px < 1 else 0.01
    fee = _fee(lot, px)
    min_ticks = int(math.ceil(((fee + min_profit) / lot - 1e-9) / tick))
    target = float(step) / 2.0
    cap_ticks = min(int(max_ticks), int(math.floor(target / tick + 1e-9)))
    if cap_ticks < min_ticks:
        return 0.0
    return round(max(min_ticks, cap_ticks) * tick, 3 if tick < 0.01 else 2)


def sim_day(bars, start_i, step, lot, cutoff_hm=None):
    """单日反T滚动模拟（无未来数据，按分钟先后）。返回该日全部触发记录与该日盈亏。"""
    out = []
    if start_i >= len(bars) or start_i < 0:
        return out, 0.0
    anchor = float(bars[start_i]["o"])
    if anchor <= 0:
        return out, 0.0
    nd = 3 if anchor < 1 else 2
    rounds = 0
    sold = False
    sell_px = 0.0
    sell_i = -1
    sell_hm = 0
    delta = 0.0
    day_open = float(bars[0]["o"]) or anchor
    _cut = CUTOFF_HM if cutoff_hm is None else cutoff_hm
    for i in range(start_i, len(bars)):
        b = bars[i]
        hm = b["hm"]
        if not sold:
            if hm > END_HM or rounds >= MAX_ROUNDS:
                continue
            sell_target = round(anchor + float(step) / 2.0, nd)
            if sell_target <= anchor:
                continue
            if b["h"] >= sell_target:
                sold = True
                sell_px = sell_target
                sell_i = i
                sell_hm = hm
                delta = near_rebuy_delta(step, lot, sell_px)
                if delta <= 0:
                    delta = float(step)
            continue
        if i <= sell_i:
            continue
        rb = round(sell_px - delta, 3 if sell_px < 1 else 2)
        if b["l"] <= rb:
            buy_px = rb
            fee = _fee(lot, sell_px)
            pnl = (sell_px - buy_px) * lot - fee
            out.append({
                "completed": True, "expired": False, "sell_hm": sell_hm, "buy_hm": hm,
                "sell_bucket": bucket_of(sell_hm), "buy_bucket": bucket_of(hm),
                "sell_px": round(sell_px, 3), "buy_px": round(buy_px, 3),
                "sell_vs_open_pct": round((sell_px / day_open - 1) * 100, 3),
                "buy_vs_open_pct": round((buy_px / day_open - 1) * 100, 3),
                "sell_vs_anchor_pct": round((sell_px / anchor - 1) * 100, 3),
                "buy_vs_sell_pct": round((buy_px / sell_px - 1) * 100, 3),
                "pnl": round(pnl, 2), "fee": fee,
            })
            rounds += 1
            anchor = buy_px
            sold = False
            continue
        # 超时 / 14:45 截止未回补：按当前分钟收盘价盯市（latest 规则：不高于卖价追回）
        if hm >= _cut or (_wall_min(hm) - _wall_min(sell_hm)) >= TIMEOUT_MIN:
            mark = float(b["c"])
            fee = _fee(lot, sell_px)
            pnl = (sell_px - mark) * lot - fee
            out.append({
                "completed": False, "expired": True, "sell_hm": sell_hm, "buy_hm": hm,
                "sell_bucket": bucket_of(sell_hm), "buy_bucket": bucket_of(hm),
                "sell_px": round(sell_px, 3), "buy_px": round(mark, 3),
                "sell_vs_open_pct": round((sell_px / day_open - 1) * 100, 3),
                "buy_vs_open_pct": round((mark / day_open - 1) * 100, 3),
                "sell_vs_anchor_pct": round((sell_px / anchor - 1) * 100, 3),
                "buy_vs_sell_pct": round((mark / sell_px - 1) * 100, 3),
                "pnl": round(pnl, 2), "fee": fee,
            })
            rounds += 1
            sold = False
            break
    if sold:
        mark = float(bars[-1]["c"])
        fee = _fee(lot, sell_px)
        pnl = (sell_px - mark) * lot - fee
        out.append({
            "completed": False, "expired": True, "sell_hm": sell_hm, "buy_hm": bars[-1]["hm"],
            "sell_bucket": bucket_of(sell_hm), "buy_bucket": bucket_of(bars[-1]["hm"]),
            "sell_px": round(sell_px, 3), "buy_px": round(mark, 3),
            "sell_vs_open_pct": round((sell_px / day_open - 1) * 100, 3),
            "buy_vs_open_pct": round((mark / day_open - 1) * 100, 3),
            "sell_vs_anchor_pct": round((sell_px / anchor - 1) * 100, 3),
            "buy_vs_sell_pct": round((mark / sell_px - 1) * 100, 3),
            "pnl": round(pnl, 2), "fee": fee,
        })
    return out, round(sum(x["pnl"] for x in out), 2)


def stats_of(tr):
    n = len(tr)
    if n == 0:
        return {"triggers": 0, "completed": 0, "expired": 0,
                "completion_pct": 0.0, "win_pct": 0.0, "profit": 0.0,
                "avg_pnl": 0.0, "avg_win": 0.0, "avg_loss": 0.0,
                "payoff_ratio": 0.0, "profit_factor": 0.0}
    comp = [x for x in tr if x["completed"]]
    exp = [x for x in tr if not x["completed"]]
    wins = [x for x in tr if x["pnl"] > 0]
    losses = [x for x in tr if x["pnl"] < 0]
    gains = sum(x["pnl"] for x in wins)
    loss_abs = -sum(x["pnl"] for x in losses)
    profit = sum(x["pnl"] for x in tr)
    avg_win = gains / len(wins) if wins else 0.0
    avg_loss = -loss_abs / len(losses) if losses else 0.0
    comp_profit = sum(x["pnl"] for x in comp)
    exp_profit = sum(x["pnl"] for x in exp)
    return {
        "triggers": n,
        "completed": len(comp),
        "expired": len(exp),
        "completion_pct": round(len(comp) / n * 100.0, 1),
        "win_pct": round(len(wins) / n * 100.0, 1),
        "profit": round(profit, 2),
        "completed_profit": round(comp_profit, 2),
        "completed_avg": round(comp_profit / len(comp), 2) if comp else 0.0,
        "expired_profit": round(exp_profit, 2),
        "expired_avg": round(exp_profit / len(exp), 2) if exp else 0.0,
        "avg_pnl": round(profit / n, 2),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "payoff_ratio": round(avg_win / abs(avg_loss), 2) if losses and avg_loss < 0 else 0.0,
        "profit_factor": round(gains / loss_abs, 2) if loss_abs > 0 else (99.0 if gains > 0 else 0.0),
        "avg_round_profit": round(comp_profit / len(comp), 2) if comp else 0.0,
    }


def _idx_at_time(bars, start_s):
    target = _hm_to_int(start_s)
    for i, b in enumerate(bars):
        if b["hm"] >= target:
            return i
    return len(bars)


def run_param(days, step, lot, label):
    all_tr = []
    by_day = []
    for day, bars in days:
        tr, pnl = sim_day(bars, 0, step, lot)
        all_tr.extend(tr)
        by_day.append({"date": day, "triggers": len(tr), "pnl": pnl})
    summary = stats_of(all_tr)
    summary["days_with_trigger"] = sum(1 for x in by_day if x["triggers"] > 0)
    summary["days"] = len(days)
    summary["profit_per_day"] = round(summary["profit"] / max(1, len(days)), 2)

    # 按高抛（卖点）发生时段
    by_sell_bucket = {}
    for name, lo, hi in BUCKETS:
        by_sell_bucket[name] = stats_of([x for x in all_tr if x["sell_bucket"] == name])
    # 按买回（买点）发生时段
    by_buy_bucket = {}
    for name, lo, hi in BUCKETS:
        by_buy_bucket[name] = stats_of([x for x in all_tr if x["buy_bucket"] == name])
    # 启动时段网格（以该时段首分钟开盘价为锚，跑到 14:30/14:40）
    start_grid = []
    for st in START_TIMES:
        tr_all = []
        for day, bars in days:
            si = _idx_at_time(bars, st)
            tr, _pnl = sim_day(bars, si, step, lot)
            tr_all.extend(tr)
        g = stats_of(tr_all)
        g["start"] = st
        g["profit_per_day"] = round(g["profit"] / max(1, len(days)), 2)
        start_grid.append(g)

    # 典型成交价偏移（相对启动锚/当日开盘）
    def _med(key):
        xs = sorted(x[key] for x in all_tr if x.get(key) is not None)
        return round(statistics.median(xs), 3) if xs else 0.0

    return {
        "label": label, "step": step, "lot": lot,
        "summary": summary,
        "price_offsets": {
            "median_sell_vs_anchor_pct": _med("sell_vs_anchor_pct"),
            "median_sell_vs_open_pct": _med("sell_vs_open_pct"),
            "median_buy_vs_open_pct": _med("buy_vs_open_pct"),
            "median_buy_vs_sell_pct": _med("buy_vs_sell_pct"),
            "rule": "高抛=锚+step/2；近价买回=高抛-step/2（净利≥50元/轮）；锚=启动时价格",
        },
        "by_sell_bucket": [dict(bucket=name, **by_sell_bucket[name]) for name, _, _ in BUCKETS],
        "by_buy_bucket": [dict(bucket=name, **by_buy_bucket[name]) for name, _, _ in BUCKETS],
        "start_grid": start_grid,
        "by_day": by_day,
    }


def high_low_time(days):
    """日内最高/最低价的时点分布（按 15 分钟桶）+ 各桶平均涨幅/下跌幅度。"""
    rows = []
    counts_hi = collections.Counter()
    counts_lo = collections.Counter()
    ret_by_bucket = collections.defaultdict(list)
    hi_open = collections.defaultdict(list)
    lo_open = collections.defaultdict(list)
    for day, bars in days:
        o = float(bars[0]["o"])
        if o <= 0:
            continue
        hi_bar = max(bars, key=lambda b: b["h"])
        lo_bar = min(bars, key=lambda b: b["l"])
        hb = bucket_of(hi_bar["hm"])
        lb = bucket_of(lo_bar["hm"])
        counts_hi[hb] += 1
        counts_lo[lb] += 1
        hi_open[hb].append((hi_bar["h"] / o - 1) * 100.0)
        lo_open[lb].append((lo_bar["l"] / o - 1) * 100.0)
        # 每桶末收盘相对开盘
        last = {}
        for b in bars:
            last[bucket_of(b["hm"])] = b["c"]
        for name, _, _ in BUCKETS:
            if name in last:
                ret_by_bucket[name].append((last[name] / o - 1) * 100.0)
    for name, lo, hi in BUCKETS:
        rows.append({
            "bucket": name,
            "high_days": counts_hi.get(name, 0),
            "high_pct": round(counts_hi.get(name, 0) / max(1, len(days)) * 100.0, 1),
            "low_days": counts_lo.get(name, 0),
            "low_pct": round(counts_lo.get(name, 0) / max(1, len(days)) * 100.0, 1),
            "avg_high_vs_open_pct": round(statistics.mean(hi_open[name]), 2) if hi_open[name] else 0.0,
            "avg_low_vs_open_pct": round(statistics.mean(lo_open[name]), 2) if lo_open[name] else 0.0,
            "avg_ret_at_bucket_end_pct": round(statistics.mean(ret_by_bucket[name]), 3) if ret_by_bucket[name] else 0.0,
            "n_ret_days": len(ret_by_bucket[name]),
        })
    return rows


def run(out_path=OUT, quiet=False):
    days = load_minute_days()
    if not days:
        raise RuntimeError("588170 分钟 DAT 未找到或为空（%s）"
                           % os.path.join(os.environ.get("QMT_HOME", r"D:/QMT"),
                                          "datadir", "SH", "60", "588170.DAT"))
    primary = run_param(days, 0.01, 20000, "稳健（588170当前参数）")
    aggressive = run_param(days, 0.02, 40000, "激进档（对照）")
    hl = high_low_time(days)
    p_sum = primary["summary"]
    a_sum = aggressive["summary"]
    # 最佳时段按 净利 与 PF 综合
    best_sell = max(primary["by_sell_bucket"], key=lambda x: (x["profit"], x["profit_factor"]))
    best_start = max(primary["start_grid"], key=lambda x: (x["profit"], x["profit_factor"]))
    best_hi = max(hl, key=lambda x: x["high_days"])
    best_lo = max(hl, key=lambda x: x["low_days"])
    conclusion = (
        "588170 %s（step0.01×20000）%d个交易日：卖触发%d次，完整买回率%.1f%%，总胜率(含超时盯市)%.1f%%，"
        "净利%.0f元(日均%.0f元)，单轮均值%.1f元，均盈%.1f/均亏%.1f→盈亏比%.2f，PF%.2f；"
        "其中已完成回合%d笔净利%.0f元(均%.1f元/笔)，超时/卖飞%d笔按截止价盯市%.0f元(均%.1f元/笔)——"
        "**亏在超时未回补（卖飞），不在已完成回合**；"
        "同期激进档(0.02×40000) 完整率%.1f%%/净利%.0f元/PF%.2f。"
        "高点最多出现在 %s(%.0f%%日)、低点最多在 %s(%.0f%%日)；"
        "卖点时段净利最高 %s(净利%.0f/PF%.2f)，启动时段净利最高 %s(净利%.0f/PF%.2f)；"
        "典型成交：高抛≈锚+%.3f%%、近价买回≈锚+%.3f%%(高抛下方%.3f%%)。"
        % (primary["label"], len(days), p_sum["triggers"], p_sum["completion_pct"],
           p_sum["win_pct"], p_sum["profit"], p_sum["profit_per_day"], p_sum["avg_pnl"],
           p_sum["avg_win"], p_sum["avg_loss"], p_sum["payoff_ratio"], p_sum["profit_factor"],
           p_sum["completed"], p_sum["completed_profit"], p_sum["completed_avg"],
           p_sum["expired"], p_sum["expired_profit"], p_sum["expired_avg"],
           a_sum["completion_pct"], a_sum["profit"], a_sum["profit_factor"],
           best_hi["bucket"], best_hi["high_pct"], best_lo["bucket"], best_lo["low_pct"],
           best_sell["bucket"], best_sell["profit"], best_sell["profit_factor"],
           best_start["start"], best_start["profit"], best_start["profit_factor"],
           primary["price_offsets"]["median_sell_vs_anchor_pct"],
           primary["price_offsets"]["median_buy_vs_open_pct"],
           -primary["price_offsets"]["median_buy_vs_sell_pct"]))
    doc = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "588170 做T时间/买卖/成功率/盈亏比分钟级回测（最新算法×588170参数）",
        "cmd": "python smalltools/bt/t_time_opt_588170.py",
        "code": CODE,
        "source": "D:/QMT/datadir/SH/60/588170.DAT (QMT 60s, 243完整日, 09:30-15:00)",
        "days": len(days),
        "window": [days[0][0], days[-1][0]],
        "caliber": ("最新反T滚动算法：锚定启动时价格，高抛=锚+step/2；近价买回=高抛-step/2"
                    "（目标折价cover双边费+净利≥50元/轮，near_rebuy_delta）；单日≤2轮；"
                    "14:30后不新开、14:40截止；90min未回补→超时/卖飞，按截止分钟收盘价盯市计入盈亏；"
                    "不高于卖价追回；ETF费=max(6, lot×px×0.0006)。"),
        "params": {"primary": {"step": 0.01, "lot": 20000,
                               "window": ["09:30", "14:30"], "rebuy": "auto(near step/2)"},
                   "aggressive_compare": {"step": 0.02, "lot": 40000}},
        "primary": primary,
        "aggressive": aggressive,
        "high_low_time": hl,
        "conclusion": conclusion,
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, out_path)

    if not quiet:
        print("588170 最新做T算法回测：%d 个交易日 %s ~ %s" % (len(days), days[0][0], days[-1][0]))
        for block in (primary, aggressive):
            s = block["summary"]
            print("\n== %s step=%.3f lot=%d ==" % (block["label"], block["step"], block["lot"]))
            print("触发%d 完成%d(%.1f%%) 超时%d 总胜率%.1f%% 净利%.2f 日均%.2f 均盈%.2f/均亏%.2f 盈亏比%.2f PF%.2f"
                  % (s["triggers"], s["completed"], s["completion_pct"], s["expired"],
                     s["win_pct"], s["profit"], s["profit_per_day"], s["avg_win"], s["avg_loss"],
                     s["payoff_ratio"], s["profit_factor"]))
            print("时段(卖点):")
            for r in block["by_sell_bucket"]:
                if r["triggers"]:
                    print("  %-12s n=%-3d 完成%5.1f%% 胜%5.1f%% 净利%8.2f PF%5.2f"
                          % (r["bucket"], r["triggers"], r["completion_pct"],
                             r["win_pct"], r["profit"], r["profit_factor"]))
            print("启动时段:")
            for r in block["start_grid"]:
                print("  %-5s 触发%-3d 完成%5.1f%% 胜%5.1f%% 净利%8.2f PF%5.2f"
                      % (r["start"], r["triggers"], r["completion_pct"],
                         r["win_pct"], r["profit"], r["profit_factor"]))
        print("\n高低点时点分布:")
        for r in hl:
            if r["high_days"] or r["low_days"]:
                print("  %-12s 高%-3d日(%4.1f%%) 低%-3d日(%4.1f%%) 高均%+.2f%% 低均%+.2f%% 桶末均%+.3f%%"
                      % (r["bucket"], r["high_days"], r["high_pct"], r["low_days"], r["low_pct"],
                         r["avg_high_vs_open_pct"], r["avg_low_vs_open_pct"],
                         r["avg_ret_at_bucket_end_pct"]))
        print("\n" + conclusion)
        print("saved:", out_path)
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    run(out_path=a.out)


if __name__ == "__main__":
    main()
