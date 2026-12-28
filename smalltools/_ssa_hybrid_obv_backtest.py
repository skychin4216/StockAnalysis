# -*- coding: utf-8 -*-
"""
SSA 混合策略 × OBV 量能确认 · 池级回测
=======================================
基线（与 App SsaHybridEngine 默认口径一致）：
  trend 短线上穿长线（金叉）→ 买入；
  trend 多头排列期间 cycle 谷底确认 → 买回（波段）；
  cycle 峰顶确认 → 卖出；
  trend 死叉 → 强制卖出（兜底）。
  全部 t 收盘确认 → t+1 开盘成交；佣金 0.025% + 印花税 0.05%；trend/cycle 做 EMA(span=2) 平滑。
  日线级别天然满足 T+1。

本轮增量：OBV（能量潮）作为成交量确认闸门。
  OBV_t = OBV_{t-1} + vol_t · sign(close_t - close_{t-1})
  所有指标只用 t 及之前数据，无未来函数。

买入闸变体：
  none      基线（不闸）
  up1       OBV_t > OBV_{t-1}
  up3       OBV_t > OBV_{t-3}
  up10      OBV_t > OBV_{t-10}
  ma10      OBV_t > SMA10(OBV)
  ma20      OBV_t > SMA20(OBV)
  pos20     20 日唐奇安位置 (OBV-中位)/(上轨-下轨) > 0
  ma20_exit ma20 买入闸 + 持仓中 pos20 < -0.3 视为派发破位立即卖出

数据：data/_dct_kline_cache.json（300 只，2015 起，OHLCV 全本地离线）。
输出：smalltools/_records/_ssa_hybrid_obv_report.json

用法：
  python smalltools/_ssa_hybrid_obv_backtest.py --quick      # 40 只冒烟
  python smalltools/_ssa_hybrid_obv_backtest.py              # 全池 300 只
"""
import argparse
import importlib.util
import json
import os
import sys
import time
from multiprocessing import Pool

# 多进程并行时禁止 BLAS 内部再开线程（否则 8 进程 × N 线程严重过载）
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

CACHE_DAY = os.path.join(ROOT, "data", "_dct_kline_cache.json")
CACHE_1H = os.path.join(HERE, "data", "_kalman_1h_cache.json")
PANEL_DAY = os.path.join(HERE, "data", "_ssa_hybrid_obv_panel_day.npz")
PANEL_1H = os.path.join(HERE, "data", "_ssa_hybrid_obv_panel_1h.npz")
OUT_DAY = os.path.join(HERE, "_records", "_ssa_hybrid_obv_report_day.json")
OUT_1H = os.path.join(HERE, "_records", "_ssa_hybrid_obv_report_1h.json")

# 统一对齐窗口（两个粒度覆盖交集最大区间）
WIN_START = 20250919
WIN_END = 20261016

COM = 0.00025          # 单边佣金
STAMP = 0.0005         # 卖出印花税
CAP = 100000.0
SMOOTH = 2             # 与 App smoothSpan 默认一致
WORKERS = 8
MIN_BARS_DAY = 120      # 日线 ~ 120 根 ≈ 半年（对齐窗口下）
MIN_BARS_1H = 600       # 1H ~ 600 根 ≈ 150 交易日

COMBOS = [(5, 10, 60), (10, 20, 60), (20, 30, 60)]
VARIANTS = ["none", "up1", "up3", "up10", "ma10", "ma20", "pos20", "ma20_exit", "reentry_ma20"]


def _load_tdx():
    spec = importlib.util.spec_from_file_location("_ssa_tdx", os.path.join(HERE, "_ssa_tdx.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tdx = _load_tdx()


def trend_cycle_at(bars, L):
    """逐 K 展开窗口 SSA：t 只用 close[0..t]，取分解末端 trend/cycle（与 SsaHybridEngine 同口径）。"""
    close = np.array([b["close"] for b in bars], dtype=np.float64)
    n = close.size
    tr = np.full(n, np.nan)
    cy = np.full(n, np.nan)
    for t in range(L, n):
        trend, cycle, _noise, _sig = tdx.decompose2(close[:t + 1], L)
        tr[t] = trend[-1]
        cy[t] = cycle[-1]
    return tr, cy


# ───────────────────────────── 数据面板 ─────────────────────────────
def build_panel(tf="day"):
    """把大 JSON 压成紧凑 npz（只保留回测所需字段），避免多进程反复解析大 JSON。
    tf=day  → 日线 _dct_kline_cache.json（完整 OHLCV）
    tf=1h   → 1H _kalman_1h_cache.json（只有 c/v；open 用 close 近似）
    两个面板统一对齐 WIN_START~WIN_END。"""
    panel_path = PANEL_DAY if tf == "day" else PANEL_1H
    if os.path.isfile(panel_path):
        return panel_path
    t0 = time.time()
    arrays = {}
    kept = 0
    if tf == "day":
        raw = json.load(open(CACHE_DAY, encoding="utf-8"))
        for code, v in raw.items():
            snaps = [b for b in v.get("snaps", [])]
            dat = np.array([int(b["date"].replace("-", "")) for b in snaps], dtype=np.int64)
            mask = (dat >= WIN_START) & (dat <= WIN_END)
            if mask.sum() < MIN_BARS_DAY:
                continue
            k = code
            arrays[f"{k}_date"] = dat[mask]
            arrays[f"{k}_open"] = np.array([b["open"] for b in snaps], dtype=np.float64)[mask]
            arrays[f"{k}_close"] = np.array([b["close"] for b in snaps], dtype=np.float64)[mask]
            arrays[f"{k}_vol"] = np.array([b.get("volume", 0.0) or 0.0 for b in snaps], dtype=np.float64)[mask]
            kept += 1
    else:
        raw = json.load(open(CACHE_1H, encoding="utf-8"))
        for code, v in raw.items():
            dates = np.array([int(s[:10].replace("-", "")) for s in v["d"]], dtype=np.int64)
            mask = (dates >= WIN_START) & (dates <= WIN_END)
            if mask.sum() < MIN_BARS_1H:
                continue
            k = code
            c = np.array(v["c"], dtype=np.float64)
            arrays[f"{k}_date"] = dates[mask]
            arrays[f"{k}_open"] = c[mask]           # open 用 close 近似（Kalman cache 缺 open）
            arrays[f"{k}_close"] = c[mask]
            arrays[f"{k}_vol"] = np.array(v["v"], dtype=np.float64)[mask]
            kept += 1
    os.makedirs(os.path.dirname(panel_path), exist_ok=True)
    np.savez(panel_path, **arrays)
    print(f"[面板-{tf}] {kept} 只 → {panel_path}  ({time.time() - t0:.1f}s)")
    return panel_path


_P = None


def _init(panel_path):
    global _P
    _P = np.load(panel_path, mmap_mode="r")


# ───────────────────────────── 指标 ─────────────────────────────
def ema(arr, span):
    """因果 EMA：只用历史值。"""
    if span <= 1:
        return arr
    alpha = 2.0 / (span + 1)
    out = np.full(len(arr), np.nan)
    last = np.nan
    for i, v in enumerate(arr):
        if np.isnan(v):
            continue
        last = v if np.isnan(last) else alpha * v + (1 - alpha) * last
        out[i] = last
    return out


def obv_series(close, vol):
    n = close.size
    obv = np.zeros(n)
    for t in range(1, n):
        d = close[t] - close[t - 1]
        obv[t] = obv[t - 1] + (vol[t] if d > 0 else (-vol[t] if d < 0 else 0.0))
    return obv


def sma(x, n):
    """因果 SMA：t 只用 t-n+1..t。"""
    out = np.full(x.size, np.nan)
    if x.size < n:
        return out
    cs = np.cumsum(np.insert(x, 0, 0.0))
    out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def donchian_pos(obv, win=20):
    n = obv.size
    pos = np.zeros(n)
    for t in range(n):
        lo = max(0, t - win + 1)
        seg = obv[lo:t + 1]
        hi, lw = seg.max(), seg.min()
        rng = hi - lw
        pos[t] = float((obv[t] - (hi + lw) / 2.0) / rng) if rng > 1e-9 else 0.0
    return pos


def build_gates(obv, pos):
    """返回 {variant: (cross_ok, trough_ok, exit_ok)}；None = 该买点不闸。"""
    n = obv.size
    tr = np.ones(n, dtype=bool)
    g = {}
    g["none"] = (None, None, None)
    up1 = np.r_[tr[:1], obv[1:] > obv[:-1]]
    up3 = np.r_[tr[:3], obv[3:] > obv[:-3]]
    up10 = np.r_[tr[:10], obv[10:] > obv[:-10]]
    m10s = sma(obv, 10)
    m20s = sma(obv, 20)
    m10 = np.where(np.isnan(m10s), True, obv > m10s)
    m20 = np.where(np.isnan(m20s), True, obv > m20s)
    g["up1"] = (up1, up1, None)
    g["up3"] = (up3, up3, None)
    g["up10"] = (up10, up10, None)
    g["ma10"] = (m10, m10, None)
    g["ma20"] = (m20, m20, None)
    g["pos20"] = (pos > 0.0, pos > 0.0, None)
    g["ma20_exit"] = (m20, m20, pos < -0.3)
    g["reentry_ma20"] = (None, m20, None)      # 金叉不闸，只闸波段回补
    return g


# ───────────────────────────── 模拟 ─────────────────────────────
def sim(bars, tr_s, tr_l, cy, cross_ok, trough_ok, exit_ok):
    """t 收盘确认 → t+1 开盘成交。*_ok 为 t 收盘时可用的布尔闸（None=不闸）。
    A 股 T+1：卖出执行日必须晚于买入日（日线天然跨日，1H 需显式判交易日）。"""
    n = len(bars)
    op = np.array([b["open"] for b in bars])
    cl = np.array([b["close"] for b in bars])
    # 交易日（int，YYYYMMDD）：日线 date 已形如 20230103；1H 也同口径
    dates_day = np.array([int(b["date"]) for b in bars], dtype=np.int64)
    cash = max(CAP, op[0] * 100 * 1.2)
    shares = 0
    bi, bp, bwhy = -1, 0.0, ""
    trades = []
    equity = np.zeros(n)
    pend, pend_why = None, ""
    in_bull = False
    hold_bars = 0

    for t in range(n):
        px = op[t]
        cur_day = int(dates_day[t])
        if pend == "B" and shares == 0:
            lot = int(cash / (1 + COM) / px / 100) * 100
            if lot > 0:
                cash -= lot * px * (1 + COM)
                shares = lot
                bi, bp = t, px
        elif pend == "S" and shares > 0:
            if cur_day <= int(dates_day[bi]):
                pend, pend_why = "S", pend_why + "（T+1顺延）"
            else:
                cash += shares * px * (1 - COM - STAMP)
                trades.append(dict(bi=bi, bp=bp, si=t, sp=px, why=bwhy, reason=pend_why,
                                   ret=(px * (1 - COM - STAMP) / (bp * (1 + COM)) - 1) * 100,
                                   hold=t - bi))
                shares = 0
        pend, pend_why = None, ""

        if t >= 1:
            s0, l0, s1, l1 = tr_s[t - 1], tr_l[t - 1], tr_s[t], tr_l[t]
            gold = dead = False
            if not (np.isnan(s0) or np.isnan(l0) or np.isnan(s1) or np.isnan(l1)):
                gold = s0 <= l0 and s1 > l1
                dead = s0 >= l0 and s1 < l1
                in_bull = s1 > l1
            trough = peak_ = False
            if t >= 2 and not (np.isnan(cy[t - 2]) or np.isnan(cy[t - 1]) or np.isnan(cy[t])):
                trough = cy[t - 2] > cy[t - 1] and cy[t - 1] < cy[t]
                peak_ = cy[t - 2] < cy[t - 1] and cy[t - 1] > cy[t]

            if shares > 0:
                if dead:
                    pend, pend_why = "S", "trend死叉"
                elif exit_ok is not None and exit_ok[t]:
                    pend, pend_why = "S", "OBV破位"
                elif peak_:
                    pend, pend_why = "S", "cycle峰顶"
            else:
                gold_ok = cross_ok is None or bool(cross_ok[t])
                trough_okv = trough_ok is None or bool(trough_ok[t])
                if gold and gold_ok:
                    pend, pend_why = "B", "金叉"
                elif in_bull and trough and trough_okv:
                    pend, pend_why = "B", "谷底买回"
        if shares > 0:
            hold_bars += 1
        equity[t] = cash + shares * cl[t]

    if shares > 0:
        px = cl[-1]
        trades.append(dict(bi=bi, bp=bp, si=n - 1, sp=px, why=bwhy, reason="期末收盘",
                           ret=(px * (1 - COM - STAMP) / (bp * (1 + COM)) - 1) * 100,
                           hold=n - 1 - bi))
    return trades, equity, hold_bars / max(n, 1)


def perf(trades, equity, close):
    peak = equity[0] if len(equity) else CAP
    cap0 = peak
    mdd = 0.0
    for e in equity:
        peak = max(peak, e)
        mdd = min(mdd, (e / peak - 1) * 100)
    total = (equity[-1] / cap0 - 1) * 100 if len(equity) else 0.0
    bench = (close[-1] / close[0] - 1) * 100
    wins = [t for t in trades if t["ret"] > 0]
    gl = sum(abs(t["ret"]) for t in trades if t["ret"] <= 0)
    gw = sum(t["ret"] for t in wins)
    wr = len(wins) / len(trades) * 100 if trades else 0.0
    pf = gw / gl if gl > 1e-9 else float("inf")
    ah = sum(t["hold"] for t in trades) / len(trades) if trades else 0.0
    return dict(total=total, mdd=mdd, bench=bench, wr=wr, pf=pf, ah=ah,
                cnt=len(trades))


# ───────────────────────────── 单票 ─────────────────────────────
def run_one(code):
    try:
        dates = _P[f"{code}_date"][:]
        op = _P[f"{code}_open"][:]
        cl = _P[f"{code}_close"][:]
        vol = _P[f"{code}_vol"][:]
    except KeyError:
        return None
    bars = [dict(date=str(int(dates[i])), open=float(op[i]), close=float(cl[i]), volume=float(vol[i]))
            for i in range(dates.size)]

    need = sorted({x for c in COMBOS for x in c})
    tc = {}
    for L in need:
        tr, cy = trend_cycle_at(bars, L)
        tc[L] = (ema(tr, SMOOTH), ema(cy, SMOOTH))

    obv = obv_series(cl, vol)
    gates = build_gates(obv, donchian_pos(obv, 20))

    res = {}
    for combo in COMBOS:
        s, l, lc = combo
        tr_s, _ = tc[s]
        tr_l, tr_cy = tc[l]
        cy = tc[lc][1]
        for v in VARIANTS:
            cross_ok, trough_gate, exit_ok = gates[v]
            trades, equity, expo = sim(bars, tr_s, tr_l, cy, cross_ok, trough_gate, exit_ok)
            m = perf(trades, equity, cl)
            m["expo"] = expo
            m["combo"] = f"{s}/{l}:{lc}"
            res[f"{s}/{l}:{lc}|{v}"] = m
    return dict(code=code, n=len(bars), start=bars[0]["date"], end=bars[-1]["date"], res=res)


# ───────────────────────────── 汇总 ─────────────────────────────
def _stats(vals):
    a = np.array(vals, dtype=float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return dict(mean=None, median=None, std=None)
    return dict(mean=float(a.mean()), median=float(np.median(a)), std=float(a.std(ddof=1)) if a.size > 1 else 0.0)


def summarize(rows):
    combos = [f"{s}/{l}:{lc}" for s, l, lc in COMBOS]
    out = {"stocks": len(rows), "by_combo": {}, "pooled": {}}

    def collect(combo, variant, field):
        return [r["res"][f"{combo}|{variant}"][field] for r in rows]

    def paired(combo, variant, field="total"):
        base = np.array(collect(combo, "none", field), dtype=float)
        cur = np.array(collect(combo, variant, field), dtype=float)
        d = cur - base
        d = d[np.isfinite(d)]
        if d.size < 3:
            return dict(diff=None, t=None, win=None)
        sd = d.std(ddof=1)
        return dict(diff=float(d.mean()),
                    t=float(d.mean() / (sd / np.sqrt(d.size))) if sd > 1e-9 else None,
                    win=float((d > 0).mean() * 100))

    for combo in combos:
        tbl = {}
        for v in VARIANTS:
            tbl[v] = {
                "总收益": _stats(collect(combo, v, "total")),
                "超额": _stats([a - b for a, b in zip(collect(combo, v, "total"), collect(combo, v, "bench"))]),
                "回撤": _stats(collect(combo, v, "mdd")),
                "胜率": _stats(collect(combo, v, "wr")),
                "盈亏比": _stats(collect(combo, v, "pf")),
                "笔数": _stats(collect(combo, v, "cnt")),
                "持仓占比": _stats(collect(combo, v, "expo")),
                "vs基线": paired(combo, v, "total"),
            }
        out["by_combo"][combo] = tbl

    # 跨组合平均：每只票先把各组合取均值，再做配对检验，降低参数挑选偏差
    for v in VARIANTS:
        tot, exc, mdd, wr, cnt, expo = [], [], [], [], [], []
        for r in rows:
            vals = [r["res"][f"{c}|{v}"] for c in combos]
            tot.append(float(np.mean([x["total"] for x in vals])))
            exc.append(float(np.mean([x["total"] - x["bench"] for x in vals])))
            mdd.append(float(np.mean([x["mdd"] for x in vals])))
            wr.append(float(np.mean([x["wr"] for x in vals])))
            cnt.append(float(np.mean([x["cnt"] for x in vals])))
            expo.append(float(np.mean([x["expo"] for x in vals])))
        # 配对差异（均值口径）
        base_tot = []
        for r in rows:
            base_tot.append(float(np.mean([r["res"][f"{c}|none"]["total"] for c in combos])))
        d = np.array(tot) - np.array(base_tot)
        d = d[np.isfinite(d)]
        sd = d.std(ddof=1) if d.size > 1 else 0.0
        out["pooled"][v] = {
            "总收益": _stats(tot), "超额": _stats(exc), "回撤": _stats(mdd),
            "胜率": _stats(wr), "笔数": _stats(cnt), "持仓占比": _stats(expo),
            "vs基线": dict(diff=float(d.mean()) if d.size else None,
                           t=float(d.mean() / (sd / np.sqrt(d.size))) if sd > 1e-9 else None,
                           win=float((d > 0).mean() * 100) if d.size else None),
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", choices=["day", "1h", "both"], default="both")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    def run_tf(tf):
        panel_path = build_panel(tf)
        out_path = OUT_DAY if tf == "day" else OUT_1H
        with np.load(panel_path, mmap_mode="r") as z:
            codes = sorted({k.split("_")[0] for k in z.files})
        if args.limit:
            codes = codes[:args.limit]
        print(f"\n[{tf}] 标的 {len(codes)} 只 | 组合 {len(COMBOS)} × 变体 {len(VARIANTS)} | "
              f"窗口 {WIN_START} ~ {WIN_END}")
        t0 = time.time()
        rows = []
        with Pool(WORKERS, initializer=_init, initargs=(panel_path,)) as p:
            for i, r in enumerate(p.imap_unordered(run_one, codes), 1):
                if r:
                    rows.append(r)
                if i % 10 == 0 or i == len(codes):
                    print(f"  进度 {i}/{len(codes)}  用时 {time.time() - t0:.0f}s", flush=True)

        rep = {"params": dict(tf=tf, win_start=WIN_START, win_end=WIN_END,
                              smooth=SMOOTH, combos=[f"{s}/{l}:{c}" for s, l, c in COMBOS],
                              variants=VARIANTS, com=COM, stamp=STAMP, fee="双边计费",
                              tf_open_proxy="close 替代（1H 缓存缺 open）" if tf == "1h" else "原始 open",
                              t1_enforced=True),
               **summarize(rows)}
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        json.dump(rep, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

        print(f"\n  [{tf}] 跨组合平均（{len(rows)} 只）")
        print(f"  {'变体':<12}{'总收益':>10}{'回撤':>9}{'vs基线':>11}{'t':>7}{'改善占比':>9}")
        for v in VARIANTS:
            s = rep["pooled"][v]
            g = s["总收益"]["mean"]
            m = s["回撤"]["mean"]
            d = s["vs基线"]["diff"]
            t = s["vs基线"]["t"]
            ww = s["vs基线"]["win"]
            print(f"  {v:<12}{g:>+9.1f}%{m:>8.1f}%"
                  f"{d:>+10.2f}%{('—' if t is None else f'{t:.2f}'):>7}{ww:>8.1f}%")
        print(f"  明细: {out_path}  用时 {time.time() - t0:.0f}s")
        return rep

    if args.tf == "both":
        rep_day = run_tf("day")
        rep_1h = run_tf("1h")
        # ── 粒度对比汇总 ──
        print("\n" + "=" * 118)
        print(f"日线 vs 1H 同窗口 ({WIN_START}~{WIN_END}) 同参数  OBV 闸门显著性对比")
        print("=" * 118)
        print(f"{'变体':<12}{'日线收益':>10}{'日线Δ':>9}{'日线t':>7}{'1H收益':>10}{'1HΔ':>9}{'1Ht':>7}{'Δ(1H-日)':>9}")
        for v in ["none", "pos20", "ma10", "ma20", "up10"]:
            d_pool = rep_day["pooled"][v]
            h_pool = rep_1h["pooled"][v]
            dg = d_pool["总收益"]["mean"]
            dd = d_pool["vs基线"]["diff"]
            dt = d_pool["vs基线"]["t"]
            hg = h_pool["总收益"]["mean"]
            hd = h_pool["vs基线"]["diff"]
            ht = h_pool["vs基线"]["t"]
            dt_s = "—" if dt is None else f"{dt:.2f}"
            ht_s = "—" if ht is None else f"{ht:.2f}"
            print(f"{v:<12}{dg:>+9.1f}%{dd:>+9.2f}%{dt_s:>7}"
                  f"{hg:>+9.1f}%{hd:>+9.2f}%{ht_s:>7}"
                  f"{hg - dg:>+8.1f}%")
    else:
        run_tf(args.tf)


if __name__ == "__main__":
    main()
