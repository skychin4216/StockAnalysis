# -*- coding: utf-8 -*-
"""Alpha158 因子有效性体检（IC / RankIC / ICIR / 分层收益）——出处：Qlib

**出处（与 Qlib 对应关系）**
- IC / RankIC 图与统计：microsoft/qlib → `qlib/contrib/report/analysis_position/score_ic.py :: IC`
- 指标定义：`qlib/contrib/evaluate.py :: pred_ic`（Pearson IC）、`pred_icir`（ICIR = mean/std）、
  `pred_autocorr`（因子自相关/换手，本文件未实现）
- 分层收益（decile / 分位组年化）：`qlib/contrib/report/analysis_position/risk_analysis.py`
  + `qlib/contrib/evaluate.py :: pred_long_short`（top-bottom 多空组合）
- 因子定义与计算：本仓库 `alpha158.py`（Qlib `Alpha158DL.get_feature_config()` 的 pandas 复算）

**统计口径**
- 每个交易日做**横截面** Spearman 秩相关（= Qlib 的 RankIC），再对时间序列取均值/标准差。
- `icir = mean(IC)/std(IC)`；`t = icir * sqrt(交易日数)`（Qlib evaluate 同口径）。
- 分层：每个交易日按因子值分 10 组（Q0 最小 … Q9 最大），统计各组前向 `--label` 日平均收益，
  `monotonic` = 组序号与组收益的 Spearman 相关（越接近 ±1 越单调，±0.8 以上算可用）。
- 数据是未复权 kline_store → 默认 `--drop-split` 剔除 |日涨跌|>25% 的疑似除权日。

用法：
    python factor_ic.py --sample 120 --label 5 --start 2019-01-01
    python factor_ic.py --sample 300 --label 5 --workers 6 --out data/factor_ic_report.csv
"""
import argparse
import json
import time
from datetime import datetime

import numpy as np
import pandas as pd

import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

from ai import alpha158 as A158 

OUT_DIR = _os.path.join(_ROOT, "data")


def pick_universe(store, min_rows=600, sample=None, seed=42):
    """从 kline_store 选个股（排除指数），要求历史足够长。"""
    codes = [c for c in store if A158.is_stock(c)
             and len((store[c] or {}).get("snaps") or []) >= min_rows]
    codes.sort()
    if sample and sample < len(codes):
        rng = np.random.default_rng(seed)
        codes = list(rng.choice(codes, size=sample, replace=False))
        codes.sort()
    return codes


def build_panel(store, codes, label=5, start=None, end=None, drop_split=True,
                log=None, min_rows=600):
    """逐票算 Alpha158 + 前向收益，拼成长表 (date, code) × 因子/标签。

    返回 (panel_df, meta)：
        panel_df.columns = 158 因子 + ["label", "code"]
        meta = {"codes": n, "rows": n, "start": ..., "end": ...}
    """
    log = log or (lambda s: None)
    frames = []
    t0 = time.time()
    for i, code in enumerate(codes, 1):
        ent = store.get(code) or {}
        df = A158.to_frame(ent.get("snaps") or [])
        if len(df) < max(A158.WINDOWS) + label + 5:
            continue
        if drop_split:
            df = A158.drop_split_days(df)
        feats = A158.compute(df)
        if feats.empty:
            continue
        lab = A158.forward_return(df["close"], n=label,
                                 drop_split_thr=0.25 if drop_split else 0)
        feats = feats.copy()
        feats["label"] = lab.values
        feats["code"] = code
        feats["date"] = df["date"].values if "date" in df.columns else df.index.astype(str)
        if start:
            feats = feats[feats["date"] >= start]
        if end:
            feats = feats[feats["date"] <= end]
        feats = feats.dropna(subset=["label"])
        if len(feats):
            frames.append(feats)
        if i % 20 == 0 or i == len(codes):
            log("  面板 %d/%d 只（累计 %d 行，%.0fs）"
                % (i, len(codes), sum(len(f) for f in frames), time.time() - t0))
    if not frames:
        return pd.DataFrame(), {"codes": 0, "rows": 0}
    panel = pd.concat(frames, ignore_index=True)
    meta = {"codes": len(frames), "rows": len(panel),
            "start": str(panel["date"].min()), "end": str(panel["date"].max())}
    return panel, meta


def daily_rank_ic(panel, factors=None, min_cs=20):
    """逐日横截面 RankIC → DataFrame(index=date, columns=factor)（一次矩阵运算，勿逐日循环）。"""
    factors = factors or [c for c in panel.columns
                          if c not in ("label", "code", "date")]
    d = panel["date"]
    xr = panel.groupby("date")[factors].rank()
    yr = panel.groupby("date")["label"].rank()
    # 每日横截面样本数不足的日期整行置 NaN
    cnt = panel.groupby("date")[factors[0]].count()
    ok_dates = set(cnt[cnt >= min_cs].index)
    keep = d.isin(ok_dates)
    xr, yr, d2 = xr[keep], yr[keep], d[keep]
    xc = xr - xr.groupby(d2).transform("mean")
    yc = yr - yr.groupby(d2).transform("mean")
    num = xc.mul(yc, axis=0).groupby(d2).sum()
    denx = (xc ** 2).groupby(d2).sum()
    deny = (yc ** 2).groupby(d2).sum()
    # 浮点误差会让乘积出现 -1e-13 之类，np.sqrt 会告警 → 先 clip 到 0
    den = np.sqrt(denx.mul(deny, axis=0).clip(lower=0))
    return num.div(den.replace(0, np.nan), axis=0).sort_index()


def decile_stats(panel, factors=None, n_bins=10, min_cs=None):
    """分层收益：每日按因子值分 n_bins 组 → 各组平均前向收益 → 全样本均值（向量化）。"""
    factors = factors or [c for c in panel.columns
                          if c not in ("label", "code", "date")]
    min_cs = min_cs or n_bins * 2
    d = panel["date"]
    cnt = panel.groupby("date")[factors[0]].count()
    keep = d.isin(set(cnt[cnt >= min_cs].index))
    p = panel[keep]
    if p.empty:
        return pd.DataFrame(index=factors)
    pct = p.groupby("date")[factors].rank(pct=True)
    bucket = np.clip((pct * n_bins).to_numpy(dtype=float), 0, n_bins - 1e-9)
    bucket = np.floor(np.nan_to_num(bucket, nan=-1)).astype(int)
    lab = p["label"].to_numpy(dtype=float)
    rows = {}
    for b in range(n_bins):
        m = (bucket == b)
        cnt_b = m.sum(axis=0)
        with np.errstate(invalid="ignore"):
            mean_b = np.where(cnt_b > 0,
                              np.nansum(np.where(m, lab[:, None], np.nan), axis=0) / cnt_b,
                              np.nan)
        rows["Q%d" % b] = mean_b
    out = pd.DataFrame(rows, index=factors)
    return out


def report(panel, factors=None, n_bins=10):
    """汇总成一张体检表（与 Qlib IC/ICIR 口径一致）。"""
    ic = daily_rank_ic(panel, factors)
    dec = decile_stats(panel, factors, n_bins)
    rows = []
    for f in ic.columns:
        s = ic[f].dropna()
        n = len(s)
        if n < 20:
            continue
        mean, std = float(s.mean()), float(s.std(ddof=0))
        icir = mean / std if std else np.nan
        t = icir * np.sqrt(n) if std else np.nan
        q = dec.loc[f] if f in dec.index else None
        mono = np.nan
        spread = np.nan
        if q is not None and q.notna().sum() >= n_bins:
            idx = np.arange(len(q), dtype=float)
            mono = float(pd.Series(idx).corr(pd.Series(q.values), method="spearman"))
            spread = float(q.iloc[-1] - q.iloc[0])
        rows.append({"factor": f, "n_days": n, "ic_mean": mean, "ic_std": std,
                     "icir": icir, "t": t, "ic_pos_ratio": float((s > 0).mean()),
                     "decile_monotonic": mono, "decile_spread": spread})
    rep = pd.DataFrame(rows)
    if not rep.empty:
        rep["abs_ic"] = rep["ic_mean"].abs()
        rep = rep.sort_values("abs_ic", ascending=False).reset_index(drop=True)
    return rep, ic, dec


def save(rep, ic, dec, meta, label, out_csv=None, out_md=None):
    _os.makedirs(OUT_DIR, exist_ok=True)
    if out_md and not _os.path.isabs(out_md):
        out_md = _os.path.join(_ROOT, out_md)
    out_csv = out_csv or _os.path.join(OUT_DIR, "factor_ic_report.csv")
    rep.to_csv(out_csv, index=False, encoding="utf-8-sig")
    with open(_os.path.join(OUT_DIR, "factor_ic_raw.json"), "w", encoding="utf-8") as f:
        json.dump({"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "label_days": label, "meta": meta,
                   "ic_daily": {k: [None if pd.isna(v) else round(float(v), 6)
                                    for v in ic[k].tolist()] for k in ic.columns},
                   "ic_dates": list(ic.index)}, f, ensure_ascii=False)
    if out_md:
        top = rep.head(25)
        lines = ["# Alpha158 因子体检（RankIC / ICIR / 分层）", "",
                 "生成时间：%s ｜ 标签：前向 %d 日收益 ｜ 样本：%d 只 / %d 行 ｜ %s ~ %s"
                 % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), label,
                    meta.get("codes"), meta.get("rows"), meta.get("start"), meta.get("end")),
                 "",
                 "口径出处：Qlib `score_ic.py::IC` / `evaluate.py::pred_ic, pred_icir`；"
                 "因子定义见 `smalltools/ai/alpha158.py`。",
                 "", "| 因子 | IC均值 | ICIR | t值 | IC>0占比 | 分层单调性 | Q9-Q0 |",
                 "|---|---|---|---|---|---|---|"]
        for _, r in top.iterrows():
            lines.append("| %s | %.4f | %.3f | %.2f | %.1f%% | %s | %s |" % (
                r["factor"], r["ic_mean"], r["icir"], r["t"], r["ic_pos_ratio"] * 100,
                "—" if pd.isna(r["decile_monotonic"]) else "%.2f" % r["decile_monotonic"],
                "—" if pd.isna(r["decile_spread"]) else "%.2f%%" % (r["decile_spread"] * 100)))
        with open(out_md, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return out_csv


def run(sample=120, label=5, start=None, end=None, workers=1, n_bins=10,
        log=None, codes=None, out_md=None):
    """一键体检（GUI/CLI 共用入口）。返回 (rep, meta)。"""
    from kline.kline_store import load_store
    log = log or (lambda s: None)
    store = load_store()
    codes = codes or pick_universe(store, sample=sample)
    log("因子体检开始：%d 只 / 标签前向%d日 / start=%s" % (len(codes), label, start or "全部"))
    panel, meta = build_panel(store, codes, label=label, start=start, end=end, log=log)
    if panel.empty:
        log("面板为空（样本不足）")
        return pd.DataFrame(), meta
    rep, ic, dec = report(panel, n_bins=n_bins)
    out = save(rep, ic, dec, meta, label, out_md=out_md)
    log("完成：%d 个因子有 IC，落盘 %s" % (len(rep), out))
    return rep, meta


def main():
    ap = argparse.ArgumentParser(description="Alpha158 因子有效性体检（IC/ICIR/分层）")
    ap.add_argument("--sample", type=int, default=120, help="随机抽样股票数（0=全池）")
    ap.add_argument("--label", type=int, default=5, help="标签：前向 N 日收益")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--bins", type=int, default=10)
    ap.add_argument("--workers", type=int, default=1, help="预留（当前单进程）")
    ap.add_argument("--md", default=_os.path.join(
        "docs", "选股思路", "02_量化模型与系统", "Alpha158因子体检.md"))
    a = ap.parse_args()
    t0 = time.time()
    rep, meta = run(sample=(a.sample or None), label=a.label, start=a.start, end=a.end,
                    n_bins=a.bins, log=print, out_md=a.md)
    if not rep.empty:
        cols = ["factor", "ic_mean", "icir", "t", "ic_pos_ratio",
                "decile_monotonic", "decile_spread"]
        print(rep[cols].head(20).to_string(index=False,
                                          float_format=lambda x: "%.4f" % x))
    print("耗时 %.0fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
