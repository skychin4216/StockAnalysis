# -*- coding: utf-8 -*-
"""周期性 × 指数 regime 叠加回测（2026-10-31，回答用户两个问题）。

## Part A：「能不能预测有周期性、比较平稳的票」
对每只票近 250 日**对数收盘**做 FFT，取 20~120 交易日频段：
- `energy_ratio` = 主周期能量 / 全频段能量（越大越"像有单一周期"）
- `peak` = 主周期能量 / 该频段均值（谱峰显著度）
按 energy_ratio 分五档，比较**前向 5/20 日收益**（低位子集单独统计）。
→ 若高分档显著优于低分档，说明「周期平稳」本身就是选股维度。

## Part B：把上证指数状态叠加到选股/持股
以 sh000001 分 regime：
- 趋势：收盘 > MA20 (up) / < MA20 (down)
- 近 5 日：≥+2% 强势 / ≤-4% 跌透 / 其余 中性
对「低位信号」（pos60≤0.45 且 距 60 日高 ≤ -20%）统计各 regime 下前向收益，
量化「下跌期该不该买、跌透后买胜率是否更高」。

用法：
    python smalltools/cycle_regime_bt.py
    python smalltools/cycle_regime_bt.py --start 2021-01-01 --step 10
输出：控制台表格 + data/stats/_cycle_regime_bt.json
"""
from __future__ import annotations
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, TOOLS)

import numpy as np                       # noqa: E402

from kline.kline_store import load_store      # noqa: E402

OUT = os.path.join(_ROOT,
                   "data", "stats", "_cycle_regime_bt.json")
IDX = "sh000001"


def _fft_cycle(closes, lo=20, hi=120):
    """最近 N 日对数收盘的周期强度 → (energy_ratio, peak, main_period)。"""
    x = np.log(np.asarray(closes, dtype=float))
    if len(x) < 60 or np.any(~np.isfinite(x)):
        return None
    x = x - x.mean()
    f = np.fft.rfft(x)
    power = np.abs(f) ** 2
    if len(power) < 4:
        return None
    freqs = np.fft.rfftfreq(len(x))
    with np.errstate(divide="ignore"):
        periods = np.where(freqs > 0, 1.0 / np.where(freqs > 0, freqs, 1), np.nan)
    band = np.where((periods >= lo) & (periods <= hi))[0]
    if len(band) == 0:
        return None
    total = float(power[1:].sum())
    if total <= 0:
        return None
    k = int(band[np.argmax(power[band])])
    ratio = float(power[k] / total)
    peak = float(power[k] / max(power[band].mean(), 1e-12))
    return ratio, peak, float(periods[k])


def _pos60(snaps, i, n=60):
    seg = snaps[max(0, i - n + 1): i + 1]
    if len(seg) < 20:
        return None
    hi = max(s.get("high") or s.get("close") or 0 for s in seg)
    lo = min(s.get("low") or s.get("close") or 0 for s in seg)
    c = snaps[i].get("close") or 0
    if hi <= lo or c <= 0:
        return None
    return (c - lo) / (hi - lo)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--fwd", default="5,20")
    a = ap.parse_args(argv)
    fwds = [int(x) for x in a.fwd.split(",")]

    store = load_store()
    idx_snaps = [s for s in ((store.get(IDX) or {}).get("snaps") or [])
                 if s.get("date") and s.get("close")]
    if not idx_snaps:
        print("缺少上证指数数据（%s）" % IDX)
        return 1
    idx_close = [float(s["close"]) for s in idx_snaps]
    idx_date = {s["date"]: i for i, s in enumerate(idx_snaps)}
    n_idx = len(idx_close)
    ma20 = [None] * n_idx
    for i in range(19, n_idx):
        ma20[i] = sum(idx_close[i - 19: i + 1]) / 20.0
    chg5 = [None] * n_idx
    for i in range(5, n_idx):
        chg5[i] = idx_close[i] / idx_close[i - 5] - 1

    # ── 采样 ──
    rows = []          # (date, code, ratio, peak, period, pos60, low, trend, reg5, fwd...)
    for code, obj in store.items():
        if code == IDX:
            continue
        snaps = [s for s in (obj.get("snaps") or []) if s.get("date") and s.get("close")]
        if len(snaps) < 300:
            continue
        closes = np.array([float(s["close"]) for s in snaps])
        cache = {}
        for t in range(250, len(snaps) - max(fwds), a.step):
            d = snaps[t]["date"]
            if d < a.start:
                continue
            j = idx_date.get(d)
            if j is None or ma20[j] is None or chg5[j] is None:
                continue
            if t % (a.step * 2) == 0 or t not in cache:
                cache[t] = _fft_cycle(closes[t - 249: t + 1])
            cyc = cache.get(t)
            if cyc is None:
                continue
            pos = _pos60(snaps, t)
            if pos is None:
                continue
            hi60 = max((s.get("high") or s.get("close") or 0) for s in snaps[t - 59: t + 1])
            c0 = closes[t]
            dist60 = (c0 / hi60 - 1) if hi60 > 0 else 0.0
            low = pos <= 0.45 and dist60 <= -0.20
            trend = "up" if idx_close[j] > ma20[j] else "down"
            g5 = chg5[j]
            reg5 = "强势" if g5 >= 0.02 else ("跌透" if g5 <= -0.04 else "中性")
            fws = []
            for k in fwds:
                fws.append(float(closes[t + k] / c0 - 1) if c0 > 0 else None)
            rows.append({
                "date": d, "code": code,
                "ratio": cyc[0], "peak": cyc[1], "period": cyc[2],
                "pos60": pos, "low": low, "trend": trend, "reg5": reg5,
                "fwd": fws,
            })
    if not rows:
        print("样本为空（检查 --start / kline_store）")
        return 1

    def _stat(xs):
        xs = [x for x in xs if x is not None]
        if not xs:
            return (0, None, None)
        win = sum(1 for x in xs if x > 0) / len(xs) * 100
        return (len(xs), sum(xs) / len(xs) * 100, win)

    print("=" * 78)
    print("样本 %d 个（%s 起，step=%d，前向 %s 日）" % (
        len(rows), a.start, a.step, "/".join(map(str, fwds))))
    print("=" * 78)

    # ── Part A：周期性分档 ──
    ratios = sorted(r["ratio"] for r in rows)
    cuts = [ratios[int(len(ratios) * q)] for q in (0.2, 0.4, 0.6, 0.8)]
    def bucket(v):
        for i, c in enumerate(cuts):
            if v <= c:
                return i
        return len(cuts)
    print("\n[Part A] 周期性强度（FFT 20~120 日频段能量占比）分档 → 前向收益")
    print("  档     样本   低位数  fwd%s均值%% 胜率%%" % fwds[0])
    a_out = []
    for b in range(5):
        sub = [r for r in rows if bucket(r["ratio"]) == b]
        if not sub:
            continue
        n, avg, win = _stat([r["fwd"][0] for r in sub])
        n2, avg2, win2 = _stat([r["fwd"][1] for r in sub]) if len(fwds) > 1 else (0, None, None)
        nl = sum(1 for r in sub if r["low"])
        print("  Q%d   %6d  %6d  %+7.2f  %5.1f   | fwd%s %+7.2f 胜%5.1f" % (
            b + 1, n, nl, avg or 0, win or 0, fwds[-1], avg2 or 0, win2 or 0))
        # 低位子集
        lowsub = [r for r in sub if r["low"]]
        n3, avg3, win3 = _stat([r["fwd"][0] for r in lowsub])
        a_out.append({"bucket": "Q%d" % (b + 1), "n": n, "avg": avg, "win": win,
                      "n_low": n3, "avg_low": avg3, "win_low": win3,
                      "avg_last": avg2, "win_last": win2})

    print("\n[Part A2] 只看「低位信号」（pos60≤0.45 且 距60高≤-20%）里的周期强度")
    for item in a_out:
        if item["n_low"]:
            print("  %s  n=%5d  fwd%s 均%+.2f%% 胜%.1f%%" % (
                item["bucket"], item["n_low"], fwds[0],
                item["avg_low"] or 0, item["win_low"] or 0))

    # ── Part B：指数 regime × 低位信号 ──
    print("\n[Part B] 上证 regime 叠加「低位信号」→ 前向收益")
    print("  近5日   趋势   样本   fwd%s均值%%  胜率%%   fwd%s均值%%  胜率%%" % (
        fwds[0], fwds[-1]))
    b_out = []
    for reg in ("跌透", "中性", "强势"):
        for tr in ("up", "down"):
            sub = [r for r in rows if r["low"] and r["reg5"] == reg and r["trend"] == tr]
            if not sub:
                continue
            n, avg, win = _stat([r["fwd"][0] for r in sub])
            n2, avg2, win2 = _stat([r["fwd"][-1] for r in sub])
            print("  %-5s %-5s %6d  %+8.2f  %6.1f   %+8.2f  %6.1f" % (
                reg, tr, n, avg or 0, win or 0, avg2 or 0, win2 or 0))
            b_out.append({"reg5": reg, "trend": tr, "n": n,
                          "avg": avg, "win": win, "avg_last": avg2, "win_last": win2})

    # 全样本基线（所有票所有采样，非低位）
    n0, avg0, win0 = _stat([r["fwd"][0] for r in rows])
    n1, avg1, win1 = _stat([r["fwd"][-1] for r in rows])
    print("\n  基线（全样本）：n=%d fwd%s 均%+.2f%% 胜%.1f%% ｜ fwd%s 均%+.2f%% 胜%.1f%%" % (
        n0, fwds[0], avg0 or 0, win0 or 0, fwds[-1], avg1 or 0, win1 or 0))

    payload = {"start": a.start, "step": a.step, "n": len(rows),
               "baseline": {"n": n0, "avg": avg0, "win": win0,
                            "avg_last": avg1, "win_last": win1},
               "cycle": a_out, "regime": b_out}
    try:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print("\n已写 %s" % OUT)
    except OSError as e:
        print("写盘失败: %r" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
