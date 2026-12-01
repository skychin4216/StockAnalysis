# -*- coding: utf-8 -*-
"""开盘缺口 × 做T方向 实证（2026-09-25 新增，正式工具）

回答用户最关心的两个问题：
  1) 突然低开 —— 是「先买再卖（正T）」还是「观察」？
  2) 高开     —— 「祖训先卖（反T）」到底对不对？

## 口径（全部用日K OHLC，无未来函数）
对任一交易日 d，记 open/close/high/low，前收 pc：
  gap      = (open / pc - 1) * 100            开盘缺口（%）
  正T上限  = (high - open) / open * 100        开盘买入 → 日内最高卖出 的可得收益
  反T上限  = (open - low)  / open * 100        开盘卖出 → 日内最低买回 的可得收益
  日内方向 = (close - open) / open * 100       >0 收阳（先买对） / <0 收阴（先卖对）
  上影     = (high - max(open,close)) / open * 100  冲高后回落的幅度
  下影     = (min(open,close) - low)  / open * 100  探底后回升的幅度

「正T可执行」= 正T上限 ≥ COST_PCT（双边成本，默认 0.3%）
「反T可执行」= 反T上限 ≥ COST_PCT

## 为什么还要看「上影/下影」
日K 的 open→close 只给出**首尾方向**，给不出**日内路径**；而做T 赚的正是路径。
同一根高开阳线，可能是「高开→冲高→回落」（先卖对），也可能是「高开→一路上行」（先卖错）。
用上影 vs 下影可以无未来函数地刻画路径形态：
  上影 > 下影 ⇒ 先冲高后回落 ⇒ **反T（先卖后买）友好**
  下影 > 上影 ⇒ 先探底后回升 ⇒ **正T（先买后卖）友好**

**关键恒等式**：同一天里 正T 与 反T 是零和的两面 ——
  先买后卖赚的是 close-open 的那一段，先卖后买赚的是 open-close 的那一段。
所以「低开先买还是先卖」本质上就是在问 **P(close > open | gap)**，
本工具把它按缺口档 × 大盘状态 拆开统计，用数据说话，不靠口诀。

## 用法
  python _gap_t_study.py                      # 默认 2020-01-01 起全池
  python _gap_t_study.py --start 2015-01-01   # 换起点
  python _gap_t_study.py --cost 0.5           # 双边成本 0.5%
  python _gap_t_study.py --markdown           # 输出可直接贴报告的表格

产物：data/_gap_t_study.json
"""
import argparse
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

ROOT = os.path.dirname(HERE)
OUT_JSON = os.path.join(ROOT, "data", "_gap_t_study.json")

import _full_cycle_backtest as F  # noqa: E402

INDEXES = F.INDEXES
COST_PCT = 0.3          # A股双边成本（佣金+印花税）≈0.15%，留一倍余量取 0.3%
# 缺口档（%）—— 低开为负、高开为正
GAP_BINS = [
    (-99, -5, "≤-5% 深低开"),
    (-5, -3, "-5~-3% 低开"),
    (-3, -2, "-3~-2% 低开"),
    (-2, -1, "-2~-1% 低开"),
    (-1, -0.5, "-1~-0.5% 微低开"),
    (-0.5, 0.5, "±0.5% 平开"),
    (0.5, 1, "+0.5~1% 微高开"),
    (1, 2, "+1~2% 高开"),
    (2, 3, "+2~3% 高开"),
    (3, 5, "+3~5% 高开"),
    (5, 99, "≥+5% 大幅高开"),
]


def gap_bin(g):
    for lo, hi, label in GAP_BINS:
        if lo <= g < hi:
            return label
    return GAP_BINS[-1][2]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2020-01-01", help="统计起点 YYYY-MM-DD")
    ap.add_argument("--end", default="", help="统计终点（默认数据末端）")
    ap.add_argument("--cost", type=float, default=COST_PCT, help="双边成本 %%（默认 0.3）")
    ap.add_argument("--markdown", action="store_true", help="输出 markdown 表格")
    a = ap.parse_args()

    cache = F.load_cache()
    idx_snaps = {s: cache.get(s, {}).get("snaps", []) for s in INDEXES}
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    end = a.end or all_dates[-1]
    print("缓存 %d 只 | 交易日 %s ~ %s | 统计窗口 %s ~ %s | 成本 %.2f%%"
          % (len(cache), all_dates[0], all_dates[-1], a.start, end, a.cost))

    # state 缓存（同一日期只算一次）
    state_cache = {}

    def state_of(d):
        if d not in state_cache:
            state_cache[d] = F.market_state(idx_snaps, d, all_dates, date_to_idx)
        return state_cache[d]

    # bucket -> 累计
    def _blank():
        return dict(n=0, yang=0, t_ok=0, rt_ok=0, t_up=0.0, rt_up=0.0,
                    dirsum=0.0, up_sh=0.0, lo_sh=0.0, sh_rt=0)

    agg = defaultdict(_blank)
    agg_state = defaultdict(_blank)

    for code, ent in cache.items():
        if code.startswith(("sh000", "sz399", "sh880", "bj")):
            continue
        snaps = ent.get("snaps") or []
        for i in range(1, len(snaps)):
            d = snaps[i]["date"]
            if d < a.start or d > end:
                continue
            o = snaps[i].get("open") or 0
            pc = snaps[i - 1].get("close") or 0
            h = snaps[i].get("high") or 0
            lo = snaps[i].get("low") or 0
            c = snaps[i].get("close") or 0
            if o <= 0 or pc <= 0 or h <= 0 or lo <= 0 or c <= 0:
                continue
            gap = (o / pc - 1) * 100
            t_up = (h - o) / o * 100          # 正T 可得上限
            rt_up = (o - lo) / o * 100        # 反T 可得上限
            direction = (c - o) / o * 100     # 日内方向
            up_sh = (h - max(o, c)) / o * 100                  # 上影：冲高回落
            lo_sh = (min(o, c) - lo) / o * 100                 # 下影：探底回升
            b = gap_bin(gap)
            st = state_of(d)
            for key, store in ((b, agg), ((b, st), agg_state)):
                r = store[key]
                r["n"] += 1
                r["yang"] += 1 if direction > 0 else 0
                r["t_ok"] += 1 if t_up >= a.cost else 0
                r["rt_ok"] += 1 if rt_up >= a.cost else 0
                r["t_up"] += t_up
                r["rt_up"] += rt_up
                r["dirsum"] += direction
                r["up_sh"] += up_sh
                r["lo_sh"] += lo_sh
                r["sh_rt"] += 1 if up_sh > lo_sh else 0        # 冲高回落占多数?

    def fin(r):
        n = r["n"] or 1
        return dict(
            n=r["n"],
            yang_pct=round(r["yang"] / n * 100, 1),            # 日内收阳率
            t_ok_pct=round(r["t_ok"] / n * 100, 1),            # 正T 可执行率
            rt_ok_pct=round(r["rt_ok"] / n * 100, 1),          # 反T 可执行率
            t_up_avg=round(r["t_up"] / n, 2),                  # 正T 平均空间
            rt_up_avg=round(r["rt_up"] / n, 2),                # 反T 平均空间
            dir_avg=round(r["dirsum"] / n, 3),                 # 平均日内方向(open→close)
            up_sh_avg=round(r["up_sh"] / n, 2),                # 平均上影
            lo_sh_avg=round(r["lo_sh"] / n, 2),                # 平均下影
            rt_path_pct=round(r["sh_rt"] / n * 100, 1),        # 上影>下影 占比(反T路径友好)
        )

    rows = [(lab, fin(r)) for lab, r in agg.items()]
    rows.sort(key=lambda x: GAP_BINS.index(next(g for g in GAP_BINS if g[2] == x[0])))

    print("\n══════ 开盘缺口 × 做T方向（全池，%s 起）══════" % a.start)
    hdr = ("%-14s %8s %8s %9s %9s %8s %8s %9s %8s %8s %9s" %
           ("缺口档", "样本", "收阳率%", "正T可做%", "反T可做%", "正T空间", "反T空间",
            "open→clo", "上影", "下影", "反T路径%"))
    print(hdr)
    for lab, r in rows:
        print("%-14s %8d %8.1f %9.1f %9.1f %8.2f %8.2f %9.3f %8.2f %8.2f %9.1f" %
              (lab, r["n"], r["yang_pct"], r["t_ok_pct"], r["rt_ok_pct"],
               r["t_up_avg"], r["rt_up_avg"], r["dir_avg"],
               r["up_sh_avg"], r["lo_sh_avg"], r["rt_path_pct"]))

    # 大盘状态拆分（只打印有代表性的三档）
    print("\n══════ 关键缺口档 × 大盘状态 ══════")
    print("%-14s %-11s %8s %8s %9s %9s %9s %8s" %
          ("缺口档", "大盘状态", "样本", "收阳率%", "正T可做%", "反T可做%", "反T路径%", "open→clo"))
    focus = ["≤-5% 深低开", "-3~-2% 低开", "-2~-1% 低开", "±0.5% 平开",
             "+1~2% 高开", "+2~3% 高开", "≥+5% 大幅高开"]
    for lab in focus:
        for st in ("BULLISH", "OSCILLATION", "BEARISH", "CRASH"):
            r = agg_state.get((lab, st))
            if not r or r["n"] < 200:
                continue
            f = fin(r)
            print("%-14s %-11s %8d %8.1f %9.1f %9.1f %9.1f %8.3f" %
                  (lab, st, f["n"], f["yang_pct"], f["t_ok_pct"], f["rt_ok_pct"],
                   f["rt_path_pct"], f["dir_avg"]))

    payload = dict(
        updated=a.start, start=a.start, end=end, cost_pct=a.cost,
        by_gap={lab: r for lab, r in rows},
        by_gap_state={"%s|%s" % k: fin(v) for k, v in agg_state.items()},
    )
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print("\n💾 已保存 → %s" % OUT_JSON)

    if a.markdown:
        print("\n| 缺口档 | 样本 | 收阳率% | 正T可做% | 反T可做% | 正T空间% | 反T空间% |")
        print("|---|---:|---:|---:|---:|---:|---:|")
        for lab, r in rows:
            print("| %s | %d | %.1f | %.1f | %.1f | %.2f | %.2f |" %
                  (lab, r["n"], r["yang_pct"], r["t_ok_pct"], r["rt_ok_pct"],
                   r["t_up_avg"], r["rt_up_avg"]))


if __name__ == "__main__":
    main()
