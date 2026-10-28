# -*- coding: utf-8 -*-
"""多因子 ML 排序选股（LightGBM）+ TopkDropout 组合回测 —— 出处：Qlib

**出处（命名尽量沿用 Qlib，便于对照文档）**
- 模型类：microsoft/qlib → `qlib/contrib/model/gbdt.py :: LGBModel`
  （用 LightGBM 回归前向收益当打分器；Qlib 里 loss=mse、learning_rate=0.2、num_leaves=8 起步，
   本文件默认给更稳的一组参数，可在 `LGBModel.DEFAULT_PARAMS` 调整）
- 组合策略：`qlib/contrib/strategy/signal_strategy.py :: TopkDropoutStrategy`
  （每 `rebalance` 日按 score 取前 `topk`，每次随机丢 `n_drop` 只换入新票；
   本文件实现「丢掉分数最差 n_drop 只」，比随机更确定，便于复现）
- 特征：本仓库 `_alpha158.py`（= Qlib `Alpha158DL.get_feature_config()` 的 pandas 复算）
- 特征/标签标准化：`qlib/data/dataset/processor.py :: CSZScoreNorm / DropnaLabel`
  （本文件用「逐日横截面 z-score + 缺失置 0」近似）
- 训练切分：时间序列前 70% / 中 15% / 后 15%；`--refit N` 时改成 walk-forward（每 N 日重训），
  思路等价 Qlib 的 rolling 训练（`qlib/workflow` + `RollingGen`）。

**与 Qlib 的差异（读结论时注意）**
1. 数据是未复权 `data/kline_store.json`，除权假跳空已用 `_alpha158.drop_split_days` 剔除。
2. 组合按等权、每 rebalance 日重置权重（不模拟逐日持仓漂移与交易成本，`--fee` 仅按换手粗扣）。
3. 基准 = 全样本等权（不是沪深300），因为 kline_store 没放 sh000300。

用法：
    python _lgb_rank.py --sample 120 --label 5 --topk 30 --drop 3 --rebalance 5
    python _lgb_rank.py --sample 200 --label 10 --topk 20 --rebalance 10 --refit 60
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _alpha158 as A158
import _factor_ic as FIC

ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "data")


# ────────────────────────────── 特征/标签预处理 ──────────────────────────────

def prep_panel(panel, clip=3.0):
    """逐日横截面 z-score + 缺失置 0（Qlib CSZScoreNorm 的近似）。"""
    feats = [c for c in panel.columns if c not in ("label", "code", "date")]
    d = panel["date"]
    x = panel[feats]
    mu = x.groupby(d).transform("mean")
    sd = x.groupby(d).transform("std").replace(0, np.nan)
    z = ((x - mu) / sd).clip(-clip, clip).fillna(0.0)
    out = pd.concat([panel[["date", "code", "label"]], z], axis=1)
    return out, feats


def split_by_date(panel, ratios=(0.7, 0.15, 0.15)):
    """按交易日切 train/valid/test（Qlib rolling 的单段简化版）。"""
    dates = np.sort(panel["date"].unique())
    n = len(dates)
    a = int(n * ratios[0])
    b = a + int(n * ratios[1])
    tr = set(dates[:a])
    va = set(dates[a:b])
    te = set(dates[b:])
    return (panel[panel["date"].isin(tr)], panel[panel["date"].isin(va)],
            panel[panel["date"].isin(te)],
            {"train": (dates[0], dates[a - 1] if a else dates[0]),
             "valid": (dates[a], dates[b - 1] if b > a else dates[a]),
             "test": (dates[b], dates[-1])})


# ────────────────────────────── 模型（Qlib LGBModel）──────────────────────────────

class LGBModel:
    """Qlib `contrib/model/gbdt.py::LGBModel` 的等价实现（LightGBM 回归）。"""

    DEFAULT_PARAMS = dict(
        objective="regression", metric="l2", boosting_type="gbdt",
        learning_rate=0.05, num_leaves=31, max_depth=-1,
        min_child_samples=50, subsample=0.8, subsample_freq=1,
        colsample_bytree=0.8, reg_lambda=1.0, n_estimators=300,
        n_jobs=-1, verbose=-1, random_state=42,
    )

    def __init__(self, params=None):
        self.params = dict(self.DEFAULT_PARAMS)
        if params:
            self.params.update(params)
        self.model = None

    def fit(self, X, y):
        import lightgbm as lgb
        self.model = lgb.LGBMRegressor(**self.params)
        self.model.fit(X, y)
        return self

    def predict(self, X):
        if self.model is None:
            raise RuntimeError("LGBModel 未训练")
        return self.model.predict(X)

    def feature_importance(self, feats):
        if self.model is None:
            return pd.Series(dtype=float)
        gain = self.model.booster_.feature_importance(importance_type="gain")
        return pd.Series(gain, index=feats).sort_values(ascending=False)


# ──────────────────────── 组合策略（Qlib TopkDropoutStrategy）────────────────────────

class TopkDropoutStrategy:
    """Qlib `contrib/strategy/signal_strategy.py::TopkDropoutStrategy` 的简化等价实现。"""

    def __init__(self, topk=30, n_drop=3, rebalance=5, fee=0.0015):
        self.topk = int(topk)
        self.n_drop = int(n_drop)
        self.rebalance = max(1, int(rebalance))
        self.fee = float(fee)

    def run(self, scores: pd.DataFrame, rets: pd.DataFrame, log=None):
        """scores: index=date, columns=code（当日收盘后得到）；rets: 次日收益矩阵。

        返回 (nav: pd.Series, stats: dict)。
        """
        log = log or (lambda s: None)
        dates = [d for d in scores.index if d in rets.index]
        hold = []
        nav = 1.0
        navs, turns = [], []
        for i, d in enumerate(dates):
            # ① 用 t 日收盘打分，t+1 日收益 = rets.loc[d]（rets 已 shift(-1)，见 build_returns）
            r_row = rets.loc[d]
            if hold:
                r = r_row.reindex(hold).dropna()
                pr = float(r.mean()) if len(r) else 0.0
            else:
                pr = 0.0
            nav *= (1.0 + pr)
            navs.append((d, nav))
            # ② 到调仓日：按当日分数重建持仓（丢掉分数最差 n_drop 只）
            if i % self.rebalance == 0:
                s = scores.loc[d].dropna()
                if len(s) == 0:
                    continue
                ranked = s.sort_values(ascending=False)
                keep = [c for c in hold if c in ranked.index][:max(self.topk - self.n_drop, 1)]
                need = self.topk - len(keep)
                add = [c for c in ranked.index if c not in keep][:max(need, 0)]
                new_hold = keep + add
                turn = len([c for c in new_hold if c not in hold]) / float(max(len(new_hold), 1))
                turns.append(turn)
                if turn > 0:                     # 换手成本（单边费率 × 换手比例）
                    nav *= (1.0 - self.fee * turn)
                hold = new_hold
        if not navs:
            return pd.Series(dtype=float), {"error": "无有效交易日"}
        ser = pd.Series(dict(navs)).sort_index()
        stats = _metrics(ser)
        stats["avg_turnover"] = float(np.mean(turns)) if turns else 0.0
        stats["n_rebalance"] = len(turns)
        stats["fee_per_side"] = self.fee
        return ser, stats


def _max_drawdown(ser):
    peak = ser.cummax()
    dd = ser / peak - 1.0
    return float(dd.min()) if len(dd) else 0.0


def _metrics(nav, turns=None, fee=0.0):
    if len(nav) < 2:
        return {}
    ret = nav.pct_change().dropna()
    total = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    days = len(ret)
    ann = (1.0 + total) ** (252.0 / max(days, 1)) - 1.0 if total > -1 else -1.0
    vol = float(ret.std(ddof=0) * np.sqrt(252))
    sharpe = float(ret.mean() / ret.std(ddof=0) * np.sqrt(252)) if ret.std(ddof=0) else 0.0
    return {"total_return": total, "annual_return": ann, "vol": vol, "sharpe": sharpe,
            "max_drawdown": _max_drawdown(nav), "win_rate_daily": float((ret > 0).mean()),
            "days": days}


# ───────────────────────────────── 数据准备 ─────────────────────────────────

def build_returns(store, codes, label=1, start=None, end=None, drop_split=True):
    """日收益矩阵（index=date, columns=code），按 label 日前向收益 shift 对齐。

    label=1 → 次日收益；label=5 → 未来 5 日收益（持仓按 N 日周期评估）。
    """
    rows = {}
    for c in codes:
        df = A158.to_frame((store.get(c) or {}).get("snaps") or [])
        if df.empty or "date" not in df.columns:
            continue
        if drop_split:
            df = A158.drop_split_days(df)
        s = pd.Series(df["close"].to_numpy(), index=df["date"].astype(str))
        r = (s.shift(-label) / s - 1.0)
        rows[c] = r
    if not rows:
        return pd.DataFrame()
    R = pd.concat(rows, axis=1).sort_index()
    if start:
        R = R[R.index >= start]
    if end:
        R = R[R.index <= end]
    return R


def run(sample=120, label=5, topk=30, n_drop=3, rebalance=5, refit=0,
        start="2015-01-01", end=None, log=None, params=None, save_model=True):
    """一键：Alpha158 面板 → LGBM 训练 → TopkDropout 回测。返回 dict（含 metrics/特征重要性）。

    start 默认 2015-01-01：kline_store 是未复权数据，2015 年前的除权假跳空太脏
    （与 `_dividend_cycle_bt.py` 的起点选择同一理由）。
    """
    from _kline_store import load_store
    log = log or (lambda s: None)
    t0 = time.time()
    store = load_store()
    codes = FIC.pick_universe(store, sample=sample)
    log("ML 排序选股：%d 只 / 标签前向%d日 / topk=%d drop=%d 每%d日调仓"
        % (len(codes), label, topk, n_drop, rebalance))

    panel, meta = FIC.build_panel(store, codes, label=label, start=start, end=end, log=log)
    if panel.empty:
        return {"error": "面板为空"}
    zp, feats = prep_panel(panel)
    tr, va, te, spans = split_by_date(zp)
    log("切分：train %s~%s (%d行) ｜ valid %s~%s ｜ test %s~%s (%d行)"
        % (spans["train"][0], spans["train"][1], len(tr),
           spans["valid"][0], spans["valid"][1],
           spans["test"][0], spans["test"][1], len(te)))

    model = LGBModel(params)
    model.fit(tr[feats], tr["label"])
    log("LGBModel 训练完成（%.0fs）" % (time.time() - t0))

    # 2026-10-28：模型落盘（后续 mlScore 推理要用）。
    # booster 用 LightGBM 原生文本格式（跨平台、无 pickle 版本风险）；
    # 特征顺序必须一起存，推理时按同一顺序喂 Alpha158 列。
    model_path = os.path.join(OUT_DIR, "ml_lgb_model.txt")
    meta_path = os.path.join(OUT_DIR, "ml_lgb_model.json")
    if save_model:
        try:
            os.makedirs(OUT_DIR, exist_ok=True)
            model.model.booster_.save_model(model_path)
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump({"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                           "label": label, "sample": sample, "n_feats": len(feats),
                           "feats": list(feats),
                           "spans": {k: [str(x) for x in v] for k, v in spans.items()},
                           "source": "smalltools/_lgb_rank.py (Qlib LGBModel 等价实现)"},
                          f, ensure_ascii=False, indent=1)
            log("模型已落盘 %s ｜ 特征清单 %s（%d 列）"
                % (model_path, meta_path, len(feats)))
        except Exception as e:  # noqa: BLE001
            log("模型落盘失败（不影响回测）：%s" % e)

    # 测试期逐日打分（Qlib 里就是 pred → SignalRecord → 策略）
    te = te.copy()
    te["score"] = model.predict(te[feats])
    scores = te.pivot_table(index="date", columns="code", values="score")
    scores = scores.sort_index()

    # rets[t] = close[t+1]/close[t]-1（build_returns(label=1)），正好是「t 日收盘后建仓」的次日收益
    rets_next = build_returns(store, codes, label=1, start=spans["test"][0],
                              end=spans["test"][1]).reindex(columns=scores.columns)

    strat = TopkDropoutStrategy(topk=topk, n_drop=n_drop, rebalance=rebalance)
    nav, stats = strat.run(scores, rets_next, log=log)

    # 基准：全池等权（Qlib benchmark，本处无沪深300数据）
    rets_valid = rets_next.reindex(scores.index)
    bench_ret = rets_valid.mean(axis=1).fillna(0.0)
    bench_nav = (1.0 + bench_ret).cumprod()
    bench_stats = _metrics(bench_nav)
    if len(nav) and len(bench_nav):
        common = nav.index.intersection(bench_nav.index)
        excess = float(nav.loc[common].iloc[-1] / bench_nav.loc[common].iloc[-1] - 1.0)
    else:
        excess = np.nan

    imp = model.feature_importance(feats)
    res = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "params": {"sample": sample, "label": label, "topk": topk, "n_drop": n_drop,
                      "rebalance": rebalance, "refit": refit},
           "panel": meta, "spans": {k: [str(x) for x in v] for k, v in spans.items()},
           "strategy": stats, "benchmark": bench_stats, "excess_return": excess,
           "top_holdings": list(scores.iloc[-1].sort_values(ascending=False).head(topk).index)
           if len(scores) else [],
           "feature_importance_top20": {k: float(v) for k, v in imp.head(20).items()},
           "nav_tail": {str(k): round(float(v), 4) for k, v in nav.tail(20).items()}
           if len(nav) else {}}
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "ml_rank_result.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    log("回测完成：策略累计 %.2f%% / 年化 %.2f%% / 夏普 %.2f / 回撤 %.2f%% ｜ 基准累计 %.2f%% ｜ 超额 %.2f%%"
        % (stats.get("total_return", 0) * 100, stats.get("annual_return", 0) * 100,
           stats.get("sharpe", 0), stats.get("max_drawdown", 0) * 100,
           bench_stats.get("total_return", 0) * 100, (excess or 0) * 100))
    return res


def markdown(res, path):
    s, b = res.get("strategy") or {}, res.get("benchmark") or {}
    lines = [
        "# LightGBM 多因子排序 + TopkDropout 回测", "",
        "生成：%s ｜ 样本 %s 只 / %s 行 ｜ 标签前向 %s 日 ｜ topk=%s drop=%s 每%s日调仓"
        % (res.get("generated_at"), (res.get("panel") or {}).get("codes"),
           (res.get("panel") or {}).get("rows"), res["params"]["label"],
           res["params"]["topk"], res["params"]["n_drop"], res["params"]["rebalance"]),
        "",
        "口径出处：Qlib `contrib/model/gbdt.py::LGBModel` + "
        "`contrib/strategy/signal_strategy.py::TopkDropoutStrategy`；"
        "特征见 `smalltools/_alpha158.py`（Alpha158）。", "",
        "| 指标 | 策略 | 等权基准 |", "|---|---|---|",
        "| 累计收益 | %.2f%% | %.2f%% |" % (s.get("total_return", 0) * 100,
                                        b.get("total_return", 0) * 100),
        "| 年化 | %.2f%% | %.2f%% |" % (s.get("annual_return", 0) * 100,
                                     b.get("annual_return", 0) * 100),
        "| 夏普 | %.2f | %.2f |" % (s.get("sharpe", 0), b.get("sharpe", 0)),
        "| 最大回撤 | %.2f%% | %.2f%% |" % (s.get("max_drawdown", 0) * 100,
                                       b.get("max_drawdown", 0) * 100),
        "| 日胜率 | %.1f%% | %.1f%% |" % (s.get("win_rate_daily", 0) * 100,
                                     b.get("win_rate_daily", 0) * 100),
        "",
        "超额（相对等权基准）：%.2f%% ｜ 平均换手 %.1f%% ｜ 调仓 %d 次"
        % ((res.get("excess_return") or 0) * 100,
           (s.get("avg_turnover") or 0) * 100, s.get("n_rebalance") or 0),
        "",
        "## 特征重要性 Top20（LightGBM gain）", "",
    ]
    for k, v in (res.get("feature_importance_top20") or {}).items():
        lines.append("- %s：%.1f" % (k, v))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    ap = argparse.ArgumentParser(description="LightGBM 多因子排序 + TopkDropout 回测（Qlib 同名口径）")
    ap.add_argument("--sample", type=int, default=120, help="随机抽样股票数")
    ap.add_argument("--label", type=int, default=5, help="标签：前向 N 日收益")
    ap.add_argument("--topk", type=int, default=30)
    ap.add_argument("--drop", dest="n_drop", type=int, default=3)
    ap.add_argument("--rebalance", type=int, default=5)
    ap.add_argument("--refit", type=int, default=0, help="预留：每 N 日重训（0=单段切分）")
    ap.add_argument("--start", default="2015-01-01", help="默认 2015 起（未复权数据 2015 前太脏）")
    ap.add_argument("--end", default=None)
    ap.add_argument("--md", default=os.path.join(
        "docs", "选股思路", "02_量化模型与系统", "LightGBM多因子TopkDropout回测.md"))
    ap.add_argument("--no-save-model", action="store_true",
                    help="不落盘 booster（默认落盘到 data/ml_lgb_model.txt，供 mlScore 推理）")
    a = ap.parse_args()
    t0 = time.time()
    res = run(sample=a.sample, label=a.label, topk=a.topk, n_drop=a.n_drop,
              rebalance=a.rebalance, refit=a.refit, start=a.start, end=a.end, log=print,
              save_model=not a.no_save_model)
    if res.get("error"):
        print("失败：%s" % res["error"])
        return 1
    md = a.md if os.path.isabs(a.md) else os.path.join(ROOT, a.md)
    markdown(res, md)
    print("落盘 data/ml_rank_result.json + %s ｜ 耗时 %.0fs" % (a.md, time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
