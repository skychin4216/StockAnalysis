# -*- coding: utf-8 -*-
"""MACD 绿区过滤 A/B 回测（2026-12-17 用户问题：不选 MACD 绿区能否提高盈亏比）。

口径：
  · MACD 绿区 = HIST=(DIF−DEA)×2 < 0（vnpy/本机 indicators.macd 同口径）；
  · 入场样本 = 全池每只票最近 N 根的**每个交易日**（近似"任意选股信号"的候选分布），
    再按「入场日 MACD 状态」分两组：绿区(hist<0) vs 红区(hist>=0)；
  · 前向收益：收盘买入，持有 5/10/20 日，另给 −5% 止损口径；
  · 对比指标：样本数 n / 胜率 win / 均值 mean / **盈亏比 PF**（总盈利÷总亏损）；
  · 关键：**盈亏比**才是用户问的——绿区组的 PF 若显著低于红区组，则"绿区不选"提高 PF。

另做「按周期间隔抽样」（每 5 日取 1 个信号）避免日度样本高度重叠，作为稳健性对照。

无未来函数：只用入场日及之前的 close 算 MACD，前向收益用之后的数据。

用法：
    python smalltools/bt/macd_green_filter_bt.py --hold 5
    python smalltools/bt/macd_green_filter_bt.py --hold 10 --bars 400
输出：控制台表格 + data/stats/macd_green_filter_bt.json
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

from signals.indicators import macd as _macd  # noqa: E402

STORE = os.path.join(ROOT, "data", "kline_store.json")
OUT = os.path.join(ROOT, "data", "stats", "macd_green_filter_bt.json")


def _clean(snaps):
    out, prev = [], None
    for s in snaps:
        c = float(s.get("close") or 0)
        if c <= 0:
            prev = None
            continue
        if prev and prev > 0 and abs(c / prev - 1.0) > 0.21:
            prev = None
            continue
        out.append(c)
        prev = c
    return out


def _fwd(closes, i, hold, stop):
    if i + 1 >= len(closes):
        return None
    entry = closes[i]
    end = min(i + hold, len(closes) - 1)
    seg = closes[i + 1:end + 1]
    if not seg:
        return None
    if stop > 0 and min(seg) <= entry * (1 - stop):
        return -stop * 100.0
    return (closes[end] / entry - 1.0) * 100.0


def _stat(vals):
    n = len(vals)
    if not n:
        return {"n": 0, "win": 0.0, "mean": 0.0, "pf": 0.0}
    win = sum(1 for v in vals if v > 0)
    gain = sum(v for v in vals if v > 0)
    loss = -sum(v for v in vals if v < 0)
    return {"n": n, "win": round(100.0 * win / n, 1),
            "mean": round(sum(vals) / n, 3),
            "pf": round(gain / loss, 2) if loss > 0 else 0.0}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bars", type=int, default=250)
    ap.add_argument("--hold", type=int, default=5)
    ap.add_argument("--stop", type=float, default=0.05, help="止损比例，0=不止损")
    ap.add_argument("--step", type=int, default=5, help="抽样间隔（5=每5日1信号，降低重叠）")
    ap.add_argument("--store", default=STORE)
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args(argv)

    with open(a.store, encoding="utf-8") as f:
        store = json.load(f)

    green, red = [], []       # 按入场日 MACD 状态分组
    codes_n = 0
    for code, v in store.items():
        snaps = v.get("snaps") or []
        closes = _clean(snaps)
        if len(closes) < 60:
            continue
        closes = closes[-a.bars:]
        dif, dea, hist = _macd(closes)
        codes_n += 1
        for i in range(40, len(closes) - a.hold):
            if i % a.step != 0:
                continue
            r = _fwd(closes, i, a.hold, a.stop)
            if r is None:
                continue
            (green if hist[i] < 0 else red).append(r)

    sg, sr = _stat(green), _stat(red)
    # 过滤后组合：剔除绿区，只剩红区 → 就是 sr；给出相对提升
    delta = {
        "pf_gain_pp": round(sr["pf"] - sg["pf"], 3),
        "win_gain_pp": round(sr["win"] - sg["win"], 1),
        "mean_gain_pp": round(sr["mean"] - sg["mean"], 3),
    }
    out = {
        "desc": "MACD绿区(HIST<0)过滤A/B；绿区=剔除对象，红区=保留对象",
        "params": {"bars": a.bars, "hold": a.hold, "stop": a.stop,
                   "step": a.step, "codes": codes_n},
        "green_excluded": sg, "red_kept": sr, "filter_delta": delta,
        "conclusion": (
            "剔绿区提高盈亏比(PF)" if delta["pf_gain_pp"] > 0.3
            else "剔绿区降低盈亏比(PF)" if delta["pf_gain_pp"] < -0.3
            else "剔绿区对盈亏比影响不显著(±0.3内)")
    }
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print("=== MACD 绿区过滤 A/B（hold=%d, stop=%.0f%%, step=%d, %d只）===" % (
        a.hold, a.stop * 100, a.step, codes_n))
    print("  绿区(剔除): n=%d 胜%.1f%% 均%+.2f%% PF=%.2f" % (
        sg["n"], sg["win"], sg["mean"], sg["pf"]))
    print("  红区(保留): n=%d 胜%.1f%% 均%+.2f%% PF=%.2f" % (
        sr["n"], sr["win"], sr["mean"], sr["pf"]))
    print("  Δ PF=%+.2f  胜率%+.1fpp  均值%+.2fpp" % (
        delta["pf_gain_pp"], delta["win_gain_pp"], delta["mean_gain_pp"]))
    print("  结论:", out["conclusion"])
    print("  落盘:", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
