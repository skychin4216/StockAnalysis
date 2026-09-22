# -*- coding: utf-8 -*-
"""「主力」状态列的历史回测（2020 年起）—— 验证新 Pipeline 判定是否真的有效。

## 回测什么

表格里的「主力」列把股票分成四类：

    机构吸筹 / 主力在场(价格) / 疑似撤退 / 主力已走

问题是：**这个分类到底有没有预测力？** 如果四类之后的前向收益没差别，
那这列就只是好看，没有决策价值。所以必须回测。

## 方法（严格无未来函数）

- 对每个采样日 i，**只用截至 i 的 K 线**（`snaps[:i+1]`）判定状态；
- 收益用 **i 之后的** T+1 / T+3 / T+5 / T+10 收盘价计算 → 未来数据不参与判定；
- 状态判定函数**直接复用 `_publish_candidates._main_force_cell`**，
  与推送表格**口径完全一致**（不另写一套，避免"回测好但实盘不是那回事"）。

## 为什么按 10 日采样而不是每天

相邻交易日的状态高度重叠（今天和明天大概率同类），逐日采样会让样本
**严重自相关**，胜率看起来很稳其实样本量是被虚增的。按 --step 采样
降低重叠；报告里同时给出**独立样本数**供判断显著性。

用法：
    python _backtest_mainforce.py                    # 默认 2020起，每10日采样
    python _backtest_mainforce.py --step 5 --json data/_mf_bt.json
    python _backtest_mainforce.py --sweep            # 阈值敏感性扫描（拟合）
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

HERE = os.path.dirname(os.path.abspath(__file__))
WARMUP = 60                      # 最少需要的前置K线（_vp 要求 >=60）
WIN = 250                        # 传入判定的窗口（够用且省复制开销）
HOLDS = (1, 3, 5, 10)


def _load():
    import _kline_store
    return _kline_store.load_store()


def _state_key(cell: str) -> Optional[str]:
    """把单元格文本归一化成状态 key（「主力在场 6.17」→「主力在场」）。"""
    if not cell or cell == "—":
        return None
    if cell.startswith("主力在场"):
        return "主力在场"
    return cell


def _one(args) -> List[Tuple[str, str, Dict[int, float]]]:
    """处理一只票 → [(date, 状态, {持有期: 收益})]。"""
    secid, snaps, step, start = args
    import _publish_candidates as P
    if len(snaps) < WARMUP + max(HOLDS) + 5:
        return []
    out = []
    n = len(snaps)
    for i in range(WARMUP, n - max(HOLDS), step):
        d = str(snaps[i].get("date") or "")
        if d[:10] < start:
            continue
        try:
            cell = P._main_force_cell(snaps[max(0, i - WIN + 1): i + 1])
        except Exception:  # noqa: BLE001
            continue
        key = _state_key(cell)
        if key is None:
            continue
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
            out.append((d[:10], key, rets))
    return out


def _stats(vals: List[float]) -> Dict:
    if not vals:
        return {"n": 0}
    vals_sorted = sorted(vals)
    return {
        "n": len(vals),
        "mean": round(statistics.mean(vals) * 100, 3),
        "median": round(statistics.median(vals) * 100, 3),
        "win": round(sum(1 for v in vals if v > 0) / len(vals) * 100, 1),
        "std": round(statistics.pstdev(vals) * 100, 2),
        "p25": round(vals_sorted[len(vals) // 4] * 100, 2),
        "p75": round(vals_sorted[len(vals) * 3 // 4] * 100, 2),
    }


def run_backtest(step: int = 10, start: str = "2020-01-01",
                 max_codes: int = 0, jobs: int = 8) -> Dict:
    t0 = time.time()
    store = _load()
    tasks = []
    for secid, ent in store.items():
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) >= WARMUP + max(HOLDS) + 5:
            tasks.append((secid, snaps, step, start))
    if max_codes:
        tasks = tasks[:max_codes]
    print("回测规模：%d 只票，起始 %s，每 %d 日采样" % (len(tasks), start, step))

    rows: List[Tuple[str, str, Dict[int, float]]] = []
    if jobs > 1:
        from multiprocessing import Pool
        with Pool(processes=jobs) as pool:
            for r in pool.imap_unordered(_one, tasks, chunksize=4):
                rows.extend(r)
    else:
        for t in tasks:
            rows.extend(_one(t))

    by_state: Dict[str, Dict[int, List[float]]] = defaultdict(
        lambda: defaultdict(list))
    allr: Dict[int, List[float]] = defaultdict(list)
    for _d, k, rets in rows:
        for h, v in rets.items():
            by_state[k][h].append(v)
            allr[h].append(v)

    states = ["机构吸筹", "主力在场", "疑似撤退", "主力已走"]
    res = {
        "meta": {"step": step, "start": start, "codes": len(tasks),
                 "samples": len(rows), "secs": round(time.time() - t0, 1)},
        "states": {},
    }
    for s in states:
        res["states"][s] = {str(h): _stats(by_state[s].get(h, [])) for h in HOLDS}
    res["baseline"] = {str(h): _stats(allr[h]) for h in HOLDS}

    # ★ 按年份分组（稳健性检验）：结论若只在某几年成立，就不能当成普遍规律 ——
    #   很可能只是那段时间的市场环境（趋势市 vs 震荡市）造成的。
    by_year: Dict[str, Dict[str, List[float]]] = defaultdict(
        lambda: defaultdict(list))
    for d, k, rets in rows:
        by_year[d[:4]][k].append(rets.get(5))
    res["by_year"] = {}
    for y in sorted(by_year):
        cell = {}
        for s in states:
            v = [x for x in by_year[y].get(s, []) if x is not None]
            cell[s] = _stats(v)
        allv = [x for s in states for x in by_year[y].get(s, []) if x is not None]
        cell["【基准】"] = _stats(allv)
        res["by_year"][y] = cell
    return res


# ══════════════════════════ 阈值敏感性扫描（拟合） ══════════════════════════

def _sweep_one(args) -> List[Tuple[int, float]]:
    """一只票 → [(主力分数, T+5收益)]。模块级函数（multiprocessing 需要可 pickle）。"""
    import _chip_dist
    import _vp_pipeline as VP
    secid, snaps, st, start = args
    out = []
    n = len(snaps)
    for i in range(WARMUP, n - max(HOLDS), st):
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
        sc = ((v.get("dims") or {}).get("main_force") or {}).get("score")
        if sc is None:
            continue
        p0 = float(snaps[i].get("close") or 0)
        p1 = float(snaps[i + 5].get("close") or 0)
        if p0 <= 0 or p1 <= 0:
            continue
        out.append((int(sc), p1 / p0 - 1.0))
    return out


def sweep(step: int = 20, start: str = "2020-01-01", jobs: int = 8) -> Dict:
    """扫描「主力在场 / 疑似撤退」的分数阈值，看现行阈值（70/45）是否合意。

    做法：直接对原始分数分档，统计各档 T+5 收益 —— 本质是**分箱拟合**，
    用数据回答"阈值应该定在哪"，而不是沿用拍脑袋的 70/45。
    """
    store = _load()
    tasks = [(s, (e or {}).get("snaps") or [], step, start)
             for s, e in store.items()
             if len(((e or {}).get("snaps") or [])) >= WARMUP + max(HOLDS) + 5]
    rows = []
    if jobs > 1:
        from multiprocessing import Pool
        with Pool(processes=jobs) as pool:
            for r in pool.imap_unordered(_sweep_one, tasks, chunksize=4):
                rows.extend(r)
    else:
        for t in tasks:
            rows.extend(_sweep_one(t))

    # 10 分一档
    bins: Dict[int, List[float]] = defaultdict(list)
    for sc, r in rows:
        bins[min(90, (sc // 10) * 10)].append(r)
    return {"n": len(rows),
            "bins": {str(k): _stats(v) for k, v in sorted(bins.items())}}


def main():
    ap = argparse.ArgumentParser(description="主力状态列历史回测（2020起）")
    ap.add_argument("--step", type=int, default=10, help="采样间隔（交易日）")
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--max-codes", type=int, default=0)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--sweep", action="store_true", help="阈值敏感性扫描")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    if args.sweep:
        r = sweep(step=max(10, args.step), start=args.start, jobs=args.jobs)
        print("\n=== 主力分数分箱 → T+5 收益（分箱拟合）===")
        print("%-8s %8s %9s %8s %8s" % ("分数档", "样本", "均值%", "中位%", "胜率%"))
        for k, v in r["bins"].items():
            if v.get("n", 0) < 20:
                continue
            print("%-8s %8d %9.2f %8.2f %8.1f"
                  % (k + "~" + str(int(k) + 9), v["n"], v["mean"], v["median"], v["win"]))
        print("\n总样本:", r["n"])
        if args.json:
            json.dump(r, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return 0

    r = run_backtest(step=args.step, start=args.start,
                     max_codes=args.max_codes, jobs=args.jobs)
    m = r["meta"]
    print("\n样本 %d 个（%d 只票，耗时 %.0fs）" % (m["samples"], m["codes"], m["secs"]))
    print("\n=== 各「主力」状态 → 前向收益 ===")
    print("%-8s %7s %8s %9s %8s %7s" % ("状态", "持有", "样本", "均值%", "中位%", "胜率%"))
    base = r["baseline"]
    for h in HOLDS:
        b = base[str(h)]
        print("%-8s %7s %8d %9.2f %8.2f %7.1f"
              % ("【基准】", "T+%d" % h, b["n"], b["mean"], b["median"], b["win"]))
    print()
    for s in ["机构吸筹", "主力在场", "疑似撤退", "主力已走"]:
        st = r["states"][s]
        for h in HOLDS:
            v = st[str(h)]
            if v.get("n", 0) < 10:
                print("%-8s %7s %8d %9s %8s %7s" % (s, "T+%d" % h, v["n"], "—", "—", "—"))
                continue
            d = v["mean"] - base[str(h)]["mean"]
            print("%-8s %7s %8d %9.2f %8.2f %7.1f  (超额%+.2f)"
                  % (s, "T+%d" % h, v["n"], v["mean"], v["median"], v["win"], d))
        print()

    by = r.get("by_year") or {}
    if by:
        print("=== 稳健性检验：分年度 T+5 均值%（各状态 vs 基准）===")
        print("%-6s %9s %9s %9s %9s %9s %8s" %
              ("年份", "基准", "机构吸筹", "主力在场", "疑似撤退", "主力已走", "样本"))
        for y, cell in by.items():
            def g(k):
                v = cell.get(k) or {}
                return v.get("mean") if v.get("n", 0) >= 30 else None
            b = g("【基准】")
            if b is None:
                continue
            def fm(k):
                v = g(k)
                return ("%+.2f" % (v - b)) if v is not None else "  —  "
            n = (cell.get("【基准】") or {}).get("n", 0)
            print("%-6s %9.2f %9s %9s %9s %9s %8d"
                  % (y, b, fm("机构吸筹"), fm("主力在场"), fm("疑似撤退"), fm("主力已走"), n))
        print("\n（表中为「相对当年基准的超额%」；正=跑赢，负=跑输）")

    if args.json:
        json.dump(r, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
