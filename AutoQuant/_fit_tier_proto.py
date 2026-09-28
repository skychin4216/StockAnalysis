# -*- coding: utf-8 -*-
"""低波动分档参数「已知结果拟合」原型。

思路：历史每笔信号都拥有完整未来价格路径（回溯=已知结果）。把 lowVol 档参数
(vol20_max, maxHold, tp, sl) 视作待优化自由变量：
  - 网格搜索使「整体组合（standard 现状 + lowVol 分档）」平均单笔收益最大化；
  - 拟合在早期窗口信号池选参 → 在更新窗口样本外验证（防前视/过拟合）。

对照三个口径：
  baseline    现状 9 格（全量一律 standard）
  artificial  人工阈值 vol20<2.8 / 250d / 无tp / -15（A2 实验经验值）
  fitted      样本内网格最优 θ*
用法：
  python _fit_tier_proto.py --fit M --eval R2 H R1    # M 拟合，R2/H/R1 样本外评估
  python _fit_tier_proto.py --pool R1R2               # 只看单池全网格（上界）
"""
import argparse
import json
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "smalltools"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import _ab_validation as abv
from _full_cycle_backtest import sell_rule_for, sell_rule_auto, vol20_at

POOLS = {
    "H": ["wf_H_1518.json"],
    "M": ["wf_M_1923.json"],
    "R1": ["wf_R1_2324.json"],
    "R2": ["wf_R2_2526.json"],
    "R1R2": ["wf_R1_2324.json", "wf_R2_2526.json"],
}
# 网格空间
VOL_MAXS = [2.4, 2.8, 3.0, 3.4, 3.8]
HOLDS = [180, 250, 300]
TPS = [0.0, 50.0]
SLS = [-12.0, -15.0, -18.0, -22.0]
ARTIFICIAL = dict(vol_max=2.8, hold=250, tp=0.0, sl=-15.0)

_SIM_MEMO = {}


def _sim(t, rule):
    key = (t["code"], t["buy"], tuple(sorted((k, rule[k]) for k in sorted(rule))))
    r = _SIM_MEMO.get(key)
    if r is None:
        r = abv.sim(t, rule)
        _SIM_MEMO[key] = r
    return r


def load_pool(name):
    trades = abv.load_trades(POOLS[name], "long")
    stk = abv.STOCK
    for t in trades:
        snaps_d = stk.get(t["code"])
        t["_snaps"] = [snaps_d[d] for d in sorted(snaps_d)] if snaps_d else []
        t["_vol"] = vol20_at(t["_snaps"], t["buy"]) if t["_snaps"] else None
        t["_std"] = dict(sell_rule_for("长线", t.get("state")))
    return trades


def evaluate(trades, cfg, label):
    """cfg: dict(vol_max, hold, tp, sl) → lowVol 档（None=纯 baseline）；返回统计。"""
    rets, lv_rets, reasons = [], [], []
    n_low = 0
    for t in trades:
        lv = bool(cfg and cfg.get("vol_max") and t["_vol"] is not None
                  and t["_vol"] < cfg["vol_max"])
        if lv:
            rule = dict(style="hold", maxHold=cfg["hold"], tp=cfg["tp"],
                        sl=cfg["sl"], tRatio=0.4)
            n_low += 1
        else:
            rule = t["_std"]
        r = _sim(t, rule)
        if r is None:
            continue
        rets.append(r[0])
        reasons.append(r[1])
        if lv:
            lv_rets.append(r[0])
    n = len(rets)
    if not n:
        return None
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    pf = sum(wins) / abs(sum(losses)) if losses and sum(losses) != 0 else float("inf")
    lv_avg = sum(lv_rets) / len(lv_rets) if lv_rets else 0.0
    return dict(n=n, wr=len(wins) / n * 100, avg=sum(rets) / n, cum=sum(rets),
                pf=pf, n_low=n_low, lv_avg=lv_avg,
                sl_rate=Counter(reasons).get("止损", 0) / max(n, 1) * 100)


def fmt(st):
    if st is None:
        return "  无样本"
    return ("n=%4d 胜率%5.1f%% 均%+6.2f%% 累计%+8.1f%% PF%5.2f | 低波%3.0f%% 低波组均%+6.2f%% 止损率%4.1f%%"
            % (st["n"], st["wr"], st["avg"], st["cum"], st["pf"],
               st["n_low"] / st["n"] * 100, st["lv_avg"], st["sl_rate"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", default=None, help="拟合池名（H/M/R1/R2/R1R2）")
    ap.add_argument("--eval", nargs="*", default=[], help="样本外验证池列表")
    ap.add_argument("--pool", default=None, help="单池全网格（上界）")
    ap.add_argument("--no-json", action="store_true")
    args = ap.parse_args()

    if args.pool:
        trades = load_pool(args.pool)
        print("[%s] 单池全网格上界: %d 笔" % (args.pool, len(trades)))
        print("  baseline : " + fmt(evaluate(trades, None, "base")))
        print("  artificial(2.8/250/无tp/-15): " + fmt(evaluate(trades, ARTIFICIAL, "art")))
        rows = []
        t0 = time.time()
        for vm in VOL_MAXS:
            for h in HOLDS:
                for tp in TPS:
                    for sl in SLS:
                        st = evaluate(trades, dict(vol_max=vm, hold=h, tp=tp, sl=sl), "")
                        if st:
                            rows.append((st["avg"], st, vm, h, tp, sl))
        print("  网格完成 %.0fs" % (time.time() - t0))
        rows.sort(key=lambda r: -r[0])
        for avg, st, vm, h, tp, sl in rows[:8]:
            print("  θ*=(vol<%.1f, %dd, tp%s, sl%s) → %s"
                  % (vm, h, "无" if tp == 0 else "+%.0f" % tp, sl, fmt(st)))
        return

    # ---- 拟合 → 样本外验证 ----
    fit_trades = load_pool(args.fit)
    print("[拟合] 池 %s: %d 笔 → 网格搜参" % (args.fit, len(fit_trades)))
    t0 = time.time()
    best = None
    for vm in VOL_MAXS:
        for h in HOLDS:
            for tp in TPS:
                for sl in SLS:
                    st = evaluate(fit_trades, dict(vol_max=vm, hold=h, tp=tp, sl=sl), "")
                    if st and (best is None or st["avg"] > best[0]):
                        best = (st["avg"], st, vm, h, tp, sl)
    print("  网格 %.0fs → 最优 θ*" % (time.time() - t0))
    _, st, vm, h, tp, sl = best
    print("  θ*=(vol<%.1f, %dd, tp%s, sl%s) 样本内: %s" % (vm, h, "无" if tp == 0 else "+%.0f" % tp, sl, fmt(st)))

    for name in (args.eval or []):
        trades = load_pool(name)
        print("\n[样本外] 池 %s: %d 笔" % (name, len(trades)))
        print("  baseline    : " + fmt(evaluate(trades, None, "base")))
        print("  artificial  : " + fmt(evaluate(trades, ARTIFICIAL, "art")))
        print("  fitted θ*   : " + fmt(evaluate(trades, dict(vol_max=vm, hold=h, tp=tp, sl=sl), "fit")))


if __name__ == "__main__":
    main()
