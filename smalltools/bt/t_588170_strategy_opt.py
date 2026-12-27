# -*- coding: utf-8 -*-
"""588170 做T策略优化设计（2026-12-26）：T-1 板块×上证/MA5·10 + 当日缺口 + 强日买回规则 + 正T对照。

纪律：所有过滤只用 **T-1 已知日线**（板块/上证前日涨跌、昨收与 MA5/MA10 关系）与 **当日开盘缺口**
（09:30 已知），不使用当日收盘/当日板块涨跌（避免未来函数）。
测试：
  ① T-1 指数对齐/MA 状态 × 当日缺口 → 反T 表现；
  ② 强次日（T-1 板块涨/齐涨）的「无低位也强制买回」规则：30/60min 市价买回、卖价保本买回、stop_up；
  ③ step 0.01/0.015/0.02 范围；④ 低开/平开日正T（开盘买→+step/2卖/14:40收盘卖）对照。
产物：`data/stats_archive/t_588170_strategy_opt.json`
用法：`python smalltools/bt/t_588170_strategy_opt.py`
"""
from __future__ import print_function

import collections
import json
import math
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from bt import t_time_opt_588170 as BASE       # noqa: E402
from bt import t_588170_param_lab as LAB        # noqa: E402
from bt.t_micro_588170 import _idx_daily_chg, daily_from_minute  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_strategy_opt.json")
START = "0930"


def _ctx(days):
    daily = daily_from_minute(days)
    dates = [d for d, _ in days]
    closes = [daily[d]["c"] for d in dates]
    idx = _idx_daily_chg()
    ctx = {}
    for i, d in enumerate(dates):
        c = daily[d]
        pc = daily[dates[i - 1]]["c"] if i > 0 else c["o"]
        ma5 = sum(closes[max(0, i - 4):i + 1]) / max(1, min(5, i + 1))
        ma10 = sum(closes[max(0, i - 9):i + 1]) / max(1, min(10, i + 1))
        # T-1 已知：前一日涨跌、前一日 MA5/MA10 与收盘关系
        if i > 0:
            p_d = dates[i - 1]
            prev = daily[p_d]
            prev_pc = daily[dates[i - 2]]["c"] if i > 1 else prev["o"]
            p_ma5 = sum(closes[max(0, i - 5):i]) / max(1, min(5, i))
            p_ma10 = sum(closes[max(0, i - 10):i]) / max(1, min(10, i))
            ctx[d] = {
                "gap": (c["o"] / pc - 1.0) * 100.0,
                "prev_ret": (prev["c"] / prev_pc - 1.0) * 100.0,
                "prev_close": prev["c"], "prev_ma5": p_ma5, "prev_ma10": p_ma10,
                "prev_below_ma5": prev["c"] < p_ma5,
                "prev_ma5_lt_ma10": p_ma5 < p_ma10,
                "prev_sh": float(idx["sh_chg"].get(p_d) or 0.0),
                "prev_kc": float(idx["kc_chg"].get(p_d) or 0.0),
            }
        else:
            ctx[d] = {"gap": 0.0, "prev_ret": 0.0, "prev_close": pc, "prev_ma5": ma5,
                      "prev_ma10": ma10, "prev_below_ma5": False, "prev_ma5_lt_ma10": False,
                      "prev_sh": 0.0, "prev_kc": 0.0}
    return ctx


def gap_bucket(g):
    return "高开" if g >= 0.3 else ("低开" if g <= -0.3 else "平开")


def t1_regime(c):
    kc, sh = c["prev_kc"], c["prev_sh"]
    if kc > 0.3 and sh < -0.3:
        return "K涨S跌"
    if kc < -0.3 and sh > 0.3:
        return "K跌S涨"
    if kc > 0.3 and sh > 0.3:
        return "KS齐涨"
    if kc < -0.3 and sh < -0.3:
        return "KS齐跌"
    return "其它"


def sim_rev(bars, start_i, step, lot, max_rounds, buyback, **kw):
    """反T模拟：cutoff(90min/14:40收盘) / stop_up(涨破卖价+X%买回) / force_min(X分钟无低位市价买回)。
    delta_mode: auto(near_rebuy_delta 回落 step/2 或 step) / quarter(step/4，强次日更易低位买回)。
    """
    out = []
    if start_i < 0 or start_i >= len(bars):
        return out
    anchor = float(bars[start_i]["o"])
    if anchor <= 0:
        return out
    nd = 3 if anchor < 1 else 2
    tick = 0.001 if anchor < 1 else 0.01
    rounds = 0
    sold = False
    sell_px = sell_hm = sell_i = 0
    delta = stop = 0.0
    for i in range(start_i, len(bars)):
        b = bars[i]
        hm = b["hm"]
        if not sold:
            if hm > BASE.END_HM or rounds >= max_rounds:
                continue
            target = round(anchor + float(step) / 2.0, nd)
            if target <= anchor:
                continue
            if b["h"] >= target:
                sold, sell_px, sell_i, sell_hm = True, target, i, hm
                if kw.get("delta_mode") == "quarter":
                    delta = max(tick, round(float(step) / 4.0, nd))
                else:
                    delta = LAB.near_rebuy_delta(step, lot, sell_px) or float(step)
                stop = round(sell_px * (1 + kw.get("stop_up_pct", 0.005)), nd)
            continue
        if i <= sell_i:
            continue
        rb = round(sell_px - delta, 3 if sell_px < 1 else 2)
        way = buy_px = None
        if b["l"] <= rb:
            buy_px, way = rb, "completed"
        elif buyback == "stop_up" and b["h"] >= stop:
            buy_px, way = max(stop, float(b["o"])), "stop_up"
        else:
            age = BASE._wall_min(hm) - BASE._wall_min(sell_hm)
            fm = kw.get("force_min")
            if buyback == "force_min" and fm and age >= fm:
                buy_px, way = float(b["c"]), "force_time"
            elif hm >= BASE.CUTOFF_HM or age >= BASE.TIMEOUT_MIN:
                buy_px, way = float(b["c"]), "cutoff"
        if way is None:
            continue
        fee = BASE._fee(lot, sell_px)
        pnl = (sell_px - buy_px) * lot - fee
        out.append({"completed": way == "completed", "way": way, "pnl": round(pnl, 2),
                    "sell_hm": sell_hm, "buy_hm": hm, "sell_px": sell_px, "buy_px": buy_px})
        rounds += 1
        sold = False
        if way in ("cutoff", "force_time"):
            break
        anchor = buy_px
    if sold:
        mark = float(bars[-1]["c"])
        fee = BASE._fee(lot, sell_px)
        out.append({"completed": False, "way": "last", "sell_hm": sell_hm,
                    "buy_hm": bars[-1]["hm"], "pnl": round((sell_px - mark) * lot - fee, 2)})
    return out


def sim_forward(bars, start_i, step, lot):
    """正T：开盘价买入，涨到 +step/2 卖出；截止(BASE.CUTOFF_HM)未达按该分钟收盘卖出（无未来）。"""
    if start_i >= len(bars):
        return []
    buy_px = float(bars[start_i]["o"])
    nd = 3 if buy_px < 1 else 2
    target = round(buy_px + float(step) / 2.0, nd)
    for i in range(start_i + 1, len(bars)):
        b = bars[i]
        if b["h"] >= target:
            fee = BASE._fee(lot, buy_px)
            return [{"completed": True, "way": "completed", "buy_hm": bars[start_i]["hm"],
                     "sell_hm": b["hm"], "sell_px": target, "buy_px": buy_px,
                     "pnl": round((target - buy_px) * lot - fee, 2)}]
        if b["hm"] >= BASE.CUTOFF_HM:
            mark = float(b["c"])
            fee = BASE._fee(lot, buy_px)
            return [{"completed": False, "way": "cutoff", "buy_hm": bars[start_i]["hm"],
                     "sell_hm": b["hm"], "sell_px": mark, "buy_px": buy_px,
                     "pnl": round((mark - buy_px) * lot - fee, 2)}]
    last = float(bars[-1]["c"])
    fee = BASE._fee(lot, buy_px)
    return [{"completed": False, "way": "last", "buy_hm": bars[start_i]["hm"],
             "sell_hm": bars[-1]["hm"], "sell_px": last, "buy_px": buy_px,
             "pnl": round((last - buy_px) * lot - fee, 2)}]


def stats(tr):
    s = BASE.stats_of(tr)
    ways = collections.Counter(x["way"] for x in tr)
    s["ways"] = dict(ways)
    s["force_n"] = ways.get("force_time", 0) + ways.get("force_be", 0)
    s["force_pnl"] = round(sum(x["pnl"] for x in tr if x["way"] in ("force_time", "force_be")), 2)
    return s


def run_eval(days, ctx, pred=None, step=0.01, lot=20000, max_rounds=2,
             buyback="cutoff", force_min=None, stop_up_pct=0.005, start="09:30",
             forward=False, delta_mode="auto"):
    tr_all = []
    for d, bars in days:
        if pred is not None and not pred(d, ctx[d]):
            continue
        si = BASE._idx_at_time(bars, start)
        if forward:
            tr = sim_forward(bars, si, step, lot)
        else:
            tr = sim_rev(bars, si, step, lot, max_rounds, buyback,
                         force_min=force_min, stop_up_pct=stop_up_pct,
                         delta_mode=delta_mode)
        tr_all.extend(tr)
    return stats(tr_all)


def main():
    days = BASE.load_minute_days()
    ctx = _ctx(days)
    res = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "days": len(days),
           "window": [days[0][0], days[-1][0]],
           "note": "过滤全部使用 T-1 已知日线 + 当日开盘缺口；不使用当日收盘/当日板块涨跌"}
    # ① T-1 指数对齐分布
    reg_days = collections.Counter(t1_regime(ctx[d]) for d, _ in days)
    res["t1_regime_days"] = dict(reg_days)
    print("T-1 regime 日数:", dict(reg_days))
    # ② T-1 regime × 缺口 反T基准（step0.01）
    tabs = {}
    for g in ("高开", "平开", "低开"):
        for rg in ("K涨S跌", "KS齐涨", "K跌S涨", "KS齐跌", "其它"):
            pred = lambda d, c, g=g, rg=rg: gap_bucket(c["gap"]) == g and t1_regime(c) == rg
            st = run_eval(days, ctx, pred, step=0.01)
            if st["triggers"]:
                tabs["%s|%s" % (g, rg)] = st
    res["gap_x_t1regime_step001"] = tabs
    print("\n== 反T：缺口 × T-1 指数对齐（step0.01，T-1无未来） ==")
    for k, v in sorted(tabs.items()):
        print("  %-14s n=%-3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f 盈亏比%4.2f PF%4.2f"
              % (k, v["triggers"], v["completion_pct"], v["win_pct"], v["profit"],
                 v["payoff_ratio"], v["profit_factor"]))
    # ③ T-1 MA 过滤 × 缺口
    print("\n== 反T：T-1 MA 状态 × 缺口 ==")
    ma_tabs = {}
    for name, base_pred in (
            ("昨收<MA5", lambda c: c["prev_below_ma5"]),
            ("MA5<MA10", lambda c: c["prev_ma5_lt_ma10"]),
            ("T-1双跌", lambda c: t1_regime(c) == "KS齐跌"),
            ("T-1双跌&MA空", lambda c: t1_regime(c) == "KS齐跌" and c["prev_ma5_lt_ma10"]),
            ("T-1K跌S涨", lambda c: t1_regime(c) == "K跌S涨"),
    ):
        for g in ("高开", "低开/平开", "全部"):
            if g == "全部":
                pred = lambda d, c, bp=base_pred: bp(c)
            elif g == "高开":
                pred = lambda d, c, bp=base_pred: bp(c) and gap_bucket(c["gap"]) == "高开"
            else:
                pred = lambda d, c, bp=base_pred: bp(c) and gap_bucket(c["gap"]) != "高开"
            st = run_eval(days, ctx, pred, step=0.01)
            if st["triggers"]:
                ma_tabs["%s|%s" % (name, g)] = st
    res["ma_x_gap"] = ma_tabs
    for k, v in sorted(ma_tabs.items()):
        print("  %-22s n=%-3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f 盈亏比%4.2f PF%4.2f"
              % (k, v["triggers"], v["completion_pct"], v["win_pct"], v["profit"],
                 v["payoff_ratio"], v["profit_factor"]))
    # ④ 强次日买回规则：全部日 vs T-1 K涨S跌/齐涨（强次日）对照
    print("\n== 强次日买回规则（无低位也买回） ==")
    bb_res = {}
    strong_preds = {
        "T-1K涨S跌": lambda d, c: t1_regime(c) == "K涨S跌",
        "T-1齐涨": lambda d, c: t1_regime(c) == "KS齐涨",
        "T-1K涨(含齐涨)": lambda d, c: c["prev_kc"] > 0.3,
        "全部": lambda d, c: True,
    }
    for rname, rpred in strong_preds.items():
        variants = [("cutoff", None, "cutoff", "auto"),
                    ("stop_up0.5%", None, "stop_up", "auto"),
                    ("stop_up0.2%", None, "stop_up", "auto"),
                    ("force30m", 30, "force_min", "auto"),
                    ("force60m", 60, "force_min", "auto"),
                    ("quarter_cutoff", None, "cutoff", "quarter"),
                    ("quarter_stop_up", None, "stop_up", "quarter")]
        for vname, fm, bbmode, dm in variants:
            st = run_eval(days, ctx, rpred, step=0.01, buyback=bbmode,
                          force_min=fm, delta_mode=dm)
            if st["triggers"]:
                bb_res["%s|%s" % (rname, vname)] = st
    res["buyback_rules"] = bb_res
    for k, v in sorted(bb_res.items()):
        print("  %-20s n=%-3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f PF%4.2f 强制买回%d笔(%.0f元)"
              % (k, v["triggers"], v["completion_pct"], v["win_pct"], v["profit"],
                 v["profit_factor"], v.get("force_n", 0), v.get("force_pnl", 0)))
    # ⑤ step 0.01~0.02 在「高开」与「T-1双跌+高开」上的表现
    print("\n== step 0.01/0.015/0.02 ==")
    step_res = {}
    for label, pred in (("高开", lambda d, c: gap_bucket(c["gap"]) == "高开"),
                        ("T-1双跌", lambda d, c: t1_regime(c) == "KS齐跌"),
                        ("T-1双跌+高开", lambda d, c: t1_regime(c) == "KS齐跌" and gap_bucket(c["gap"]) == "高开"),
                        ("昨收<MA5+高开", lambda d, c: c["prev_below_ma5"] and gap_bucket(c["gap"]) == "高开")):
        for stp in (0.01, 0.015, 0.02):
            st = run_eval(days, ctx, pred, step=stp)
            step_res["%s|%.3f" % (label, stp)] = st
    res["step_range"] = step_res
    for k, v in sorted(step_res.items()):
        if v["triggers"]:
            print("  %-18s n=%-3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f PF%4.2f"
                  % (k, v["triggers"], v["completion_pct"], v["win_pct"], v["profit"], v["profit_factor"]))
    # ⑥ 正T 对照：低开/平开/高开 日（开盘买 +step/2 卖）
    print("\n== 正T（开盘买→+step/2卖，14:40收盘卖） ==")
    fwd_res = {}
    for label, pred in (("低开", lambda d, c: gap_bucket(c["gap"]) == "低开"),
                        ("平开", lambda d, c: gap_bucket(c["gap"]) == "平开"),
                        ("高开", lambda d, c: gap_bucket(c["gap"]) == "高开"),
                        ("全部", lambda d, c: True)):
        for stp in (0.01, 0.02):
            st = run_eval(days, ctx, pred, step=stp, forward=True)
            fwd_res["%s|%.3f" % (label, stp)] = st
    res["forward_t"] = fwd_res
    for k, v in sorted(fwd_res.items()):
        print("  %-14s n=%-3d 完成%5.1f%% 胜%5.1f%% 净利%8.1f PF%4.2f"
              % (k, v["triggers"], v["completion_pct"], v["win_pct"], v["profit"], v["profit_factor"]))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("saved:", OUT)


if __name__ == "__main__":
    main()
