# -*- coding: utf-8 -*-
"""Win-Rate 元闸门（A 方案落地）：把上游候选池二次过滤，目标从「收益」改为「5日上涨概率」。

背景（用户 2026-09-24 诊断）：
  quant_pick 输入源（三周期 dag + 轮选候选）前向 5 日盲持 胜率仅 41.5%、均值 +2.0%、
  盈亏比 3.19 —— 不是「票不涨」，是「涨的只占 41%、跌的占 59」。精选层只能在已有池里
  重排，补不了胜率。_walk_forward 只拟合「卖出规则」、目标收益优先，碰不到入场池胜率。
  故本模块在「输入池」上训练一个预测「未来5日是否上涨」的分类器，做二次过滤，验证
  OOS 胜率能否从 ~41% 拉到 >52%。

方法（严格无未来函数）：
  输入池 = _records/selected_*.json 的四周期信号（上游闸门历史输出）= quant_pick 实际消费的候选。
  特征   = 复用 _ml_predict.build_stock_features（10 维：粘合度/量比/距高跌幅/粘合天数/
           当日涨幅/换手/动量5/MA60乖离/MA250乖离/方向）。
  标签   = y_h5：未来 5 日收盘涨幅 > 0 记为 1（统一 5 日口径，不论原周期）。
  切分   = 按月滚动 expanding walk-forward：训练用 < 测试月 全部历史，测试用该月信号。
  模型   = KNeighborsClassifier（与 _ml_predict 一致，无 XGB 依赖）；预测 win-prob。
  选择   = 测试月内按 win-prob 降序取 Top-K（默认 30%），统计该子集 OOS 胜率 vs 全池基线。

产出：_records/winrate_gate.json + 控制台对比表（各周期 基线胜率 / OOS选中胜率 / 提升）。
用法：
  python _winrate_gate.py                # 默认 Top30% 选择
  python _winrate_gate.py --top 0.5      # 只选 win-prob>=0.5 的预测赢家
  python _winrate_gate.py --periods 超短,短线
"""
import argparse
import json
import os
import sys
import time

import numpy as np
import pandas as pd
from sklearn.neighbors import KNeighborsClassifier
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _ml_predict import build_stock_features, FEATURES, PERIODS  # noqa: E402
from _full_cycle_backtest import load_cache  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD_DIR = os.path.join(HERE, "_records")
PERIODS = PERIODS  # ["超短","短线","中线","长线"]


def load_universe(cache, want_periods):
    """selected_*.json 的四周期信号 → DataFrame(date, code, period, 10特征, y_h5, fwd_h5)。"""
    feat_cache = {}
    rows = []
    if not os.path.isdir(RECORD_DIR):
        return None
    files = sorted(f for f in os.listdir(RECORD_DIR)
                   if f.startswith("selected_") and f.endswith(".json"))
    for f in files:
        rec = json.load(open(os.path.join(RECORD_DIR, f), encoding="utf-8"))
        for period, sigs in (rec.get("signals") or {}).items():
            if period not in want_periods:
                continue
            for sig in sigs:
                code, asof = sig[0], sig[2]
                df = feat_cache.get(code)
                if df is None:
                    snaps = cache.get(code, {}).get("snaps") or []
                    df = build_stock_features(snaps)
                    if df is None:
                        continue
                    feat_cache[code] = df
                idx = df["date"].searchsorted(asof, side="right") - 1
                if idx < 0:
                    continue
                row = df.iloc[idx]
                y = row.get("y_h5")
                if y is None or (isinstance(y, float) and np.isnan(y)):
                    continue
                recd = {"date": row["date"], "code": code, "period": period,
                        "y": int(y), "fwd": float(row["fwd_h5"])}
                bad = False
                for k in FEATURES:
                    v = row[k]
                    try:
                        v = float(v)
                    except (TypeError, ValueError):
                        v = float("nan")
                    if not np.isfinite(v):  # inf/nan（停牌股 vol20=0 → volumeRatio=∞）
                        v = float("nan")
                    recd[k] = v
                # 任一特征非有限 → 丢弃该行（避免 KNN 校验报错）
                if any(not np.isfinite(recd[k]) for k in FEATURES):
                    bad = True
                if not bad:
                    rows.append(recd)
    if not rows:
        return None
    data = pd.DataFrame(rows).dropna().reset_index(drop=True)
    return data.sort_values("date").reset_index(drop=True)


def walk_forward_period(data, top_frac):
    """单周期 expanding walk-forward：返回逐月 (base_wr, sel_wr, sel_n, base_n, auc)。"""
    months = sorted(data["date"].str[:7].unique())
    out = []
    for i in range(1, len(months)):
        m = months[i]
        tr = data[data["date"].str[:7] < m]
        te = data[data["date"].str[:7] == m]
        if len(tr) < 80 or len(te) < 8:
            continue
        Xtr, ytr = tr[FEATURES].values, tr["y"].values
        Xte, yte = te[FEATURES].values, te["y"].values
        if len(np.unique(ytr)) < 2 or len(np.unique(yte)) < 2:
            continue
        clf = KNeighborsClassifier(n_neighbors=10, weights="distance", n_jobs=-1)
        clf.fit(Xtr, ytr)
        p = clf.predict_proba(Xte)[:, 1]
        auc = roc_auc_score(yte, p)
        base_wr = float(yte.mean())
        n_sel = max(1, int(len(te) * top_frac))
        order = np.argsort(-p)
        sel_idx = order[:n_sel]
        sel_wr = float(yte[sel_idx].mean())
        out.append(dict(month=m, base_wr=base_wr, sel_wr=sel_wr,
                         base_n=len(te), sel_n=n_sel, auc=auc))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=float, default=0.30,
                    help="测试月内按 win-prob 取 Top 比例（0~1）；设 1.0=不筛选仅看 AUC")
    ap.add_argument("--periods", default=",".join(PERIODS))
    args = ap.parse_args()
    want = [p for p in args.periods.split(",") if p in PERIODS]
    top = args.top

    cache = load_cache()
    print("缓存 %d 只 | 复用 _ml_predict 10 维特征 | 标签=未来5日上涨(y_h5) | "
          "按月 expanding walk-forward" % len(cache))
    universe = load_universe(cache, want)
    if universe is None:
        print("无可用输入池样本（selected_*.json 缺失？）")
        return 1
    print("输入池样本 %d 条 | 日期 %s~%s | 全池 5日胜率基线=%.1f%%"
          % (len(universe), universe.date.iloc[0], universe.date.iloc[-1],
             universe["y"].mean() * 100))

    summary = {}
    print("\n%-6s %8s %8s %8s %8s %9s" % ("周期", "基线WR", "OOS选中WR", "提升", "月份数", "AUC均值"))
    print("-" * 56)
    all_base, all_sel, all_n_base, all_n_sel = [], [], 0, 0
    for period in want:
        d = universe[universe["period"] == period]
        if len(d) < 150:
            print("%-6s 样本不足(%d) 跳过" % (period, len(d)))
            continue
        res = walk_forward_period(d, top)
        if not res:
            continue
        base = np.mean([r["base_wr"] for r in res]) * 100
        sel = np.mean([r["sel_wr"] for r in res]) * 100
        auc = np.mean([r["auc"] for r in res])
        nb = sum(r["base_n"] for r in res)
        ns = sum(r["sel_n"] for r in res)
        lift = sel - base
        print("%-6s %7.1f%% %7.1f%% %+7.1fpp %6d %9.3f" % (period, base, sel, lift, len(res), auc))
        summary[period] = dict(base_wr=base, sel_wr=sel, lift_pp=lift,
                               n_months=len(res), auc=auc, base_n=nb, sel_n=ns)
        all_base.extend([r["base_wr"] for r in res])
        all_sel.extend([r["sel_wr"] for r in res])
        all_n_base += nb
        all_n_sel += ns
    if all_base:
        ob = np.mean(all_base) * 100
        os_ = np.mean(all_sel) * 100
        print("-" * 56)
        print("%-6s %7.1f%% %7.1f%% %+7.1fpp %6d" %
              ("合计", ob, os_, os_ - ob, len(all_base)))
        summary["__overall__"] = dict(base_wr=ob, sel_wr=os_,
                                      lift_pp=os_ - ob, n_months=len(all_base),
                                      base_n=all_n_base, sel_n=all_n_sel)
        verdict = "✅ 元闸门可把输入池 OOS 胜率拉过 50%" if os_ >= 52 else \
                  ("⚠️ 胜率有提升但未稳过 52%" if os_ > ob else "❌ 元闸门未提升胜率")
        print("结论：%s" % verdict)
    with open(os.path.join(RECORD_DIR, "winrate_gate.json"), "w", encoding="utf-8") as f:
        json.dump(dict(top_frac=top, summary=summary,
                       generated_at=time.strftime("%Y-%m-%d %H:%M:%S")),
                  f, ensure_ascii=False, indent=1)
    print("结果已存 _records/winrate_gate.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
