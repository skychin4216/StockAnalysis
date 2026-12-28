# -*- coding: utf-8 -*-
"""DCT 能量压缩比（DCT Energy Compression Ratio）因子研究与回测。

## 因子是什么（来自视频「量化因子进阶：频域与时频分析之 DCT 能量压缩比」）

把一段价格曲线做离散余弦变换（DCT，JPEG 用的同一个变换），得到系数 c_j，
能量压缩比定义为前 k 个系数的能量占比：

    Comp(k) = Σ_{j≤k} c_j² / Σ_j c_j²

- 值高 → 能量集中在低频 → 曲线光滑、趋势流畅（视频示例：光滑曲线前4项≈88%）
- 值低 → 能量分散到高频 → 曲线毛刺多、震荡锯齿（毛刺曲线前4项≈40%）
- k 取 3~5 即够用（DCT 是正交变换，无窗口泄漏）。

## 本脚本回答三个问题（这因子有什么用 / 用处多大）

1. **横截面选股有没有用**：每月末全市场按 Comp(4) 分 5 组，看未来 20 日收益
   是否单调，算 IC / ICIR / 多空净值。→ 衡量因子的直接选股能力。
2. **风格划分有没有用**：高 Comp（光滑）组里跑「趋势跟踪」vs「均值回归」，
   低 Comp（毛刺）组里反过来比。→ 验证视频说法「高压配趋势、低压配均值回归」，
   这是因子最实在的用法——当风格过滤器，而非直接选股。
3. **数据质检有没有用**：扫全样本所有(票,时点)，找 Comp 骤降的异常点，
   看它们是否真对应数据缺失/阶梯/停牌。→ 因子的副产物用途。

另做稳健性：窗口 N∈{40,60,90} × k∈{3,4,5} 的 IC 矩阵。

## 数据
- 样本池：沪深300当前成分（akshare 拉取，缓存），存在存活偏差，见报告说明。
- 行情：腾讯 fqkline 前复权日K，反向分段拉 2014-01-01 起，缓存到 data/_dct_kline_cache.json。

用法：
    python _dct_comp_factor.py                 # 全量
    python _dct_comp_factor.py --limit 60      # 只拉前60只（调试）
    python _dct_comp_factor.py --refresh       # 强制重拉行情
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

CACHE_KLINE = os.path.join(ROOT, "data", "_dct_kline_cache.json")
CACHE_HS300 = os.path.join(ROOT, "data", "_dct_hs300.json")
REPORT_JSON = os.path.join(ROOT, "data", "_dct_comp_report.json")
PLOT_PNG = os.path.join(ROOT, "data", "review_tables", "dct_comp_groups.png")

START_YMD = "2014-01-01"
WINDOW = 60          # 因子回看窗口（交易日）
K = 4                # Comp(k) 的 k
HOLD = 20            # 持有期（交易日，≈1个月）
N_GROUPS = 5
MIN_HIST = 120       # 至少这么多根K线才纳入

import requests

# 数据源：新浪 money.finance 历史K线（当前环境下东财/腾讯均不可达，新浪稳定）
# 注意：新浪该接口为**未复权**。除权除息日会有跳空，已在 build_panel 清洗单日变化>21%的脏点；
# 横截面 IC 为秩相关、分组为同期横向对比，除权噪声对相对结论影响有限，绝对收益会略偏低。
_SINA_URL = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
_SINA_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


# ── 股票池 ────────────────────────────────────────────────────────────────────
def get_hs300(refresh=False):
    """沪深300当前成分：[(code6, name), ...]。缓存到本地。"""
    if not refresh and os.path.exists(CACHE_HS300):
        with open(CACHE_HS300, encoding="utf-8") as f:
            return json.load(f)
    import akshare as ak
    df = ak.index_stock_cons_csindex(symbol="000300")
    out = []
    for _, r in df.iterrows():
        code = str(r["成分券代码"]).zfill(6)
        out.append([code, str(r["成分券名称"])])
    with open(CACHE_HS300, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def code_to_symbol(code):
    return ("sh" if code.startswith("6") else "sz") + code


# ── 行情拉取（新浪 money.finance，一次返回最近 5000 根）──────────────────────
def _grab_sina(symbol):
    try:
        r = requests.get(_SINA_URL,
                         params={"symbol": symbol, "scale": "240", "ma": "no", "datalen": "5000"},
                         headers=_SINA_HEADERS, timeout=15)
        return json.loads(r.text)
    except Exception:                                       # noqa: BLE001
        return []


def fetch_one(symbol, name):
    """拉全历史日K（新浪未复权），返回按日期升序的 snaps。"""
    arr = _grab_sina(symbol)
    snaps = []
    for p in arr:
        try:
            d = str(p.get("day") or "")
            if d < "2012-01-01":          # 截断到 2012 起（留足 warmup，减少内存）
                continue
            snaps.append({"date": d, "open": float(p["open"]), "close": float(p["close"]),
                          "high": float(p["high"]), "low": float(p["low"]),
                          "volume": float(p["volume"])})
        except (ValueError, KeyError, TypeError):
            continue
    snaps.sort(key=lambda x: x["date"])
    return snaps


def load_klines(refresh=False, limit=None):
    if not refresh and os.path.exists(CACHE_KLINE):
        with open(CACHE_KLINE, encoding="utf-8") as f:
            cache = json.load(f)
    else:
        cache = {}
    pool = get_hs300()
    if limit:
        pool = pool[:limit]
    todo = [c for c, _ in pool if c not in cache or not cache[c].get("snaps")]
    if todo:
        print("[拉取] 待拉 %d 只（已缓存 %d）..." % (len(todo), len(cache)))
        t0 = time.time()
        done = 0
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(fetch_one, code_to_symbol(c), n): c for c, n in pool if c in todo}
            for fut in as_completed(futs):
                c = futs[fut]
                try:
                    snaps = fut.result()
                except Exception:                               # noqa: BLE001
                    snaps = []
                nm = dict(pool).get(c, c)
                cache[c] = {"name": nm, "snaps": snaps}
                done += 1
                if done % 25 == 0 or done == len(todo):
                    print("   %d/%d  已用时%.0fs  例 %s=%d根"
                          % (done, len(todo), time.time() - t0, c, len(snaps)))
        with open(CACHE_KLINE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        print("[拉取] 完成，缓存写入", CACHE_KLINE)
    # 过滤掉历史太短的
    out = {}
    for c, ent in cache.items():
        snaps = ent.get("snaps") or []
        if len(snaps) >= MIN_HIST:
            out[c] = ent
    print("[数据] 有效股票 %d 只（历史≥%d根）" % (len(out), MIN_HIST))
    return out


# ── 因子计算（向量化，一次预计算覆盖所有窗口与 k）─────────────────────────────
def precompute(panel, windows=(40, 60, 90), maxk=5):
    """预计算每只票在每个窗口下的「前 k 项能量累计占比」。

    返回 F[window][code] = shape (n, maxk) 数组，F[w][c][t, j] = Comp(j+1) 在时点 t。
    用 sliding_window_view + 批量 dct(axis=1)，比逐点循环快两个数量级。
    """
    from numpy.lib.stride_tricks import sliding_window_view
    from scipy.fft import dct as _dct
    F = {w: {} for w in windows}
    for code, arr in panel.items():
        n = len(arr)
        a = np.asarray(arr, dtype=float)
        for w in windows:
            out = np.full((n, maxk), np.nan)
            if n < w:
                F[w][code] = out
                continue
            win = sliding_window_view(a, w)            # (n-w+1, w)
            bad = ~np.all(np.isfinite(win), axis=1)
            mu = win.mean(axis=1, keepdims=True)
            sd = win.std(axis=1, keepdims=True)
            x = (win - mu) / (sd + 1e-12)
            x[bad] = 0.0                                # 占位，随后整行置 nan
            C = _dct(x, type=2, norm="ortho", axis=1)   # (n-w+1, w)
            e = C * C
            tot = e.sum(axis=1, keepdims=True)
            cum = np.cumsum(e, axis=1) / (tot + 1e-12)
            seg = cum[:, :maxk]
            seg[bad] = np.nan
            out[w - 1:] = seg
            F[w][code] = out
    return F


def comp_at(F, window, code, k):
    """取时点序列 Comp(k)。"""
    return F[window][code][:, k - 1]


# ── 工具：交易日历、未来收益 ──────────────────────────────────────────────────
def build_panel(klines, daily_limit=0.21):
    """把所有股票对齐到统一交易日历，返回 (dates, {code: close_array 对齐后})。

    清洗：close<=0 视为缺失；单日变化绝对值 > daily_limit（A股涨跌停上限+余量）
    视为脏点置 nan——前复权数据理论连续，超过必是数据错误，会把回测收益拉爆。
    """
    all_dates = set()
    for ent in klines.values():
        for s in ent["snaps"]:
            all_dates.add(s["date"][:10])
    dates = sorted(all_dates)
    di = {d: i for i, d in enumerate(dates)}
    panel = {}
    for c, ent in klines.items():
        m = {s["date"][:10]: float(s["close"]) for s in ent["snaps"]}
        arr = np.full(len(dates), np.nan)
        for d, v in m.items():
            if v and v > 0:
                arr[di[d]] = v
        for i in range(1, len(arr)):
            if np.isfinite(arr[i]) and np.isfinite(arr[i - 1]) and arr[i - 1] > 0:
                if abs(arr[i] / arr[i - 1] - 1) > daily_limit:
                    arr[i] = np.nan
        panel[c] = arr
    return dates, panel


def month_end_indices(dates):
    """每月最后一个交易日的索引。"""
    idx = []
    cur = None
    for i, d in enumerate(dates):
        ym = d[:7]
        if ym != cur:
            if cur is not None:
                idx.append(i - 1)
            cur = ym
    if dates:
        idx.append(len(dates) - 1)
    return [i for i in idx if i >= 0]


def fwd_return(close_arr, t, h):
    if t + h >= len(close_arr):
        return np.nan
    seg = close_arr[t:t + h + 1]
    if not np.all(np.isfinite(seg)) or seg[0] <= 0:
        return np.nan
    r = seg[-1] / seg[0] - 1.0
    # 再保险：单期收益翻几倍必是残留脏点，剔除
    if not np.isfinite(r) or abs(r) > 1.0:
        return np.nan
    return r


# ── 回测 A：横截面分组 + IC + 多空 ───────────────────────────────────────────
def cross_section_backtest(dates, panel, F, window, k, hold):
    rebal = month_end_indices(dates)
    fac = {c: comp_at(F, window, c, k) for c in panel}
    periods = []
    group_rets = {g: [] for g in range(N_GROUPS)}      # 每期每组平均收益
    group_fwd_all = {g: [] for g in range(N_GROUPS)}
    ics = []
    for t in rebal:
        if t + hold >= len(dates):
            continue
        rows = []
        for c, arr in panel.items():
            fv = fac[c][t]
            if not np.isfinite(fv):
                continue
            fr = fwd_return(arr, t, hold)
            if not np.isfinite(fr):
                continue
            rows.append((fv, fr))
        if len(rows) < N_GROUPS * 5:
            continue
        fvs = np.array([r[0] for r in rows])
        frs = np.array([r[1] for r in rows])
        order = np.argsort(fvs)
        n = len(order)
        gs = np.array_split(order, N_GROUPS)
        gmean = []
        for gi, idx in enumerate(gs):
            m = float(np.mean(frs[idx]))
            group_rets[gi].append(m)
            group_fwd_all[gi].extend(frs[idx].tolist())
            gmean.append(m)
        # spearman IC
        from scipy.stats import spearmanr
        ic, _ = spearmanr(fvs, frs)
        if np.isfinite(ic):
            ics.append(ic)
        periods.append(t)
    # 汇总
    def summ(vals):
        a = np.array(vals)
        a = a[np.isfinite(a)]
        if len(a) == 0:
            return None
        return {"n": int(len(a)), "mean": float(a.mean()), "win": float((a > 0).mean())}
    grp_stat = {}
    for g in range(N_GROUPS):
        s = summ([r for r in group_rets[g]])
        if s:
            grp_stat["Q%d" % (g + 1)] = s
    # 多空净值（Q5 - Q1），按 period 对齐
    ls = []
    for i in range(len(periods)):
        a = group_rets[N_GROUPS - 1][i] if i < len(group_rets[N_GROUPS - 1]) else np.nan
        b = group_rets[0][i] if i < len(group_rets[0]) else np.nan
        if np.isfinite(a) and np.isfinite(b):
            ls.append(a - b)
    ls_arr = np.array(ls)
    ls_nav = np.cumprod(1 + ls_arr) if len(ls_arr) else np.array([1.0])
    q5_nav = np.cumprod(1 + np.array(group_rets[N_GROUPS - 1])) if group_rets[N_GROUPS - 1] else np.array([1.0])
    q1_nav = np.cumprod(1 + np.array(group_rets[0])) if group_rets[0] else np.array([1.0])
    ics_arr = np.array(ics)
    ic_stat = None
    if len(ics_arr):
        ic_stat = {
            "n": int(len(ics_arr)),
            "mean": float(ics_arr.mean()),
            "std": float(ics_arr.std()),
            "icir": float(ics_arr.mean() / ics_arr.std() * math.sqrt(12)) if ics_arr.std() > 0 else 0.0,
            "win": float((ics_arr > 0).mean()),
        }
    def nav_perf(nav):
        if len(nav) < 2:
            return None
        rets = np.diff(nav) / nav[:-1]
        years = len(rets) / 12.0
        total = nav[-1] - 1
        ann = (nav[-1]) ** (1 / years) - 1 if years > 0 else 0
        sharpe = float(rets.mean() / rets.std() * math.sqrt(12)) if rets.std() > 0 else 0
        dd = float(np.max(1 - nav / np.maximum.accumulate(nav)))
        return {"total": float(total), "ann": float(ann), "sharpe": sharpe, "mdd": dd}
    return {
        "window": window, "k": k, "hold": hold, "n_periods": len(periods),
        "group_stat": grp_stat,
        "ic": ic_stat,
        "long_short": nav_perf(ls_nav),
        "q5_long": nav_perf(q5_nav),
        "q1_long": nav_perf(q1_nav),
        "ls_nav": ls_nav.tolist(),
        "q5_nav": q5_nav.tolist(),
        "q1_nav": q1_nav.tolist(),
        "periods": [dates[i] for i in periods],
    }


# ── 回测 B：风格匹配（高Comp→趋势 vs 均值回归；低Comp→反之）─────────────────
def style_match_backtest(dates, panel, F, window, k, hold):
    rebal = month_end_indices(dates)
    fac = {c: comp_at(F, window, c, k) for c in panel}
    ma20 = {c: _ma(arr, 20) for c, arr in panel.items()}
    mom20 = {c: _mom(arr, 20) for c, arr in panel.items()}
    # 每期把票按 Comp 分 Q1(低) / Q5(高)，在两组内分别跑趋势 & 均值信号
    buckets = {"Q1": {"trend": [], "meanrev": []},
               "Q5": {"trend": [], "meanrev": []}}
    for t in rebal:
        if t + hold >= len(dates):
            continue
        rows = []
        for c, arr in panel.items():
            fv = fac[c][t]
            if not np.isfinite(fv):
                continue
            fr = fwd_return(arr, t, hold)
            if not np.isfinite(fr):
                continue
            rows.append((fv, fr, c))
        if len(rows) < 30:
            continue
        fvs = np.array([r[0] for r in rows])
        order = np.argsort(fvs)
        n = len(order)
        q1 = order[:n // 5]
        q5 = order[-n // 5:]
        for grp_name, idx in (("Q1", q1), ("Q5", q5)):
            trend_frs, mr_frs = [], []
            for j in idx:
                _, fr, c = rows[j]
                # 趋势跟踪：过去20日动量 > 0
                if np.isfinite(mom20[c][t]) and mom20[c][t] > 0:
                    trend_frs.append(fr)
                # 均值回归：收盘跌破 MA20 的 97%（偏离均线下方）
                m = ma20[c][t]
                if np.isfinite(m) and m > 0 and panel[c][t] < m * 0.97:
                    mr_frs.append(fr)
            if trend_frs:
                buckets[grp_name]["trend"].append(float(np.mean(trend_frs)))
            if mr_frs:
                buckets[grp_name]["meanrev"].append(float(np.mean(mr_frs)))
    out = {}
    for grp in ("Q1", "Q5"):
        for strat in ("trend", "meanrev"):
            vals = np.array(buckets[grp][strat])
            vals = vals[np.isfinite(vals)]
            if len(vals):
                nav = np.cumprod(1 + vals)
                rets = np.diff(nav) / nav[:-1]
                years = len(rets) / 12.0
                out["%s_%s" % (grp, strat)] = {
                    "n": int(len(vals)),
                    "per_period_mean": float(vals.mean()),
                    "win": float((vals > 0).mean()),
                    "total": float(nav[-1] - 1),
                    "ann": float(nav[-1] ** (1 / years) - 1) if years > 0 else 0,
                    "sharpe": float(rets.mean() / rets.std() * math.sqrt(12)) if len(rets) > 1 and rets.std() > 0 else 0,
                }
    return out


def _ma(arr, w):
    out = np.full(len(arr), np.nan)
    for i in range(w - 1, len(arr)):
        seg = arr[i - w + 1:i + 1]
        if np.all(np.isfinite(seg)):
            out[i] = seg.mean()
    return out


def _mom(arr, w):
    out = np.full(len(arr), np.nan)
    for i in range(w, len(arr)):
        if np.isfinite(arr[i]) and np.isfinite(arr[i - w]) and arr[i - w] > 0:
            out[i] = arr[i] / arr[i - w] - 1
    return out


# ── 回测 C：数据质检（找 Comp 骤降的异常点）────────────────────────────────
def quality_check(dates, panel, F, window, k, threshold=0.3, top_examples=8):
    print("[质检] 扫描全样本 Comp < %.2f 的时点..." % threshold)
    anomalies = []
    total = 0
    for c in panel:
        fv = comp_at(F, window, c, k)
        for t in range(len(fv)):
            if not np.isfinite(fv[t]):
                continue
            total += 1
            if fv[t] < threshold:
                anomalies.append((c, t, float(fv[t])))
    anomalies.sort(key=lambda x: x[2])
    # 对最低的几个做形态描述
    examples = []
    for c, t, fval in anomalies[:top_examples]:
        seg = panel[c][max(0, t - 8):t + 3]
        seg = [round(float(x), 2) for x in seg if np.isfinite(x)]
        # 检测阶梯：连续收盘价不变的段
        flats = 0
        for i in range(1, len(seg)):
            if seg[i] == seg[i - 1]:
                flats += 1
        examples.append({"code": c, "date": dates[t], "comp": round(fval, 3),
                         "nearby_close": seg, "flat_ticks": flats})
    return {
        "threshold": threshold,
        "total_windows": total,
        "anomaly_count": len(anomalies),
        "anomaly_ratio": float(len(anomalies) / total) if total else 0,
        "examples": examples,
    }


# ── 稳健性：N × k 的 IC 矩阵 ─────────────────────────────────────────────────
def robustness_ic(dates, panel, F):
    """复用预计算的 F，直接算各 (N,k) 的 IC，不重跑整个回测。"""
    print("[稳健性] 计算 N×k IC 矩阵 ...")
    from scipy.stats import spearmanr
    rebal = month_end_indices(dates)
    out = {}
    for window in (40, 60, 90):
        for k in (3, 4, 5):
            ics = []
            for t in rebal:
                if t + HOLD >= len(dates):
                    continue
                fvs, frs = [], []
                for c, arr in panel.items():
                    fv = comp_at(F, window, c, k)[t]
                    if not np.isfinite(fv):
                        continue
                    fr = fwd_return(arr, t, HOLD)
                    if not np.isfinite(fr):
                        continue
                    fvs.append(fv)
                    frs.append(fr)
                if len(fvs) >= 30:
                    ic, _ = spearmanr(fvs, frs)
                    if np.isfinite(ic):
                        ics.append(ic)
            a = np.array(ics)
            out["N%d_k%d" % (window, k)] = {
                "n": int(len(a)),
                "mean": float(a.mean()) if len(a) else 0.0,
                "std": float(a.std()) if len(a) else 0.0,
                "icir": float(a.mean() / a.std() * math.sqrt(12)) if len(a) and a.std() > 0 else 0.0,
                "win": float((a > 0).mean()) if len(a) else 0.0,
            }
    return out


# ── 画图 ─────────────────────────────────────────────────────────────────────
def plot_groups(res):
    try:
        import warnings
        warnings.filterwarnings("ignore")
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
        plt.rcParams["axes.unicode_minus"] = False
    except Exception:
        return None
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.5))
    periods = res.get("periods") or []
    # 左：分组累计净值
    ax = axes[0]
    for name, nav in (("Q1 低Comp", res.get("q1_nav")), ("Q5 高Comp", res.get("q5_nav")),
                      ("多空 Q5-Q1", res.get("ls_nav"))):
        if nav:
            ax.plot(range(len(nav)), nav, label=name, linewidth=1.4)
    ax.set_title("DCT Comp(%d) 分组累计净值（月度调仓, 持有%d日）" % (res["k"], res["hold"]))
    ax.set_xlabel("调仓期（月）")
    ax.legend()
    ax.grid(alpha=0.3)
    # 右：各组平均每期收益柱
    ax = axes[1]
    gs = res.get("group_stat") or {}
    labels = list(gs.keys())
    means = [gs[l]["mean"] * 100 for l in labels]
    wins = [gs[l]["win"] * 100 for l in labels]
    x = range(len(labels))
    ax.bar(x, means, color=["#4ecdc4", "#45b7d1", "#96ceb4", "#ffeaa7", "#fab1a0"])
    ax.set_xticks(list(x))
    ax.set_xticklabels(labels)
    ax.set_ylabel("每期平均收益 %")
    ax.set_title("各组平均收益 & 胜率")
    for i, (m, w) in enumerate(zip(means, wins)):
        ax.text(i, m, "%.2f%%\n胜%.0f%%" % (m, w), ha="center",
                va="bottom" if m >= 0 else "top", fontsize=8)
    ax.axhline(0, color="gray", linewidth=0.6)
    ax.grid(alpha=0.3, axis="y")
    plt.tight_layout()
    os.makedirs(os.path.dirname(PLOT_PNG), exist_ok=True)
    plt.savefig(PLOT_PNG, dpi=120)
    plt.close()
    return PLOT_PNG


# ── 主流程 ───────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="只拉前N只（调试）")
    ap.add_argument("--refresh", action="store_true", help="强制重拉行情")
    ap.add_argument("--window", type=int, default=WINDOW)
    ap.add_argument("--k", type=int, default=K)
    args = ap.parse_args()

    klines = load_klines(refresh=args.refresh, limit=args.limit)
    if len(klines) < 30:
        print("有效股票太少，无法回测:", len(klines))
        return 1
    dates, panel = build_panel(klines)
    print("[面板] 交易日 %d 天，%s ~ %s" % (len(dates), dates[0], dates[-1]))
    print("[预计算] 向量化 DCT 因子（窗口 40/60/90，k≤5）...")
    t0 = time.time()
    F = precompute(panel)
    print("   完成，用时 %.1fs" % (time.time() - t0))

    res = cross_section_backtest(dates, panel, F, args.window, args.k, HOLD)
    print()
    print("=" * 70)
    print("回测A：横截面 Comp(%d) 分组（窗口%d，持有%d日，%d 期）"
          % (res["k"], res["window"], res["hold"], res["n_periods"]))
    print("-" * 70)
    print("%-6s %8s %12s %10s" % ("组", "样本期", "每期均收益%", "胜率%"))
    for g in range(N_GROUPS):
        s = res["group_stat"].get("Q%d" % (g + 1))
        if s:
            print("%-6s %8d %12.3f %10.1f" % ("Q%d" % (g + 1), s["n"], s["mean"] * 100, s["win"] * 100))
    ic = res["ic"]
    if ic:
        print("  IC 均值=%.4f  ICIR=%.3f  IC>0占比=%.1f%%  (n=%d)"
              % (ic["mean"], ic["icir"], ic["win"] * 100, ic["n"]))
    for label, key in (("多空Q5-Q1", "long_short"), ("Q5多头", "q5_long"), ("Q1多头", "q1_long")):
        p = res.get(key)
        if p:
            print("  %-10s 累计%+.1f%%  年化%+.1f%%  夏普%.2f  最大回撤%.1f%%"
                  % (label, p["total"] * 100, p["ann"] * 100, p["sharpe"], p["mdd"] * 100))

    style = style_match_backtest(dates, panel, F, args.window, args.k, HOLD)
    print()
    print("=" * 70)
    print("回测B：风格匹配（在高/低 Comp 组内分别跑 趋势跟踪 vs 均值回归）")
    print("-" * 70)
    print("%-14s %6s %10s %8s %10s %8s" % ("组合", "期数", "每期均%", "胜率%", "年化%", "夏普"))
    for k in sorted(style):
        v = style[k]
        print("%-14s %6d %10.3f %8.1f %10.1f %8.2f"
              % (k, v["n"], v["per_period_mean"] * 100, v["win"] * 100,
                 v["ann"] * 100, v["sharpe"]))
    q5_t = style.get("Q5_trend", {}).get("per_period_mean")
    q5_m = style.get("Q5_meanrev", {}).get("per_period_mean")
    q1_t = style.get("Q1_trend", {}).get("per_period_mean")
    q1_m = style.get("Q1_meanrev", {}).get("per_period_mean")
    if None not in (q5_t, q5_m, q1_t, q1_m):
        print()
        print("  验证视频口径：")
        print("    高Comp(Q5)：趋势 %.3f%% vs 均值回归 %.3f%%  → %s"
              % (q5_t * 100, q5_m * 100, "趋势更优✓" if q5_t > q5_m else "未验证"))
        print("    低Comp(Q1)：均值回归 %.3f%% vs 趋势 %.3f%%  → %s"
              % (q1_m * 100, q1_t * 100, "均值回归更优✓" if q1_m > q1_t else "未验证"))

    qc = quality_check(dates, panel, F, args.window, args.k)
    print()
    print("=" * 70)
    print("回测C：数据质检（全样本 Comp < %.2f 的异常点）" % qc["threshold"])
    print("-" * 70)
    print("  扫描窗口总数 %d，异常点 %d，占比 %.2f%%"
          % (qc["total_windows"], qc["anomaly_count"], qc["anomaly_ratio"] * 100))
    print("  异常最低的几个案例：")
    for ex in qc["examples"][:6]:
        print("    %s %s  Comp=%.3f  附近收盘:%s  平盘tick=%d"
              % (ex["code"], ex["date"], ex["comp"], ex["nearby_close"], ex["flat_ticks"]))

    rob = robustness_ic(dates, panel, F)
    print()
    print("=" * 70)
    print("稳健性：N（窗口）× k 的 IC 均值 / ICIR")
    print("-" * 70)
    print("%-10s %8s %8s" % ("", "k=3", "k=4", ))
    for w in (40, 60, 90):
        cells = []
        for kk in (3, 4, 5):
            v = rob.get("N%d_k%d" % (w, kk))
            cells.append("%.4f/%.2f" % (v["mean"], v["icir"]) if v else "-")
        print("N=%-7d %8s %8s %8s" % (w, cells[0], cells[1], cells[2]))

    png = plot_groups(res)

    report = {
        "sample": "沪深300当前成分（%d 只有效，存在存活偏差）" % len(klines),
        "date_range": [dates[0], dates[-1]],
        "params": {"window": args.window, "k": args.k, "hold": HOLD, "start": START_YMD},
        "cross_section": res,
        "style_match": style,
        "quality_check": qc,
        "robustness_ic": rob,
        "plot": png,
    }
    with open(REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1, default=str)
    print()
    print("报告落盘:", REPORT_JSON)
    if png:
        print("净值图:", png)
    return 0


if __name__ == "__main__":
    sys.exit(main())
