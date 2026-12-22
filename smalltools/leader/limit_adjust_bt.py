# -*- coding: utf-8 -*-
"""洗盘段打分权重（limit_adjust_weights.json）回测验证（2026-12-22）。

目的：用户要求「洗盘段打分权重先回测再决定是否接生产」。
做法：
  · 复用 limit_adjust_pattern.find_cases 生成「首板→调整→再板」样本；
  · 用已落盘权重（data/leader/limit_adjust_weights.json）逐样本打分；
  · 评估：目标形态命中率（结构，事后确认）、Top10%/20%/30% 精确率与 lift、
    AUC、前向 5/10 日收益（调整结束日收盘买入）；
  · 窗口：
      1) insample      : 训练窗口（2026-02-19~最新）参考，不作为验证；
      2) oos_pre       : 2024-01-01~训练窗口前一日（严格时间外）；
      3) y2025         : 2025 全年；
      4) walk_forward  : 2024-01-01~2025-06-30 重新 fit_weights → 2025-07-01~训练前一日 测试；
  · 产物：data/stats_archive/limit_adjust_weights_bt.json

用法：python smalltools/leader/limit_adjust_bt.py
"""
from __future__ import print_function
import datetime
import io
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import limit_adjust_pattern as LAP  # noqa: E402

ROOT = LAP.ROOT
OUT = os.path.join(ROOT, "data", "stats_archive", "limit_adjust_weights_bt.json")
W_IN = os.path.join(ROOT, "data", "leader", "limit_adjust_weights.json")


def score_row(row, weights):
    s = 0.0
    hits = []
    feats = row.get("features") or {}
    for w in weights:
        val = feats.get(w["feature"], 0.0)
        op = w["op"]
        thr = w["threshold"]
        if op == ">=":
            ok = val >= thr
        elif op == "<":
            ok = val < thr
        else:
            ok = val == thr
        if ok:
            s += float(w.get("points") or 0.0)
            hits.append(w["feature"])
    return round(s, 2), hits


def _forward_ret(store, row, n):
    snaps = [s for s in ((store.get(row["code"]) or {}).get("snaps") or [])
             if LAP._f(s.get("close")) > 0]
    idx = next((k for k, s in enumerate(snaps)
                if str(s.get("date")) == row.get("resume_date")), None)
    if idx is None or idx < 1 or idx - 1 + n >= len(snaps):
        return None
    base_c = LAP._f(snaps[idx - 1].get("close"))
    if base_c <= 0:
        return None
    return (LAP._f(snaps[idx - 1 + n].get("close")) / base_c - 1.0) * 100.0


def _top_group(scored, frac):
    if not scored:
        return None
    n = len(scored)
    k = max(1, int(round(n * frac)))
    ordered = sorted(scored, key=lambda x: -x[0])
    cutoff = ordered[k - 1][0]
    picked = [x for x in scored if x[0] >= cutoff]
    if len(picked) < 1:
        return None
    rate = sum(1 for x in picked if x[1]) / float(len(picked))
    base = sum(1 for x in scored if x[1]) / float(n)
    return {
        "frac": frac, "n": len(picked), "cutoff_score": round(cutoff, 2),
        "target_rate": round(rate * 100, 2), "lift": round((rate - base) * 100, 2),
    }


def eval_scores(rows, weights, store):
    scored = []
    for r in rows:
        s, _ = score_row(r, weights)
        scored.append((s, bool(r["target"]), r))
    n = len(scored)
    base = sum(1 for _, t, _ in scored if t) / max(1, n) if n else 0.0
    pos = [s for s, t, _ in scored if t]
    neg = [s for s, t, _ in scored if not t]
    auc = None
    if pos and neg:
        vals = sorted([(s, 1) for s in pos] + [(s, 0) for s in neg],
                      key=lambda x: x[0])
        i = 0
        rsum = 0.0
        while i < len(vals):
            j = i
            while j < len(vals) and vals[j][0] == vals[i][0]:
                j += 1
            avg_rank = (i + 1 + j) / 2.0
            for k in range(i, j):
                if vals[k][1] == 1:
                    rsum += avg_rank
            i = j
        auc = (rsum - len(pos) * (len(pos) + 1) / 2.0) / (len(pos) * len(neg))
    # 分桶
    buckets = []
    defs = [("0", lambda s: s <= 0),
            ("(0,10)", lambda s: 0 < s < 10),
            ("[10,20)", lambda s: 10 <= s < 20),
            ("[20,30)", lambda s: 20 <= s < 30),
            ("[30,40)", lambda s: 30 <= s < 40),
            (">=40", lambda s: s >= 40)]
    for name, fn in defs:
        sub = [x for x in scored if fn(x[0])]
        if not sub:
            buckets.append({"bucket": name, "n": 0})
            continue
        rate = sum(1 for x in sub if x[1]) / float(len(sub))
        buckets.append({"bucket": name, "n": len(sub),
                        "target_rate": round(rate * 100, 2),
                        "lift": round((rate - base) * 100, 2)})
    tops = [g for g in (_top_group(scored, f) for f in (0.10, 0.20, 0.30)) if g]
    # 前向收益（Top20% vs 其余）
    fwd = {}
    for label, sel in (("top20", None), ("rest", None)):
        vals5, vals10 = [], []
        if label == "top20":
            if not tops:
                continue
            t20 = next((g for g in tops if abs(g["frac"] - 0.20) < 1e-6), tops[0])
            cutoff = t20["cutoff_score"]
            subset = [r for s, t, r in scored if s >= cutoff]
        else:
            if not tops:
                continue
            t20 = next((g for g in tops if abs(g["frac"] - 0.20) < 1e-6), tops[0])
            cutoff = t20["cutoff_score"]
            subset = [r for s, t, r in scored if s < cutoff]
        for r in subset:
            v5 = _forward_ret(store, r, 5)
            v10 = _forward_ret(store, r, 10)
            if v5 is not None:
                vals5.append(v5)
            if v10 is not None:
                vals10.append(v10)
        fwd[label] = {
            "n": len(subset),
            "5d_mean": round(statistics.mean(vals5), 2) if vals5 else 0.0,
            "5d_win": round(100.0 * sum(1 for x in vals5 if x > 0) / len(vals5), 1)
            if vals5 else 0.0,
            "10d_mean": round(statistics.mean(vals10), 2) if vals10 else 0.0,
            "10d_win": round(100.0 * sum(1 for x in vals10 if x > 0) / len(vals10), 1)
            if vals10 else 0.0,
        }
    return {
        "cases": n, "base_rate": round(base * 100, 2),
        "auc": round(auc, 4) if auc is not None else None,
        "mean_score_target": round(statistics.mean([s for s, t, _ in scored if t]), 2)
        if pos else None,
        "mean_score_control": round(statistics.mean([s for s, t, _ in scored if not t]), 2)
        if neg else None,
        "buckets": buckets, "top": tops, "forward": fwd,
    }


def collect_cases(store, codes, start, end):
    rows = []
    for code in codes:
        ent = store.get(code) or {}
        snaps = [s for s in (ent.get("snaps") or []) if LAP._f(s.get("close")) > 0]
        if len(snaps) < 80:
            continue
        if start and str(snaps[0].get("date") or "") > start:
            continue
        rows.extend(LAP.find_cases(snaps, code, ent.get("name") or code, start, end))
    seen = set()
    uniq = []
    for r in rows:
        k = (r["code"], r["signal_date"], r["resume_date"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    return uniq


def main():
    from kline import kline_store as K
    store = K.load_store()
    all_dates = [str(s.get("date") or "")
                 for s in (store.get("sh000001", {}).get("snaps") or []) if s.get("date")]
    end = all_dates[-1]
    ed = datetime.date.fromisoformat(end)
    start_train = (ed - datetime.timedelta(days=305)).isoformat()  # 约 10 个月（同 main）
    pre_end = (datetime.date.fromisoformat(start_train) - datetime.timedelta(days=1)).isoformat()
    codes = [c for c, e in store.items()
             if not str(c).startswith(("sh000", "sz399")) and not LAP._is_etf(c)
             and len((e or {}).get("snaps") or []) >= 80]
    with io.open(W_IN, encoding="utf-8") as f:
        win_doc = json.load(f)
    weights_file = win_doc.get("weights") or []

    windows = [
        ("insample", start_train, end),
        ("oos_pre", "2024-01-01", pre_end),
        ("y2025", "2025-01-01", "2025-12-31"),
    ]
    doc = {
        "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "weights_file": {"ts": win_doc.get("ts"), "base_rate": win_doc.get("base_rate"),
                         "n_weights": len(weights_file)},
        "windows": {},
    }
    cache_rows = {}
    for name, ws, we in windows:
        rows = collect_cases(store, codes, ws, we)
        cache_rows[name] = rows
        res = eval_scores(rows, weights_file, store)
        res["window"] = {"start": ws, "end": we, "universe": len(codes)}
        doc["windows"][name] = res
        print("[%s] %s~%s n=%d base=%.2f%% AUC=%s mean(目标/对照)=%s/%s"
              % (name, ws, we, res["cases"], res["base_rate"], res["auc"],
                 res["mean_score_target"], res["mean_score_control"]))
        print("   Top:", json.dumps(res["top"], ensure_ascii=False))
        print("   Buckets:", json.dumps(res["buckets"], ensure_ascii=False))
        print("   Fwd:", json.dumps(res["forward"], ensure_ascii=False))

    # Walk-forward：前段重新拟合 → 后段样本外验证
    wf_train_s, wf_train_e = "2024-01-01", "2025-06-30"
    wf_test_s, wf_test_e = "2025-07-01", pre_end
    train_rows = collect_cases(store, codes, wf_train_s, wf_train_e)
    test_rows = collect_cases(store, codes, wf_test_s, wf_test_e)
    wf_weights, wf_base = LAP.fit_weights(train_rows)
    wf_res = eval_scores(test_rows, wf_weights, store)
    wf_res["window"] = {"train": [wf_train_s, wf_train_e], "test": [wf_test_s, wf_test_e],
                        "train_cases": len(train_rows),
                        "train_base_rate": round(wf_base * 100, 2)}
    doc["walk_forward"] = {"weights": wf_weights, "result": wf_res}
    print("[walk_forward] train %s~%s n=%d base=%.2f%% → test %s~%s n=%d base=%.2f%% AUC=%s"
          % (wf_train_s, wf_train_e, len(train_rows), wf_base * 100,
             wf_test_s, wf_test_e, wf_res["cases"], wf_res["base_rate"], wf_res["auc"]))
    print("   Top:", json.dumps(wf_res["top"], ensure_ascii=False))
    print("   Buckets:", json.dumps(wf_res["buckets"], ensure_ascii=False))
    print("   Fwd:", json.dumps(wf_res["forward"], ensure_ascii=False))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("落盘", OUT)


if __name__ == "__main__":
    main()
