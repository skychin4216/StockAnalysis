# -*- coding: utf-8 -*-
"""群体心理学规则 → 选股增益 A/B 回测（2026-11-01，用户需求：攻震荡市胜率 + 把
《交易体系整合文档.md》的群体心理/量价情绪体系融进选股）。

为什么要单独一个脚本
--------------------
`_phase_chain_bt.py` 跑一次 DAG 要 10 分钟、单档样本只有 4~19 个，做不了规则筛选。
本脚本走**横截面**：全主板池 × 每 5 个交易日一个采样点（2016 起），一次评估十条规则，
样本量几十万股票-日，秒级出结果；筛出有效规则后再回 DAG 验证（两步走）。

规则 ↔ 文档条目映射
------------------
| 规则 | 文档出处 | 判定 |
|---|---|---|
| `above60` | 二.3 60 日均线牛熊分界 | 收盘 > MA60 |
| `fish` | 三.3 只吃鱼肚 | pos60 ∈ [40, 85] |
| `notchase` | 二.1 加速赶顶 | 非(pos60≥90 或 5日涨幅≥7%) |
| `newlow3` | 二.4 反转确认要素②回踩不再创新低 | 近 3 日最低 > 前 20 日最低 |
| `volup` | 要素①成交量持续跟进 | 量比≥1.2 且 当日量 > 前日量 |
| `ma20up` | 要素③底部结构稳住 | MA20 三日上翘 |
| `leader` | 三.1 只做龙头 | 池内 20 日动量排名前 10% |
| `notbomb` | 二.2 加速赶底(下跌初期) | 非(近 5 日 ≤ -12% 且 pos60 < 20) |
| `liq` | 三.4 避开流动性差 | 当日成交额 ≥ 3000 万 |

用法
----
  python smalltools/_psych_factor_bt.py                 # 全流程
  python smalltools/_psych_factor_bt.py --start 2016-01-01 --step 5
输出：控制台 A/B 表 + data/_stats/psych_factor_bt.json
"""
import os
import sys
import json
import argparse

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from _kline_store import load_store  # noqa: E402
from _full_cycle_backtest import market_state  # noqa: E402

MAIN_EXCL = ("sz300", "sz301", "sh688", "sh689", "bj")
IDX = ("sh000001", "sz399001", "sz399006", "sh000688", "sh000300",
       "sh000905", "sh000016")
# 与 _phase_core 的 5 因子口径一致（PHASE_C1_ANALYZE=0 时的权重）
W_MOM5, W_POS, W_AMP, W_VOLR = 8.0, 10.0, 6.0, 5.0

RULES = ["above60", "fish", "notchase", "newlow3", "volup", "ma20up",
         "leader", "notbomb", "liq"]


def build_matrices(cache):
    """主板票 → 按上证交易日对齐的 OHLCV 矩阵（NaN 填充）。"""
    dates = [s["date"] for s in cache["sh000001"]["snaps"]]
    t_index = {d: i for i, d in enumerate(dates)}
    codes = []
    for c, ent in cache.items():
        if c in IDX or c.startswith(("sh000", "sz399")) or c.startswith(MAIN_EXCL):
            continue
        name = (ent.get("name") or "").upper()
        if "ST" in name or len(ent.get("snaps") or []) < 400:
            continue
        codes.append(c)
    codes.sort()
    T, N = len(dates), len(codes)
    C = np.full((T, N), np.nan)
    H = np.full((T, N), np.nan)
    L = np.full((T, N), np.nan)
    V = np.full((T, N), np.nan)
    for j, c in enumerate(codes):
        rows, cl, hi, lo, vo = [], [], [], [], []
        for s in cache[c]["snaps"]:
            i = t_index.get(s["date"])
            if i is None:
                continue
            rows.append(i)
            cl.append(s.get("close") or np.nan)
            hi.append(s.get("high") or np.nan)
            lo.append(s.get("low") or np.nan)
            vo.append(s.get("volume") or 0.0)
        C[rows, j] = cl
        H[rows, j] = hi
        L[rows, j] = lo
        V[rows, j] = vo
    return dates, codes, C, H, L, V


def rolling_feats(dates, C, H, L, V):
    """滚动特征（全部只用 t 及之前数据，无未来函数）。"""
    dfc = pd.DataFrame(C, index=dates)
    dfh = pd.DataFrame(H, index=dates)
    dfl = pd.DataFrame(L, index=dates)
    dfv = pd.DataFrame(V, index=dates)
    f = {}
    f["ma5"] = dfc.rolling(5).mean()
    f["ma10"] = dfc.rolling(10).mean()
    f["ma20"] = dfc.rolling(20).mean()
    f["ma60"] = dfc.rolling(60).mean()
    mn60 = dfc.rolling(60).min()
    mx60 = dfc.rolling(60).max()
    f["pos60"] = (dfc - mn60) / (mx60 - mn60).replace(0, np.nan) * 100
    f["mom5"] = dfc / dfc.shift(5) - 1
    f["mom20"] = dfc / dfc.shift(20) - 1
    f["amp20"] = ((dfh - dfl) / dfc).rolling(20).mean() * 100
    v20 = dfv.rolling(20).mean()
    f["volr"] = dfv / v20.replace(0, np.nan)
    f["v5"] = dfv.rolling(5).mean()
    f["minlow3"] = dfl.rolling(3).min()
    f["minlow20p"] = dfl.shift(3).rolling(20).min()      # 前 20 日（不含近 3 日）
    f["ma20up"] = (f["ma20"] > f["ma20"].shift(3))
    f["amt"] = dfv * 100 * dfc                            # 成交额（V 是手）
    f["fwd5"] = dfc.shift(-5) / dfc - 1
    f["fwd10"] = dfc.shift(-10) / dfc - 1
    f["fwd20"] = dfc.shift(-20) / dfc - 1
    f["C"] = dfc
    return f


def state3_of(ucl, i):
    """大盘三态（与 `_market_env.state3` 同阈值，只用 t 及之前数据）。"""
    if i < 60:
        return "中线"
    ma20 = ucl[i - 19:i + 1].mean()
    ma60 = ucl[i - 59:i + 1].mean()
    chg5 = ucl[i] / ucl[i - 5] - 1 if i >= 5 else 0.0
    chg20 = ucl[i] / ucl[i - 20] - 1
    lo60, hi60 = ucl[i - 59:i + 1].min(), ucl[i - 59:i + 1].max()
    pos60 = (ucl[i] - lo60) / (hi60 - lo60) * 100 if hi60 > lo60 else 50.0
    if chg5 <= -0.04 or (ucl[i] < ma60 and pos60 <= 20 and chg20 <= -0.05):
        return "跌透"
    if ucl[i] > ma20 > ma60 and chg20 >= 0.03:
        return "强势"
    return "中线"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--min-amt", type=float, default=3000.0, help="成交额下限（万元）")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    print("加载 K 线库 …")
    cache = load_store()
    dates, codes, C, H, L, V = build_matrices(cache)
    print("主板池 %d 只 × %d 交易日" % (len(codes), len(dates)))
    f = rolling_feats(dates, C, H, L, V)
    ucl = np.array([s["close"] for s in cache["sh000001"]["snaps"]])

    df_c = f["C"]
    pos60, mom5, mom20, amp20 = f["pos60"], f["mom5"], f["mom20"], f["amp20"]
    volr, ma20up, ma60 = f["volr"], f["ma20up"], f["ma60"]
    cond = {
        "above60": df_c > ma60,
        "fish": (pos60 >= 40) & (pos60 <= 85),
        "notchase": ~((pos60 >= 90) | (mom5 >= 0.07)),
        "newlow3": f["minlow3"] > f["minlow20p"],
        "volup": (volr >= 1.2) & (V > 0) & (pd.DataFrame(V, index=dates).shift(1) < pd.DataFrame(V, index=dates)),
        "ma20up": ma20up,
        "leader": mom20.rank(axis=1, pct=True) >= 0.90,
        "notbomb": ~((mom5 <= -0.12) & (pos60 < 20)),
        "liq": f["amt"] >= args.min_amt * 1e4,
    }
    valid = df_c.notna() & f["fwd20"].notna() & (df_c >= 2.0) & (V > 0) & cond["liq"]

    # 采样日
    sel = [i for i, d in enumerate(dates)
           if d >= args.start and i % args.step == 0 and i >= 60 and i + 20 < len(dates)]
    print("采样日 %d 个（%s ~ %s）" % (len(sel), dates[sel[0]], dates[sel[-1]]))

    rows = []
    for i in sel:
        st = state3_of(ucl, i)
        v = valid.iloc[i].values
        if not v.any():
            continue
        base = {k: cond[k].iloc[i].values for k in RULES}
        fwd20 = f["fwd20"].iloc[i].values
        fwd10 = f["fwd10"].iloc[i].values
        fwd5 = f["fwd5"].iloc[i].values
        rows.append({
            "date": dates[i], "state": st,
            "codes": np.array(codes)[v],
            "cond": {k: base[k][v] for k in RULES},
            "f5": fwd5[v], "f10": fwd10[v], "f20": fwd20[v],
            "pos60": pos60.iloc[i].values[v],
            "mom5": mom5.iloc[i].values[v],
            "mom20": mom20.iloc[i].values[v],
            "amp20": amp20.iloc[i].values[v],
            "volr": volr.iloc[i].values[v],
        })
    print("有效采样 %d 个" % len(rows))

    def grp(state):
        return rows if state == "ALL" else [r for r in rows if r["state"] == state]

    out = {"start": args.start, "step": args.step, "n_samples": len(rows)}

    def _fin(a):
        a = np.asarray(a, dtype=float)
        return a[np.isfinite(a)]

    def stats(rs, mask_key=None):
        f20, f10, f5 = [], [], []
        for r in rs:
            m = r["cond"][mask_key] if mask_key else np.ones(len(r["f20"]), bool)
            f20.append(r["f20"][m])
            f10.append(r["f10"][m])
            f5.append(r["f5"][m])
        a20 = _fin(np.concatenate(f20) if f20 else np.array([]))
        a10 = _fin(np.concatenate(f10) if f10 else np.array([]))
        a5 = _fin(np.concatenate(f5) if f5 else np.array([]))
        if a20.size == 0:
            return None
        return {
            "n": int(a20.size),
            "m5": round(float(a5.mean() * 100), 2) if a5.size else 0.0,
            "m10": round(float(a10.mean() * 100), 2) if a10.size else 0.0,
            "m20": round(float(a20.mean() * 100), 2),
            "win20": round(float((a20 > 0).mean() * 100), 1),
        }

    print()
    print("=" * 96)
    print("群体心理规则 A/B（全池候选层面，非 top-k；fwd20 = 20 交易日后收盘涨幅）")
    print("=" * 96)
    for st in ("强势", "中线", "跌透", "ALL"):
        rs = grp(st)
        base = stats(rs)
        if not base:
            continue
        print()
        print("【%s】%d 采样 / %d 股票-日   基线: m20 %+.2f%% / 胜率 %.1f%%"
              % (st, len(rs), base["n"], base["m20"], base["win20"]))
        print("%-10s %8s %8s %8s %8s %8s" % ("规则", "通过n", "m20", "胜20", "Δm20", "Δ胜率"))
        out.setdefault(st, {"baseline": base, "rules": {}})
        for k in RULES:
            s2 = stats(rs, k)
            if not s2 or s2["n"] < 200:
                continue
            d_m = s2["m20"] - base["m20"]
            d_w = s2["win20"] - base["win20"]
            print("%-10s %8d %+8.2f %7.1f%% %+8.2f %+8.1f"
                  % (k, s2["n"], s2["m20"], s2["win20"], d_m, d_w))
            out[st]["rules"][k] = dict(s2, dm20=round(d_m, 2), dwin=round(d_w, 1))

    # ── 组合规则（只在震荡市=中线 上验证）──
    print()
    print("=" * 96)
    print("震荡市（中线）组合：鱼肚 + 回踩不新低 + 放量 + MA20上翘 + 不追高")
    print("=" * 96)
    combos = {
        "fish": ["fish"],
        "fish+newlow3": ["fish", "newlow3"],
        "fish+newlow3+volup": ["fish", "newlow3", "volup"],
        "fish+newlow3+volup+ma20up": ["fish", "newlow3", "volup", "ma20up"],
        "fish+notchase": ["fish", "notchase"],
        "fish+leader": ["fish", "leader"],
        "ALL6": ["fish", "notchase", "newlow3", "volup", "ma20up", "above60"],
    }
    rs = grp("中线")
    base = stats(rs)
    print("基线: n=%d m20 %+.2f%% 胜率 %.1f%%" % (base["n"], base["m20"], base["win20"]))
    combo_out = {}
    for name, ks in combos.items():
        f20, f10, f5 = [], [], []
        for r in rs:
            m = np.ones(len(r["f20"]), bool)
            for k in ks:
                m &= r["cond"][k]
            f20.append(r["f20"][m])
            f10.append(r["f10"][m])
            f5.append(r["f5"][m])
        a20 = _fin(np.concatenate(f20))
        if a20.size < 100:
            print("%-28s 样本不足 %d" % (name, a20.size))
            continue
        a10, a5 = _fin(np.concatenate(f10)), _fin(np.concatenate(f5))
        d = {"n": int(a20.size),
             "m5": round(float(a5.mean() * 100), 2) if a5.size else 0.0,
             "m10": round(float(a10.mean() * 100), 2) if a10.size else 0.0,
             "m20": round(float(a20.mean() * 100), 2),
             "win20": round(float((a20 > 0).mean() * 100), 1)}
        d["dm20"] = round(d["m20"] - base["m20"], 2)
        d["dwin"] = round(d["win20"] - base["win20"], 1)
        combo_out[name] = d
        print("%-28s n=%7d m5 %+.2f%% m10 %+.2f%% m20 %+.2f%% 胜率 %.1f%%  Δm20 %+.2f  Δ胜 %+.1f"
              % (name, d["n"], d["m5"], d["m10"], d["m20"], d["win20"], d["dm20"], d["dwin"]))
    out["osc_combos"] = combo_out

    # ── pos60 分桶（文档「只吃鱼肚」到底哪一段最好）──
    print()
    print("=" * 96)
    print("pos60 分桶（60 日位置分位，各市场状态分开）")
    print("=" * 96)
    buckets = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 95), (95, 101)]
    buck_out = {}
    for st in ("强势", "中线", "跌透"):
        rs = grp(st)
        if not rs:
            continue
        print()
        print("【%s】" % st)
        print("%-12s %8s %8s %8s" % ("pos60", "n", "m20", "胜20"))
        buck_out[st] = {}
        for lo, hi in buckets:
            f20 = []
            for r in rs:
                f20.append(r["f20"][(r["pos60"] >= lo) & (r["pos60"] < hi)])
            a = _fin(np.concatenate(f20))
            if a.size < 300:
                continue
            d = {"n": int(a.size), "m20": round(float(a.mean() * 100), 2),
                 "win20": round(float((a > 0).mean() * 100), 1)}
            buck_out[st]["%d-%d" % (lo, hi)] = d
            print("%-12s %8d %+8.2f %7.1f%%"
                  % ("%d~%d" % (lo, hi), d["n"], d["m20"], d["win20"]))
    out["pos60_buckets"] = buck_out

    # ── top-k 口径（贴近实盘：按 5 因子打分取头名，再看加心理学规则后的变化）──
    print()
    print("=" * 96)
    print("top-k 口径（5 因子打分 = phase_score 关掉 analyze 时的口径）")
    print("=" * 96)

    def score_of(r):
        pos, m5, amp, vr = r["pos60"], r["mom5"] * 100, r["amp20"], r["volr"]
        s = np.full(len(pos), 50.0)
        s += W_MOM5 * np.clip(m5 / 5.0, -1.0, 1.5)
        s += W_POS * (1.0 - np.abs(pos - 55.0) / 55.0)
        s += W_AMP * np.where((amp >= 2.0) & (amp <= 6.0), 1.0,
                              np.where(amp < 2.0, 0.4, 0.55))
        s += W_VOLR * np.where((vr >= 1.0) & (vr <= 2.5), 1.0,
                               np.where(vr < 1.0, 0.30, 0.20))
        return s

    topk_out = {}
    for st in ("强势", "中线", "跌透", "ALL"):
        rs = grp(st)
        for kk in (1, 3):
            for tag, ks in (("base", []), ("psych", ["fish", "newlow3", "volup", "ma20up"])):
                rec = []
                for r in rs:
                    sc = score_of(r).copy()
                    if ks:
                        m = np.ones(len(sc), bool)
                        for k in ks:
                            m &= r["cond"][k]
                        if int(m.sum()) < 1:
                            continue
                        sc = np.where(m, sc, -1e9)
                    order = np.argsort(-sc)[:kk]
                    rec.extend(r["f20"][order])
                a = _fin(np.array(rec))
                if a.size < 30:
                    continue
                d = {"n": int(a.size), "m20": round(float(a.mean() * 100), 2),
                     "win20": round(float((a > 0).mean() * 100), 1)}
                topk_out["%s_k%d_%s" % (st, kk, tag)] = d
                print("%-12s top%d %-6s n=%5d m20 %+6.2f%% 胜率 %5.1f%%"
                      % (st, kk, tag, d["n"], d["m20"], d["win20"]))
    out["topk"] = topk_out

    # ── 第二轮：状态差异化规则（数据驱动：强势追高 / 震荡低位 / 跌透超跌）──
    print()
    print("=" * 96)
    print("状态差异化 top1：强势=追高 pos60≥90；震荡=低位≤40+放量+MA20上翘；跌透=超跌 pos60≤20")
    print("=" * 96)

    def topk_with(rs, kk, mask_fn):
        rec = []
        for r in rs:
            sc = score_of(r).copy()
            if mask_fn is not None:
                m = mask_fn(r)
                if int(m.sum()) < 1:
                    continue
                sc = np.where(m, sc, -1e9)
            rec.extend(r["f20"][np.argsort(-sc)[:kk]])
        a = _fin(np.array(rec))
        if a.size == 0:
            return None
        return {"n": int(a.size), "m20": round(float(a.mean() * 100), 2),
                "win20": round(float((a > 0).mean() * 100), 1)}

    masks = [
        ("高90", lambda r: r["pos60"] >= 90),
        ("高90+放量", lambda r: (r["pos60"] >= 90) & r["cond"]["volup"]),
        ("低40+放量+MA20翘", lambda r: (r["pos60"] <= 40) & r["cond"]["volup"] & r["cond"]["ma20up"]),
        ("低40+放量", lambda r: (r["pos60"] <= 40) & r["cond"]["volup"]),
        ("低20", lambda r: r["pos60"] <= 20),
        ("放量only", lambda r: r["cond"]["volup"]),
    ]
    diff_out = {}
    for st in ("强势", "中线", "跌透"):
        rs = grp(st)
        base1 = topk_with(rs, 1, None)
        print()
        print("【%s】基线 top1 n=%d m20 %+.2f%% 胜率 %.1f%%"
              % (st, base1["n"], base1["m20"], base1["win20"]))
        diff_out[st] = {"base": base1}
        for name, fn in masks:
            d = topk_with(rs, 1, fn)
            if not d or d["n"] < 20:
                continue
            d["dwin"] = round(d["win20"] - base1["win20"], 1)
            d["dm20"] = round(d["m20"] - base1["m20"], 2)
            diff_out[st][name] = d
            print("  %-18s n=%4d m20 %+6.2f%% 胜率 %5.1f%%   Δm20 %+.2f  Δ胜 %+.1f"
                  % (name, d["n"], d["m20"], d["win20"], d["dm20"], d["dwin"]))
    out["state_diff_top1"] = diff_out

    dst = args.out or os.path.join(ROOT, "data", "_stats", "psych_factor_bt.json")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, indent=1)
    print("\n已落盘 %s" % dst)


if __name__ == "__main__":
    main()
