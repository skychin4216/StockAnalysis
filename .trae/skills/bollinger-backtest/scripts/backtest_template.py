# -*- coding: utf-8 -*-
"""布林极限策略回测模板（复制到 %TEMP% 后改 STRATS 字典即可）。
口径：日线、t 收盘信号 → t+1 开盘成交、单边 0.08%、只做多、START=N+150。
用法：
    1. 复制本文件到 %TEMP%\boll_xxx.py
    2. 在 STRATS 字典里加你的策略函数
    3. python %TEMP%\boll_xxx.py
    4. 对最优策略跑 random_test() 判断显著性
"""
import sys
import numpy as np

sys.path.insert(0, r"d:\Stock\StockAnalysis\smalltools")
from _chanlun_engine import load_klines
from _bollinger_limit import bollinger

POOL = [("sh600176", "中国巨石"), ("sh600141", "兴发集团"), ("sh600206", "有研新材"),
        ("sh600460", "士兰微"), ("sh600011", "华能国际"), ("sh601088", "中国神华"),
        ("sh603683", "晶华新材"), ("sh513310", "ETF513310")]
N, K = 20, 2.0
FEE = 0.0008
FW = 10
START = N + 150


# ── 工具函数（不要改）──────────────────────────────────────────
def rolling_mean_nan(x, w):
    """滚动均值；NaN 只出现在开头，切掉后 cumsum。"""
    x = np.asarray(x, float); n = x.size
    out = np.full(n, np.nan)
    if not np.isfinite(x).any():
        return out
    first = int(np.argmax(np.isfinite(x)))
    seg = x[first:]
    c = np.cumsum(np.insert(seg, 0, 0.0))
    if len(seg) >= w:
        out[first + w - 1:] = (c[w:] - c[:-w]) / w
    return out


def expanding_pct(arr, q, min_n=150):
    """扩张分位：只用截至 t 的历史，避免阈值前视。"""
    n = len(arr); out = np.full(n, np.nan); hist = []
    for t in range(n):
        v = arr[t]
        if np.isfinite(v):
            hist.append(v)
        if len(hist) >= min_n:
            out[t] = float(np.percentile(hist, q))
    return out


def sim(sig, opens, start):
    """t-1 收盘信号 → t+1 开盘成交；单边 FEE；只做多。"""
    n = len(opens)
    eq, peak, mdd, prev, entry = 1.0, 1.0, 0.0, 0, None
    eps, trades, expo = [], 0, 0
    for t in range(start, n - 1):
        h = int(sig[t - 1]) if t >= 1 else 0
        if h != prev:
            eq *= (1 - FEE)
            if h == 1:
                trades += 1; entry = eq
            elif entry is not None:
                eps.append(eq / entry - 1); entry = None
        if h == 1:
            eq *= (1 + opens[t + 1] / opens[t] - 1)
            expo += 1
        prev = h
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1)
    if entry is not None:
        eps.append(eq / entry - 1)
    span = max(1, n - 1 - start)
    return dict(total=(eq - 1) * 100, mdd=mdd * 100, trades=trades,
                win=(np.mean([e > 0 for e in eps]) * 100 if eps else float("nan")),
                expo=expo / span * 100)


# ── 策略函数（在这里加新变体）──────────────────────────────────
def strat_buyhold(pctb, ma6, close, mid, bw, bw_ma):
    return np.ones(len(pctb), dtype=int)


def strat_bb_ma6(pctb, ma6, close, mid, bw, bw_ma):
    """原版：BB>MA6 持多。"""
    return np.where(np.isfinite(pctb) & np.isfinite(ma6) & (pctb > ma6), 1, 0)


def strat_b_buffer(pctb, ma6, close, mid, bw, bw_ma):
    """B 缓冲带：BB>MA6 买；BB < MA6 - 0.1 才卖（容忍小回调）。"""
    n = len(pctb); out = np.zeros(n, dtype=int); pos = 0
    for t in range(n):
        if not (np.isfinite(pctb[t]) and np.isfinite(ma6[t])):
            out[t] = pos; continue
        if pos == 0 and pctb[t] > ma6[t]:
            pos = 1
        elif pos == 1 and pctb[t] < ma6[t] - 0.1:
            pos = 0
        out[t] = pos
    return out


# 在这里追加你的 strat_xxx ...


STRATS = {
    "买持": strat_buyhold,
    "BB×MA6": strat_bb_ma6,
    "B缓冲带": strat_b_buffer,
    # "你的策略": strat_xxx,
}


# ── 主回测 ─────────────────────────────────────────────────────
def run_backtest():
    rows = []
    for code, name in POOL:
        bars = load_klines(code, "day")
        if not bars or len(bars) < START + FW:
            continue
        close = np.array([b["close"] for b in bars], float)
        op = np.array([b["open"] for b in bars], float)
        b = bollinger(close, N, K)
        pctb, mid, bw = b["pctb"], b["mid"], b["bw"]
        ma6 = rolling_mean_nan(pctb, 6)
        bw_ma = rolling_mean_nan(bw, 20)

        row = dict(name=name)
        for k, fn in STRATS.items():
            sig = fn(pctb, ma6, close, mid, bw, bw_ma)
            row[k] = sim(sig, op, START)
        rows.append(row)

    cols = list(STRATS.keys())
    print("=" * (12 + 13 * len(cols)))
    print(f"{'票':>10} " + " ".join(f"{c:>11}" for c in cols))
    for r in rows:
        print(f"{r['name']:>10} " + " ".join(f"{r[c]['total']:>11.1f}" for c in cols))
    print("-" * (12 + 13 * len(cols)))
    print(f"{'中位':>10} " + " ".join(
        f"{np.median([r[c]['total'] for r in rows]):>11.1f}" for c in cols))
    print(f"{'胜买持':>10} " + " ".join(
        f"{sum(r[c]['total'] > r['买持']['total'] for r in rows) if c != '买持' else '-':>11}"
        for c in cols))

    print("\n风险（中位）：MDD / 笔数 / 持仓率 / 胜率")
    print(f"{'策略':>10} {'MDD':>8} {'笔数':>6} {'持仓率':>8} {'胜率':>7}")
    for c in cols:
        print(f"{c:>10} {np.median([r[c]['mdd'] for r in rows]):>8.1f} "
              f"{np.median([r[c]['trades'] for r in rows]):>6.0f} "
              f"{np.median([r[c]['expo'] for r in rows]):>8.1f} "
              f"{np.nanmedian([r[c]['win'] for r in rows]):>7.1f}")
    return rows


# ── 随机段序对照（波段级：游程长度不变、顺序重排）────────────
def random_test(strat_name, n_perm=500, seed=20261103):
    rng = np.random.default_rng(seed)
    fn = STRATS[strat_name]

    def runs(sig):
        out, cur, ln = [], sig[0], 1
        for v in sig[1:]:
            if v == cur:
                ln += 1
            else:
                out.append((cur, ln)); cur, ln = v, 1
        out.append((cur, ln))
        return out

    def rebuild(rs):
        return np.concatenate([np.full(ln, v, dtype=int) for v, ln in rs])

    print(f"\n随机段序对照：{strat_name}（{n_perm} 次）")
    print(f"{'票':>10} {'实际%':>9} {'置换中位%':>10} {'分位':>7} {'≥95':>5}")
    pcts = []
    for code, name in POOL:
        bars = load_klines(code, "day")
        if not bars or len(bars) < START + FW:
            continue
        close = np.array([b["close"] for b in bars], float)
        op = np.array([b["open"] for b in bars], float)
        b = bollinger(close, N, K)
        pctb, mid, bw = b["pctb"], b["mid"], b["bw"]
        ma6 = rolling_mean_nan(pctb, 6)
        bw_ma = rolling_mean_nan(bw, 20)
        sig = fn(pctb, ma6, close, mid, bw, bw_ma)

        real = sim(sig, op, START)["total"]
        head = sig[:START]
        tail = runs(sig[START:])
        vals = []
        for _ in range(n_perm):
            idx = rng.permutation(len(tail))
            sh = np.concatenate([head, rebuild([tail[i] for i in idx])])
            vals.append(sim(sh, op, START)["total"])
        vals = np.array(vals)
        p = float((vals < real).mean() * 100)
        pcts.append(p)
        print(f"{name:>10} {real:>9.1f} {np.median(vals):>10.1f} {p:>7.0f} "
              f"{'是' if p >= 95 else '否':>5}")
    pcts = np.array(pcts)
    print("-" * 50)
    print(f"分位中位 {np.median(pcts):.0f}，≥95 票数 {int((pcts >= 95).sum())}/{len(pcts)}")


if __name__ == "__main__":
    run_backtest()
    # 对最优策略跑显著性：
    # random_test("B缓冲带")
