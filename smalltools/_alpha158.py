# -*- coding: utf-8 -*-
"""Alpha158 因子引擎（纯 pandas 复算，出处：Qlib）

**出处（务必保留，便于与 Qlib 对照）**
- 因子清单与表达式：microsoft/qlib → `qlib/contrib/data/loader.py :: Alpha158DL.get_feature_config()`
- 实现口径（rolling 运算定义）：`qlib/contrib/data/handler.py :: Alpha158`
- 命名：**完全沿用 Qlib 原名**（KMID / KLEN / ROC5 / RANK20 / WVMA60 …），不中文化，
  这样查 Qlib 文档/论文时可以直接对上号。

**为什么自己写一遍而不是 import qlib**
本机装的 `qlib 0.0.2.dev20` 是 Q-Engineering 的同名包（`pip show qlib` →
Summary: "A Q Library for Data Scientist"），**不是微软 Qlib**（微软包名是 `pyqlib`），
没有 `qlib.contrib`。而且 Qlib 需要它自己的 bin 数据格式，我们只有 `data/kline_store.json`
（未复权日线）。所以这里只借 Qlib 的**因子定义**，用 pandas 在自家数据上复算。

**与 Qlib 的已知差异（结论解读时必须知道）**
1. Qlib 用 `vwap` 字段；kline_store 没有 amount → `VWAP0` 用 (high+low+close)/3 近似。
2. Qlib 的 bin 数据是复权后的，kline_store 是**未复权** → 除权日会出现假跳空，
   算 IC 前建议用 `drop_split_days()` 剔除 |单日涨跌| > 25% 的样本点。
3. `STD/VSTD/WVMA` 用总体标准差（ddof=0，与 Qlib 的 numpy std 一致）。
4. `RANK/IMAX/IMIN` 用 rolling.apply 逐窗口算，712 只 × 4024 天全量约需数分钟。

用法：
    from _alpha158 import compute, factor_names
    feats = compute(df)          # df 需含 open/high/low/close/volume（date 可作 index）
    names = factor_names()       # 158 个，Qlib 顺序
"""
import numpy as np
import pandas as pd

# Qlib Alpha158 的滚动窗口（默认集合，与 Alpha158DL 一致）
WINDOWS = (5, 10, 20, 30, 60)

# K 线形态类（9 个，无窗口）
KBAR = ("KMID", "KLEN", "KMID2", "KUP", "KUP2", "KLOW", "KLOW2", "KSFT", "KSFT2")
# 价格位置类（4 个，无窗口）
PRICE = ("OPEN0", "HIGH0", "LOW0", "VWAP0")
# 滚动类（29 个 × 5 窗口 = 145 个；9+4+145 = 158）
ROLLING = ("ROC", "MA", "STD", "BETA", "RSQR", "RESI", "MAX", "MIN",
           "QTLU", "QTLD", "RANK", "RSV", "IMAX", "IMIN", "IMXD",
           "CORR", "CORD", "CNTP", "CNTN", "CNTD", "SUMP", "SUMN", "SUMD",
           "VMA", "VSTD", "WVMA", "VSUMP", "VSUMN", "VSUMD")

_EPS = 1e-12


def factor_names(windows=WINDOWS):
    """158 个因子名（Qlib Alpha158 顺序：kbar → price → rolling×window）。"""
    out = list(KBAR) + list(PRICE)
    for w in windows:
        out += ["%s%d" % (n, w) for n in ROLLING]
    return out


def to_frame(snaps):
    """kline_store 的 snaps 列表 → DataFrame（index=date，数值列）。"""
    if not snaps:
        return pd.DataFrame()
    df = pd.DataFrame(snaps)
    for c in ("open", "high", "low", "close", "volume"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    if "amount" in df.columns:
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])
    if "date" in df.columns:
        df = df.sort_values("date").reset_index(drop=True)
    return df


def drop_split_days(df, thr=0.25):
    """剔除疑似除权/数据毛刺日（未复权数据的假跳空，Qlib 侧因用复权 bin 不存在此问题）。

    只把该日收益置 NaN（不删行，保持窗口连续），后续 IC 计算自然跳过。
    """
    df = df.copy()
    ret = df["close"] / df["close"].shift(1) - 1.0
    bad = ret.abs() > thr
    if "changePct" in df.columns:
        cp = pd.to_numeric(df["changePct"], errors="coerce") / 100.0
        bad = bad | (cp.abs() > thr)
    if bad.any():
        for c in ("open", "high", "low", "close"):
            df.loc[bad, c] = np.nan
        df[["open", "high", "low", "close"]] = df[["open", "high", "low", "close"]].ffill()
    return df


def _rolling_ols(y, d, idx):
    """rolling OLS（y ~ 1 + t，t=1..d）→ (slope, rsquare, residual_last)。

    与 Qlib 的 Slope/Rsquare/Resi 算子等价（Qlib: qlib/data/ops.py）。
    用滚动和一次性算出，比 rolling.apply 快两个量级。
    """
    n = float(d)
    sx = n * (n + 1) / 2.0
    sxx = n * (n + 1) * (2 * n + 1) / 6.0
    sy = y.rolling(d, min_periods=d).sum()
    syy = (y * y).rolling(d, min_periods=d).sum()
    sxy_abs = (y * idx).rolling(d, min_periods=d).sum()
    # Σ_{k=0..d-1} y[i-k]*k = idx*sy - Σ(y*idx)；窗口内 t = d-k
    sxy = n * sy - (idx * sy - sxy_abs)
    den = n * sxx - sx * sx
    slope = (n * sxy - sx * sy) / den
    den_y = (n * syy - sy * sy).replace(0, np.nan)
    rsq = ((n * sxy - sx * sy) ** 2) / (den * den_y)
    a = (sy - slope * sx) / n
    resi = y - (a + slope * n)
    return slope, rsq, resi


def _roll_corr(x, y, d):
    """rolling 皮尔逊相关（总体口径，与 Qlib Corr 算子一致）。"""
    n = float(d)
    sx = x.rolling(d, min_periods=d).sum()
    sy = y.rolling(d, min_periods=d).sum()
    sxy = (x * y).rolling(d, min_periods=d).sum()
    sxx = (x * x).rolling(d, min_periods=d).sum()
    syy = (y * y).rolling(d, min_periods=d).sum()
    cov = sxy - sx * sy / n
    vx = (sxx - sx * sx / n).replace(0, np.nan)
    vy = (syy - sy * sy / n).replace(0, np.nan)
    return cov / np.sqrt(vx * vy)


def _win(arr, d):
    """滑窗视图（len(arr)-d+1, d），用于向量化 Rank/IdxMax/IdxMin（比 rolling.apply 快 ~50x）。"""
    a = np.asarray(arr, dtype=float)
    if len(a) < d:
        return None
    return np.lib.stride_tricks.sliding_window_view(a, d)


def _pad_front(vals, n, d):
    out = np.full(n, np.nan)
    if vals is not None and len(vals):
        out[d - 1:] = vals
    return out


def _roll_pct_rank(arr, d):
    """Qlib Rank：当前值在窗口内的分位（(小于它的个数)/(d-1)）。"""
    w = _win(arr, d)
    if w is None:
        return np.full(len(arr), np.nan)
    last = w[:, -1:]
    bad = np.isnan(last[:, 0])
    vals = (w[:, :-1] < last).sum(axis=1) / float(max(d - 1, 1))
    vals = np.where(bad, np.nan, vals)
    return _pad_front(vals, len(arr), d)


def _roll_idxmax(arr, d):
    w = _win(arr, d)
    if w is None:
        return np.full(len(arr), np.nan)
    vals = (np.nanargmax(w, axis=1) + 1.0) / float(d)
    return _pad_front(vals, len(arr), d)


def _roll_idxmin(arr, d):
    w = _win(arr, d)
    if w is None:
        return np.full(len(arr), np.nan)
    vals = (np.nanargmin(w, axis=1) + 1.0) / float(d)
    return _pad_front(vals, len(arr), d)


def compute(df, windows=WINDOWS):
    """输入 DataFrame(open/high/low/close/volume) → 158 列因子 DataFrame（同 index）。

    所有因子**只在窗口完整时有值**（min_periods=d），不做填充。
    """
    if df is None or len(df) < max(windows) + 1:
        return pd.DataFrame(index=df.index if df is not None else None)
    o = df["open"].astype(float)
    h = df["high"].astype(float)
    l = df["low"].astype(float)
    c = df["close"].astype(float)
    v = df["volume"].astype(float)
    if "amount" in df.columns:
        vwap = (df["amount"].astype(float) / v.replace(0, np.nan)).fillna((h + l + c) / 3.0)
    else:
        vwap = (h + l + c) / 3.0

    idx = pd.Series(np.arange(len(df), dtype=float), index=df.index)
    out = {}

    # ── ① K 线形态（KBAR，9 个）────────────────────────────────────────────
    gap = (h - l).replace(0, np.nan)
    up = np.maximum(o, c)     # Qlib: Greater($open, $close)
    dn = np.minimum(o, c)     # Qlib: Less($open, $close)
    out["KMID"] = (c - o) / o
    out["KLEN"] = (h - l) / o
    out["KMID2"] = (c - o) / gap
    out["KUP"] = (h - up) / o
    out["KUP2"] = (h - up) / gap
    out["KLOW"] = (dn - l) / o
    out["KLOW2"] = (dn - l) / gap
    out["KSFT"] = (2 * c - h - l) / o
    out["KSFT2"] = (2 * c - h - l) / gap

    # ── ② 价格位置（PRICE，4 个）──────────────────────────────────────────
    out["OPEN0"] = o / c
    out["HIGH0"] = h / c
    out["LOW0"] = l / c
    out["VWAP0"] = vwap / c

    # ── ③ 滚动类（ROLLING × WINDOWS，145 个）──────────────────────────────
    logv = np.log(v + 1.0)
    ret1 = c / c.shift(1)
    logv_ret = np.log(v / v.shift(1) + 1.0)
    diff = c - c.shift(1)
    pos = diff.clip(lower=0)
    neg = (-diff).clip(lower=0)
    for d in windows:
        r_c = c.rolling(d, min_periods=d)
        r_h = h.rolling(d, min_periods=d)
        r_l = l.rolling(d, min_periods=d)
        r_v = v.rolling(d, min_periods=d)
        out["ROC%d" % d] = c.shift(d) / c
        out["MA%d" % d] = r_c.mean() / c
        out["STD%d" % d] = r_c.std(ddof=0) / c
        slope, rsq, resi = _rolling_ols(c, d, idx)
        out["BETA%d" % d] = slope / c
        out["RSQR%d" % d] = rsq
        out["RESI%d" % d] = resi / c
        out["MAX%d" % d] = r_h.max() / c
        out["MIN%d" % d] = r_l.min() / c
        out["QTLU%d" % d] = r_c.quantile(0.8) / c
        out["QTLD%d" % d] = r_c.quantile(0.2) / c
        out["RANK%d" % d] = _roll_pct_rank(c.to_numpy(), d)
        out["RSV%d" % d] = (c - r_l.min()) / (r_h.max() - r_l.min()).replace(0, np.nan)
        out["IMAX%d" % d] = _roll_idxmax(h.to_numpy(), d)
        out["IMIN%d" % d] = _roll_idxmin(l.to_numpy(), d)
        out["IMXD%d" % d] = out["IMAX%d" % d] - out["IMIN%d" % d]
        out["CORR%d" % d] = _roll_corr(c, logv, d)
        out["CORD%d" % d] = _roll_corr(ret1, logv_ret, d)
        up_mv = (c > c.shift(1)).astype(float)
        dn_mv = (c < c.shift(1)).astype(float)
        out["CNTP%d" % d] = up_mv.rolling(d, min_periods=d).mean()
        out["CNTN%d" % d] = dn_mv.rolling(d, min_periods=d).mean()
        out["CNTD%d" % d] = out["CNTP%d" % d] - out["CNTN%d" % d]
        absum = diff.abs().rolling(d, min_periods=d).sum() + _EPS
        out["SUMP%d" % d] = pos.rolling(d, min_periods=d).sum() / absum
        out["SUMN%d" % d] = neg.rolling(d, min_periods=d).sum() / absum
        out["SUMD%d" % d] = out["SUMP%d" % d] - out["SUMN%d" % d]
        out["VMA%d" % d] = r_v.mean() / (v + _EPS)
        out["VSTD%d" % d] = r_v.std(ddof=0) / (v + _EPS)
        wv = (ret1 - 1.0).abs() * v
        out["WVMA%d" % d] = (wv.rolling(d, min_periods=d).std(ddof=0)
                             / (wv.rolling(d, min_periods=d).mean() + _EPS))
        vabsum = (diff.abs() * v).rolling(d, min_periods=d).sum() + _EPS
        out["VSUMP%d" % d] = (pos * v).rolling(d, min_periods=d).sum() / vabsum
        out["VSUMN%d" % d] = (neg * v).rolling(d, min_periods=d).sum() / vabsum
        out["VSUMD%d" % d] = out["VSUMP%d" % d] - out["VSUMN%d" % d]

    feats = pd.DataFrame(out, index=df.index)
    # 极端值截断（Qlib handler 外部会做 CSRankNorm/CSZScoreNorm，坐标轴一致）
    return feats.replace([np.inf, -np.inf], np.nan).clip(-1e6, 1e6)


def forward_return(close, n=5, drop_split_thr=0.25):
    """标签：Ref($close, -n)/$close - 1（与 Qlib 标签表达式同口径）。

    drop_split_thr：窗口内出现疑似除权假跳空（|日涨跌|>thr）则置 NaN，避免污染 IC。
    """
    close = pd.Series(close).astype(float)
    fwd = close.shift(-n) / close - 1.0
    if drop_split_thr:
        ret = close / close.shift(1) - 1.0
        bf = (ret.abs() > drop_split_thr).astype(float)   # 1=该日疑似除权/毛刺
        mask = bf.copy()
        for k in range(1, n + 1):
            mask = mask + bf.shift(-k).fillna(0.0)        # 前向窗口内只要有一天跳空就置 NaN
        fwd = fwd.where(mask == 0)
    return fwd


def is_stock(code):
    """kline_store 里混了指数（sh000xxx / sz399xxx）；因子研究只用个股。"""
    c = str(code).lower()
    return (c.startswith(("sh60", "sh68", "sz00", "sz30", "bj"))) and not c.startswith(("sz399",))


if __name__ == "__main__":
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from _kline_store import load_store

    store = load_store()
    code = "sh600141"
    df = to_frame((store.get(code) or {}).get("snaps") or [])
    feats = compute(df)
    names = factor_names()
    print("股票: %s %s  行数=%d" % (code, (store.get(code) or {}).get("name"), len(df)))
    print("因子数: %d（期望 158）" % len(feats.columns))
    print("名字一致: %s" % (list(feats.columns) == names))
    tail = feats.iloc[-1].dropna()
    print("末行有效因子: %d / %d" % (len(tail), len(feats.columns)))
    print(tail.head(10).round(4).to_string())
