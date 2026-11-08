# -*- coding: utf-8 -*-
"""板块资金流「反向排除指标」评估（2026-11-08 新增）。

## 思路（用户 2026-11-08 口径）
正向指标弱不要紧 —— 只要**反向**够硬就能用：把某类板块排除掉，剩下的池子变好就是赚。
判据不看 IC，看「**剔除后的剩余池**」相对全样本提升了多少，以及被剔除组本身的
**亏损率**（= 100 − 胜率）是否 ≥ 60%（用户给的及格线）。

## 评估方式
对每个口径、每个方向（low=剔除最低 pct% / high=剔除最高 pct%）、每个剔除比例 pct：
  · excl 组 = 被剔除样本，keep 组 = 剩余样本
  · 输出 excl 的 fwd 均值 / 亏损率、keep 的 fwd 均值 / 胜率、以及 lift = keep − 全样本
逐日横截面分位切档（不用全局阈值），避免市况漂移。

最后做**多规则组合**（OR = 命中任一即剔除 / AND = 全部命中才剔除），看能不能把
剩余池的 20 日均值从基线拉起来。

用法：
    python _sector_flow_reverse.py                  # 单指标排行 + 阈值扫描 + 组合
    python _sector_flow_reverse.py --fwd 20         # 只评估 fwd20
    python _sector_flow_reverse.py --min-excl-loss 60
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from _sector_flow_strength import feat_panel, load_hist  # noqa: E402
from _sector_flow_bt import (  # noqa: E402
    FEATS, POS_BANDS, build_records, baseline, _pct_rank, stat,
)

D = os.path.join(ROOT, "data")
STATS_D = os.path.join(D, "_stats")
OUT = os.path.join(STATS_D, "sector_flow_reverse.json")
PCTS = (5, 10, 20, 30, 50)


# ══════════════════════════════════════════════════════════
# 横截面分位
# ══════════════════════════════════════════════════════════

def pct_map(recs, feat):
    """{(date,name): 当日横截面百分位 0~100}。"""
    by_date = {}
    for r in recs:
        by_date.setdefault(r["date"], []).append(r)
    m = {}
    for dt, rs in by_date.items():
        ps = _pct_rank([r[feat] for r in rs])
        for r, p in zip(rs, ps):
            m[(dt, r["name"])] = p
    return m


def excl_eval(recs, m, side, pct, fwd):
    """返回 (excl_stat, keep_stat)。"""
    ex, keep = [], []
    for r in recs:
        v = r.get(f"fwd{fwd}")
        if v is None:
            continue
        p = m.get((r["date"], r["name"]), 50.0)
        hit = (p <= pct) if side == "low" else (p >= 100.0 - pct)
        (ex if hit else keep).append(v)
    return stat(ex), stat(keep)


def loss_rate(s):
    """被剔除组的亏损率（%）。"""
    if not s.get("n"):
        return 0.0
    return round(100.0 - s.get("win", 0.0), 1)


# ══════════════════════════════════════════════════════════
# 组合排除
# ══════════════════════════════════════════════════════════

def pos_x_flow(recs, lo, hi, feat, q, fwd, nq=5):
    """位置档 [lo,hi) 内，按当日横截面 feat 分 nq 档，取第 q 档（1=最弱）统计。"""
    by_date = {}
    for r in recs:
        if r.get(f"fwd{fwd}") is None:
            continue
        p = r.get("pos120", 0.5)
        if lo <= p < hi:
            by_date.setdefault(r["date"], []).append(r)
    vals = []
    for dt, rs in by_date.items():
        ps = _pct_rank([r[feat] for r in rs])
        for r, p in zip(rs, ps):
            b = min(nq, int(p * nq / 100.0) + 1)
            if b == q:
                vals.append(r[f"fwd{fwd}"])
    return stat(vals)


def hit_sets(recs, rules):
    """rules = [(feat, side, pct)] → 每条规则的命中键集合。"""
    sets = []
    for feat, side, pct in rules:
        m = pct_map(recs, feat)
        s = set()
        for r in recs:
            p = m.get((r["date"], r["name"]), 50.0)
            if (side == "low" and p <= pct) or (side == "high" and p >= 100.0 - pct):
                s.add((r["date"], r["name"]))
        sets.append(s)
    return sets


def combo_eval(recs, rules, mode, fwd):
    sets = hit_sets(recs, rules)
    if not sets:
        return stat([]), stat([])
    if mode == "or":
        hit = set()
        for s in sets:
            hit |= s
    else:
        hit = set(sets[0])
        for s in sets[1:]:
            hit &= s
    ex, keep = [], []
    for r in recs:
        v = r.get(f"fwd{fwd}")
        if v is None:
            continue
        (ex if (r["date"], r["name"]) in hit else keep).append(v)
    return stat(ex), stat(keep)


# ══════════════════════════════════════════════════════════
# 主流程
# ══════════════════════════════════════════════════════════

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fwd", type=int, default=20, choices=[1, 5, 10, 20])
    ap.add_argument("--pct", type=int, default=20, help="单指标排行用的剔除比例")
    ap.add_argument("--min-excl-loss", type=float, default=60.0, help="被剔除组亏损率及格线")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args()

    hist = load_hist()
    if not hist:
        print("无 data/_sector_flow_hist.json，请先跑 _sector_flow_strength.py --fetch")
        return
    panel = feat_panel(hist)
    recs = build_records(hist, panel)
    base = baseline(recs)
    bm = base[f"fwd{a.fwd}"]["mean"]
    bw = base[f"fwd{a.fwd}"]["win"]
    print(f"样本 {len(recs)}  交易日 {len(panel)}  ({min(panel)} ~ {max(panel)})")
    print(f"全样本基线 fwd{a.fwd}：均值 {bm:+.2f}% / 胜率 {bw:.1f}%")

    # ── 1) 单指标反向排行（每口径取 lift 更大的方向）──
    print(f"\n单指标反向排除排行（剔除 {a.pct}%，fwd{a.fwd}）")
    print(f"  {'口径':<18}{'方向':<6}{'剔除n':>7}{'剔除均值':>10}{'剔除亏损率':>11}"
          f"{'剩余均值':>10}{'剩余胜率':>10}{'lift':>8}{'及格':>6}")
    rows = []
    for feat in FEATS:
        m = pct_map(recs, feat)
        best = None
        for side in ("low", "high"):
            ex, keep = excl_eval(recs, m, side, a.pct, a.fwd)
            if not ex.get("n") or not keep.get("n"):
                continue
            lift = keep["mean"] - bm
            if best is None or lift > best[0]:
                best = (lift, side, ex, keep)
        if best is None:
            continue
        lift, side, ex, keep = best
        lr = loss_rate(ex)
        ok = "✓" if (lr >= a.min_excl_loss and lift > 0) else ""
        rows.append({"feat": feat, "side": side, "pct": a.pct,
                     "excl": ex, "keep": keep, "lift": round(lift, 3),
                     "excl_loss": lr, "pass": bool(ok)})
        print(f"  {feat:<18}{side:<6}{ex['n']:>7}{ex['mean']:>+10.2f}{lr:>10.1f}%"
              f"{keep['mean']:>+10.2f}{keep['win']:>9.1f}%{lift:>+8.2f}{ok:>6}")
    rows.sort(key=lambda x: -x["lift"])

    # ── 2) 最优剔除比例扫描（对 lift 前 5 的口径）──
    print(f"\n阈值扫描（fwd{a.fwd}，取 lift 前 5 口径）")
    print(f"  {'口径':<18}{'方向':<6}" + "".join(f"{('剔' + str(p) + '%'):>11}" for p in PCTS))
    scan = {}
    for row in rows[:5]:
        feat, side = row["feat"], row["side"]
        m = pct_map(recs, feat)
        line = f"  {feat:<18}{side:<6}"
        scan[feat] = {}
        for p in PCTS:
            ex, keep = excl_eval(recs, m, side, p, a.fwd)
            lift = (keep["mean"] - bm) if keep.get("n") else 0.0
            scan[feat][f"pct{p}"] = {"excl": ex, "keep": keep,
                                     "lift": round(lift, 3),
                                     "excl_loss": loss_rate(ex)}
            line += f"{lift:>+11.2f}"
        print(line)
    print("  （单元格 = 剩余组相对全样本的 lift；正值越大越好）")

    # ── 2b) 位置 × 资金 交叉极端格子（真正能过 60% 及格线的在这里）──
    print(f"\n交叉极端格子（位置 × 资金 a10，fwd{a.fwd}）→ 均值% / 亏损率% (n)")
    print("  " + "位置档".ljust(16) + "".join(("资金Q" + str(q)).rjust(20) for q in range(1, 6)))
    grid = {}
    for lab, lo, hi in POS_BANDS:
        row = "  " + lab.ljust(16)
        for q in range(1, 6):
            s = pos_x_flow(recs, lo, hi, "a10", q, a.fwd)
            grid[f"{lab}|Q{q}"] = s
            if not s.get("n"):
                row += "-".rjust(20)
                continue
            lr = loss_rate(s)
            cell = f"{s['mean']:+.2f}/{lr:.0f}%({s['n']})"
            if lr >= a.min_excl_loss:
                cell += "*"
            row += cell.rjust(20)
        print(row)
    print("  （资金Q1..Q5 = 当日 a10 横截面由弱到强；* = 该格亏损率过及格线，可当排除规则）")

    # ── 3) 组合排除（取 lift 前 3 且亏损率及格的做规则）──
    picked = [r for r in rows if r["pass"]][:3]
    if len(picked) < 2:
        picked = rows[:3]
    rules = [(r["feat"], r["side"], r["pct"]) for r in picked]
    print(f"\n组合排除（规则 {len(rules)} 条）")
    for r in rules:
        print(f"  规则：{r[0]} 的{'最低' if r[1] == 'low' else '最高'} {r[2]}% 视为不合格")
    combo = {}
    for mode, name in (("or", "OR 命中任一即剔"), ("and", "AND 全部命中才剔")):
        ex, keep = combo_eval(recs, rules, mode, a.fwd)
        combo[mode] = {"excl": ex, "keep": keep, "rules": rules,
                       "excl_loss": loss_rate(ex)}
        if ex.get("n") and keep.get("n"):
            print(f"  {name}：剔除 {ex['n']} 只次（{ex['n'] / (ex['n'] + keep['n']) * 100:.0f}%）"
                  f"剔除组 {ex['mean']:+.2f}%/亏损率 {loss_rate(ex):.1f}% → "
                  f"剩余 {keep['mean']:+.2f}%/胜率 {keep['win']:.1f}%"
                  f"（lift {keep['mean'] - bm:+.2f}）")

    out = {"meta": {"asof": max(panel), "fwd": a.fwd, "pct": a.pct,
                    "n_samples": len(recs), "baseline": base[f"fwd{a.fwd}"],
                    "min_excl_loss": a.min_excl_loss},
           "single": rows, "scan": scan, "grid": grid, "combo": combo}
    if not a.no_save:
        os.makedirs(STATS_D, exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print(f"\n已落盘 {OUT}")


if __name__ == "__main__":
    main()
