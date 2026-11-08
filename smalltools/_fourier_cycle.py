# -*- coding: utf-8 -*-
"""傅里叶（谱分析 + 谐波外推）能不能预测趋势？—— 实证检验（2026-10-30）。

回答用户两问：
  ① 能不能用「微积分 / 卷积 / 傅里叶变换」预测未来趋势？
  ② 有没有把傅里叶用在「因子/指标主要参数」上的思路，效果如何？

本脚本做三件事（全部无未来函数、滚动窗口）：
  A. 谱分析：对上证/沪深300/科创50 的对数价格去趋势后做 FFT，列出能量最大的周期
     （trading days），看所谓「周期」是否稳定（同一周期在不同窗口里的漂移）。
  B. 指数方向预测（walk-forward）：每 step 根取最近 W 根，去线性趋势 → FFT → 保留振幅最大的
     K 个谐波 → 用解析式外推 h 根 → 预测「t+h 收盘 > t 收盘」。与三条基线对比：
       - 随机（50%）
       - 动量（最近 h 根同向延续）
       - MA20 斜率同向
     指标：方向命中率、预测涨时的前向平均收益、预测涨幅与真实涨幅的相关。
  C. 个股横截面：同一算法对全池每只票出「未来 h 日预测涨幅」，按预测横截面排序分 5 组，
     看最高组 vs 最低组的真实前向收益差（多空 spread）。这是检验「有没有 alpha」最直接的口径。

结论落：data/_stats/fourier_cycle.json（供 docs 引用）
用法： python smalltools/_fourier_cycle.py [--step 10] [--k 5] [--h 5,10,20]
"""
import os
import sys
import json
import argparse
from datetime import date

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "smalltools"))
TODAY = date.today().strftime("%Y%m%d")
IDX = [("上证指数", "sh000001"), ("沪深300", "sh000300"), ("科创50", "sh000688")]


# ────────────────────────── FFT 外推核心 ──────────────────────────
def harmonic_forecast(closes, K=5, h=20, W=None):
    """对 closes 末尾 W 根做「去线性趋势 + FFT 取前 K 谐波 + 解析外推」。

    返回 (pred_ret_pct, used_cycles)：
      pred_ret_pct = 预测 (t+h) 收盘相对最后一根收盘的涨跌幅%
      used_cycles  = 保留的周期长度（交易日）
    """
    x = np.asarray(closes, dtype=float)
    if W:
        x = x[-W:]
    n = len(x)
    if n < 64:
        return None, []
    lx = np.log(x)
    t = np.arange(n, dtype=float)
    # 线性趋势（对应"微积分"里的趋势项），残差进 FFT
    k1, b1 = np.polyfit(t, lx, 1)
    detr = lx - (k1 * t + b1)
    F = np.fft.rfft(detr)
    amp = np.abs(F).copy()
    amp[0] = 0.0                      # 去掉直流分量
    if K >= len(amp) - 1:
        K = max(1, len(amp) - 2)
    idx = np.argsort(-amp)[1:K + 1]    # 振幅最大的 K 个频点

    t_future = n - 1 + h              # 预测目标点（相对窗口起点）
    rec = 0.0
    cycles = []
    for k in idx:
        c = F[k]
        a = 2.0 * c.real / n
        b = -2.0 * c.imag / n
        w = 2.0 * np.pi * k / n
        rec += a * np.cos(w * t_future) + b * np.sin(w * t_future)
        cycles.append(round(n / k, 1) if k else None)
    pred_log = k1 * t_future + b1 + rec
    pred_ret = (np.exp(pred_log) / x[-1] - 1.0) * 100.0
    return float(pred_ret), cycles


def spectra_top(closes, W=512, topn=8):
    """返回能量最大的 topn 个周期（交易日）及其能量占比。"""
    x = np.log(np.asarray(closes, dtype=float)[-W:])
    n = len(x)
    t = np.arange(n, dtype=float)
    k1, b1 = np.polyfit(t, x, 1)
    detr = x - (k1 * t + b1)
    F = np.fft.rfft(detr)
    p = np.abs(F) ** 2
    p[0] = 0
    tot = p.sum() or 1.0
    order = np.argsort(-p)[1:topn + 1]
    return [(round(n / k, 1), round(100 * p[k] / tot, 2)) for k in order]


def fft_denoise(closes, K=10):
    """保留趋势项 + 振幅最大的 K 个谐波，重建价格序列（去噪）。"""
    x = np.log(np.asarray(closes, dtype=float))
    n = len(x)
    t = np.arange(n, dtype=float)
    k1, b1 = np.polyfit(t, x, 1)
    detr = x - (k1 * t + b1)
    F = np.fft.rfft(detr)
    amp = np.abs(F).copy()
    amp[0] = 0
    idx = np.argsort(-amp)[:K]
    Ff = np.zeros_like(F)
    Ff[0] = F[0]
    Ff[idx] = F[idx]
    rec = np.fft.irfft(Ff, n=n)
    return np.exp(rec + (k1 * t + b1))


def rsi(closes, period=14):
    """标准 RSI（Wilder 平滑的简化版：等权平均涨跌幅）。"""
    x = np.asarray(closes, dtype=float)
    if len(x) <= period:
        return None
    d = np.diff(x)
    up = np.where(d > 0, d, 0.0)
    dn = np.where(d < 0, -d, 0.0)
    au = up[-period:].mean()
    ad = dn[-period:].mean()
    if au + ad == 0:
        return 50.0
    return 100.0 * au / (au + ad)


# ────────────────────────── 数据 ──────────────────────────
def load():
    from _kline_store import load_store
    return load_store()


def series_of(rec):
    return [(s["date"], float(s["close"])) for s in sorted(rec["snaps"], key=lambda x: x["date"])
            if s.get("close")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--h", type=str, default="5,10,20")
    ap.add_argument("--w", type=int, default=512)
    ap.add_argument("--pool-step", type=int, default=20)
    ap.add_argument("--pool-w", type=int, default=256)
    ap.add_argument("--max-stocks", type=int, default=400)
    a = ap.parse_args()
    HS = [int(v) for v in a.h.split(",")]

    store = load()
    out = dict(ts=TODAY, cmd="python smalltools/_fourier_cycle.py", k=a.k,
               window=a.w, horizons=HS, spectra={}, index_test={}, cross_section={})

    print("=" * 78)
    print("A. 谱分析：能量最大的周期（交易日, 能量占比%）")
    for nm, code in IDX:
        s = series_of(store[code])
        cl = [c for _, c in s]
        sp = spectra_top(cl, W=min(a.w, len(cl)))
        out["spectra"][nm] = sp
        print("  %-8s %s" % (nm, "  ".join("%sd(%.1f%%)" % (p, q) for p, q in sp)))
    # 周期稳定性：把全历史切成 4 段，看主周期是否漂移
    print("\n  周期稳定性（分段主周期，说明「周期」是不是稳定物理量）：")
    s0 = [c for _, c in series_of(store["sh000001"])]
    seg = len(s0) // 4
    drift = []
    for i in range(4):
        part = s0[i * seg:(i + 1) * seg]
        sp = spectra_top(part, W=min(512, len(part)), topn=3)
        drift.append([p for p, _ in sp])
        print("    第%d段(%s~%s) 主周期 %s" % (i + 1, "…", "…", sp))
    out["spectra"]["stability_sh"] = drift

    print("=" * 78)
    print("B. 指数方向预测 walk-forward（W=%d, K=%d, step=%d）" % (a.w, a.k, a.step))
    for nm, code in IDX:
        s = series_of(store[code])
        cl = np.array([c for _, c in s], dtype=float)
        n = len(cl)
        res = {}
        for h in HS:
            hit = tot = 0
            up_pred = []
            pred_chg, act_chg = [], []
            base_mom_hit = base_mom_tot = 0
            base_ma_hit = base_ma_tot = 0
            for t in range(a.w, n - h, a.step):
                win = cl[:t]                      # 只用 t 之前（含 t-1）的数据
                pr, _ = harmonic_forecast(win, K=a.k, h=h, W=a.w)
                if pr is None:
                    continue
                act = (cl[t + h - 1] / cl[t - 1] - 1) * 100
                hit += 1 if (pr > 0) == (act > 0) else 0
                tot += 1
                if pr > 0:
                    up_pred.append(act)
                pred_chg.append(pr)
                act_chg.append(act)
                # 基线1：动量延续
                mom = (cl[t - 1] / cl[t - 1 - h] - 1) * 100
                base_mom_hit += 1 if (mom > 0) == (act > 0) else 0
                base_mom_tot += 1
                # 基线2：MA20 斜率
                ma = cl[t - 1 - 20:t - 1].mean()
                base_ma_hit += 1 if (cl[t - 1] > ma) == (act > 0) else 0
                base_ma_tot += 1
            corr = float(np.corrcoef(pred_chg, act_chg)[0, 1]) if len(pred_chg) > 10 else 0.0
            res["h%d" % h] = dict(
                n=tot, hit=100.0 * hit / tot if tot else None,
                corr=corr,
                up_mean=float(np.mean(up_pred)) if up_pred else None,
                base_momentum=100.0 * base_mom_hit / base_mom_tot if base_mom_tot else None,
                base_ma20=100.0 * base_ma_hit / base_ma_tot if base_ma_tot else None,
                base_random=50.0,
            )
            print("  %-8s h=%-3d n=%-4d FFT命中 %.1f%% | 动量 %.1f%% | MA20 %.1f%% | 预测涨幅vs真实相关 %+.3f"
                  % (nm, h, tot, res["h%d" % h]["hit"] or 0, res["h%d" % h]["base_momentum"] or 0,
                     res["h%d" % h]["base_ma20"] or 0, corr))
        out["index_test"][nm] = res

    print("=" * 78)
    print("C. 个股横截面：FFT 预测涨幅分 5 组，真实前向收益（W=%d, step=%d）"
          % (a.pool_w, a.pool_step))
    codes = [c for c in store.keys() if not c.startswith(("sh000", "sz399", "sh5", "sz1"))]
    codes = codes[:a.max_stocks]
    # 统一锚点日历：必须用「同一批交易日」做横截面（按各票自己的索引 t 对齐是错的）
    cal = [d for d, _ in series_of(store["sh000001"])]
    anchors = [cal[i] for i in range(len(cal) - 1, 300, -a.pool_step)][::-1]
    print("  锚点日 %d 个：%s ~ %s" % (len(anchors), anchors[0] if anchors else "-",
                                   anchors[-1] if anchors else "-"))
    for h in HS:
        all_rows = []
        ndates = 0
        for code in codes:
            s = series_of(store[code])
            if not s:
                continue
            cl = np.array([c for _, c in s], dtype=float)
            if (cl <= 0).any():
                continue                      # 脏数据（0 价）直接跳过，避免 log 出 nan
            n = len(cl)
            if n < a.pool_w + h + 40:
                continue
            ndates += 1
            pos = {d: i for i, (d, _) in enumerate(s)}
            for anc in anchors:
                t = pos.get(anc)
                if t is None or t < a.pool_w or t + h >= n:
                    continue
                pr, _ = harmonic_forecast(cl[:t], K=a.k, h=h, W=a.pool_w)
                if pr is None or np.isnan(pr):
                    continue
                all_rows.append((anc, code, pr, (cl[t + h - 1] / cl[t - 1] - 1) * 100))
        grp = {}
        for dt, code, pr, act in all_rows:
            grp.setdefault(dt, []).append((pr, act))
        q_ret = {i: [] for i in range(5)}
        for t, rows in grp.items():
            if len(rows) < 20:
                continue
            rows.sort(key=lambda r: r[0])
            m = len(rows) // 5
            for i in range(5):
                seg_rows = rows[i * m:(i + 1) * m] if i < 4 else rows[4 * m:]
                q_ret[i].extend([r[1] for r in seg_rows])
        summ = {("q%d" % (i + 1)): (float(np.mean(v)) if v else None, len(v)) for i, v in q_ret.items()}
        spread = ((summ["q5"][0] or 0) - (summ["q1"][0] or 0)) if summ["q1"][0] is not None and summ["q5"][0] is not None else None
        out["cross_section"]["h%d" % h] = dict(buckets={k: v[0] for k, v in summ.items()},
                                               n={k: v[1] for k, v in summ.items()},
                                               spread=spread, stocks=ndates)
        print("  h=%-3d  Q1(预测最差)%.2f%%  Q3%.2f%%  Q5(预测最好)%.2f%%  多空 %s pp"
              % (h, summ["q1"][0] or 0, summ["q3"][0] or 0, summ["q5"][0] or 0,
                 ("%+.2f" % spread) if spread is not None else "—"))

    # ── D. 傅里叶去噪后再算指标参数（用户问：把 FFT 作用在指标/因子参数上有没有用？）──
    print("=" * 78)
    print("D. FFT 去噪（保留 top10 谐波）后重算 RSI14：超卖(<30)信号的前向 %d 日收益" % 10)
    H_D = 10
    sig = dict(raw=[], fft=[], all_=[])
    for code in codes:
        s = series_of(store[code])
        if not s:
            continue
        cl = np.array([c for _, c in s], dtype=float)
        if (cl <= 0).any() or len(cl) < 200:
            continue
        n = len(cl)
        pos = {d: i for i, (d, _) in enumerate(s)}
        for anc in anchors:
            t = pos.get(anc)
            if t is None or t < 160 or t + H_D >= n:
                continue
            fwd = (cl[t + H_D - 1] / cl[t - 1] - 1) * 100
            win = cl[:t][-120:]
            r_raw = rsi(win, 14)
            r_dn = rsi(fft_denoise(win, K=10), 14)
            if r_raw is None or r_dn is None:
                continue
            sig["all_"].append(fwd)
            if r_raw < 30:
                sig["raw"].append(fwd)
            if r_dn < 30:
                sig["fft"].append(fwd)
    d_out = {}
    for k, v in sig.items():
        if not v:
            continue
        d_out[k] = dict(n=len(v), mean=float(np.mean(v)),
                        win=100.0 * sum(1 for x in v if x > 0) / len(v))
        print("  %-4s n=%-6d 前向%d日均值 %+.2f%%  胜率 %.1f%%"
              % (k, len(v), H_D, d_out[k]["mean"], d_out[k]["win"]))
    out["indicator_denoise"] = d_out

    os.makedirs(os.path.join(ROOT, "data", "_stats"), exist_ok=True)
    p = os.path.join(ROOT, "data", "_stats", "fourier_cycle.json")
    open(p, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False, indent=1, default=float))
    print("=" * 78)
    print("结果落盘：", p)


if __name__ == "__main__":
    main()
