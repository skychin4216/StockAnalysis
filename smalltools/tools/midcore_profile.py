# -*- coding: utf-8 -*-
"""阶段3：中军特征归因——"先找到连涨的票，再看它们有哪些信号特征"。

对阶段2 的每个 (板块,启动段,候选票) 抽取**启动段之前**的行为+财务特征（无未来函数）：
  启动前 20/60/120 日涨幅、波动率、量比、距60日高(pos60)、均线粘合度、MA20斜率、
  财务 ROE/营收增速（取 start 之前最近报告期，防未来函数）。

然后做 leader vs 非leader 的分位对比 + leader 组内按特征分桶的前向20日收益，
回答"机构/资金为什么反复选中这一类票"。

## 输出
`data/_midcore_features.jsonl`  每条带特征的样本
`data/_stats/midcore_attribution.json`  机器可读归因统计
用法：python smalltools/midcore_profile.py
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import io
import json
import math
import os
import statistics
from collections import defaultdict

ROOT = _ROOT
STORE = os.path.join(ROOT, "data", "kline_store.json")
LEADERS = os.path.join(ROOT, "data", "_midcore_leaders.jsonl")
PERF = os.path.join(ROOT, "data", "_em_perf_hist.json")
OUT = os.path.join(ROOT, "data", "_midcore_features.jsonl")
STATS = os.path.join(ROOT, "data", "_stats", "midcore_attribution.json")


def load_json(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def perf_before(perf_data, code6, start):
    """取 start 之前最近报告期的 [ystz, roe]；perf_data[period][code6]=[ystz,roe]。"""
    per = perf_data.get("perf", {})
    cands = sorted((p for p in per if p < start and code6 in per[p]), reverse=True)
    if not cands:
        return None, None
    rec = per[cands[0]][code6]
    return rec[0], rec[1]


def features(store, perf_data, row):
    v = store.get(row["code"])
    if not isinstance(v, dict):
        return None
    snaps = [s for s in v.get("snaps", []) if s.get("date") < row["start"] and s.get("close") and s["close"] > 0]
    if len(snaps) < 130:
        return None
    closes = [s["close"] for s in snaps]
    vols = [s.get("volume", 0) or 0 for s in snaps]
    n = len(closes)

    def chg(k):
        return closes[-1] / closes[-1 - k] - 1.0 if n > k else None

    def vol(k):
        if n <= k:
            return None
        rs = [closes[i] / closes[i - 1] - 1.0 for i in range(n - k, n)]
        return statistics.pstdev(rs) if len(rs) > 2 else None

    ma5 = sum(closes[-5:]) / 5
    ma20 = sum(closes[-20:]) / 20
    ma60 = sum(closes[-60:]) / 60
    ma20_prev = sum(closes[-25:-5]) / 20
    hi60 = max(closes[-60:])
    pos60 = closes[-1] / hi60 - 1.0
    v20 = sum(vols[-20:]) / 20
    v60 = sum(vols[-60:]) / 60
    vr = v20 / v60 if v60 > 0 else None
    # 均线粘合：MA5/MA20/MA60 最大偏离（越小越粘）
    bunch = max(abs(ma5 / ma20 - 1), abs(ma20 / ma60 - 1), abs(ma5 / ma60 - 1))
    ystz, roe = perf_before(perf_data, row["code"][2:], row["start"])

    return {
        "pre20": round(chg(20), 4) if chg(20) is not None else None,
        "pre60": round(chg(60), 4) if chg(60) is not None else None,
        "pre120": round(chg(120), 4) if chg(120) is not None else None,
        "vol60": round(vol(60), 4) if vol(60) is not None else None,
        "pos60": round(pos60, 4),
        "vr": round(vr, 3) if vr is not None else None,
        "bunch": round(bunch, 4),
        "ma20_slope": round(ma20 / ma20_prev - 1.0, 4),
        "roe": roe,
        "ystz": ystz,
    }


def median(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 4) if xs else None


def main():
    store = load_json(STORE)
    perf_data = load_json(PERF)
    rows = [json.loads(l) for l in io.open(LEADERS, encoding="utf-8")]
    feats = []
    for row in rows:
        f = features(store, perf_data, row)
        if f is None:
            continue
        rec = dict(row)
        rec.update(f)
        feats.append(rec)
    with io.open(OUT, "w", encoding="utf-8") as fo:
        for r in feats:
            fo.write(json.dumps(r, ensure_ascii=False) + "\n")

    leaders = [r for r in feats if r["is_leader"]]
    others = [r for r in feats if not r["is_leader"]]
    fields = ["pre20", "pre60", "pre120", "vol60", "pos60", "vr", "bunch", "ma20_slope", "roe", "ystz", "seg_ret", "fwd20"]

    cmp_rows = []
    for f in fields:
        lv = [r.get(f) for r in leaders if r.get(f) is not None]
        ov = [r.get(f) for r in others if r.get(f) is not None]
        cmp_rows.append({
            "field": f,
            "leader_n": len(lv), "leader_med": median(lv),
            "other_n": len(ov), "other_med": median(ov),
        })

    # leader 组内按特征三分位分桶的前向20日收益
    bucket_rows = []
    for f in ["pre20", "pos60", "vol60", "vr", "bunch", "roe", "ystz"]:
        vals = sorted([(r[f], r.get("fwd20")) for r in leaders if r.get(f) is not None and r.get("fwd20") is not None])
        if len(vals) < 30:
            continue
        k = len(vals) // 3
        for bi, name in enumerate(["低", "中", "高"]):
            chunk = vals[bi * k:(bi + 1) * k] if bi < 2 else vals[2 * k:]
            rets = [x[1] for x in chunk]
            bucket_rows.append({
                "field": f, "bucket": name,
                "n": len(rets),
                "fwd20_med": median(rets),
                "fwd20_win": round(sum(1 for x in rets if x > 0) / len(rets), 4),
            })

    stat = {
        "name": "中军特征归因（2024起）",
        "cmd": "python smalltools/midcore_index.py && python smalltools/midcore_detect.py && python smalltools/midcore_profile.py",
        "n": len(feats), "n_leaders": len(leaders), "n_others": len(others),
        "caliber": "启动段之前特征，无未来函数；板块由成分股等权合成；ROE/营收取start前最近报告期",
        "compare": cmp_rows,
        "buckets": bucket_rows,
        "conclusion": "见 docs/量化统计与算法手册.md",
    }
    os.makedirs(os.path.dirname(STATS), exist_ok=True)
    with io.open(STATS, "w", encoding="utf-8") as f:
        json.dump(stat, f, ensure_ascii=False, indent=2)
    print("特征样本", len(feats), "leader", len(leaders), "对照", len(others), "→", OUT)
    print("=== leader vs 非leader 中位 ===")
    for r in cmp_rows:
        print("  %-12s leader %-8s other %-8s n=%d/%d" % (r["field"], r["leader_med"], r["other_med"], r["leader_n"], r["other_n"]))


if __name__ == "__main__":
    main()
