# -*- coding: utf-8 -*-
"""SSA(trend+cycle) 判 regime：趋势段持股 vs 震荡段做T —— 实证（2026-10-30）。

用户方向（明确**不接谐波外推下单**）：
  ① 用 SSA / 带通把价格分成 trend + cycle，**只用来判 regime**（趋势段 / 震荡段）；
  ② 把「主周期强度 / 频谱熵 / 相位分位」当特征喂给已有打分/ML，而不是当预测值。

SSA 分解口径复用 maosheng `_ssa_t0_engine.decompose`：trend = 第1主成分、cycle = 第2+3主成分、noise = 残差。

三个判据（阈值一律取**全样本分位**，研究口径；实盘须换滚动分位）：
  ① SSA 斜率 |slope|  —— 趋势段 = |slope| ≥ 中位，再按符号分「上行趋势 / 下行趋势」
  ② Kaufman ER        —— 趋势段 = ER ≥ 中位
  ③ 带通能量比 cyc_ratio —— 趋势段 = cyc_ratio ≤ 中位

两个数据源：
  --source h1   171 只 × 1023 根 1H（2025-09-19→2026-10-16，仅收盘+量）
  --source day  data/kline_store.json 日线全池（多年，前向 5/10/20 日）

统计口径：
  前向净收益 = 信号根收盘 → t+h 收盘（无未来）；方向胜率 = 净收益>0 占比；
  路径振幅 = 前向窗口内**收盘** max-min（1H 无 high/low，天然低估真实高低点）；
  做T 可实现 ≈ 振幅 × 捕获率 35% − 往返费 0.26%。
  策略对照：P(用户假设)=趋势段持有/其余做T  vs  B(全程持有)。

输出：data/_stats/ssa_regime_bt_{source}.json
用法：
  python smalltools/_ssa_regime_bt.py                     # 1H 全池
  python smalltools/_ssa_regime_bt.py --source day --step 10
  python smalltools/_ssa_regime_bt.py --max-stocks 20 --step 12   # 试跑
"""
import os
import sys
import json
import argparse
from datetime import date

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CACHE = os.path.join(HERE, "data", "_kalman_1h_cache.json")
BASE = os.path.join(HERE, "data", "_t0_pool_results.json")
TODAY = date.today().strftime("%Y%m%d")

CAPTURE = 0.35      # 做T 捕获率（震荡区间能吃到振幅的比例，保守）
FEE = 0.26          # 一次往返成本 %（双边各 0.13%）


# ═══════════════════════ SSA 分解（= SsaEngine.decompose）═══════════════════════
def _diag_avg(Y, ns, K, L):
    F = np.fliplr(Y)
    out = np.empty(ns)
    for kk in range(ns):
        out[kk] = np.diagonal(F, offset=L - 1 - kk).mean()
    return out


def decompose(x, L):
    """标准 SSA 四步：trend=rank0，cycle=rank1~2，noise=残差（与 Kotlin 同口径）。"""
    x = np.asarray(x, float)
    ns = len(x)
    K = ns - L + 1
    X = np.lib.stride_tricks.sliding_window_view(x, L)
    G = X.T @ X
    eigvals, V = np.linalg.eigh(G)
    order = np.argsort(eigvals)[::-1]
    sigma = np.sqrt(np.maximum(eigvals, 0.0))

    def reconstruct(ranks):
        Y = np.zeros((K, L))
        for r in ranks:
            orig = order[r]
            if sigma[orig] < 1e-12:
                continue
            v = V[:, orig]
            Y += np.outer(X @ v, v)
        return _diag_avg(Y, ns, K, L)

    trend = reconstruct([0])
    cycle = reconstruct([1, 2]) if L >= 3 else np.zeros(ns)
    noise = x - trend - cycle
    return trend, cycle, noise


# ═══════════════════════ 特征（只用窗口内数据）═══════════════════════
def features(x, L, k=20):
    lx = np.log(np.asarray(x, float))
    n = len(lx)
    trend, cycle, noise = decompose(lx, L)
    k = min(k, n)
    tt = np.arange(k, dtype=float)
    slope = float(np.polyfit(tt, trend[-k:], 1)[0]) * 100.0      # %/根
    er = float(abs(lx[-1] - lx[0]) / (np.abs(np.diff(lx)).sum() + 1e-12))
    vt, vc, vn = np.var(trend), np.var(cycle), np.var(noise)
    cyc_ratio = float((vc + vn) / (vt + vc + vn + 1e-12))
    t = np.arange(n, dtype=float)
    detr = lx - np.polyval(np.polyfit(t, lx, 1), t)
    amp = np.abs(np.fft.rfft(detr))[1:]
    p = amp ** 2
    p = p / (p.sum() + 1e-12)
    ps = float(p.max())                                          # 主周期强度
    ent = float(-(p * np.log(p + 1e-12)).sum() / np.log(len(p)))  # 归一化频谱熵
    top_cycle = float(n / (int(np.argmax(p)) + 1))
    w = max(20, n // 8)
    amax = float(np.abs(cycle[-w:]).max()) + 1e-12
    phase = float(cycle[-1] / amax)                              # +1≈周期峰 / -1≈周期谷
    return dict(slope=slope, er=er, cyc_ratio=cyc_ratio, ps=ps, ent=ent,
                phase=phase, top_cycle=top_cycle)


# ═══════════════════════ 统计 ═══════════════════════
def stat(vals):
    if not vals:
        return dict(n=0, mean=None, win=None)
    a = np.asarray(vals, float)
    return dict(n=int(len(a)), mean=round(float(a.mean()), 3),
                win=round(float(100.0 * (a > 0).mean()), 1))


def spearman(a, b):
    if len(a) < 30:
        return None
    ra = np.argsort(np.argsort(np.asarray(a, float))).astype(float)
    rb = np.argsort(np.argsort(np.asarray(b, float))).astype(float)
    ra -= ra.mean()
    rb -= rb.mean()
    d = np.sqrt((ra * ra).sum() * (rb * rb).sum())
    return round(float((ra * rb).sum() / d), 4) if d > 0 else None


def buckets(vals, rets, nb=5):
    v = np.asarray(vals, float)
    r = np.asarray(rets, float)
    order = np.argsort(v)
    out, m = [], len(v) // nb
    for i in range(nb):
        sel = order[i * m:(i + 1) * m] if i < nb - 1 else order[(nb - 1) * m:]
        out.append(round(float(r[sel].mean()), 3) if len(sel) else None)
    return out


# ═══════════════════════ 数据源 ═══════════════════════
def load_h1():
    pool = json.load(open(CACHE, encoding="utf-8"))
    return {k: np.asarray(v.get("c") or [], float) for k, v in pool.items()}, 1


def load_day():
    sys.path.insert(0, HERE)
    from _kline_store import load_store
    store = load_store()
    out = {}
    for code, rec in store.items():
        snaps = sorted((rec.get("snaps") or []), key=lambda s: s.get("date", ""))
        c = np.asarray([float(s.get("close") or 0) for s in snaps], float)
        if len(c) >= 300 and not (c <= 0).any():
            out[code] = c
    return out, 5


# ═══════════════════════ 主流程 ═══════════════════════
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="h1", choices=["h1", "day"])
    ap.add_argument("--step", type=int, default=6)
    ap.add_argument("--w", type=int, default=0, help="0=按 source 默认")
    ap.add_argument("--l", type=int, default=30)
    ap.add_argument("--hs", type=str, default="", help="0=按 source 默认")
    ap.add_argument("--max-stocks", type=int, default=0)
    a = ap.parse_args()

    if a.source == "h1":
        series, def_h = load_h1()
        W = a.w or 160
        HS = [int(v) for v in (a.hs or "6,12,24").split(",")]
    else:
        series, def_h = load_day()
        W = a.w or 250
        HS = [int(v) for v in (a.hs or "5,10,20").split(",")]
    HMAX = max(HS)
    codes = [c for c in series if len(series[c]) >= W + HMAX + 5]
    if a.max_stocks:
        codes = codes[:a.max_stocks]
    print("source=%s 可用 %d 只 / 池 %d；W=%d L=%d step=%d 前向 %s 根"
          % (a.source, len(codes), len(series), W, a.l, a.step, HS))

    rows = []
    for ci, code in enumerate(codes):
        c = series[code]
        for t in range(W - 1, len(c) - HMAX - 1, a.step):
            x = c[t - W + 1: t + 1]
            try:
                f = features(x, a.l)
            except Exception:  # noqa: BLE001
                continue
            row = dict(f)
            for h in HS:
                seg = c[t: t + h]
                row["r%d" % h] = float((c[t + h - 1] / c[t] - 1) * 100)
                row["a%d" % h] = float((seg.max() - seg.min()) / c[t] * 100)
            rows.append(row)
        if (ci + 1) % 60 == 0:
            print("  ...%d/%d 只，样本 %d" % (ci + 1, len(codes), len(rows)))
    print("总采样 %d" % len(rows))
    if not rows:
        print("无样本")
        return 1

    out = dict(ts=TODAY, source=a.source, cmd="python smalltools/_ssa_regime_bt.py --source %s" % a.source,
               stocks=len(codes), samples=len(rows),
               params=dict(w=W, l=a.l, step=a.step, hs=HS, capture=CAPTURE, fee=FEE),
               regimes={}, features={}, strategy={})

    sl = np.array([r["slope"] for r in rows])
    er = np.array([r["er"] for r in rows])
    cy = np.array([r["cyc_ratio"] for r in rows])
    q = lambda v, p: float(np.percentile(v, p))
    med = dict(slope=q(np.abs(sl), 50), er=q(er, 50), cyc=q(cy, 50))
    print("中位切点：|slope| %.4f %%/根 | ER %.4f | cyc_ratio %.4f" % (med["slope"], med["er"], med["cyc"]))
    out["cuts"] = dict(median=med, slope_q=[q(sl, 20), q(sl, 50), q(sl, 80)],
                       er_q=[q(er, 20), q(er, 50), q(er, 80)],
                       cyc_q=[q(cy, 20), q(cy, 50), q(cy, 80)])

    judges = {
        "SSA斜率": lambda r: abs(r["slope"]) >= med["slope"],
        "Kaufman_ER": lambda r: r["er"] >= med["er"],
        "带通能量比": lambda r: r["cyc_ratio"] <= med["cyc"],
    }
    for name, fn in judges.items():
        tr = [r for r in rows if fn(r)]
        up = [r for r in tr if r["slope"] > 0]
        dn = [r for r in tr if r["slope"] <= 0]
        rg = [r for r in rows if not fn(r)]
        res = dict(n=dict(trend=len(tr), up=len(up), dn=len(dn), range=len(rg)))
        print("\n=== 判据「%s」 趋势段 %d(上 %d/下 %d) / 震荡段 %d"
              % (name, len(tr), len(up), len(dn), len(rg)))
        for h in HS:
            def blk(grp):
                s = stat([r["r%d" % h] for r in grp])
                amp = float(np.mean([r["a%d" % h] for r in grp])) if grp else 0.0
                return dict(ret=s, amp=round(amp, 3), t0=round(amp * CAPTURE - FEE, 3))
            b_tr, b_up, b_dn, b_rg = blk(tr), blk(up), blk(dn), blk(rg)
            res["h%d" % h] = dict(trend=b_tr, trend_up=b_up, trend_dn=b_dn, range=b_rg,
                                  edge_hold_vs_t=round((b_tr["ret"]["mean"] or 0) - b_rg["t0"], 3))
            print("  h=%-3d 趋势段 净%+.2f%%/胜%.1f%%/振幅%.2f%% | 上行 净%+.2f%%/胜%.1f%% | "
                  "下行 净%+.2f%%/胜%.1f%% | 震荡段 净%+.2f%%/胜%.1f%%/振幅%.2f%%(做T≈%+.2f%%) "
                  "| 持有-做T %+.2f"
                  % (h, b_tr["ret"]["mean"] or 0, b_tr["ret"]["win"] or 0, b_tr["amp"],
                     b_up["ret"]["mean"] or 0, b_up["ret"]["win"] or 0,
                     b_dn["ret"]["mean"] or 0, b_dn["ret"]["win"] or 0,
                     b_rg["ret"]["mean"] or 0, b_rg["ret"]["win"] or 0, b_rg["amp"], b_rg["t0"],
                     res["h%d" % h]["edge_hold_vs_t"]))
        out["regimes"][name] = res

        # 做T break-even：震荡段「持有均值 + 往返费」需要多大振幅捕获率才打平；
        # 再做捕获率敏感性（不做 35% 单一假设，避免机械加成误导）。
        for h in HS:
            rg_mean = float(np.mean([r["r%d" % h] for r in rg])) if rg else 0.0
            rg_amp = float(np.mean([r["a%d" % h] for r in rg])) if rg else 0.0
            be = round((rg_mean + FEE) / rg_amp, 3) if rg_amp > 0 else None
            sens = {}
            for c in (0.25, 0.35, 0.50):
                p = [r["r%d" % h] if fn(r) else (r["a%d" % h] * c - FEE) for r in rows]
                b = [r["r%d" % h] for r in rows]
                sens["c%.2f" % c] = dict(P=round(float(np.mean(p)), 3),
                                         B=round(float(np.mean(b)), 3),
                                         diff=round(float(np.mean(p) - np.mean(b)), 3))
            out["strategy"]["%s_h%d" % (name, h)] = dict(
                breakeven_capture=be, range_mean=round(rg_mean, 3),
                range_amp=round(rg_amp, 3), sens=sens)

    print("\n=== 特征区分度（Spearman IC / 5 档均值）")
    for fe in ["slope", "er", "cyc_ratio", "ps", "ent", "phase", "top_cycle"]:
        vals = [r[fe] for r in rows]
        rec = {}
        for h in HS:
            rets = [r["r%d" % h] for r in rows]
            rec["h%d" % h] = dict(ic=spearman(vals, rets), buckets=buckets(vals, rets))
        out["features"][fe] = rec
        print("  %-10s " % fe + " | ".join(
            "h%d IC%+.3f %s" % (h, rec["h%d" % h]["ic"] or 0, rec["h%d" % h]["buckets"])
            for h in HS))

    print("\n=== 做T break-even（震荡段：打平持有需要的振幅捕获率）+ 捕获率敏感性")
    for k, v in out["strategy"].items():
        print("  %-22s 震荡段均值%+.2f%% 振幅%.2f%% → 打平需捕获 %.0f%% | %s"
              % (k, v["range_mean"], v["range_amp"],
                 (v["breakeven_capture"] or 0) * 100,
                 "  ".join("c%.2f:P%+.2f/B%+.2f(差%+.2f)"
                           % (float(c[1:]), s["P"], s["B"], s["diff"])
                           for c, s in v["sens"].items())))

    if a.source == "h1" and os.path.isfile(BASE):
        try:
            b = json.load(open(BASE, encoding="utf-8"))
            if isinstance(b, list):        # maosheng 基线是「每股一条」的 list
                rets = [x.get("t0_ret") for x in b
                        if isinstance(x, dict) and x.get("t0_ret") is not None]
                wrs = [x.get("t0_wr") for x in b
                       if isinstance(x, dict) and x.get("t0_wr") is not None]
                trd = [x.get("t0_trades") or 0 for x in b if isinstance(x, dict)]
                out["baseline_maosheng"] = dict(
                    n=len(rets), mean_ret=round(float(np.mean(rets)), 2),
                    median_ret=round(float(np.median(rets)), 2),
                    win_stocks=int(sum(1 for r in rets if r > 0)),
                    mean_wr=round(float(np.mean(wrs)), 1) if wrs else None,
                    mean_trades=round(float(np.mean(trd)), 1) if trd else None)
            else:
                out["baseline_maosheng"] = {"keys": list(b)[:15]}
            print("\nmaosheng SsaT0Engine 基线（171 只 1H 实盘模拟）：%s"
                  % json.dumps(out["baseline_maosheng"], ensure_ascii=False))
        except Exception as e:  # noqa: BLE001
            print("基线读取失败: %s" % e)

    out["notes"] = [
        "阈值取全样本分位中位（研究口径，样本内）；实盘须改滚动/每票分位。",
        "做T 空间用前向收盘 max-min 近似（无 high/low，低估真实高低），捕获率 35%、往返费 0.26%。",
        "信号 t 收盘、理想 t+1 开盘成交；无开盘价用 t 收盘近似 → 略乐观。",
    ]
    fp = os.path.join(ROOT, "data", "_stats", "ssa_regime_bt_%s.json" % a.source)
    os.makedirs(os.path.dirname(fp), exist_ok=True)
    json.dump(out, open(fp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n结论落盘: %s" % fp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
