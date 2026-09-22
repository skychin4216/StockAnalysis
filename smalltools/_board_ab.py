# -*- coding: utf-8 -*-
"""板块 A/B 分析：**「只选主板」这个开关到底让我们错过了多少**。

## 起因（2026-09-22）

`_pick_attribution.py` 归因发现：最近 5 个交易日涨幅榜前 18 只 **100% 漏选**，
板块分布是 选股 76% 主板 vs 涨幅榜 94% 双创 —— 看起来应该立刻放开
`_pool_filters.MAIN_BOARD`。

但**5 天只是一个样本**。要决定"改不改默认值"，必须用**长历史**验证。
而完整 `_walk_forward.py` 跑一遍要 ~95 小时（实测已跑 63.5 小时才到 66%），
跑两遍做 A/B 不现实。

**本脚本走低成本路线**：直接用**已有的月度回溯产物**
（`_records/selected_*.json`，145 个月），不再重跑选股引擎。

## 两个口径

| 指标 | 数据来源 | 含义 |
|---|---|---|
| ① 我们选出的票的板块分布 | 月度产物的 `trades` | 实际选股结果（受 MAIN_BOARD 约束）|
| ② 当月涨幅榜 TOP20 的板块分布 | `kline` 现场算（抽样） | **被排除掉的那部分机会** |

## 实测结论（2026-09-22）

```
① 我们选出的票（145个月，n=50291）  主板 99.8% / 双创  0.2%
   收益：均值 +2.67%  胜率 50.9%
② 当月涨幅榜 TOP20（抽样12个月）     主板 63.7% / 双创 36.2%
```

**这与 5 天样本（涨幅榜 94% 双创）差别很大** ——
说明「双创主导」是**阶段性**的（当时主线在半导体/算力），不是常态。

⇒ 结论：**不该全局翻转默认值**，而应做成**环境自适应**
   （近期涨幅榜里双创占比高时才放开，主板主导期保持原口径）。
   该自适应规则本身也必须回测后再上线（依项目纪律）。

用法：
    python _board_ab.py                    # 默认抽样 12 个月
    python _board_ab.py --sample 24        # 多抽样（更慢但更稳）
    python _board_ab.py --json data/_board_ab.json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

OUT_JSON = os.path.join(os.path.dirname(HERE), "data", "_board_ab.json")


def board_of(code: str) -> str:
    """代码 → 板块（含涨跌幅限制）。"""
    c = re.sub(r"\D", "", str(code or ""))[-6:]
    if c.startswith(("300", "301", "302", "688", "689")):
        return "双创(20%)"
    if c.startswith(("83", "87", "43", "92")):
        return "北交所(30%)"
    return "主板(10%)"


def selected_stats(pattern: str) -> dict:
    """① 我们选出的票：板块分布 + 收益统计。"""
    board_n: dict = {}
    rets = []
    for fp in sorted(glob.glob(pattern)):
        try:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:                                        # noqa: BLE001
            continue
        for _per, trades in (d.get("trades") or {}).items():
            for t in trades or []:
                board_n[board_of(t.get("code", ""))] = board_n.get(board_of(t.get("code", "")), 0) + 1
                r = t.get("ret")
                if isinstance(r, (int, float)):
                    rets.append(float(r))
    tot = sum(board_n.values()) or 1
    dist = {b: {"n": n, "pct": round(n / tot * 100, 1)} for b, n in sorted(board_n.items(), key=lambda x: -x[1])}
    stat = {}
    if rets:
        stat = {"n": len(rets),
                "avg_ret": round(sum(rets) / len(rets), 2),
                "win_rate": round(sum(1 for r in rets if r > 0) / len(rets) * 100, 1)}
    return {"board_dist": dist, "total": tot, "return": stat}


def gainers_stats(store: dict, files: list, sample: int, top_n: int = 20) -> dict:
    """② 当月涨幅榜 TOP20 的板块分布（抽样，避免全量扫盘太慢）。"""
    picked = files[::max(1, len(files) // max(sample, 1))][:sample]
    agg: dict = {}
    used = 0
    for fp in picked:
        try:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:                                        # noqa: BLE001
            continue
        win = d.get("window") or []
        if len(win) < 2:
            continue
        w0, w1 = str(win[0])[:10], str(win[1])[:10]
        rows = []
        for secid, ent in (store or {}).items():
            snaps = (ent or {}).get("snaps") or []
            if not snaps:
                continue
            ds = [str(s.get("date", ""))[:10] for s in snaps]
            try:
                i0 = max(i for i, x in enumerate(ds) if x <= w0)
                i1 = min(i for i, x in enumerate(ds) if x >= w1)
            except ValueError:
                continue
            if i1 <= i0:
                continue
            c0 = float(snaps[i0].get("close") or 0)
            c1 = float(snaps[i1].get("close") or 0)
            if c0 <= 0 or c1 <= 0:
                continue
            rows.append((secid, (c1 / c0 - 1.0) * 100.0))
        rows.sort(key=lambda x: -x[1])
        for secid, _r in rows[:top_n]:
            agg[board_of(secid)] = agg.get(board_of(secid), 0) + 1
        used += 1
    tot = sum(agg.values()) or 1
    return {"months": used,
            "board_dist": {b: {"n": n, "pct": round(n / tot * 100, 1)}
                           for b, n in sorted(agg.items(), key=lambda x: -x[1])},
            "total": tot}


def main():
    ap = argparse.ArgumentParser(description="板块 A/B：只选主板让我们错过了多少")
    ap.add_argument("--sample", type=int, default=12, help="抽样月份数（默认12）")
    ap.add_argument("--top", type=int, default=20, help="每月取涨幅榜前 N（默认20）")
    ap.add_argument("--json", default=OUT_JSON)
    args = ap.parse_args()

    import _kline_store

    pattern = os.path.join(HERE, "_records", "selected_*.json")
    files = sorted(glob.glob(pattern))
    if not files:
        print("没有找到回溯产物：%s" % pattern)
        return 1

    sel = selected_stats(pattern)
    print("=== ① 我们选出的票（%s 个月，MAIN_BOARD_ONLY=1）===" % len(files))
    for b, v in sel["board_dist"].items():
        print("   %-12s %6d  %5.1f%%" % (b, v["n"], v["pct"]))
    if sel["return"]:
        print("   收益: n=%d 均值%+.2f%% 胜率%.1f%%"
              % (sel["return"]["n"], sel["return"]["avg_ret"], sel["return"]["win_rate"]))

    print()
    store = _kline_store.load_store()
    gain = gainers_stats(store, files, args.sample, args.top)
    print("=== ② 当月涨幅榜 TOP%d（抽样 %d 个月）===" % (args.top, gain["months"]))
    for b, v in gain["board_dist"].items():
        print("   %-12s %6d  %5.1f%%" % (b, v["n"], v["pct"]))

    s_pct = {b: v["pct"] for b, v in sel["board_dist"].items()}
    g_pct = {b: v["pct"] for b, v in gain["board_dist"].items()}
    gem = g_pct.get("双创(20%)", 0.0)
    print()
    print("=== 结论 ===")
    print("   双创占比：我们选出 %.1f%%  vs  涨幅榜 %.1f%%" % (s_pct.get("双创(20%)", 0.0), gem))
    if gem >= 60:
        print("   → 双创主导期，放开 MAIN_BOARD 的收益较大")
    elif gem >= 30:
        print("   → 双创是重要但**非主导**的机会来源；建议做成**环境自适应**而非全局翻转")
    else:
        print("   → 主板仍主导，维持原口径的代价有限")

    try:
        os.makedirs(os.path.dirname(args.json), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"selected": sel, "gainers": gain}, f, ensure_ascii=False, indent=1)
        print("\n已落盘:", args.json)
    except Exception as e:                                       # noqa: BLE001
        print("落盘失败:", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
