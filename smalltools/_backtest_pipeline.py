# -*- coding: utf-8 -*-
"""统一 Pipeline（_vp_pipeline.evaluate）的完整回测 + 拟合（2020 起）。

## 回测什么

`evaluate()` 把四维度（主力在场 / 机构扫货 / 量价结构 / 基本面）合成一个
**综合分（0~100）与结论（strong / watch / weak / veto）**。

问题是：这个综合分到底有没有预测力？会不会像之前「主力」列那样
**分数越高反而越差**（_backtest_mainforce 实测：主力分越高后续越差、单调）？

必须回测，不能想当然。

## 方法（严格无未来函数）

- 每 step 个交易日采样，只用截至当日 K 线算 evaluate()；
- 收益用之后 T+1/3/5/10 收盘价；
- 复用 `evaluate(include_quality=False)`：聚焦**量价 + 主力 + 机构**三维度
  （基本面数据在 kline store 里普遍缺失，且回测已证短线不看基本面）。

## 拟合（不是只看分档，还要找最优切点）

- 分箱：score 每 10 分一档，看单调性；
- 切点扫描：对每个阈值 s，统计「score >= s」组的 T+5/T+10 均值与胜率，
  找最优切点（对比默认的 strong>=70 / watch>=50）。

用法：
    python _backtest_pipeline.py --step 10 --json data/_bt_pipeline.json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

WARMUP = 60
WIN = 250
HOLDS = (1, 3, 5, 10)


def _stats(vals: List[float]) -> Dict:
    if not vals:
        return {"n": 0}
    vs = sorted(vals)
    return {
        "n": len(vals),
        "mean": round(statistics.mean(vals) * 100, 3),
        "median": round(statistics.median(vals) * 100, 3),
        "win": round(sum(1 for v in vals if v > 0) / len(vals) * 100, 1),
        "std": round(statistics.pstdev(vals) * 100, 2),
    }


def _one(args) -> List[Tuple[str, int, Dict[int, float]]]:
    """一只票 → [(verdict, score, {持有期:收益})]。"""
    secid, snaps, step, start = args
    import _chip_dist
    import _vp_pipeline as VP
    out = []
    n = len(snaps)
    for i in range(WARMUP, n - max(HOLDS), step):
        d = str(snaps[i].get("date") or "")
        if d[:10] < start:
            continue
        w = snaps[max(0, i - WIN + 1): i + 1]
        try:
            chip = {"main_cost": float(_chip_dist.compute(w, window=120)
                                       .get("main_cost") or 0.0)}
        except Exception:  # noqa: BLE001
            chip = None
        try:
            v = VP.evaluate(w, chip=chip, period="short", include_quality=False)
        except Exception:  # noqa: BLE001
            continue
        score = int(round(float(v.get("score") or 0)))
        verdict = str(v.get("verdict") or "")
        p0 = float(snaps[i].get("close") or 0)
        if p0 <= 0:
            continue
        rets = {}
        ok = True
        for h in HOLDS:
            p1 = float(snaps[i + h].get("close") or 0)
            if p1 <= 0:
                ok = False
                break
            rets[h] = p1 / p0 - 1.0
        if ok:
            out.append((verdict, score, rets))
    return out


def run(step: int = 10, start: str = "2020-01-01", jobs: int = 8) -> Dict:
    import _kline_store
    t0 = time.time()
    store = _kline_store.load_store()
    tasks = [(s, (e or {}).get("snaps") or [], step, start)
             for s, e in store.items()
             if len(((e or {}).get("snaps") or [])) >= WARMUP + max(HOLDS) + 5]
    print("回测：%d 只票，起始 %s，每 %d 日采样" % (len(tasks), start, step))

    rows: List[Tuple[str, int, Dict[int, float]]] = []
    if jobs > 1:
        from multiprocessing import Pool
        with Pool(processes=jobs) as pool:
            for r in pool.imap_unordered(_one, tasks, chunksize=4):
                rows.extend(r)
    else:
        for t in tasks:
            rows.extend(_one(t))

    # 按 verdict 分组
    gv: Dict[str, Dict[int, List[float]]] = defaultdict(lambda: defaultdict(list))
    # 按 score 分箱（每 10 分）
    gb: Dict[int, Dict[int, List[float]]] = defaultdict(lambda: defaultdict(list))
    allr: Dict[int, List[float]] = defaultdict(list)
    # 供切点扫描：score → (T+5, T+10) 收益
    score_ret5: Dict[int, List[float]] = defaultdict(list)
    score_ret10: Dict[int, List[float]] = defaultdict(list)

    for _verdict, score, rets in rows:
        for h, v in rets.items():
            gv[_verdict][h].append(v)
            gb[min(90, score // 10 * 10)][h].append(v)
            allr[h].append(v)
        score_ret5[score].append(rets.get(5))
        score_ret10[score].append(rets.get(10))

    res = {
        "meta": {"step": step, "start": start, "codes": len(tasks),
                 "samples": len(rows), "secs": round(time.time() - t0, 1)},
        "verdicts": {k: {str(h): _stats(v.get(h, [])) for h in HOLDS}
                     for k, v in gv.items()},
        "bins": {str(k): {str(h): _stats(v.get(h, [])) for h in HOLDS}
                 for k, v in sorted(gb.items())},
        "baseline": {str(h): _stats(allr[h]) for h in HOLDS},
    }

    # 切点扫描：阈值 s 下「score>=s」的 T+5 / T+10 表现
    scores_sorted = sorted(score_ret5.keys())
    sweep = {}
    for s in range(20, 91, 5):
        v5 = [x for sc, xs in score_ret5.items() if sc >= s for x in xs if x is not None]
        v10 = [x for sc, xs in score_ret10.items() if sc >= s for x in xs if x is not None]
        sweep[str(s)] = {"t5": _stats(v5), "t10": _stats(v10)}
    res["threshold_sweep"] = sweep
    return res


def main():
    ap = argparse.ArgumentParser(description="统一 Pipeline 回测 + 拟合")
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    r = run(step=args.step, start=args.start, jobs=args.jobs)
    m = r["meta"]
    print("\n样本 %d 个（%d 只票，耗时 %.0fs）" % (m["samples"], m["codes"], m["secs"]))

    print("\n=== ① 各 verdict 前向收益 ===")
    print("%-8s %6s %8s %9s %9s %8s" % ("结论", "持有", "样本", "均值%", "中位%", "胜率%"))
    base = r["baseline"]
    for h in HOLDS:
        b = base[str(h)]
        print("%-8s %6s %8d %9.2f %9.2f %8.1f"
              % ("【基准】", "T+%d" % h, b["n"], b["mean"], b["median"], b["win"]))
    print()
    for v in ["strong", "watch", "weak", "veto"]:
        d = r["verdicts"].get(v)
        if not d:
            continue
        for h in HOLDS:
            s = d.get(str(h)) or {}
            if s.get("n", 0) < 20:
                continue
            ex = s["mean"] - base[str(h)]["mean"]
            print("%-8s %6s %8d %9.2f %9.2f %8.1f  (超额%+.2f)"
                  % (v, "T+%d" % h, s["n"], s["mean"], s["median"], s["win"], ex))
        print()

    print("=== ② 分箱拟合（score → T+5/T+10）===")
    print("%-6s %8s %9s %8s %9s %8s" % ("分数档", "样本", "T5均值%", "T5胜%", "T10均值%", "T10胜%"))
    for k in sorted(r["bins"], key=lambda x: int(x)):
        b = r["bins"][k]
        t5 = b.get("5") or {}
        t10 = b.get("10") or {}
        if t5.get("n", 0) < 20:
            continue
        print("%-6s %8d %9.2f %8.1f %9.2f %8.1f"
              % (k + "~" + str(int(k) + 9), t5["n"], t5["mean"], t5["win"],
                 t10.get("mean", 0), t10.get("win", 0)))

    print("\n=== ③ 切点扫描（score >= s 的表现，找最优切点）===")
    print("%-6s %8s %9s %8s %9s %8s" % ("阈值s", "样本", "T5均值%", "T5胜%", "T10均值%", "T10胜%"))
    for s in sorted(r["threshold_sweep"], key=int):
        sw = r["threshold_sweep"][s]
        t5 = sw["t5"]; t10 = sw["t10"]
        if t5.get("n", 0) < 100:
            continue
        print("%-6s %8d %9.2f %8.1f %9.2f %8.1f"
              % (s, t5["n"], t5["mean"], t5["win"], t10["mean"], t10["win"]))

    if args.json:
        json.dump(r, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
