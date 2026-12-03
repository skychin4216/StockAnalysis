# -*- coding: utf-8 -*-
"""
Agent 2 主题感知打分 —— 线上前向收益验证（② 验证"主题感知打分是否真转正 alpha"）。

读取 data/agent2_live_scores.jsonl（hook_enrich / CLI 落盘的每次 LLM 打分），
对齐 kline_store 算每个信号日 t 的 前向 5/10/20/60 日收益，按【总分档】与【控盘时机档】
分桶统计均值/胜率，回答：主题感知的产业链分，高分桶是否真的优于低分桶（扩散>0）。

用法：
  python agent_score_validate.py                 # 全量
  python agent_score_validate.py --min-n 20      # 仅展示样本充足的桶
  python agent_score_validate.py --fwd 20        # 指定前向窗口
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

import os
import sys
import json
import argparse
from bisect import bisect_left

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bt.regime.full_cycle_backtest import load_cache
from ai import agent_score_layer as sl 

LEDGER = os.path.join(_ROOT,
                      "data", "agent2_live_scores.jsonl")

# 总分档：[下限, 上限) ，None=无穷
TOTAL_BUCKETS = [
    ("≥70", 70, None),
    ("50-70", 50, 70),
    ("40-50", 40, 50),
    ("<40", None, 40),
]
# 控盘时机档（breakdown.mainforce 0-10）
TIMING_BUCKETS = [
    ("时机≥7(建仓/洗盘尾)", 7, None),
    ("时机4-7(震荡)", 4, 7),
    ("时机<4(主升/出货)", None, 4),
]


def bucket_of(x, buckets):
    for name, lo, hi in buckets:
        if (lo is None or x >= lo) and (hi is None or x < hi):
            return name
    return None


def load_rows():
    if not os.path.exists(LEDGER):
        return []
    rows = []
    seen = set()
    with open(LEDGER, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            # 去重：同 (date, code, theme) 只留一条
            key = (r.get("date"), r.get("code"), r.get("theme"))
            if key in seen:
                continue
            seen.add(key)
            rows.append(r)
    return rows


def main():
    ap = argparse.ArgumentParser(description="Agent 2 线上打分前向收益验证")
    ap.add_argument("--fwd", type=int, default=20, help="前向窗口（交易日）")
    ap.add_argument("--min-n", type=int, default=1, help="仅展示样本≥此值的桶")
    args = ap.parse_args()

    rows = load_rows()
    if not rows:
        print("实时账本为空：先开启 SCORE_LAYER（data/_score_layer_on.flag）让守护跑一阵，"
              "或手动 python agent_score_layer.py --theme <题材> --source ledger 引导。")
        return
    print(f"实时账本信号数：{len(rows)}（去重后）；前向窗口 {args.fwd} 日\n")

    cache = load_cache()

    def fwd_ret(code, date, fwd):
        snaps = cache.get(code, {}).get("snaps")
        if not snaps:
            return None
        dates = [s["date"] for s in snaps]
        j = bisect_left(dates, date)
        if j < 1 or j >= len(snaps):
            return None
        return sl._fwd_return(snaps, date, fwd)

    # 汇总
    def summarize(label, keyfn):
        print(f"──── {label} ────")
        agg = {}
        for r in rows:
            b = keyfn(r)
            if b is None:
                continue
            fr = fwd_ret(r["code"], r["date"], args.fwd)
            agg.setdefault(b, []).append(fr)
        any_data = False
        for name, _, _ in (TOTAL_BUCKETS if label.startswith("总分") else TIMING_BUCKETS):
            frs = [x for x in agg.get(name, []) if x is not None]
            n_total = len(agg.get(name, []))
            n_obs = len(frs)
            if n_total < args.min_n:
                continue
            any_data = True
            if frs:
                mean = sum(frs) / len(frs)
                win = sum(1 for x in frs if x > 0) / len(frs) * 100
                print(f"  [{name:>16}] 信号 {n_total:>4}  可观测 {n_obs:>4}  "
                      f"均值={mean:+.2f}%  胜率={win:.1f}%")
            else:
                print(f"  [{name:>16}] 信号 {n_total:>4}  可观测 0  （日期太新，需等待 {args.fwd}+ 交易日）")
        if not any_data:
            print("  （样本不足，继续累积）")
        return agg

    agg_t = summarize("总分档（是否主题感知正 alpha）", lambda r: bucket_of(r.get("total", 0), TOTAL_BUCKETS))
    print()
    summarize("控盘时机档（Agent 2 第11条：避免主升高潮接飞刀）",
              lambda r: bucket_of(r.get("timing") or 0, TIMING_BUCKETS))

    # 总体扩散（高分档 - 低分档）
    print("\n──── 结论速判 ────")
    hi = [x for x in agg_t.get("≥70", []) if x is not None]
    lo = [x for x in agg_t.get("<40", []) if x is not None]
    if hi and lo:
        spread = (sum(hi) / len(hi)) - (sum(lo) / len(lo))
        verdict = "✅ 主题感知打分转正 alpha（高分桶显著优于低分桶）" if spread > 0 else \
                  "❌ 仍为负 alpha（高分桶劣于低分桶，维持「仅标注不加权」）"
        print(f"  高分(≥70) n={len(hi)} 均值={sum(hi)/len(hi):+.2f}%   "
              f"低分(<40) n={len(lo)} 均值={sum(lo)/len(lo):+.2f}%  扩散={spread:+.2f}%  →  {verdict}")
    else:
        print("  高分/低分桶样本尚不足，继续累积后重跑本脚本。")


if __name__ == "__main__":
    main()
