# -*- coding: utf-8 -*-
"""候选策略回测：**底部反转形态 × 主力状态**（2020 起）。

## 为什么组合这两个

两条**独立**的线索指向同一个方向：

1. `_backtest_mainforce`（9.3万样本）：主力**已走** 6 年中 5 年正超额，
   但幅度很小（+0.05% ~ +0.31%）—— 说明"跌过"有微弱优势，但**不足以单独使用**
   （绝大部分"已走"的票还会继续跌，即接飞刀）。
2. `_pick_attribution`：涨幅榜漏选股起点前 20 日中位数 **-9.4%** —— 热涨股
   是**超跌后反弹**的，不是已启动的强势股。

⇒ 假设：**"主力已走"（跌够了）+ "底部反转形态"（确认止跌）= 可交易的反弹点**。
   单用前者是接飞刀；加上后者才是"跌完 + 确认掉头"。

## 方法

- 形态是**事件**（某日出现），所以必须**逐日扫描**才不漏（按周采样会漏掉 ~80% 形态）；
- `detect` 仅 0.2ms，而 `_main_force_cell`（含筹码分布）约 6ms、慢 30 倍 ——
  所以**先 detect，只在形态命中时才算主力状态**（命中率约 4.8%，省掉 95% 开销）；
- 严格无未来函数：判定只用截至当日 K 线，收益用之后 T+1/3/5/10 收盘价。

## 核心对照（回答"主力维度有没有增量"）

    A 仅形态          —— 形态本身有效吗？
    B 形态 + 主力已走  —— 加上主力维度是否更好？（本策略）
    C 形态 + 主力在场  —— 反向对照
    D 形态 + 疑似撤退

用法：
    python _backtest_bottom_reversal.py
    python _backtest_bottom_reversal.py --json data/_bt_rev.json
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


def _one(args) -> List[Tuple[str, str, str, float, Dict[int, float]]]:
    """一只票 → [(date, 形态label, 主力状态, 形态分, {持有期:收益})]。

    只返回**形态命中**的样本（形态是事件，未命中不入样）。
    """
    secid, snaps, start, min_score = args
    import _publish_candidates as P
    import _reversal_patterns as RP

    out = []
    n = len(snaps)
    for i in range(WARMUP, n - max(HOLDS)):
        d = str(snaps[i].get("date") or "")
        if d[:10] < start:
            continue
        w = snaps[max(0, i - WIN + 1): i + 1]
        try:
            rp = RP.detect(w)
        except Exception:  # noqa: BLE001
            continue
        pats = rp.get("patterns") or []
        if not pats:
            continue                      # 未命中形态 → 跳过（省掉昂贵的主力计算）
        sc = float(rp.get("score") or 0.0)
        if sc < min_score:
            continue
        # ★ 只在形态命中后才算主力状态（含筹码分布，开销约为 detect 的 30 倍）
        try:
            mf = P._main_force_cell(w)
        except Exception:  # noqa: BLE001
            continue
        if mf == "—":
            continue
        key = "主力在场" if mf.startswith("主力在场") else mf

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
            out.append((d[:10], str(rp.get("label") or ""), key, sc, rets))
    return out


def run(start: str = "2020-01-01", min_score: float = 0.0,
        jobs: int = 8) -> Dict:
    import _kline_store
    t0 = time.time()
    store = _kline_store.load_store()
    tasks = [(s, (e or {}).get("snaps") or [], start, min_score)
             for s, e in store.items()
             if len(((e or {}).get("snaps") or [])) >= WARMUP + max(HOLDS) + 5]
    print("逐日扫描：%d 只票，起始 %s" % (len(tasks), start))

    rows: List[Tuple[str, str, str, float, Dict[int, float]]] = []
    if jobs > 1:
        from multiprocessing import Pool
        with Pool(processes=jobs) as pool:
            for r in pool.imap_unordered(_one, tasks, chunksize=2):
                rows.extend(r)
    else:
        for t in tasks:
            rows.extend(_one(t))

    # 分组：策略组 / 对照
    grp: Dict[str, Dict[int, List[float]]] = defaultdict(lambda: defaultdict(list))
    for _d, _lab, key, _sc, rets in rows:
        for h, v in rets.items():
            grp["A 仅形态"][h].append(v)
            grp["B 形态+主力已走" if key == "主力已走" else
                "C 形态+主力在场" if key == "主力在场" else
                "D 形态+疑似撤退" if key == "疑似撤退" else
                "E 形态+机构吸筹"][h].append(v)
            grp[key][h].append(v)

    # 按年（T+5）
    by_year: Dict[str, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(list))
    for d, _lab, key, _sc, rets in rows:
        by_year[d[:4]][key].append(rets.get(5))
        by_year[d[:4]]["__all__"].append(rets.get(5))

    res = {
        "meta": {"codes": len(tasks), "samples": len(rows), "start": start,
                 "min_score": min_score, "secs": round(time.time() - t0, 1)},
        "groups": {k: {str(h): _stats(v.get(h, [])) for h in HOLDS}
                   for k, v in grp.items() if not k.startswith(("A", "B", "C", "D", "E")) or True},
        "by_year": {},
    }
    for y in sorted(by_year):
        cell = {}
        for k in ("主力已走", "主力在场", "疑似撤退", "机构吸筹", "__all__"):
            v = [x for x in by_year[y].get(k, []) if x is not None]
            cell[k] = _stats(v)
        res["by_year"][y] = cell
    return res


def main():
    ap = argparse.ArgumentParser(description="底部反转形态 × 主力状态 策略回测")
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--min-score", type=float, default=0.0,
                    help="形态最低分（0=不过滤）")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    r = run(start=args.start, min_score=args.min_score, jobs=args.jobs)
    m = r["meta"]
    print("\n形态命中样本 %d 个（%d 只票，耗时 %.0fs，形态分≥%.1f）"
          % (m["samples"], m["codes"], m["secs"], m["min_score"]))
    if not m["samples"]:
        print("无样本")
        return 0

    order = ["A 仅形态", "B 形态+主力已走", "C 形态+主力在场",
             "D 形态+疑似撤退", "E 形态+机构吸筹"]
    print("\n=== 各组前向收益（对照「仅形态」看主力维度有无增量）===")
    print("%-16s %6s %8s %9s %9s %8s %9s"
          % ("组", "持有", "样本", "均值%", "中位%", "胜率%", "超额%"))
    base = r["groups"].get("A 仅形态") or {}
    for g in order:
        d = r["groups"].get(g)
        if not d:
            continue
        for h in HOLDS:
            v = d.get(str(h)) or {}
            if v.get("n", 0) < 20:
                continue
            b = (base.get(str(h)) or {})
            ex = v["mean"] - b["mean"] if b.get("n") else 0.0
            print("%-16s %6s %8d %9.2f %9.2f %8.1f %9s"
                  % (g, "T+%d" % h, v["n"], v["mean"], v["median"], v["win"],
                     ("%+.2f" % ex) if g != "A 仅形态" else "—"))
        print()

    by = r.get("by_year") or {}
    if by:
        print("=== 分年 T+5 均值%（形态样本内，对照当年全形态基准）===")
        print("%-6s %9s %10s %10s %10s %10s %8s"
              % ("年份", "仅形态", "已走", "在场", "撤退", "吸筹", "样本"))
        for y, cell in by.items():
            b = (cell.get("__all__") or {}).get("mean")
            if b is None or (cell.get("__all__") or {}).get("n", 0) < 30:
                continue
            def f(k):
                v = cell.get(k) or {}
                if v.get("n", 0) < 20:
                    return "   —  "
                return "%+.2f" % (v["mean"] - b)
            print("%-6s %9.2f %10s %10s %10s %10s %8d"
                  % (y, b, f("主力已走"), f("主力在场"),
                     f("疑似撤退"), f("机构吸筹"),
                     (cell.get("__all__") or {}).get("n", 0)))
        print("\n（表中除「仅形态」外均为**相对当年形态基准的超额%**）")

    if args.json:
        json.dump(r, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
