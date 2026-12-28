# -*- coding: utf-8 -*-
"""布林极限（Bollinger %B）与布林带宽因子
=========================================
%B（布林极限）= (Close - Lower) / (Upper - Lower)
    0 → 贴下轨；0.5 → 中轨；1 → 贴上轨；<0 → 跌破下轨；>1 → 突破上轨
BandWidth（带宽）= (Upper - Lower) / Middle
    低 → 布林收口（挤压，能量积蓄）；高 → 布林开口（趋势展开）

用法：
    from _bollinger_limit import bollinger
    b = bollinger(close, n=20, k=2.0)
    b["pctB"], b["bw"], b["mid"], b["up"], b["dn"]

常见策略含义：
  · %B < 0 → 超卖（均值回归买点候选）
  · %B > 1 → 超买（趋势中可能是强势信号，震荡中则是卖点）
  · 带宽低位 + 价格突破中轨 → 挤压突破（经典布林带策略）
"""
import numpy as np


def rolling_mean(x, w):
    """简单移动平均（因果，前 w-1 根 NaN）。"""
    x = np.asarray(x, dtype=float)
    n = x.size
    out = np.full(n, np.nan)
    if n < w:
        return out
    c = np.cumsum(np.insert(x, 0, 0.0))
    out[w - 1:] = (c[w:] - c[:-w]) / w
    return out


def rolling_std(x, w):
    """滚动总体标准差（因果）。"""
    x = np.asarray(x, dtype=float)
    n = x.size
    out = np.full(n, np.nan)
    for t in range(w - 1, n):
        out[t] = x[t - w + 1:t + 1].std()
    return out


def bollinger(close, n=20, k=2.0):
    """布林带三轨 + %B + 带宽。返回 dict（全部等长，前 n-1 根 NaN）。"""
    close = np.asarray(close, dtype=float)
    mid = rolling_mean(close, n)
    sd = rolling_std(close, n)
    up = mid + k * sd
    dn = mid - k * sd
    span = up - dn
    with np.errstate(invalid="ignore", divide="ignore"):
        pctb = np.where(span > 1e-12, (close - dn) / span, np.nan)
        bw = np.where(mid > 1e-12, span / mid, np.nan)
    return dict(mid=mid, up=up, dn=dn, pctb=pctb, bw=bw)


if __name__ == "__main__":
    rng = np.random.default_rng(3)
    x = 10 + np.sin(np.arange(200) * 2 * np.pi / 40) + 0.2 * rng.standard_normal(200)
    b = bollinger(x, 20, 2.0)
    print(f"%B  P10/P50/P90 = {np.nanpercentile(b['pctb'], [10, 50, 90]).round(3)}")
    print(f"带宽 P10/P50/P90 = {np.nanpercentile(b['bw'], [10, 50, 90]).round(4)}")
