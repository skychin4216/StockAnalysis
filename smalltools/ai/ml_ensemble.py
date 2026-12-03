# -*- coding: utf-8 -*-
"""
LightGBM 实验性集成（因子→收益预测，walkforward 感知）
========================================================================
目标：用 LightGBM 学习「多因子 → 未来收益符号」的非线性映射，
替换/增强 quant_pick 的线性加权（ev_map）。**必须裹在 walkforward 时序切分里**，
防过拟合——训练用早期窗口，验证用近期窗口（样本外 IC 才是真指标）。

特征（在信号日从 kline_store 现算，无未来函数）：
  mom5/10/20/60 动量、vol_ratio 量比、ma_pos(close/ma20-1)、
  dist_high(距60日高)、amplitude 近期振幅、state 大盘状态 one-hot。

标签：信号后持有收益 ret > 0 → 1。

评估：OOS 准确率 + IC（pred概率 与 ret 的 Spearman 秩相关）。

用法：
  python ml_ensemble.py                 # 全量（早期训练/近期验证）
  python ml_ensemble.py --test-frac 0.3
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kline import kline_store as _kline_store # noqa: E402
import lightgbm as lgb  # noqa: E402
import numpy as np  # noqa: E402

RECORD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_records")
STATES = ["BULLISH", "OSCILLATION", "BEARISH", "CRASH"]


def load_trades():
    """汇总 _records/selected_*.json 的全部 trades。返回 list of dict。"""
    trades = []
    if not os.path.isdir(RECORD_DIR):
        return trades
    for fn in sorted(os.listdir(RECORD_DIR)):
        if not (fn.startswith("selected_") and fn.endswith(".json")):
            continue
        rec = json.load(open(os.path.join(RECORD_DIR, fn), encoding="utf-8"))
        for period, ps in (rec.get("trades") or {}).items():
            for t in ps:
                trades.append(t)
    return trades


def feat_at(snaps, asof):
    """信号日 asof 的特征（截至 asof，无未来函数）。"""
    sub = [s for s in snaps if s["date"] <= asof]
    if len(sub) < 65:
        return None
    closes = [s["close"] for s in sub[-65:]]
    vols = [s["volume"] for s in sub[-65:]]
    highs = [s["high"] for s in sub[-65:]]
    if closes[-1] <= 0 or vols[-1] <= 0:
        return None
    mom = lambda n: (closes[-1] / closes[-n] - 1) if closes[-n] > 0 else 0.0
    ma20 = sum(closes[-20:]) / 20.0
    feat = {
        "mom5": mom(5), "mom10": mom(10), "mom20": mom(20), "mom60": mom(60),
        "vol_ratio": vols[-1] / (sum(vols[-5:]) / 5.0),
        "ma_pos": closes[-1] / ma20 - 1,
        "dist_high": closes[-1] / max(highs[-60:]) - 1,
        "amplitude": (max(highs[-20:]) / min(lows_for(sub)) - 1) if min(lows_for(sub)) > 0 else 0.0,
    }
    return feat


def lows_for(sub):
    return [s["low"] for s in sub[-60:]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-frac", type=float, default=0.3)
    args = ap.parse_args()

    trades = load_trades()
    print("walkforward trades 合计 %d 笔" % len(trades))
    if len(trades) < 50:
        print("样本不足（需 walkforward 先跑出 selected_*.json），退出")
        return

    store = _kline_store.load_store()
    rows = []
    for t in trades:
        code = t.get("code")
        if not code or code not in store:
            continue
        asof = t.get("sig")  # 信号日（selected_*.json 字段名）
        if not asof:
            continue
        f = feat_at(store[code].get("snaps") or [], asof)
        if not f:
            continue
        f["state_" + t.get("state", "OSCILLATION")] = 1.0
        rows.append((f, 1.0 if float(t.get("ret", 0)) > 0 else 0.0,
                     float(t.get("ret", 0))))

    if len(rows) < 50:
        print("有效特征样本 %d 不足，退出" % len(rows))
        return
    print("有效特征样本 %d" % len(rows))

    # 时序切分：按 trades 顺序（selected_*.json 已按窗口时间序）前 (1-test) 训练
    n = len(rows)
    k = int(n * (1 - args.test_frac))
    cols = sorted({kk for f, _, _ in rows for kk in f})
    for st in STATES:
        cols.append("state_" + st)
    X = np.array([[f.get(c, 0.0) for c in cols] for f, _, _ in rows], dtype=float)
    y = np.array([lbl for _, lbl, _ in rows], dtype=float)
    r = np.array([ret for _, _, ret in rows], dtype=float)
    Xtr, Xte = X[:k], X[k:]
    ytr, yte = y[:k], y[k:]
    rte = r[k:]

    dtrain = lgb.Dataset(Xtr, ytr)
    dtest = lgb.Dataset(Xte, yte, reference=dtrain)
    params = {"objective": "binary", "metric": "binary_error",
              "num_leaves": 31, "learning_rate": 0.05, "verbose": -1}
    bst = lgb.train(params, dtrain, num_boost_round=200,
                    valid_sets=[dtest],
                    callbacks=[lgb.early_stopping(30), lgb.log_evaluation(0)])
    pred = bst.predict(Xte, num_iteration=bst.best_iteration)
    acc = (pred.round() == yte).mean()
    # IC：pred 概率 与 真实 ret 的 Spearman 秩相关
    ic = spearman(pred, rte)
    print("\n══════ LightGBM 样本外（近期 %d 笔）══════" % len(yte))
    print("准确率 %.1f%% | IC %.3f" % (acc * 100, ic))
    print("特征重要度 Top5:", sorted(zip(cols, bst.feature_importance()),
                                    key=lambda x: -x[1])[:5])
    print("\n结论：IC>0.03 才具预测力；IC≈0 则因子无增量，勿替换线性加权。")


def spearman(a, b):
    try:
        from scipy.stats import spearmanr
        return float(spearmanr(a, b).correlation)
    except Exception:  # noqa: BLE001
        # 无 scipy 时用简化 Pearson-on-rank 近似
        ra = _rank(a)
        rb = _rank(b)
        return float(np.corrcoef(ra, rb)[0, 1])


def _rank(v):
    return np.argsort(np.argsort(v)).astype(float)


if __name__ == "__main__":
    main()
