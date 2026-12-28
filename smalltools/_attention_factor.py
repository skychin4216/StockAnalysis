# -*- coding: utf-8 -*-
"""主题注意力代理因子：构造、模拟与横截面回测。

历史新闻留档仅 2026-09-20/21 两天，不能做多年文本因子回测。本脚本因此只用
当时已知的行情构造注意力代理，结论不能冒充“历史新闻 NLP 因子”的验证。

信号（均在 t 日收盘后计算，t+1 开盘买入）：
- volume_only：当日 log 成交量相对此前 60 日的 z-score，无方向；
- stock_decay：tanh(当日收益/2%) × max(放量 z,0)，半衰期 2 日、衰减 5 日；
- industry_decay：行业内平均放量与行业当日方向，采用同样的新鲜度衰减；
- theme_combo：个股和行业信号分别横截面标准化后等权；
- 对照：20 日动量、5 日反转、20 日波动率。

收益为 t+1 开盘至 t+1+h 开盘，杜绝用当日收盘信号赚当日收益。1 日组合另报
单边 10bp、按实际换仓比例扣费后的结果；多空仅作因子诊断，不代表 A 股可裸卖空。

用法：
    python smalltools/_attention_factor.py
    python smalltools/_attention_factor.py --refresh-industry
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import rankdata

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _dct_comp_factor import load_klines  # noqa: E402

INDUSTRY_CACHE = os.path.join(ROOT, "data", "_attention_industry.json")
REPORT_JSON = os.path.join(ROOT, "data", "_attention_report.json")
PLOT_PNG = os.path.join(ROOT, "data", "review_tables", "attention_factor.png")
START = "2014-01-01"
VOL_WINDOW = 60
HALF_LIFE = 2.0
DECAY_DAYS = 5
HORIZONS = (1, 3, 5, 10)
N_GROUPS = 5
MIN_NAMES = 50
ONE_WAY_COST = 0.001

FACTOR_LABELS = {
    "volume_only": "放量强度(无方向)",
    "stock_decay": "个股注意力×方向",
    "industry_decay": "行业共振×方向",
    "theme_combo": "主题注意力组合",
    "mom20": "20日动量",
    "reversal5": "5日反转",
    "reversal_plus_attention": "反转+注意力增强",
    "volatility20": "20日波动率",
}


def shift(a, n):
    out = np.full_like(a, np.nan, dtype=float)
    if n > 0:
        out[n:] = a[:-n]
    elif n < 0:
        out[:n] = a[-n:]
    else:
        out[:] = a
    return out


def build_ohlcv_panel(klines):
    """对齐交易日；>21% 的未复权跳变按脏点剔除，避免拆股伪收益。"""
    dates = sorted({s["date"][:10] for e in klines.values() for s in e.get("snaps", [])})
    di = {d: i for i, d in enumerate(dates)}
    codes = sorted(klines)
    shape = (len(dates), len(codes))
    out = {k: np.full(shape, np.nan) for k in ("open", "close", "volume")}
    for j, c in enumerate(codes):
        snaps = klines[c].get("snaps") or []
        prev_close = np.nan
        for s in snaps:
            d = s.get("date", "")[:10]
            if d not in di:
                continue
            try:
                op, cl, vol = float(s["open"]), float(s["close"]), float(s["volume"])
            except (KeyError, TypeError, ValueError):
                continue
            i = di[d]
            if op <= 0 or cl <= 0:
                continue
            if np.isfinite(prev_close) and prev_close > 0 and abs(cl / prev_close - 1) > 0.21:
                prev_close = cl
                continue
            out["open"][i, j] = op
            out["close"][i, j] = cl
            out["volume"][i, j] = vol if vol > 0 else np.nan
            prev_close = cl
    return dates, codes, out


def volume_zscore(volume, window=VOL_WINDOW):
    """当前 log 量对“此前”window 日求 z，基准不纳入当日，避免自我稀释。"""
    logv = np.where(volume > 0, np.log(volume), np.nan)
    out = np.full(volume.shape, np.nan)
    for j in range(volume.shape[1]):
        a = logv[:, j]
        if len(a) <= window:
            continue
        sw = sliding_window_view(a, window + 1)
        hist, cur = sw[:, :-1], sw[:, -1]
        cnt = np.isfinite(hist).sum(axis=1)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            mu = np.nanmean(hist, axis=1)
            sd = np.nanstd(hist, axis=1)
        z = (cur - mu) / (sd + 1e-12)
        z[(cnt < 40) | ~np.isfinite(cur) | (sd < 1e-8)] = np.nan
        out[window:, j] = np.clip(z, -6, 6)
    return out


def decay_event(event, days=DECAY_DAYS, half_life=HALF_LIFE):
    total = np.zeros_like(event)
    count = np.zeros_like(event, dtype=int)
    for age in range(days):
        x = shift(event, age)
        ok = np.isfinite(x)
        total[ok] += x[ok] * math.exp(-math.log(2) * age / half_life)
        count += ok
    total[count == 0] = np.nan
    return total


def row_zscore(a):
    n = np.isfinite(a).sum(axis=1, keepdims=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        mu = np.nanmean(a, axis=1, keepdims=True)
        sd = np.nanstd(a, axis=1, keepdims=True)
    z = (a - mu) / (sd + 1e-12)
    return np.where((n >= 10) & (sd >= 1e-10), z, np.nan)


def _pick_industry(df):
    if df is None or df.empty:
        return None
    for standard in ("申银万国", "中证", "巨潮", "中国上市公司协会"):
        sub = df[df["分类标准"].astype(str).str.contains(standard, na=False)]
        if sub.empty:
            continue
        sub = sub.sort_values("变更日期")
        row = sub.iloc[-1]
        for col in ("行业大类", "行业门类", "行业次类"):
            val = str(row.get(col) or "").strip()
            if val and val.lower() != "nan":
                return {"industry": val, "standard": standard,
                        "changed": str(row.get("变更日期") or "")[:10]}
    return None


def load_industries(codes, names, refresh=False):
    cache = {}
    if os.path.exists(INDUSTRY_CACHE) and not refresh:
        with open(INDUSTRY_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    todo = [c for c in codes if c not in cache]
    if todo:
        import akshare as ak
        print("[行业] 巨潮待抓 %d 只，已缓存 %d 只..." % (len(todo), len(cache)))
        t0 = time.time()

        def fetch(code):
            for _ in range(2):
                try:
                    df = ak.stock_industry_change_cninfo(
                        symbol=code, start_date="19900101", end_date="20261203")
                    hit = _pick_industry(df)
                    if hit:
                        return hit
                except Exception:  # 外部接口边界，失败后重试一次
                    time.sleep(0.3)
            return None

        done = 0
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(fetch, c): c for c in todo}
            for fut in as_completed(futs):
                c = futs[fut]
                hit = fut.result()
                cache[c] = hit or {"industry": "未分类", "standard": "无", "changed": ""}
                cache[c]["name"] = names.get(c, c)
                done += 1
                if done % 50 == 0 or done == len(todo):
                    print("   %d/%d，用时 %.0fs" % (done, len(todo), time.time() - t0))
        with open(INDUSTRY_CACHE, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=1)
    return {c: cache.get(c, {}).get("industry", "未分类") for c in codes}


def make_factors(dates, codes, px, industries):
    close, volume = px["close"], px["volume"]
    ret1 = close / shift(close, 1) - 1
    ret1[np.abs(ret1) > 0.21] = np.nan
    vz = volume_zscore(volume)
    stock_event = np.tanh(ret1 / 0.02) * np.clip(vz, 0, 6)
    stock_decay = decay_event(stock_event)

    industry_event = np.full_like(close, np.nan)
    groups = {}
    for j, c in enumerate(codes):
        groups.setdefault(industries.get(c, "未分类"), []).append(j)
    used_groups = {}
    for ind, js in groups.items():
        if ind == "未分类" or len(js) < 3:
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            iz = np.nanmean(vz[:, js], axis=1)
            ir = np.nanmean(ret1[:, js], axis=1)
        ie = np.tanh(ir / 0.015) * np.clip(iz, 0, 6)
        industry_event[:, js] = ie[:, None]
        used_groups[ind] = len(js)
    industry_decay = decay_event(industry_event)

    zs, zi = row_zscore(stock_decay), row_zscore(industry_decay)
    combo = zs.copy()
    only_i = ~np.isfinite(zs) & np.isfinite(zi)
    both = np.isfinite(zs) & np.isfinite(zi)
    combo[only_i] = zi[only_i]
    combo[both] = 0.5 * (zs[both] + zi[both])

    sw = sliding_window_view(ret1, 20, axis=0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        vol20 = np.full_like(close, np.nan)
        vol20[19:] = np.nanstd(sw, axis=2)
    reversal5 = -(close / shift(close, 5) - 1)
    factors = {
        "volume_only": vz,
        "stock_decay": stock_decay,
        "industry_decay": industry_decay,
        "theme_combo": combo,
        "mom20": close / shift(close, 20) - 1,
        "reversal5": reversal5,
        # 注意力原方向 IC 为负，故以反向注意力增强传统反转。
        "reversal_plus_attention": row_zscore(reversal5) - row_zscore(combo),
        "volatility20": vol20,
    }
    factors["ret1_internal"] = ret1
    return factors, used_groups


def forward_returns(open_, h):
    # t 信号 -> t+1 开盘买入 -> t+1+h 开盘卖出
    return shift(open_, -(1 + h)) / shift(open_, -1) - 1


def rank_ic(x, y):
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < MIN_NAMES:
        return np.nan
    a, b = x[ok], y[ok]
    if len(np.unique(a)) < 5 or len(np.unique(b)) < 5:
        return np.nan
    ra, rb = rankdata(a), rankdata(b)
    ra = ra - ra.mean()
    rb = rb - rb.mean()
    den = math.sqrt(float(np.dot(ra, ra) * np.dot(rb, rb)))
    return float(np.dot(ra, rb) / den) if den > 0 else np.nan


def hac_tstat(x, lag):
    a = np.asarray(x, dtype=float)
    a = a[np.isfinite(a)]
    n = len(a)
    if n < max(30, lag + 5):
        return None
    e = a - a.mean()
    lrv = float(np.dot(e, e) / n)
    for k in range(1, min(lag, n - 1) + 1):
        gamma = float(np.dot(e[k:], e[:-k]) / n)
        lrv += 2 * (1 - k / (lag + 1)) * gamma
    se = math.sqrt(max(lrv, 0) / n)
    return float(a.mean() / se) if se > 0 else None


def perf(returns):
    a = np.asarray(returns, dtype=float)
    a = a[np.isfinite(a)]
    if len(a) < 2:
        return None
    nav = np.cumprod(1 + a)
    years = len(a) / 252.0
    sd = a.std()
    return {
        "days": int(len(a)),
        "ann": float(nav[-1] ** (1 / years) - 1) if years > 0 and nav[-1] > 0 else None,
        "total": float(nav[-1] - 1),
        "sharpe": float(a.mean() / sd * math.sqrt(252)) if sd > 0 else None,
        "mdd": float(np.max(1 - nav / np.maximum.accumulate(nav))),
        "daily_bps": float(a.mean() * 10000),
        "win": float((a > 0).mean()),
    }, nav


def summarize_ic(ics, lag):
    a = np.asarray(ics, dtype=float)
    a = a[np.isfinite(a)]
    if not len(a):
        return None
    return {
        "n": int(len(a)), "mean": float(a.mean()), "std": float(a.std()),
        "icir_daily": float(a.mean() / a.std()) if a.std() > 0 else None,
        "positive": float((a > 0).mean()), "t_hac": hac_tstat(a, lag),
    }


def row_rank_zscore(a):
    out = np.full_like(a, np.nan)
    for t in range(len(a)):
        ok = np.isfinite(a[t])
        n = int(ok.sum())
        if n < MIN_NAMES:
            continue
        r = rankdata(a[t, ok])
        z = (r - r.mean()) / (r.std() + 1e-12)
        out[t, ok] = z
    return out


def residual_ic(dates, factors, fwd, eval_mask):
    """注意力对反转、动量、波动率做逐日横截面残差化，再测独立 IC。"""
    y = row_rank_zscore(factors["theme_combo"])
    controls = [row_rank_zscore(factors[n]) for n in ("reversal5", "mom20", "volatility20")]
    residual = np.full_like(y, np.nan)
    for t in np.flatnonzero(eval_mask):
        ok = np.isfinite(y[t])
        for x in controls:
            ok &= np.isfinite(x[t])
        if ok.sum() < MIN_NAMES:
            continue
        X = np.column_stack([np.ones(int(ok.sum()))] + [x[t, ok] for x in controls])
        beta = np.linalg.lstsq(X, y[t, ok], rcond=None)[0]
        residual[t, ok] = y[t, ok] - X @ beta
    out = {}
    for h in HORIZONS:
        vals = []
        for t in np.flatnonzero(eval_mask):
            if t + h + 1 < len(dates):
                ic = rank_ic(residual[t], fwd[h][t])
                if np.isfinite(ic):
                    vals.append(ic)
        out[str(h)] = summarize_ic(vals, h + 5)
    return out


def evaluate_factor(name, fac, dates, fwd, eval_mask):
    result = {"label": FACTOR_LABELS[name], "horizons": {}}
    plot_navs = {}
    for h in HORIZONS:
        ics, ic_dates, spreads = [], [], []
        qrets, allrets, abs_qrets, memberships, kept_dates = [], [], [], [], []
        for t in np.flatnonzero(eval_mask):
            if t + h + 1 >= len(dates):
                continue
            r = fwd[h][t]
            ok = np.isfinite(fac[t]) & np.isfinite(r)
            if ok.sum() < MIN_NAMES:
                continue
            ic = rank_ic(fac[t], r)
            if np.isfinite(ic):
                ics.append(ic)
                ic_dates.append(dates[t])
            idx = np.flatnonzero(ok)
            order = idx[np.argsort(fac[t, idx], kind="stable")]
            groups = np.array_split(order, N_GROUPS)
            if min(map(len, groups)) < 5:
                continue
            spreads.append(float(np.mean(r[groups[-1]]) - np.mean(r[groups[0]])))
            if h == 1:
                qrets.append([float(np.mean(r[g])) for g in groups])
                abs_qrets.append([float(np.mean(np.abs(r[g]))) for g in groups])
                allrets.append(float(np.mean(r[idx])))
                memberships.append([set(g.tolist()) for g in groups])
                kept_dates.append(dates[t])
        item = {
            "ic": summarize_ic(ics, h + 5),
            "q5_q1_mean_bps": float(np.mean(spreads) * 10000) if spreads else None,
        }
        if name != "volume_only" and h == 1:
            periods = {"2014-2018": ("2014", "2018"),
                       "2019-2022": ("2019", "2022"),
                       "2023-2026": ("2023", "2026")}
            item["subperiod_ic"] = {}
            for label, (lo, hi) in periods.items():
                vals = [v for v, d in zip(ics, ic_dates) if lo <= d[:4] <= hi]
                item["subperiod_ic"][label] = summarize_ic(vals, 6)
        if h == 1 and qrets:
            qr = np.asarray(qrets)
            ar = np.asarray(allrets)
            item["groups"] = {"Q%d" % (g + 1): {
                "daily_bps": float(qr[:, g].mean() * 10000),
                "abs_daily_bps": float(np.asarray(abs_qrets)[:, g].mean() * 10000),
                "win": float((qr[:, g] > 0).mean()),
            } for g in range(N_GROUPS)}
            turnover_cost = np.zeros((len(qrets), N_GROUPS))
            for i in range(len(qrets)):
                for g in range(N_GROUPS):
                    if i == 0:
                        turn = 1.0
                    else:
                        prev, cur = memberships[i - 1][g], memberships[i][g]
                        turn = 1 - len(prev & cur) / max(1, len(cur))
                    turnover_cost[i, g] = 2 * ONE_WAY_COST * turn
            ls_gross = qr[:, -1] - qr[:, 0]
            ls_net = ls_gross - turnover_cost[:, -1] - turnover_cost[:, 0]
            q5_net = qr[:, -1] - turnover_cost[:, -1]
            for key, vals in (("q5_gross", qr[:, -1]), ("q5_net", q5_net),
                              ("long_short_gross", ls_gross), ("long_short_net", ls_net),
                              ("equal_weight", ar)):
                p, nav = perf(vals)
                item[key] = p
                if key in ("q5_net", "long_short_net", "equal_weight"):
                    plot_navs[key] = nav
            item["q5_excess_net_bps"] = float(np.mean(q5_net - ar) * 10000)
            item["avg_daily_one_way_turnover_q5"] = float(
                np.mean(turnover_cost[:, -1] / (2 * ONE_WAY_COST)))
            item["dates"] = kept_dates
        result["horizons"][str(h)] = item
    return result, plot_navs


def event_study(dates, factors, fwd, eval_mask):
    vz, ret1 = factors["volume_only"], factors["ret1_internal"]
    base = eval_mask[:, None] & (np.abs(ret1) >= 0.01)
    high = base & (vz >= 2)
    low = base & (np.abs(vz) <= 0.5)
    out = {"definition": "放量z>=2且|当日收益|>=1%；低关注=|z|<=0.5且同收益条件",
           "high_events": int(high.sum()), "low_events": int(low.sum()), "horizons": {}}
    for h in HORIZONS:
        rr = fwd[h]
        valid = np.isfinite(rr)
        hi, lo = high & valid, low & valid
        up, down = hi & (ret1 > 0), hi & (ret1 < 0)
        market = valid & eval_mask[:, None]
        signed = np.sign(ret1[hi]) * rr[hi]

        def stats(mask):
            vals = rr[mask]
            return {"mean_bps": float(vals.mean() * 10000),
                    "median_bps": float(np.median(vals) * 10000),
                    "win": float((vals > 0).mean()), "n": int(len(vals))} if len(vals) else None

        out["horizons"][str(h)] = {
            "high_abs_bps": float(np.mean(np.abs(rr[hi])) * 10000) if hi.any() else None,
            "low_abs_bps": float(np.mean(np.abs(rr[lo])) * 10000) if lo.any() else None,
            "abs_ratio_high_low": float(np.mean(np.abs(rr[hi])) / np.mean(np.abs(rr[lo])))
                if hi.any() and lo.any() and np.mean(np.abs(rr[lo])) > 0 else None,
            "high_signed_bps": float(np.mean(signed) * 10000) if len(signed) else None,
            "continuation_win": float((signed > 0).mean()) if len(signed) else None,
            "up_event_raw": stats(up), "down_event_raw": stats(down),
            "market_raw": stats(market),
            "n_high": int(hi.sum()), "n_low": int(lo.sum()),
        }
    return out


def plot_report(results, navs, events):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(2, 2, figsize=(14, 9))

    ax = axes[0, 0]
    names = list(results)
    x = np.arange(len(names))
    width = 0.25
    for k, h in enumerate((1, 3, 5)):
        vals = [results[n]["horizons"][str(h)]["ic"] or {} for n in names]
        ax.bar(x + (k - 1) * width, [v.get("mean", 0) for v in vals], width, label="%d日IC" % h)
    ax.set_xticks(x)
    ax.set_xticklabels([FACTOR_LABELS[n] for n in names], rotation=22, ha="right")
    ax.axhline(0, color="gray", linewidth=0.7)
    ax.set_title("因子与未来收益的 Rank IC")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)

    ax = axes[0, 1]
    selected = ["volume_only", "stock_decay", "industry_decay", "theme_combo",
                "mom20", "reversal5", "reversal_plus_attention"]
    x = np.arange(len(selected))
    width = 0.15
    for g in range(N_GROUPS):
        vals = [results[n]["horizons"]["1"]["groups"]["Q%d" % (g + 1)]["daily_bps"] for n in selected]
        ax.bar(x + (g - 2) * width, vals, width, label="Q%d" % (g + 1))
    ax.set_xticks(x)
    ax.set_xticklabels([FACTOR_LABELS[n] for n in selected], rotation=22, ha="right")
    ax.axhline(0, color="gray", linewidth=0.7)
    ax.set_ylabel("下一日收益 bp")
    ax.set_title("五分组收益（Q1低 → Q5高）")
    ax.legend(ncol=5, fontsize=8)
    ax.grid(axis="y", alpha=0.25)

    ax = axes[1, 0]
    for name in ("theme_combo", "reversal5", "reversal_plus_attention"):
        for key, suffix in (("q5_net", "Q5多头净"), ("long_short_net", "多空净")):
            nav = navs.get(name, {}).get(key)
            if nav is not None:
                ax.plot(nav, label="%s %s" % (FACTOR_LABELS[name], suffix), linewidth=1.1)
    bench = navs.get("theme_combo", {}).get("equal_weight")
    if bench is not None:
        ax.plot(bench, label="沪深300池等权(未复权)", color="gray", linewidth=1.0)
    ax.set_title("日频调仓累计净值（含成本，对数轴）")
    ax.set_yscale("log")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.25)

    ax = axes[1, 1]
    hs = [str(h) for h in HORIZONS]
    high = [events["horizons"][h]["high_abs_bps"] for h in hs]
    low = [events["horizons"][h]["low_abs_bps"] for h in hs]
    x = np.arange(len(hs))
    ax.bar(x - 0.18, high, 0.36, label="高关注事件")
    ax.bar(x + 0.18, low, 0.36, label="低关注事件")
    ax.set_xticks(x)
    ax.set_xticklabels(["未来%s日" % h for h in hs])
    ax.set_ylabel("平均绝对收益 bp")
    ax.set_title("注意力是否放大后续波动")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)

    fig.suptitle("主题注意力代理因子回测 | 沪深300当前成分 | 2014-01~2026-12", fontsize=15)
    plt.tight_layout(rect=(0, 0, 1, 0.97))
    os.makedirs(os.path.dirname(PLOT_PNG), exist_ok=True)
    plt.savefig(PLOT_PNG, dpi=140)
    plt.close()


def print_summary(results, events, industries, residual):
    print("\n" + "=" * 100)
    print("注意力代理因子：下一交易日开盘成交，未来收益 Rank IC（HAC t 值修正重叠/自相关）")
    print("-" * 100)
    print("%-22s %9s %8s %8s %9s %9s %11s" % (
        "因子", "1日IC", "HAC-t", "IC>0", "3日IC", "5日IC", "1日多空bp"))
    for name, res in results.items():
        a = res["horizons"]["1"]
        i1, i3, i5 = (res["horizons"][str(h)]["ic"] or {} for h in (1, 3, 5))
        print("%-22s %9.4f %8.2f %7.1f%% %9.4f %9.4f %11.2f" % (
            FACTOR_LABELS[name], i1.get("mean", np.nan), i1.get("t_hac") or np.nan,
            100 * i1.get("positive", np.nan), i3.get("mean", np.nan), i5.get("mean", np.nan),
            a.get("q5_q1_mean_bps") or np.nan))
    print("\n组合因子分年度 IC：", results["theme_combo"]["horizons"]["1"].get("subperiod_ic"))
    print("行业数（至少3只样本）：%d；行业映射：%s" % (len(industries), INDUSTRY_CACHE))
    print("\n高/低关注事件的后续绝对波动：")
    for h in HORIZONS:
        e = events["horizons"][str(h)]
        print("  %2d日：高 %.1fbp / 低 %.1fbp，放大 %.2f 倍；方向延续胜率 %.1f%%，延续收益 %.1fbp" % (
            h, e["high_abs_bps"], e["low_abs_bps"], e["abs_ratio_high_low"],
            100 * e["continuation_win"], e["high_signed_bps"]))
        print("       上涨事件：均值/中位 %.1f/%.1fbp，胜率 %.1f%%；下跌事件：%.1f/%.1fbp，胜率 %.1f%%" % (
            e["up_event_raw"]["mean_bps"], e["up_event_raw"]["median_bps"], 100 * e["up_event_raw"]["win"],
            e["down_event_raw"]["mean_bps"], e["down_event_raw"]["median_bps"], 100 * e["down_event_raw"]["win"]))
    print("\n剔除反转/动量/波动率后的注意力独立 IC：", residual)
    combo = results["theme_combo"]["horizons"]["1"]
    print("\n主题组合：Q5净年化 %.1f%%，净夏普 %.2f；多空净年化 %.1f%%，净夏普 %.2f；Q5日换手 %.1f%%" % (
        100 * combo["q5_net"]["ann"], combo["q5_net"]["sharpe"],
        100 * combo["long_short_net"]["ann"], combo["long_short_net"]["sharpe"],
        100 * combo["avg_daily_one_way_turnover_q5"]))


def clean_for_json(obj):
    if isinstance(obj, dict):
        return {k: clean_for_json(v) for k, v in obj.items() if k != "dates"}
    if isinstance(obj, list):
        return [clean_for_json(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return None if not np.isfinite(obj) else float(obj)
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh-industry", action="store_true")
    args = ap.parse_args()
    warnings.filterwarnings("ignore", category=RuntimeWarning)

    klines = load_klines()
    names = {c: e.get("name", c) for c, e in klines.items()}
    dates, codes, px = build_ohlcv_panel(klines)
    print("[面板] %d 只 × %d 日，%s ~ %s" % (len(codes), len(dates), dates[0], dates[-1]))
    industries = load_industries(codes, names, refresh=args.refresh_industry)
    factors, used_groups = make_factors(dates, codes, px, industries)
    eval_mask = np.array([d >= START for d in dates])
    fwd = {h: forward_returns(px["open"], h) for h in HORIZONS}

    results, navs = {}, {}
    for name in FACTOR_LABELS:
        t0 = time.time()
        results[name], navs[name] = evaluate_factor(name, factors[name], dates, fwd, eval_mask)
        ic = results[name]["horizons"]["1"]["ic"] or {}
        print("[回测] %-16s 1日IC=%+.4f，HAC-t=%s，用时 %.1fs" % (
            FACTOR_LABELS[name], ic.get("mean", np.nan), str(ic.get("t_hac")), time.time() - t0))
    events = event_study(dates, factors, fwd, eval_mask)
    residual = residual_ic(dates, factors, fwd, eval_mask)
    plot_report(results, navs, events)
    print_summary(results, events, used_groups, residual)

    report = {
        "design": {
            "signal_time": "t日收盘后", "execution": "t+1开盘", "return": "t+1开盘到t+1+h开盘",
            "start": START, "end": dates[-1], "universe": "沪深300当前成分，存在存活偏差",
            "price_adjustment": "新浪未复权；>21%跳变剔除，现金分红仍使绝对收益略偏低",
            "one_way_cost": ONE_WAY_COST, "ic_tstat": "Newey-West HAC，lag=h+5",
            "attention_formula": "z=log量相对前60日z；方向=tanh(当日收益/2%)；强度=max(z,0)；半衰期2日共5日",
            "combo_formula": "0.5×横截面z(个股衰减信号)+0.5×横截面z(行业共振衰减信号)",
            "historical_text_limit": "新闻留档仅2026-09-20/21共147条，未做历史文本NLP回测",
            "short_caveat": "多空是诊断组合，A股个股空头不可视为可直接实施",
        },
        "industry_groups": used_groups,
        "factors": results,
        "attention_residual_ic_after_reversal_momentum_volatility": residual,
        "event_study": events,
        "plot": PLOT_PNG,
    }
    with open(REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(clean_for_json(report), f, ensure_ascii=False, indent=1, allow_nan=False)
    print("\n报告：", REPORT_JSON)
    print("图表：", PLOT_PNG)
    return 0


if __name__ == "__main__":
    sys.exit(main())
