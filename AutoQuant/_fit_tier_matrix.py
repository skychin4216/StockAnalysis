# -*- coding: utf-8 -*-
"""方案B原型：结构化规则矩阵（state × 波动档 分格自动拟合）。

方案A（_fit_tier_proto）只对 lowVol 档统一放宽一组参数；本脚本把卖出规则细化成
  格子规则矩阵：
    格 = (大盘状态 state, 波动档 vol档<3.4 低波 / ≥3.4 高波)
    每格内网格搜索 maxHold×tp×sl 的最优规则（候选包含现状 40d/50/-12 → 允许保持原样）
  → 输出可编译回 sell_rules[长线].by_state[state].lowVol 的矩阵（= 官方配置直接可读）。
目的：验证"分状态×波动独立拟合"是否比单一 lowVol 档更有增量（结构级拟合是否值得）。

用法：
  python _fit_tier_matrix.py --fit M --eval R1 R2        # M 训练 → R1/R2 样本外
  python _fit_tier_matrix.py --pool R1R2                  # 单池上界
输出训练矩阵表 + 样本外 vs baseline / 方案A单一档 对照。
"""
import argparse
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import _ab_validation as abv
import _fit_tier_proto as fp  # load_pool / _sim / fmt / ARTIFICIAL

VOL_SPLIT = 3.4  # 与 backtest_params.json long.lowVol.vol20_max 一致
RULES = []       # 候选规则（含现状）
for hold in (40, 90, 180, 300):
    for tp in (0.0, 50.0):
        for sl in (-12.0, -18.0):
            RULES.append((hold, tp, sl))


def vol_tag(t):
    v = t.get("_vol")
    if v is None:
        return None
    return "lv" if v < VOL_SPLIT else "hv"


def fit_matrix(trades):
    """返回 {(state, vol_tag): best(h,tp,sl,avg,n)}；同时记录各格 baseline avg。"""
    cells = {}
    for t in trades:
        key = (t.get("state"), vol_tag(t))
        cells.setdefault(key, []).append(t)
    fitted, bl_avg = {}, {}
    for key, grp in cells.items():
        if len(grp) < 8:  # 样本太少用现状
            continue
        # 格内 baseline 平均
        rets = [r for r in (fp._sim(t, t["_std"]) for t in grp) if r]
        bl_avg[key] = sum(x[0] for x in rets) / len(rets) if rets else None
        best = None
        for hold, tp, sl in RULES:
            rule = dict(style="hold", maxHold=hold, tp=tp, sl=sl, tRatio=0.4)
            rets = [r for r in (fp._sim(t, rule) for t in grp) if r]
            if not rets:
                continue
            avg = sum(x[0] for x in rets) / len(rets)
            if best is None or avg > best[0]:
                best = (avg, hold, tp, sl, len(rets))
        if best:
            fitted[key] = best
    return fitted, bl_avg, cells


def apply_rule(t, fitted):
    """每笔按所属格取拟合规则；未覆盖格回退现状。"""
    key = (t.get("state"), vol_tag(t))
    b = fitted.get(key)
    if b:
        _, hold, tp, sl, _ = b
        return dict(style="hold", maxHold=hold, tp=tp, sl=sl, tRatio=0.4)
    return t["_std"]


def report(trades, fitted, label, fitted_flag):
    if fitted_flag:
        def rm(t):
            return apply_rule(t, fitted)
    else:
        def rm(t):
            return t["_std"]
    rets, reasons = [], []
    for t in trades:
        r = fp._sim(t, rm(t))
        if r:
            rets.append(r[0])
            reasons.append(r[1])
    if not rets:
        print("  %-24s 无样本" % label)
        return
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    pf = sum(wins) / abs(sum(losses)) if losses and sum(losses) != 0 else float("inf")
    print("  %-24s n=%4d 胜率%5.1f%% 均%+6.2f%% 累计%+8.1f%% PF%5.2f 止损率%4.1f%%"
          % (label, len(rets), len(wins) / len(rets) * 100, sum(rets) / len(rets),
             sum(rets), pf, Counter(reasons).get("止损", 0) / len(rets) * 100))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", default=None, help="训练池")
    ap.add_argument("--eval", nargs="*", default=[])
    ap.add_argument("--pool", default=None)
    args = ap.parse_args()

    def show_A(trades, label):
        print("  " + fp.fmt(fp.evaluate(trades, dict(vol_max=3.4, hold=300, tp=0.0,
                                                     sl=-20.0), "A")))

    if args.pool:
        trades = fp.load_pool(args.pool)
        print("[%s] 方案B 矩阵上界: %d 笔" % (args.pool, len(trades)))
        report(trades, {}, "baseline(现状)", False)
        print("  方案A 单一lowVol档(3.4/300/无tp/-20):")
        show_A(trades, "A")
        fitted, bl, cells = fit_matrix(trades)
        report(trades, fitted, "方案B 矩阵", True)
        print("\n训练矩阵 (格: 样本数 → 最优 h/tp/sl | baseline格均 vs fitted格均):")
        for key, grp in sorted(cells.items(), key=lambda kv: -len(kv[1])):
            st = key[0] or "?"
            b = fitted.get(key)
            bavg = bl.get(key)
            if b:
                _, h, tp, sl, n = b
                print("  state=%-12s vol=%-3s n=%4d  →  %3dd / tp%s / sl%+.0f   "
                      "格均 %+.2f%%→%+.2f%%" % (st, key[1], n, h,
                                                "无" if tp == 0 else "+%.0f" % tp, sl,
                                                bavg or 0, b[0]))
            else:
                print("  state=%-12s vol=%-3s n=%4d  →  样本不足回退现状" % (st, key[1], n))
        return

    fit_trades = fp.load_pool(args.fit)
    print("[训练] %s: %d 笔" % (args.fit, len(fit_trades)))
    t0 = time.time()
    fitted, bl, cells = fit_matrix(fit_trades)
    print("  拟合 %.1fs，覆盖格 %d 个" % (time.time() - t0, len(fitted)))
    print("\n训练矩阵：")
    for key, grp in sorted(cells.items(), key=lambda kv: -len(kv[1])):
        st = key[0] or "?"
        b = fitted.get(key)
        if b:
            _, h, tp, sl, n = b
            print("  state=%-12s vol=%-3s n=%4d → %3dd/tp%s/sl%+.0f  格均%+.2f→%+.2f%%"
                  % (st, key[1], n, h, "无" if tp == 0 else "+%.0f" % tp, sl,
                     bl.get(key) or 0, b[0]))
        else:
            print("  state=%-12s vol=%-3s n=%4d → 回退现状" % (st, key[1], len(grp)))
    for name in (args.eval or []):
        trades = fp.load_pool(name)
        print("\n[样本外] %s: %d 笔" % (name, len(trades)))
        report(trades, {}, "baseline(现状)", False)
        print("  方案A 单一lowVol档(3.4/300/无tp/-20):")
        show_A(trades, "A")
        report(trades, fitted, "方案B 矩阵(训练态)", True)


if __name__ == "__main__":
    main()
