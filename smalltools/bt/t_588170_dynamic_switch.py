# -*- coding: utf-8 -*-
"""588170 做T动态切换统计（2026-12-27）：T-1 + 当日缺口 → 每日只选一档。

档位（来自用户口径，均为 T-1 已知 + 09:30 缺口，无未来函数）：
  1) 高开 + T-1 K涨S跌        → 反T step0.01
  2) 高开 + T-1 KS齐跌(双跌)  → 反T step0.01
  3) 高开 + 预检准入(带预检高开反T) → 反T step0.01
  4) 低开                    → 正T step0.01 / step0.02（两档分别统计）
  平开 / 高开无准入 → 不做

注：档 1、2 都是档 3 的子集（K涨S跌、KS齐跌均属 regime≠其它，且都用 step0.01）；
因此按优先级切换时，反T腿的成交与「带预检高开反T」完全一致，只改变标签归属。
真正带来增量的是「高开过滤 + 低开正T + 平开不做」的动态切换。

产物：data/stats_archive/t_588170_dynamic_switch.json
用法：python smalltools/bt/t_588170_dynamic_switch.py
"""
from __future__ import print_function

import collections
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bt import t_time_opt_588170 as BASE       # noqa: E402
from bt import t_588170_strategy_opt as OPT    # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "t_588170_dynamic_switch.json")
LOT = 20000


def max_drawdown(trades):
    """按成交顺序累计净利的峰值回撤（元）。"""
    cur = peak = mdd = 0.0
    for x in trades:
        cur += x["pnl"]
        peak = max(peak, cur)
        mdd = min(mdd, cur - peak)
    return round(mdd, 2)


def enrich(trades):
    s = OPT.stats(trades)
    s["max_drawdown"] = max_drawdown(trades)
    s["gross_profit"] = round(sum(x["pnl"] for x in trades if x["pnl"] > 0), 2)
    s["gross_loss"] = round(sum(x["pnl"] for x in trades if x["pnl"] < 0), 2)
    return s


def decide_day(c, low_step):
    """返回 (rule_name, direction, step)；不做返回 (None, None, 0)。"""
    g = OPT.gap_bucket(c["gap"])
    rg = OPT.t1_regime(c)
    allow_rev = (rg != "其它") or c["prev_below_ma5"] or c["prev_ma5_lt_ma10"]
    if g == "高开":
        if rg == "K涨S跌":
            return "高开+K涨S跌 step0.01", "rev", 0.01
        if rg == "KS齐跌":
            return "T-1双跌+高开 step0.01", "rev", 0.01
        if allow_rev:
            return "带预检高开反T", "rev", 0.01
        return None, None, 0
    if g == "低开":
        return "低开正T step%.2f" % low_step, "fwd", low_step
    return None, None, 0


def run(days, ctx, low_step=0.02, strict_high=False):
    """逐日动态切换，每日最多一档，成交按日期顺序拼接。"""
    trades = []
    by_rule = collections.defaultdict(list)
    day_log = []
    for d, bars in days:
        rule, direction, step = decide_day(ctx[d], low_step)
        if strict_high and direction == "rev" and rule == "带预检高开反T":
            rule, direction, step = None, None, 0   # 严格版：高开只做 K涨S跌 / 双跌
        if direction is None:
            day_log.append({"date": d, "rule": None})
            continue
        si = BASE._idx_at_time(bars, "09:30")
        tr = (OPT.sim_forward(bars, si, step, LOT) if direction == "fwd"
              else OPT.sim_rev(bars, si, step, LOT, 2, "cutoff"))
        by_rule[rule].extend(tr)
        trades.extend(tr)
        day_log.append({"date": d, "rule": rule, "pnl": round(sum(x["pnl"] for x in tr), 2)})
    return {
        "summary": enrich(trades),
        "by_rule": {k: enrich(v) for k, v in sorted(by_rule.items())},
        "active_days": sum(1 for x in day_log if x.get("rule")),
        "total_days": len(day_log),
    }


def main():
    days = BASE.load_minute_days()
    ctx = OPT._ctx(days)
    res = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "code": "588170", "lot": LOT,
        "fee": BASE._fee(LOT, 0.73),
        "window": [days[0][0], days[-1][0]], "days": len(days),
        "note": "T-1 已知日线 + 当日开盘缺口动态切换，每日一档，无未来函数；费用单边万3/最低6元",
    }

    # ① 解释反T全基准：胜率高但净利为负
    tr_base = []
    for d, bars in days:
        si = BASE._idx_at_time(bars, "09:30")
        tr_base.extend(OPT.sim_rev(bars, si, 0.01, LOT, 2, "cutoff"))
    base = enrich(tr_base)
    base["win_days_pct"] = round(100.0 * sum(1 for x in tr_base if x["pnl"] > 0) / max(1, len(tr_base)), 1)
    res["baseline_reverse_t"] = base
    print("== 反T全基准（为何胜率%.1f%%却净利%.1f） ==" % (base["win_pct"], base["profit"]))
    print("  完成 %d 笔 净利 %.1f（均 %.1f）| 超时/未买回 %d 笔 净利 %.1f（均 %.1f）"
          % (base["completed"], base["completed_profit"], base["completed_avg"],
             base["expired"], base["expired_profit"], base["expired_avg"]))
    print("  平均盈利 %.1f × 平均亏损 %.1f → 盈亏比 %.2f，PF %.2f"
          % (base["avg_win"], base["avg_loss"], base["payoff_ratio"], base["profit_factor"]))

    # ② 用户列出的 5 档单独复算（去重后 4 档：三档反T互相嵌套 + 两档低开正T）
    singles = {
        "高开+K涨S跌 step0.01": ("rev", 0.01, lambda c: OPT.gap_bucket(c["gap"]) == "高开" and OPT.t1_regime(c) == "K涨S跌"),
        "T-1双跌+高开 step0.01": ("rev", 0.01, lambda c: OPT.gap_bucket(c["gap"]) == "高开" and OPT.t1_regime(c) == "KS齐跌"),
        "带预检高开反T": ("rev", 0.01, lambda c: OPT.gap_bucket(c["gap"]) == "高开" and ((OPT.t1_regime(c) != "其它") or c["prev_below_ma5"] or c["prev_ma5_lt_ma10"])),
        "低开正T step0.01": ("fwd", 0.01, lambda c: OPT.gap_bucket(c["gap"]) == "低开"),
        "低开正T step0.02": ("fwd", 0.02, lambda c: OPT.gap_bucket(c["gap"]) == "低开"),
    }
    single_res = {}
    print("\n== 单档复算 ==")
    for name, (direction, step, pred) in singles.items():
        tr = []
        for d, bars in days:
            if not pred(ctx[d]):
                continue
            si = BASE._idx_at_time(bars, "09:30")
            tr.extend(OPT.sim_forward(bars, si, step, LOT) if direction == "fwd"
                      else OPT.sim_rev(bars, si, step, LOT, 2, "cutoff"))
        st = enrich(tr)
        single_res[name] = st
        print("  %-24s n=%-3d 完成%5.1f%% 胜%5.1f%% 净利%9.1f PF%5.2f 回撤%8.1f"
              % (name, st["triggers"], st["completion_pct"], st["win_pct"],
                 st["profit"], st["profit_factor"], st["max_drawdown"]))
    res["single_buckets"] = single_res

    # ③ 动态切换组合
    combos = {
        "动态A_低开0.01": run(days, ctx, low_step=0.01),
        "动态B_低开0.02": run(days, ctx, low_step=0.02),
        "动态C_严高开+低开0.02": run(days, ctx, low_step=0.02, strict_high=True),
    }
    res["dynamic"] = combos
    print("\n== 动态切换（每日只选一档） ==")
    for name, c in combos.items():
        s = c["summary"]
        print("  %-22s 交易%d笔/%d日 完成%5.1f%% 胜%5.1f%% 净利%9.1f PF%5.2f 回撤%8.1f"
              % (name, s["triggers"], c["active_days"], s["completion_pct"],
                 s["win_pct"], s["profit"], s["profit_factor"], s["max_drawdown"]))
        for k, v in c["by_rule"].items():
            print("      %-24s n=%-3d 胜%5.1f%% 净利%8.1f PF%5.2f"
                  % (k, v["triggers"], v["win_pct"], v["profit"], v["profit_factor"]))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("saved:", OUT)


if __name__ == "__main__":
    main()
