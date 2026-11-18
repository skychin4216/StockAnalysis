# -*- coding: utf-8 -*-
"""因子综合打分回溯：复刻 APK FactorInsightFragment 的 12 因子打分（近250日分位 -> -1/0/+1），
看综合打分高低对未来 5/10/20 日收益是否有区分度。
口径与 app 完全一致（judge 阈值、近250日分位、<80根跳过）。
依赖 turnoverRate 的「换手均值」因子 kline_store 无该字段 -> 跳过（仅影响单因子，已注明）。
用法：python smalltools/_records/_factor_score_bt.py
"""
import os, sys, json, warnings
import numpy as np
warnings.filterwarnings("ignore", category=RuntimeWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def mom(c, n):
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    den = c[:-n]
    with np.errstate(divide="ignore", invalid="ignore"):
        r = (c[n:] / den - 1.0) * 100.0
    r[den == 0] = np.nan
    out[n:] = r
    return out


def volatility(c, n):
    out = np.full(len(c), np.nan)
    if len(c) < n + 1:
        return out
    r = np.zeros(len(c))
    r[1:] = c[1:] / c[:-1] - 1.0
    r = np.where(np.isfinite(r), r, 0.0)
    from numpy.lib.stride_tricks import sliding_window_view
    w = sliding_window_view(r, n)
    sd = np.nanstd(w, axis=1)
    out[n - 1:] = sd * 100.0
    return out


def vol_ratio(v):
    out = np.full(len(v), np.nan)
    if len(v) < 20:
        return out
    from numpy.lib.stride_tricks import sliding_window_view
    a5 = sliding_window_view(v, 5).mean(axis=1)    # index 4..len-1
    b20 = sliding_window_view(v, 20).mean(axis=1)  # index 19..len-1
    out[19:] = np.where(b20 > 0, a5[15:] / b20, np.nan)
    return out


def rsi(c, n):
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    gains = np.where(c[1:] > c[:-1], c[1:] - c[:-1], 0.0)
    loss = np.where(c[1:] < c[:-1], c[:-1] - c[1:], 0.0)
    gains = np.concatenate([[0.0], gains])
    loss = np.concatenate([[0.0], loss])
    ag = gains[:n].mean()
    al = loss[:n].mean()
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n + 1, len(c)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + loss[i]) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def ma(x, n):
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    from numpy.lib.stride_tricks import sliding_window_view
    out[n - 1:] = sliding_window_view(x, n).mean(axis=1)
    return out


def ma_dev(c, n):
    m = ma(c, n)
    return np.where((m != 0) & ~np.isnan(m), (c / m - 1.0) * 100.0, np.nan)


def dist_high(c, h, n):
    out = np.full(len(c), np.nan)
    if len(c) < n:
        return out
    from numpy.lib.stride_tricks import sliding_window_view
    hi = sliding_window_view(h, n).max(axis=1)
    out[n - 1:] = np.where(hi > 0, (c[n - 1:] / hi - 1.0) * 100.0, np.nan)
    return out


def amp20(h, l, c):
    N = 20
    out = np.full(len(c), np.nan)
    if len(c) < N:
        return out
    from numpy.lib.stride_tricks import sliding_window_view
    hh = sliding_window_view(h, N)
    ll = sliding_window_view(l, N)
    cc = sliding_window_view(c, N)
    amps = np.where(cc > 0, (hh - ll) / cc * 100.0, np.nan)
    out[N - 1:] = np.nanmedian(amps, axis=1)
    return out


# (名称, 计算函数)；换手均值依赖 turnoverRate（kline_store 无）-> 跳过
FACTORS = [
    ("动量5", lambda c, h, l, v: mom(c, 5)),
    ("动量20", lambda c, h, l, v: mom(c, 20)),
    ("动量60", lambda c, h, l, v: mom(c, 60)),
    ("反转20", lambda c, h, l, v: -mom(c, 20)),
    ("波动20", lambda c, h, l, v: volatility(c, 20)),
    ("量比5/20", lambda c, h, l, v: vol_ratio(v)),
    ("RSI6", lambda c, h, l, v: rsi(c, 6)),
    ("MA20乖离", lambda c, h, l, v: ma_dev(c, 20)),
    ("距60日高", lambda c, h, l, v: dist_high(c, h, 60)),
    ("距250日高", lambda c, h, l, v: dist_high(c, h, 250)),
    ("振幅20", lambda c, h, l, v: amp20(h, l, c)),
    ("换手均值", None),
]


def judge(name, pct):
    if name in ("动量5", "动量20", "动量60"):
        if pct >= 95: return 0
        if pct >= 80: return 1
        if pct <= 20: return -1
        return 0
    if name == "反转20":
        if pct <= 20: return 1
        if pct <= 40: return 0
        return -1
    if name == "波动20": return 0
    if name == "量比5/20":
        if pct >= 90: return 0
        if pct >= 70: return 1
        if pct <= 20: return -1
        return 0
    if name == "RSI6":
        if pct >= 90: return -1
        if pct <= 10: return 1
        return 0
    if name == "MA20乖离":
        if pct <= 20: return 1
        if pct >= 90: return -1
        return 0
    if name in ("距60日高", "距250日高"):
        return 1 if pct >= 90 else 0
    if name == "振幅20": return 0
    if name == "换手均值": return 1 if pct >= 70 else 0
    return 0


def pct_of(factor, t):
    cur = factor[t]
    if np.isnan(cur):
        return None
    win = factor[t - 249:t + 1]
    valid = win[~np.isnan(win)]
    if valid.size < 30:
        return None
    return float((valid <= cur).mean() * 100.0)


TIERS = [
    (">=6", lambda s: s >= 6),
    ("3~5", lambda s: 3 <= s <= 5),
    ("1~2", lambda s: 1 <= s <= 2),
    ("0", lambda s: s == 0),
    ("-2~-1", lambda s: -2 <= s <= -1),
    ("-5~-3", lambda s: -5 <= s <= -3),
    ("<=-6", lambda s: s <= -6),
]


def main():
    import _kline_store as KS
    store = KS.load_store() or {}
    recs = []  # (score, f5, f10, f20)
    nstock = 0
    for code, meta in store.items():
        snaps = meta.get("snaps")
        if not snaps or len(snaps) < 300:
            continue
        try:
            dates = [str(s.get("date")) for s in snaps]
            close = np.array([float(s.get("close") or "nan") for s in snaps])
            high = np.array([float(s.get("high") or "nan") for s in snaps])
            low = np.array([float(s.get("low") or "nan") for s in snaps])
            vol = np.array([float(s.get("volume") or 0) for s in snaps])
        except Exception:  # noqa: BLE001
            continue
        if np.isnan(close).any():
            continue
        nstock += 1
        fac = {name: fn(close, high, low, vol) for name, fn in FACTORS if fn}
        # 前瞻收益：fwdN[t] = close[t+N]/close[t]-1，落在 0..len-N-1
        fwd5 = np.full(len(close), np.nan)
        fwd10 = np.full(len(close), np.nan)
        fwd20 = np.full(len(close), np.nan)
        if len(close) > 5:
            fwd5[:len(close) - 5] = close[5:] / close[:-5] - 1
        if len(close) > 10:
            fwd10[:len(close) - 10] = close[10:] / close[:-10] - 1
        if len(close) > 20:
            fwd20[:len(close) - 20] = close[20:] / close[:-20] - 1
        last_m = None
        for t in range(250, len(snaps)):
            m = dates[t][:7]
            if m == last_m:
                continue
            last_m = m
            sc = 0
            ok = True
            for name, fn in FACTORS:
                if fn is None:
                    continue
                p = pct_of(fac[name], t)
                if p is None:
                    ok = False
                    break
                sc += judge(name, p)
            if not ok:
                continue
            if t + 20 >= len(snaps):
                continue
            recs.append((sc, fwd5[t], fwd10[t], fwd20[t]))
    print("股票数=%d 样本数=%d" % (nstock, len(recs)))
    print("%-8s %9s %9s %9s %9s %9s" % ("档位", "n", "fwd5均", "fwd10均", "fwd20均", "fwd20胜率"))
    for label, pred in TIERS:
        sub = [r for r in recs if pred(r[0])]
        if not sub:
            print("%-8s %9s %9s %9s %9s %9s" % (label, 0, "-", "-", "-", "-"))
            continue
        n = len(sub)
        a5 = np.nanmean([r[1] for r in sub]) * 100
        a10 = np.nanmean([r[2] for r in sub]) * 100
        a20 = np.nanmean([r[3] for r in sub]) * 100
        w20 = np.nanmean([1.0 if r[3] > 0 else 0.0 for r in sub]) * 100
        print("%-8s %9d %8.2f%% %8.2f%% %8.2f%% %8.1f%%" % (label, n, a5, a10, a20, w20))


if __name__ == "__main__":
    main()
