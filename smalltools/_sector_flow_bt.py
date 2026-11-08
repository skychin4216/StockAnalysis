# -*- coding: utf-8 -*-
"""板块资金流强度 → 未来收益 横截面回测（2026-11-08 新增）。

数据：`data/_sector_flow_hist.json`（`_sector_flow_strength.py --fetch` 抓的
东财 push2his 120 日板块资金流，含板块指数收盘 close）。
样本：约 115 个交易日 × ~480 板块（扣除末尾 fwd 窗口）。

## 检验什么（对应三条腿）
1) **强度**：当日主力净流入 A 口径（`a_yi` 亿元）、B 口径（`b_pct` 净占比%）
   → 当日横截面分 5 档（按当日分位），看 fwd 1/5/10/20 日板块指数收益与胜率。
2) **持续性**：`p3`（近 3 日 main_pct 累计）、`p5`、`b_slope5`（净占比 5 日斜率）
   → 同样分档。回答「资金连续在进是否比单日冲高更有效」。
3) **背离**：吸筹（板块跌但资金进）/ 派发（板块涨但资金走）/ 同步 → 分组收益。
4) **综合分** `score` → 分档，看三条腿合起来是否优于单腿。
5) **领先性（事件研究）**：`b_pct` 由 ≤0 转正（转正日 T0）后，T+1..T+10 的累计收益
   → 回答「净占比转正后第 N 日才涨？」这是有滞后就用它做埋伏，没滞后就只能当日用。

## 口径与局限（写结论时必须带上）
· 板块指数收益 = 东财板块指数 close（f62），非可交易标的，只作方向判断。
· 板块间成分高度重叠（银行/银行Ⅱ、电子/元件…），**样本非独立**：
  故主判据取「按日横截面 IC」（同日排序，不受重叠膨胀影响），分档收益只作量级参考。
· 分档用**当日分位**而非全局阈值，避免不同市况下阈值漂移。
· 默认剔除名称含 Ⅱ/Ⅲ 的细分重复板块与地域板块。

用法：
    python _sector_flow_bt.py                # 全量回测 + 落 data/_stats/sector_flow_bt.json
    python _sector_flow_bt.py --min-days 60 # 历史累积不足时报错退出
    python _sector_flow_bt.py --no-save     # 只打印
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
import sys
sys.path.insert(0, HERE)

from _sector_flow_strength import (  # noqa: E402
    feat_panel, load_hist, REGION_KEYS, _pct_rank,
)

D = os.path.join(ROOT, "data")
STATS_D = os.path.join(D, "_stats")
OUT = os.path.join(STATS_D, "sector_flow_bt.json")
FWDS = (1, 5, 10, 20)
FEATS = ("b_pct", "a_yi", "p3", "p5", "b_slope5", "in_streak", "score", "pos120",
         "p10", "a5", "a10", "accel5", "up5", "up10",
         "rank_persist5", "rank_persist10", "rank_pct5", "rank_pct10")

# 「资金像溪流」口径：多日累计 / 加速度 / 流入天数 / 持续排名
STREAM_FEATS = (
    ("p5", "5日累计净占比"),
    ("p10", "10日累计净占比"),
    ("a5", "5日累计净流入(亿)"),
    ("a10", "10日累计净流入(亿)"),
    ("accel5", "加速度(近5日−前5日)"),
    ("up5", "5日流入天数(0~5)"),
    ("up10", "10日流入天数(0~10)"),
    ("rank_persist5", "5日内进前20%次数"),
    ("rank_persist10", "10日内进前20%次数"),
    ("rank_pct5", "5日平均排名分位"),
    ("rank_pct10", "10日平均排名分位"),
)


# ══════════════════════════════════════════════════════════
# 数据准备
# ══════════════════════════════════════════════════════════

def close_index(hist, skip_suffix=("Ⅱ", "Ⅲ")):
    """{name: {date: close}}，剔除地域与细分重复板块。"""
    out = {}
    for nm, ent in hist.items():
        if any(k in nm for k in REGION_KEYS):
            continue
        if any(s in nm for s in skip_suffix):
            continue
        m = {r["date"]: r["close"] for r in (ent.get("rows") or []) if r.get("close")}
        if len(m) >= 30:
            out[nm] = m
    return out


def fwd_ret(rows, i, fwd):
    """rows = 升序 close 列表；返回 i → i+fwd 的收益（%）。"""
    if i + fwd >= len(rows) or rows[i] <= 0:
        return None
    v = rows[i + fwd]
    if v <= 0:
        return None
    return (v / rows[i] - 1) * 100


def build_records(hist, panel):
    """→ list[dict]（date/name/特征/fwd1..20）。"""
    idx = {}
    for nm, ent in hist.items():
        rows = ent.get("rows") or []
        idx[nm] = {"dates": [r["date"] for r in rows],
                   "close": [r["close"] for r in rows]}
    recs = []
    for dt in sorted(panel.keys()):
        for nm, f in panel[dt].items():
            e = idx.get(nm)
            if not e:
                continue
            try:
                i = e["dates"].index(dt)
            except ValueError:
                continue
            r = {"date": dt, "name": nm}
            for k in FEATS:
                r[k] = f.get(k, 0.0)
            r["diverge"] = f.get("diverge", "同步")
            ok = False
            for fwd in FWDS:
                v = fwd_ret(e["close"], i, fwd)
                r[f"fwd{fwd}"] = v
                if v is not None:
                    ok = True
            if ok:
                recs.append(r)
    return recs


# ══════════════════════════════════════════════════════════
# 统计
# ══════════════════════════════════════════════════════════

def stat(vals):
    v = [x for x in vals if x is not None]
    if not v:
        return {"n": 0}
    pos = [x for x in v if x > 0]
    neg = [x for x in v if x <= 0]
    win = len(pos) / len(v) * 100
    up_avg = sum(pos) / len(pos) if pos else 0.0
    dn_avg = abs(sum(neg) / len(neg)) if neg else 0.0
    return {
        "n": len(v),
        "mean": round(sum(v) / len(v), 3),
        "median": round(st.median(v), 3),
        "win": round(win, 1),
        "pl": round(up_avg / dn_avg, 2) if dn_avg > 1e-9 else 0.0,
        "up_avg": round(up_avg, 3),
        "dn_avg": round(-dn_avg, 3),
    }


def quintile_buckets(recs, feat, fwd, nq=5):
    """按**当日**横截面分位分 nq 档（Q1=最弱 … Qn=最强）。"""
    buckets = {q: [] for q in range(1, nq + 1)}
    by_date = {}
    for r in recs:
        if r.get(f"fwd{fwd}") is None:
            continue
        by_date.setdefault(r["date"], []).append(r)
    for dt, rs in by_date.items():
        pct = _pct_rank([r[feat] for r in rs])
        for r, p in zip(rs, pct):
            q = min(nq, int(p * nq / 100.0) + 1)
            buckets[q].append(r[f"fwd{fwd}"])
    return {f"Q{q}": stat(v) for q, v in buckets.items()}


def diverge_stats(recs, fwd):
    out = {}
    for g in ("吸筹", "派发", "同步"):
        out[g] = stat([r.get(f"fwd{fwd}") for r in recs if r["diverge"] == g])
    return out


def excess_buckets(recs, feat, fwd, nq=5):
    """**当日去均值**后的超额分档（去掉单边市/大盘漂移对绝对收益的污染）。"""
    by_date = {}
    for r in recs:
        v = r.get(f"fwd{fwd}")
        if v is None:
            continue
        by_date.setdefault(r["date"], []).append((r[feat], v))
    buckets = {q: [] for q in range(1, nq + 1)}
    for dt, pairs in by_date.items():
        if len(pairs) < 10:
            continue
        base = sum(p[1] for p in pairs) / len(pairs)
        pct = _pct_rank([p[0] for p in pairs])
        for (f, v), p in zip(pairs, pct):
            q = min(nq, int(p * nq / 100.0) + 1)
            buckets[q].append(v - base)
    return {f"Q{q}": stat(v) for q, v in buckets.items()}


POS_BANDS = (("极低<=0.20", 0.0, 0.20), ("低位0.20~0.50", 0.20, 0.50),
             ("中位0.50~0.80", 0.50, 0.80), ("高位>0.80", 0.80, 1.01))


def pos_div_grid(recs, fwd):
    """位置（pos120 四档）× 背离组 → fwd 收益统计（应用规则由这张表定）。"""
    out = {}
    for g in ("吸筹", "派发", "同步", "全部"):
        for lab, lo, hi in POS_BANDS:
            vals = []
            for r in recs:
                if g != "全部" and r["diverge"] != g:
                    continue
                p = r.get("pos120", 0.5)
                if lo <= p < hi and r.get(f"fwd{fwd}") is not None:
                    vals.append(r[f"fwd{fwd}"])
            s = stat(vals)
            if s.get("n"):
                out[f"{g}|{lab}"] = s
    return out


def pos_stream(recs, fwd):
    """位置档内再按「5 日累计净流入(a5)」强弱二分 → 检验溪流口径能否在低位档内加分。"""
    out = {}
    for lab, lo, hi in POS_BANDS:
        sub = [r for r in recs
               if lo <= r.get("pos120", 0.5) < hi and r.get(f"fwd{fwd}") is not None]
        if not sub:
            continue
        by_date = {}
        for r in sub:
            by_date.setdefault(r["date"], []).append(r)
        strong, weak = [], []
        for dt, rs in by_date.items():
            pct = _pct_rank([r["a5"] for r in rs])
            for r, p in zip(rs, pct):
                (strong if p >= 50 else weak).append(r[f"fwd{fwd}"])
        out[f"{lab}|a5强"] = stat(strong)
        out[f"{lab}|a5弱"] = stat(weak)
    return out


def _rank(vals):
    n = len(vals)
    order = sorted(range(n), key=lambda k: vals[k])
    rk = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2.0
        for k in range(i, j + 1):
            rk[order[k]] = avg
        i = j + 1
    return rk


def spear(x, y):
    n = len(x)
    if n < 5:
        return None
    rx, ry = _rank(x), _rank(y)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = sum((a - mx) ** 2 for a in rx) ** 0.5
    dy = sum((b - my) ** 2 for b in ry) ** 0.5
    if dx <= 1e-9 or dy <= 1e-9:
        return None
    return num / (dx * dy)


def ic_series(recs, feat, fwd):
    """按日横截面 Spearman IC → {mean, std, icir, pos_rate, n_days}。"""
    by_date = {}
    for r in recs:
        v = r.get(f"fwd{fwd}")
        if v is None:
            continue
        by_date.setdefault(r["date"], []).append((r[feat], v))
    ics = []
    for dt, pairs in by_date.items():
        if len(pairs) < 20:
            continue
        c = spear([p[0] for p in pairs], [p[1] for p in pairs])
        if c is not None:
            ics.append(c)
    if not ics:
        return {"n_days": 0}
    m = sum(ics) / len(ics)
    sd = st.pstdev(ics) if len(ics) > 1 else 0.0
    return {
        "n_days": len(ics),
        "mean": round(m, 4),
        "std": round(sd, 4),
        "icir": round(m / sd, 3) if sd > 1e-9 else 0.0,
        "pos_rate": round(100.0 * sum(1 for c in ics if c > 0) / len(ics), 1),
    }


def event_study(hist, panel, max_k=10):
    """b_pct 由 <=0 转正 → T0 后 T+k 的累计收益（板块指数），k=1..max_k。"""
    idx = {}
    for nm, ent in hist.items():
        rows = ent.get("rows") or []
        idx[nm] = {"dates": [r["date"] for r in rows],
                   "close": [r["close"] for r in rows],
                   "b_pct": [r["main_pct"] for r in rows]}
    curves = {k: [] for k in range(1, max_k + 1)}
    n_ev = 0
    for nm, e in idx.items():
        bp = e["b_pct"]
        for i in range(1, len(bp) - max_k):
            if not (bp[i - 1] <= 0 < bp[i]):
                continue
            n_ev += 1
            c0 = e["close"][i]
            if c0 <= 0:
                continue
            for k in range(1, max_k + 1):
                c = e["close"][i + k]
                if c > 0:
                    curves[k].append((c / c0 - 1) * 100)
    return {
        "n_events": n_ev,
        "curve": {f"T+{k}": stat(v) for k, v in curves.items()},
    }


def baseline(recs):
    return {f"fwd{f}": stat([r.get(f"fwd{f}") for r in recs]) for f in FWDS}


# ══════════════════════════════════════════════════════════
# 打印
# ══════════════════════════════════════════════════════════

def _print_buckets(title, bk, base, fwd=5):
    print(f"\n{title}  (fwd{fwd} 日收益%)")
    print(f"  {'档':<5}{'n':>7}{'均值':>9}{'中位':>9}{'胜率':>8}{'盈亏比':>8}{'超额':>9}")
    b = base.get(f"fwd{fwd}") or {}
    bm = b.get("mean", 0.0)
    for q in sorted(bk.keys()):
        s = bk[q]
        if not s.get("n"):
            print(f"  {q:<5}{0:>7}")
            continue
        print(f"  {q:<5}{s['n']:>7}{s['mean']:>9.2f}{s['median']:>9.2f}"
              f"{s['win']:>7.1f}%{s['pl']:>8.2f}{s['mean'] - bm:>+9.2f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-days", type=int, default=40)
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args()

    hist = load_hist()
    if not hist:
        print("无 data/_sector_flow_hist.json，请先跑 _sector_flow_strength.py --fetch")
        return
    panel = feat_panel(hist)
    days = len(panel)
    print(f"历史板块 {len(hist)} 个，有效交易日 {days} 个 "
          f"({min(panel)} ~ {max(panel)})")
    if days < a.min_days:
        print(f"⚠ 有效交易日不足 {a.min_days}，统计不稳（当前 {days}）")

    recs = build_records(hist, panel)
    if not recs:
        print("无样本")
        return
    print(f"样本点 {len(recs)}（板块 × 交易日）")
    base = baseline(recs)
    print(f"\n基线 fwd1 {base['fwd1']['mean']:+.2f}% / fwd5 {base['fwd5']['mean']:+.2f}% / "
          f"fwd10 {base['fwd10']['mean']:+.2f}% / fwd20 {base['fwd20']['mean']:+.2f}%")

    # ── 1) 分档（5 档，Q5=最强）──
    result = {"meta": {
        "asof": max(panel), "days": days, "n_boards": len(hist),
        "n_samples": len(recs), "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "data": "data/_sector_flow_hist.json (东财 push2his 板块资金流 120日)",
        "note": "板块间成分重叠 → 分档收益只作量级参考，主判据看按日横截面 IC",
    }, "baseline": base, "buckets": {}, "ic": {}, "diverge": {}, "event": {}}

    for feat, label in (
        ("b_pct", "① 当日 B 口径（主力净占比%）"),
        ("a_yi", "① 当日 A 口径（主力净流入亿元）"),
        ("p3", "② 持续性：3 日累计净占比"),
        ("p5", "② 持续性：5 日累计净占比"),
        ("b_slope5", "② 持续性：净占比 5 日斜率"),
        ("in_streak", "② 持续性：连续流入天数"),
        ("score", "③ 综合分（强度+持续+背离）"),
    ):
        for fwd in (1, 5, 10, 20):
            result["buckets"].setdefault(feat, {})[f"fwd{fwd}"] = quintile_buckets(recs, feat, fwd)
        _print_buckets(label, result["buckets"][feat]["fwd5"], base, 5)

    # ── 1b) 「资金像溪流」：多日累计 / 加速度 / 流入天数 / 持续排名 ──
    print("\n【溪流口径】按当日横截面分 5 档 → fwd5 / fwd10 均值%（Q5−Q1 为强−弱差）")
    print(f"  {'口径':<24}{'Q1':>7}{'Q2':>7}{'Q3':>7}{'Q4':>7}{'Q5':>7}"
          f"{'差5':>7}{'差10':>7}")
    for feat, label in STREAM_FEATS:
        for fwd in (1, 5, 10, 20):
            result["buckets"].setdefault(feat, {})[f"fwd{fwd}"] = quintile_buckets(recs, feat, fwd)
        b5 = result["buckets"][feat]["fwd5"]
        b10 = result["buckets"][feat]["fwd10"]
        v5 = [b5.get(f"Q{q}", {}).get("mean", 0.0) for q in range(1, 6)]
        d5 = v5[4] - v5[0]
        v10 = [b10.get(f"Q{q}", {}).get("mean", 0.0) for q in range(1, 6)]
        d10 = v10[4] - v10[0]
        print(f"  {label:<24}" + "".join(f"{v:>+7.2f}" for v in v5)
              + f"{d5:>+7.2f}{d10:>+7.2f}")

    # ── 2) 背离 ──
    for fwd in (1, 5, 10, 20):
        result["diverge"][f"fwd{fwd}"] = diverge_stats(recs, fwd)
    print("\n③ 背离分组 (fwd5 日收益%)")
    print(f"  {'组':<6}{'n':>7}{'均值':>9}{'胜率':>8}{'盈亏比':>8}")
    for g, s in result["diverge"]["fwd5"].items():
        print(f"  {g:<6}{s.get('n', 0):>7}{s.get('mean', 0):>9.2f}"
              f"{s.get('win', 0):>7.1f}%{s.get('pl', 0):>8.2f}")

    # ── 3) 按日横截面 IC（主判据）──
    print("\n按日横截面 Spearman IC（同日排序，不受板块重叠膨胀）")
    print(f"  {'口径':<16}{'fwd':>5}{'IC均值':>9}{'ICIR':>8}{'正比例':>8}{'天数':>6}")
    for feat in FEATS:
        for fwd in (1, 5, 10, 20):
            s = ic_series(recs, feat, fwd)
            result["ic"].setdefault(feat, {})[f"fwd{fwd}"] = s
            if s.get("n_days"):
                print(f"  {feat:<16}{fwd:>5}{s['mean']:>9.3f}{s['icir']:>8.2f}"
                      f"{s['pos_rate']:>7.1f}%{s['n_days']:>6}")

    # ── 4) 相对超额分档（去当日均值，排除单边市污染）──
    print("\n相对超额分档（每日减全板块均值，fwd5；+ = 跑赢当日板块平均）")
    print(f"  {'口径':<16}{'Q1':>8}{'Q2':>8}{'Q3':>8}{'Q4':>8}{'Q5':>8}{'Q5-Q1':>9}")
    for feat in ("b_pct", "a_yi", "p3", "p5", "b_slope5", "score"):
        eb = excess_buckets(recs, feat, 5)
        result.setdefault("excess", {})[feat] = eb
        vals = [eb.get(f"Q{q}", {}).get("mean", 0.0) for q in range(1, 6)]
        spread = vals[4] - vals[0]
        print(f"  {feat:<16}" + "".join(f"{v:>+8.2f}" for v in vals) + f"{spread:>+9.2f}")

    # ── 5) 位置 × 背离 网格（应用规则的依据）──
    for fwd in (5, 10, 20):
        result.setdefault("pos_div_grid", {})[f"fwd{fwd}"] = pos_div_grid(recs, fwd)
    print("\n位置(pos120) × 背离 → 收益% / 胜率（n）")
    g5 = result["pos_div_grid"]["fwd5"]
    g10 = result["pos_div_grid"]["fwd10"]
    g20 = result["pos_div_grid"]["fwd20"]
    print(f"  {'位置档':<16}{'吸筹5':>14}{'派发5':>14}{'同步5':>14}"
          f"{'吸筹10':>14}{'吸筹20':>14}")
    for lab, _lo, _hi in POS_BANDS:
        row = f"  {lab:<16}"
        for g in ("吸筹", "派发", "同步"):
            s = g5.get(f"{g}|{lab}") or {}
            row += f"{(str(round(s.get('mean', 0), 2)) + '/' + str(s.get('n', 0))):>14}"
        for src in (g10, g20):
            s = src.get(f"吸筹|{lab}") or {}
            row += f"{(str(round(s.get('mean', 0), 2)) + '/' + str(s.get('win', 0)) + '%'):>14}"
        print(row)
    print("  说明：单元格 = 均值%/样本数（前三个）或 均值%/胜率（后两个）")

    # ── 5b) 位置档内再看溪流（a5 强弱二分）──
    for fwd in (5, 10, 20):
        result.setdefault("pos_stream", {})[f"fwd{fwd}"] = pos_stream(recs, fwd)
    print("\n位置档 × 5日累计净流入强弱（a5 当日中位数二分）→ 均值% / 胜率 (n)")
    print(f"  {'位置档':<16}{'a5强 fwd5':>16}{'a5弱 fwd5':>16}{'a5强 fwd10':>16}"
          f"{'a5强 fwd20':>16}")
    for lab, _lo, _hi in POS_BANDS:
        row = f"  {lab:<16}"
        for src, k in ((result["pos_stream"]["fwd5"], "a5强"),
                       (result["pos_stream"]["fwd5"], "a5弱"),
                       (result["pos_stream"]["fwd10"], "a5强"),
                       (result["pos_stream"]["fwd20"], "a5强")):
            s = src.get(f"{lab}|{k}") or {}
            row += f"{(str(round(s.get('mean', 0), 2)) + '%/' + str(s.get('win', 0)) + '%(' + str(s.get('n', 0)) + ')'):>16}"
        print(row)

    # ── 6) 领先性 ──
    ev = event_study(hist, panel)
    result["event"] = ev
    print(f"\n领先性：净占比由 ≤0 转正（事件 {ev['n_events']} 次）后累计收益%")
    print(f"  {'时点':<7}{'n':>7}{'均值':>9}{'中位':>9}{'胜率':>8}")
    for k in range(1, 11):
        s = ev["curve"].get(f"T+{k}") or {}
        if s.get("n"):
            print(f"  T+{k:<5}{s['n']:>7}{s['mean']:>9.2f}{s['median']:>9.2f}{s['win']:>7.1f}%")

    if not a.no_save:
        os.makedirs(STATS_D, exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        print(f"\n已落盘 {OUT}")


if __name__ == "__main__":
    main()
