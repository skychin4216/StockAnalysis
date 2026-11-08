# -*- coding: utf-8 -*-
"""傅里叶能不能判断「板块处在周期的哪一段」？—— 板块指数实证（2026-10-30）。

用户两问：
  ① 傅里叶在股票分析里到底有没有用？（描述 vs 预测）
  ② 能不能预测「板块处在哪个周期」？

板块序列来源（kline_store 里只有 sh510050/sh512880 两只 ETF，故以**合成板块指数**为主）：
  · synth：用 data/_etf_holdings.json 的 27 个主题 ETF 各自前十大重仓（含权重 ratio），
           按权重加权日收益累乘成板块净值序列（要求成分股 ≥3 只、共同交易日 ≥ min_bars）
           ⚠ 成分股名单是 2026-09-06 快照 → 存在「当前龙头」后视偏差，只用于**节律**研究。
  · etf：直接用 sh510050 / sh512880 两只真实 ETF。

四项检验（全部无未来函数）：
  A. 谱分析：对数价格去线性趋势 → FFT → top 周期与能量占比。
     ★ 主周期落在窗口低频端点（周期 ≥ n/2）说明那是趋势/漂移，不是周期。
  B. 周期稳定性：滚动窗口逐段取主周期，统计相邻窗口「一致（比值 0.8~1.25）」比例。
     一致率低 = 周期长度本身在漂移 → 「预测处在哪个周期」失去前提。
  C. 相位可预测性：主周期分量末端相位分位 ∈[-1,1]（+1≈周期峰、-1≈周期谷），
     检验其与前向 5/10/20 日收益的 IC + 5 档均值。IC≈0 → 相位没有方向信息。
  D. 板块间一致性：各板块 top1 周期分布，看有没有共同节律。

输出：data/_stats/sector_cycle_probe.json
用法： python smalltools/_sector_cycle_probe.py [--w 400] [--min-bars 500] [--step 20]
"""
import os
import sys
import json
import argparse
from datetime import date

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ETF_HOLD = os.path.join(ROOT, "data", "_etf_holdings.json")
OUT = os.path.join(ROOT, "data", "_stats", "sector_cycle_probe.json")
TODAY = date.today().strftime("%Y%m%d")


def bare2full(code):
    code = str(code).strip()
    if code.startswith(("sh", "sz", "bj")):
        return code
    if code[:1] in ("6", "9"):
        return "sh" + code
    if code[:1] in "03":
        return "sz" + code
    return "bj" + code


def detrend(lx):
    n = len(lx)
    t = np.arange(n, dtype=float)
    return lx - np.polyval(np.polyfit(t, lx, 1), t)


def top_periods(lx, topn=5):
    n = len(lx)
    detr = detrend(lx)
    F = np.fft.rfft(detr)
    p = np.abs(F) ** 2
    p[0] = 0.0
    tot = p.sum() or 1.0
    idx = np.argsort(-p)[1:topn + 1]
    return [dict(period=round(n / k, 1), energy=round(100.0 * p[k] / tot, 2),
                 harm=int(k), low_freq=bool(k <= 2)) for k in idx]


def phase_of(lx):
    """主周期分量末端相位分位 ∈ [-1,1]（+1=周期峰，-1=周期谷）。"""
    n = len(lx)
    detr = detrend(lx)
    F = np.fft.rfft(detr)
    amp = np.abs(F)
    amp[0] = 0.0
    k = int(np.argmax(amp))
    if k == 0 or k >= len(F) - 1:
        return None
    Ff = np.zeros_like(F)
    Ff[k] = F[k]
    cyc = np.fft.irfft(Ff, n=n)
    amax = float(np.abs(cyc).max()) + 1e-12
    return float(cyc[-1] / amax)


def spearman(a, b):
    if len(a) < 50:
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


# ═══════════════════ 板块序列 ═══════════════════
def synth_sectors(store, min_common):
    """用 ETF 前十大重仓（权重 ratio）加权合成板块净值序列。"""
    ef = json.load(open(ETF_HOLD, encoding="utf-8"))
    out, skipped = {}, []
    for f in ef.get("funds") or []:
        theme = "%s(%s)" % (f.get("theme") or f.get("name"), f.get("code"))
        ser = {}
        for t in (f.get("top") or []):
            code = bare2full(t.get("code"))
            rec = store.get(code)
            if not rec:
                continue
            snaps = sorted(rec.get("snaps") or [], key=lambda s: s.get("date", ""))
            d = {s["date"]: float(s["close"]) for s in snaps if s.get("close")}
            if len(d) >= 300 and all(v > 0 for v in d.values()):   # 剔除 0/负价脏数据
                ser[code] = (d, float(t.get("ratio") or 1.0))
        if len(ser) < 3:
            skipped.append((theme, "成分股不足3只"))
            continue
        dates = None
        for d, _ in ser.values():
            dates = set(d) if dates is None else (dates & set(d))
        dates = sorted(dates or [])
        if len(dates) < min_common:
            skipped.append((theme, "共同交易日%d< %d" % (len(dates), min_common)))
            continue
        tot_w = sum(w for _, w in ser.values()) or 1.0
        rets = np.zeros(len(dates) - 1)
        for code, (d, w) in ser.items():
            c = np.asarray([d[x] for x in dates], float)
            rets += (w / tot_w) * (c[1:] / c[:-1] - 1)
        out[theme] = np.concatenate([[1.0], np.cumprod(1.0 + rets)])
    return out, skipped


def etf_series(store, min_bars):
    out = {}
    for code in ("sh510050", "sh512880"):
        rec = store.get(code)
        if not rec:
            continue
        snaps = sorted(rec.get("snaps") or [], key=lambda s: s.get("date", ""))
        c = np.asarray([float(s.get("close") or 0) for s in snaps], float)
        if len(c) >= min_bars and not (c <= 0).any():
            out[code] = c
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--w", type=int, default=400)
    ap.add_argument("--min-bars", type=int, default=500)
    ap.add_argument("--step", type=int, default=20)
    ap.add_argument("--hs", type=str, default="5,10,20")
    ap.add_argument("--only", default="", help="只跑匹配的板块（子串）")
    a = ap.parse_args()
    HS = [int(v) for v in a.hs.split(",")]

    sys.path.insert(0, HERE)
    from _kline_store import load_store
    store = load_store()

    pools, skipped = synth_sectors(store, a.min_bars)
    pools.update(etf_series(store, a.min_bars))
    # 统一剔除含非有限值/非正价的序列（合成时个别成分股脏数据会污染净值 → log 出 nan）
    bad = [k for k, v in pools.items() if not np.all(np.isfinite(v)) or (v <= 0).any()]
    for k in bad:
        pools.pop(k)
    if bad:
        skipped.append(("脏数据剔除", ", ".join(bad)))
    if a.only:
        pools = {k: v for k, v in pools.items() if a.only in k}
    print("板块序列 %d 条（W=%d，min_bars=%d）" % (len(pools), a.w, a.min_bars))
    if skipped:
        print("  跳过 %d 个主题：%s" % (len(skipped), ", ".join("%s[%s]" % s for s in skipped[:6])))
    if not pools:
        print("无可用序列")
        return 1

    out = dict(ts=TODAY, cmd="python smalltools/_sector_cycle_probe.py",
               sectors=len(pools), w=a.w, min_bars=a.min_bars, hs=HS,
               skipped=skipped, spectrum={}, stability={}, phase={}, cross_section={})

    # ── A. 谱分析 ──
    print("\n=== A. 主周期（末 %d 根）  ★=低频端点(≥窗口一半,趋势漂移非周期)" % a.w)
    lf, tops = 0, []
    for name, c in sorted(pools.items()):
        if len(c) < a.w:
            continue
        tp = top_periods(np.log(c[-a.w:]))
        out["spectrum"][name] = tp
        tops.append(tp[0]["period"])
        lf += 1 if tp[0]["low_freq"] else 0
        print("  %-22s %s" % (name, "  ".join("%.0fd(%.1f%%%s)"
                                             % (t["period"], t["energy"], "★" if t["low_freq"] else "")
                                             for t in tp[:4])))
    out["cross_section"]["low_freq_ratio"] = round(100.0 * lf / max(1, len(tops)), 1)
    print("  → 主周期落在低频端点（趋势而非周期）比例：%.1f%%" % out["cross_section"]["low_freq_ratio"])

    # ── B. 周期稳定性 ──
    print("\n=== B. 周期稳定性（滚动 W=%d 步长 %d）" % (a.w, a.step))
    cons = []
    for name, c in sorted(pools.items()):
        if len(c) < a.w + 2 * a.step:
            continue
        seq = [top_periods(np.log(c[e - a.w:e]), topn=1)[0]["period"]
               for e in range(a.w, len(c) + 1, a.step)]
        if len(seq) < 3:
            continue
        same = sum(1 for i in range(1, len(seq)) if 0.8 <= seq[i] / seq[i - 1] <= 1.25)
        rate = 100.0 * same / (len(seq) - 1)
        cons.append(rate)
        out["stability"][name] = dict(windows=len(seq), consistent_pct=round(rate, 1),
                                      distinct_periods=len(set(round(p, -1) for p in seq)),
                                      periods=[round(p) for p in seq])
    out["cross_section"]["mean_consistency_pct"] = round(float(np.mean(cons)), 1) if cons else None
    print("  平均相邻窗口主周期一致率：%.1f%%（>70%% 才算可跟踪）"
          % (out["cross_section"]["mean_consistency_pct"] or 0))
    if out["stability"]:
        w3 = sorted(out["stability"].items(), key=lambda kv: kv[1]["consistent_pct"])[:3]
        print("  最不稳定：%s" % ", ".join("%s %.0f%%(%d种)" % (k, v["consistent_pct"], v["distinct_periods"])
                                        for k, v in w3))

    # ── C. 相位 → 前向收益 ──
    print("\n=== C. 「处在周期哪一段」：相位分位 vs 前向收益")
    pv = {h: [] for h in HS}
    pr = {h: [] for h in HS}
    for name, c in sorted(pools.items()):
        if len(c) < a.w + max(HS) + 2:
            continue
        for t in range(a.w, len(c) - max(HS)):
            ph = phase_of(np.log(c[t - a.w:t]))
            if ph is None:
                continue
            for h in HS:
                pv[h].append(ph)
                pr[h].append(float((c[t + h - 1] / c[t - 1] - 1) * 100))
    for h in HS:
        if not pv[h]:
            continue
        ic = spearman(pv[h], pr[h])
        bk = buckets(pv[h], pr[h])
        out["phase"]["h%d" % h] = dict(ic=ic, buckets=bk, n=len(pv[h]),
                                       mean=round(float(np.mean(pr[h])), 3))
        print("  h=%-3d n=%-5d IC%+.4f 分档(相位低→高)%s 整体均值%+.2f%%"
              % (h, len(pv[h]), ic or 0, bk, np.mean(pr[h])))

    # ── D. 板块间一致性 ──
    print("\n=== D. 板块之间有没有共同周期")
    hist = {}
    for p in tops:
        key = int(round(p / 50.0) * 50)
        hist[key] = hist.get(key, 0) + 1
    out["cross_section"]["top1_hist"] = dict(sorted(hist.items()))
    print("  top1 周期分布(50 日分桶)：%s" % out["cross_section"]["top1_hist"])

    out["notes"] = [
        "合成板块指数用 2026-09-06 的 ETF 前十大重仓（后视偏差），只用于节律/周期研究。",
        "主周期 k<=2（周期>=窗口一半）时 FFT 已无分辨力，报出的「周期」= 趋势/漂移。",
        "相位 IC 显著不为 0 才说明「处在周期哪一段」有方向信息。",
    ]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n结论落盘: %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
