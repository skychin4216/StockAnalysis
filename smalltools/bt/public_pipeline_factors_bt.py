# -*- coding: utf-8 -*-
"""公共 Pipeline 候选因子全池 A/B（2026，kline_shards 938 只）。

回答「四大周期选股是否应有『近几日涨停』必要条件？还有哪些可进公共 Pipeline？」：
同口径逐日事件（无未来函数，仅在收盘后依据截至当日数据判定），统计
fwd3/fwd5/fwd20/fwd60 收盘收益、fwd5 最高涨幅、胜率与 PF。
归档 `data/stats_archive/public_pipeline_factors_bt.json`。
"""
from __future__ import annotations

import glob
import json
import math
import os
import pickle
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHARDS = os.path.join(ROOT, "data", "kline_shards")
OUT = os.path.join(ROOT, "data", "stats_archive", "public_pipeline_factors_bt.json")


def _stat(xs):
    if not xs:
        return {"n": 0}
    arr = np.array(xs, dtype=float)
    g = float(arr[arr > 0].sum()); l = -float(arr[arr < 0].sum())
    return {"n": len(xs), "mean": round(float(arr.mean()), 2),
            "win": round(100.0 * float((arr > 0).mean()), 1),
            "pf": round(g / l, 2) if l > 0 else 0}


def run():
    buckets = {}
    files = sorted(glob.glob(os.path.join(SHARDS, "*.pkl")))
    for fp in files:
        code = os.path.basename(fp)[:-4]
        if not code.startswith(("sh60", "sz00", "sz30", "sh51", "sh58", "sz15")):
            continue
        try:
            sn = pickle.load(open(fp, "rb")).get("snaps") or []
        except Exception:  # noqa: BLE001
            continue
        sn = [s for s in sn if str(s.get("date") or "").startswith("2026")]
        if len(sn) < 90:
            continue
        cl = np.array([float(s.get("close") or 0) for s in sn])
        hi = np.array([float(s.get("high") or c) for s, c in zip(sn, cl)])
        lo = np.array([float(s.get("low") or c) for s, c in zip(sn, cl)])
        vol = np.array([float(s.get("volume") or 0) for s in sn])
        if np.any(cl <= 0) or np.any(np.abs(np.diff(cl) / cl[:-1]) > 0.21):
            continue
        ret1 = np.concatenate([[0.0], (cl[1:] / cl[:-1] - 1) * 100])
        amp = (hi - lo) / np.concatenate([[cl[0]], cl[:-1]]) * 100
        lim = 19.8 if code[2:5] in ("300", "301", "688") else 9.8
        is_lim = (ret1 >= lim).astype(float)
        # 近10日涨停（不含当日，避免把当日涨停本身当历史条件；用 roll sum 前移1）
        lim10 = np.convolve(is_lim, np.ones(10), mode="full")[:len(cl)]
        lim10 = np.concatenate([[0.0], lim10[:-1]])
        amp20 = np.convolve(amp, np.ones(20) / 20.0, mode="full")[:len(cl)]
        amp20_prev = np.concatenate([[amp20[0]], amp20[:-1]])
        v3 = np.convolve(vol, np.ones(3) / 3.0, mode="full")[:len(vol)]
        v10 = np.convolve(vol, np.ones(10) / 10.0, mode="full")[:len(vol)]
        vr = v3 / np.maximum(v10, 1e-6)
        ma20 = np.convolve(cl, np.ones(20) / 20.0, mode="full")[:len(cl)]
        ma20_up = np.concatenate([[0.0], (ma20[5:] / ma20[:-5] - 1) * 100]) if len(cl) >= 6 else np.zeros(len(cl))
        ma20_up = np.concatenate([np.zeros(5), ma20_up[:len(cl) - 5]])
        pos60 = np.array([100.0 * sum(1 for x in cl[max(0, i - 59):i + 1] if x <= cl[i]) /
                          len(cl[max(0, i - 59):i + 1]) for i in range(len(cl))])
        for i in range(40, len(cl) - 20):
            d = str(sn[i]["date"])[:10]
            rec = {
                "fwd3": (cl[i + 3] / cl[i] - 1) * 100,
                "fwd5": (cl[i + 5] / cl[i] - 1) * 100,
                "fwd20": (cl[i + 20] / cl[i] - 1) * 100,
                "fwd60": (cl[i + 60] / cl[i] - 1) * 100 if i + 60 < len(cl) else None,
                "hi5": (float(max(hi[i + 1:i + 6])) / cl[i] - 1) * 100,
                "amp_next5": float(np.mean(amp[i + 1:i + 6])),
            }
            tags = ["全样本"]
            if lim10[i] >= 1:
                tags.append("近10日有涨停")
                if amp20_prev[i] >= 4.0:
                    tags.append("涨停+高振幅(≥4%)")
                else:
                    tags.append("涨停+低振幅(<4%)")
            else:
                tags.append("近10日无涨停")
            if amp20_prev[i] >= 4.0:
                tags.append("近20日振幅≥4%")
            else:
                tags.append("近20日振幅<4%")
            if vr[i] >= 1.2:
                tags.append("量能VR≥1.2")
            else:
                tags.append("量能VR<1.2")
            if ma20_up[i] > 0:
                tags.append("MA20上行")
            else:
                tags.append("MA20下行/走平")
            if pos60[i] <= 30:
                tags.append("pos60低位≤30%")
            elif pos60[i] >= 80:
                tags.append("pos60高位≥80%")
            else:
                tags.append("pos60中位")
            for t in tags:
                for k in ("fwd3", "fwd5", "fwd20", "fwd60", "hi5", "amp_next5"):
                    if rec[k] is not None:
                        buckets.setdefault(t, {}).setdefault(k, []).append(rec[k])
    out = {}
    for t, ks in buckets.items():
        out[t] = {k: _stat(v) for k, v in ks.items()}
    doc = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "name": "public_pipeline_factors_bt",
           "cmd": "python smalltools/bt/public_pipeline_factors_bt.py",
           "window": "2026-01-01~2026-12-31", "n_files": len(files),
           "n_events": buckets.get("全样本", {}).get("fwd20", []).__len__(),
           "groups": out}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("样本事件", doc["n_events"])
    for t in ("全样本", "近10日有涨停", "近10日无涨停", "涨停+高振幅(≥4%)", "涨停+低振幅(<4%)",
              "近20日振幅≥4%", "近20日振幅<4%", "量能VR≥1.2", "量能VR<1.2",
              "MA20上行", "MA20下行/走平", "pos60低位≤30%", "pos60中位", "pos60高位≥80%"):
        g = out.get(t, {})
        print("  %-18s fwd3=%s fwd5=%s fwd20=%s hi5=%s amp5=%s" % (
            t, g.get("fwd3", {}).get("mean"), g.get("fwd5", {}).get("mean"),
            g.get("fwd20", {}).get("mean"), g.get("hi5", {}).get("mean"),
            g.get("amp_next5", {}).get("mean")))
    return doc


if __name__ == "__main__":
    run()
