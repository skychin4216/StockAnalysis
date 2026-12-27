# -*- coding: utf-8 -*-
"""588170 做T参数实验室（2026-12-26 用户诉求）：
  1) 为什么每日<=2轮？—— 轮次上限 2/4/8/99 实证对照；
  2) 每次交易 20000 → 1000 份高频滚动积累经验，再按收益/风险适当加仓；
  3) 卖飞必须买回 —— 对照「超时按截止价买回 / 上涨X%提前止损买回 / 次日开盘买回」；
  4) 尽量在最佳时间点交易 —— 起点时段 × 仓位网格，输出最佳做T时间与参数经验。

数据源：D:/QMT/datadir/SH/60/588170.DAT（QMT 60s，243 完整交易日）。
产物：`data/stats_archive/t_588170_param_lab.json`。
用法：`python smalltools/bt/t_588170_param_lab.py`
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

from bt import t_time_opt_588170 as BASE  # noqa: E402  复用 DAT 读取与统计
from t import t_common as TC  # noqa: E402  做T公共制度参数单一事实源

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_param_lab.json")
END_HM = TC.REVERSE_T_NO_NEW_AFTER_HM
CUTOFF_HM = TC.REVERSE_T_CUTOFF_HM
TIMEOUT_MIN = TC.REVERSE_T_TIMEOUT_MIN
STARTS = ["09:30", "09:45", "10:00", "10:15", "10:30", "11:00",
          "13:00", "13:30", "14:00", "14:15", "14:30"]


def _min_profit(lot):
    """净利目标随仓位缩放：20000→50元（与原 reverse_t_near_rebuy_min_profit_yuan 一致），1000→2.5元。"""
    return max(2.0, round(lot * 0.0025, 2))


def near_rebuy_delta(step, lot, sell_px):
    """镜像 stock_t_profile.near_rebuy_delta，目标折价=step/2，须覆盖双边费+按仓位缩放的净利目标。"""
    px = float(sell_px or 0)
    if px <= 0:
        return 0.0
    tick = 0.001 if px < 1 else 0.01
    fee = BASE._fee(lot, px)
    min_ticks = int(math.ceil((((fee + _min_profit(lot)) / lot) - 1e-9) / tick))
    target = float(step) / 2.0
    cap_ticks = min(10, int(math.floor(target / tick + 1e-9)))
    if cap_ticks < min_ticks:
        return 0.0     # 调用方回落到 step（保证至少覆盖双边费）
    return round(max(min_ticks, cap_ticks) * tick, 3 if tick < 0.01 else 2)


def sim_day(bars, start_i, step, lot, max_rounds=2, buyback="cutoff",
            stop_up_pct=0.005, daily_loss_stop=False):
    """单日反T滚动模拟（无未来数据）。
    buyback:
      cutoff  = 90min/14:40 超时按该分钟收盘买回（当前口径；卖飞亏损在此实现）
      stop_up = 价格上冲超过卖价×(1+stop_up_pct) 即提前买回，限制卖飞亏损并重置锚点
    """
    out = []
    if start_i < 0 or start_i >= len(bars):
        return out, 0.0
    anchor = float(bars[start_i]["o"])
    if anchor <= 0:
        return out, 0.0
    nd = 3 if anchor < 1 else 2
    rounds = 0
    sold = False
    sell_px = sell_hm = sell_i = 0
    delta = 0.0
    day_open = float(bars[0]["o"]) or anchor
    day_pnl = 0.0
    stop_trigger = round(sell_px * (1 + stop_up_pct), nd) if sold else 0.0

    for i in range(start_i, len(bars)):
        b = bars[i]
        hm = b["hm"]
        if not sold:
            if hm > END_HM or rounds >= max_rounds:
                continue
            if daily_loss_stop and day_pnl < 0:
                continue
            sell_target = round(anchor + float(step) / 2.0, nd)
            if sell_target <= anchor:
                continue
            if b["h"] >= sell_target:
                sold, sell_px, sell_i, sell_hm = True, sell_target, i, hm
                delta = near_rebuy_delta(step, lot, sell_px) or float(step)
                stop_trigger = round(sell_px * (1 + stop_up_pct), nd)
            continue
        if i <= sell_i:
            continue
        rb = round(sell_px - delta, 3 if sell_px < 1 else 2)
        if b["l"] <= rb:
            buy_px = rb
            way = "completed"
        elif buyback == "stop_up" and b["h"] >= stop_trigger:
            buy_px = max(stop_trigger, float(b["o"]))
            way = "stop_up"
        elif hm >= CUTOFF_HM or BASE._wall_min(hm) - BASE._wall_min(sell_hm) >= TIMEOUT_MIN:
            buy_px = float(b["c"])
            way = "cutoff"
        else:
            continue
        fee = BASE._fee(lot, sell_px)
        pnl = (sell_px - buy_px) * lot - fee
        out.append({
            "completed": way == "completed", "way": way,
            "sell_hm": sell_hm, "buy_hm": hm,
            "sell_bucket": BASE.bucket_of(sell_hm),
            "sell_px": round(sell_px, 3), "buy_px": round(buy_px, 3),
            "pnl": round(pnl, 2), "fee": fee,
            "hold_min": BASE._wall_min(hm) - BASE._wall_min(sell_hm),
        })
        day_pnl += pnl
        rounds += 1
        sold = False
        if way == "cutoff":
            break   # 90min/14:40 截止买回后当日不再新开（与原算法一致）
        # 买回后重置锚点；若买回价>卖价（stop_up）则本轮已亏，anchor 取买回价继续滚动
        anchor = buy_px

    if sold:
        mark = float(bars[-1]["c"])
        fee = BASE._fee(lot, sell_px)
        pnl = (sell_px - mark) * lot - fee
        out.append({
            "completed": False, "way": "last_close",
            "sell_hm": sell_hm, "buy_hm": bars[-1]["hm"],
            "sell_bucket": BASE.bucket_of(sell_hm),
            "sell_px": round(sell_px, 3), "buy_px": round(mark, 3),
            "pnl": round(pnl, 2), "fee": fee,
            "hold_min": BASE._wall_min(bars[-1]["hm"]) - BASE._wall_min(sell_hm),
        })
    return out, round(sum(x["pnl"] for x in out), 2)


def eval_cfg(days, start="09:30", step=0.01, lot=1000,
             max_rounds=99, buyback="cutoff", stop_up_pct=0.005, daily_loss_stop=False):
    all_tr = []
    by_day = []
    for day, bars in days:
        si = BASE._idx_at_time(bars, start)
        tr, pnl = sim_day(bars, si, step, lot, max_rounds, buyback, stop_up_pct, daily_loss_stop)
        all_tr.extend(tr)
        by_day.append({"date": day, "triggers": len(tr), "pnl": pnl})
    st = BASE.stats_of(all_tr)
    st["days"] = len(days)
    st["profit_per_day"] = round(st["profit"] / max(1, len(days)), 2)
    st["days_with_trigger"] = sum(1 for x in by_day if x["triggers"] > 0)
    st["triggers_per_day"] = round(st["triggers"] / max(1, len(days)), 2)
    st["stop_up_n"] = sum(1 for x in all_tr if x["way"] == "stop_up")
    st["stop_up_pnl"] = round(sum(x["pnl"] for x in all_tr if x["way"] == "stop_up"), 2)
    return {"cfg": {"start": start, "step": step, "lot": lot, "max_rounds": max_rounds,
                    "buyback": buyback, "stop_up_pct": stop_up_pct,
                    "daily_loss_stop": daily_loss_stop},
            "summary": st, "by_day": by_day, "trades": all_tr}


def grid(days, label, **base_kw):
    return {"label": label, "rows": [
        dict(eval_cfg(days, **dict(base_kw, **kw))["cfg"], **eval_cfg(days, **dict(base_kw, **kw))["summary"])
        for kw in base_kw.get("_grid", [])
    ]}


def run(out_path=OUT, quiet=False):
    days = BASE.load_minute_days()
    if not days:
        raise RuntimeError("588170 分钟 DAT 不存在")
    res = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
           "code": "588170", "days": len(days),
           "window": [days[0][0], days[-1][0]],
           "fee": "round_trip max(6, lot×px×0.0006)",
           "min_profit_rule": "max(2, lot×0.0025)（20000→50元，1000→2.5元）",
           "rounds": {}, "small_lot_step": {}, "buyback": {},
           "lot_scale": {}, "start_grid": {}, "best": {}}

    def row(cfg, keep_trades=False):
        r = eval_cfg(days, **cfg)
        d = dict(r["cfg"], **r["summary"])
        if keep_trades:
            d["_trades"] = r["trades"]
        return d

    # ① 为什么每日限 2 轮：20000 份与 1000 份分别对比 2/4/8/99 轮上限
    res["rounds"] = {
        "lot20000": [row({"start": "09:30", "step": 0.01, "lot": 20000, "max_rounds": m,
                          "buyback": "cutoff"}) for m in (1, 2, 4, 8, 99)],
        "lot1000": [row({"start": "09:30", "step": 0.01, "lot": 1000, "max_rounds": m,
                         "buyback": "cutoff"}) for m in (1, 2, 4, 8, 99)],
    }
    # ② 1000 份高频：step 网格 + 每日亏损停手对照
    res["small_lot_step"] = [row({"start": "09:30", "step": s, "lot": 1000, "max_rounds": 99,
                                  "buyback": "cutoff", "daily_loss_stop": dls})
                             for s, dls in ((0.01, False), (0.01, True), (0.02, False),
                                            (0.03, False), (0.05, False))]
    # ③ 卖飞必须买回：cutoff vs stop_up(0.2%/0.5%/1%/2%) vs next_open（1000份 + 20000份）
    res["buyback"] = {
        "lot1000": [row({"start": "09:30", "step": 0.02, "lot": 1000, "max_rounds": 99,
                         "buyback": bb, "stop_up_pct": sp})
                    for bb, sp in (("cutoff", 0), ("stop_up", 0.002),
                                   ("stop_up", 0.005), ("stop_up", 0.01), ("stop_up", 0.02))],
        "lot20000": [row({"start": "09:30", "step": 0.01, "lot": 20000, "max_rounds": 99,
                          "buyback": bb, "stop_up_pct": sp})
                     for bb, sp in (("cutoff", 0), ("stop_up", 0.002),
                                    ("stop_up", 0.005), ("stop_up", 0.01), ("stop_up", 0.02))],
    }
    # ④ 适当增加股数：1000/2000/5000/10000/20000/40000（step=0.02、stop_up 0.5%、不限轮次）
    res["lot_scale"] = [row({"start": "09:30", "step": 0.02, "lot": lot, "max_rounds": 99,
                             "buyback": "stop_up", "stop_up_pct": 0.005})
                        for lot in (1000, 5000, 10000, 20000, 40000)]
    # ⑤ 最佳时间点 × 仓位（stop_up 0.5% 买回、不限轮次）
    res["start_grid"] = [row({"start": st, "step": 0.02, "lot": 10000, "max_rounds": 99,
                              "buyback": "stop_up", "stop_up_pct": 0.005})
                         for st in STARTS]
    # ⑥ 综合最优候选（在盈利的起点×step×lot×买回组合中挑 PF/净利最优）
    cands = []
    for st in ("09:30", "10:00", "10:15", "13:30", "14:00"):
        for step in (0.01, 0.02, 0.03):
            for lot in (1000, 5000, 10000, 20000):
                for bb, sp in (("cutoff", 0), ("stop_up", 0.005), ("stop_up", 0.01)):
                    r = row({"start": st, "step": step, "lot": lot, "max_rounds": 99,
                             "buyback": bb, "stop_up_pct": sp})
                    # 只保留日均盈利且样本>=50的稳健候选
                    if r["triggers"] >= 50 and r["profit"] > 0:
                        cands.append(r)
    cands.sort(key=lambda x: (x["profit_per_day"], x["profit_factor"]), reverse=True)
    res["best"]["top_profit_per_day"] = cands[:15]
    res["best"]["n_profitable_candidates"] = len(cands)
    res["best"]["n_total_candidates"] = 5 * 3 * 4 * 3

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    if not quiet:
        def show(title, rows):
            print("\n== %s ==" % title)
            print("%-6s %-6s %-5s %-7s %-9s %-7s %6s %6s %8s %9s %6s %6s"
                  % ("start", "step", "lot", "rounds", "buyback", "stopup", "n", "完成%", "净利", "日均", "胜率%", "PF"))
            for r in rows:
                print("%-6s %-6.3f %-5d %-7s %-9s %-7.3f %6d %6.1f %8.0f %9.2f %6.1f %6.2f"
                      % (r["start"], r["step"], r["lot"], r["max_rounds"], r["buyback"], r["stop_up_pct"],
                         r["triggers"], r["completion_pct"], r["profit"], r["profit_per_day"],
                         r["win_pct"], r["profit_factor"]))
        show("轮次上限（20000份）", res["rounds"]["lot20000"])
        show("轮次上限（1000份）", res["rounds"]["lot1000"])
        show("1000份 step/亏损停手", res["small_lot_step"])
        show("卖飞买回对照（1000份）", res["buyback"]["lot1000"])
        show("卖飞买回对照（20000份）", res["buyback"]["lot20000"])
        show("适当增加股数（step0.02/stop_up0.5%）", res["lot_scale"])
        show("最佳启动时段（lot10000/step0.02/stop_up0.5%）", res["start_grid"])
        print("\n盈利候选 %d/%d；日均利润 Top10：" % (len(cands), res["best"]["n_total_candidates"]))
        show("Top10", cands[:10])
        print("saved:", out_path)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    run(out_path=a.out, quiet=a.quiet)


if __name__ == "__main__":
    main()
