# -*- coding: utf-8 -*-
"""回测：有 LLM / 无 LLM 的 Agent 选股效果差异（用户 2026-10-12）。

对给定候选（主题 + 代码 + asof），分别用 use_llm=true / use_llm=false 打 Agent 分，
取 top-K，比较两组的：
  - 前向收益胜率（fwd > 0）
  - 5 日保本失败率（_pick_eval.pick_failure，即「入选后 5 交易日最高价未触及买入价×1.001」）
以验证「接 Agent 打分排序」是否提升选股质量（与 AGENT_SCORE_BLEND 权重联动调参）。

用法：
  python _agent_score_backtest.py --theme "锂电材料 PVDF 涨价" \
      --codes 002407,002709,300750,603659,002326 --asof 2023-04-03 --topk 5 --fwd 5
"""
import os
import sys
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _agent_score_layer import score_stock, load_store  # noqa: E402
from _full_cycle_backtest import load_cache  # noqa: E402
from _pick_eval import pick_failure  # noqa: E402


def fwd_ret(snaps, asof, days):
    dates = [s["date"] for s in snaps]
    if asof not in dates:
        c = [d for d in dates if d <= asof]
        if not c:
            return None
        asof = c[-1]
    i = dates.index(asof)
    if i + days >= len(snaps):
        return None
    p0, p1 = snaps[i]["close"], snaps[i + days]["close"]
    return (p1 / p0 - 1) * 100 if p0 else None


def eval_topk(theme, codes, store, cache, asof, topk, use_llm, fwd):
    rows = []
    for code in codes:
        r = score_stock(theme, code, store, use_llm=use_llm)
        if r:
            rows.append(r)
    rows.sort(key=lambda x: x["total"], reverse=True)
    top = rows[:topk]
    wins = n = fails = 0
    for r in top:
        code = r["code"]
        snaps = (cache.get(code) or {}).get("snaps") or []
        fr = fwd_ret(snaps, asof, fwd)
        pf = pick_failure(cache, code, asof)
        if fr is not None:
            wins += 1 if fr > 0 else 0
            n += 1
        if pf is False:
            fails += 1
    return dict(
        mode="LLM" if use_llm == "true" else "heuristic",
        scored=len(rows),
        n=len(top),
        win_rate=round(wins / n * 100, 1) if n else 0.0,
        fail5_rate=round(fails / len(top) * 100, 1) if top else 0.0,
        avg_score=round(sum(x["total"] for x in top) / len(top), 2) if top else 0.0,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--theme", required=True)
    ap.add_argument("--codes", required=True, help="逗号分隔 secid 列表")
    ap.add_argument("--asof", required=True)
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--fwd", type=int, default=5)
    args = ap.parse_args()
    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    store = load_store()
    cache = load_cache()
    llm = eval_topk(args.theme, codes, store, cache, args.asof, args.topk, "true", args.fwd)
    hep = eval_topk(args.theme, codes, store, cache, args.asof, args.topk, "false", args.fwd)
    print("主题: %s  asof=%s  topK=%d  前向=%d日" % (args.theme, args.asof, args.topk, args.fwd))
    print("  [有LLM] scored=%d 命中top%d  胜率=%s%%  5日未保本=%s%%  均分=%s" % (
        llm["scored"], args.topk, llm["win_rate"], llm["fail5_rate"], llm["avg_score"]))
    print("  [无LLM] scored=%d 命中top%d  胜率=%s%%  5日未保本=%s%%  均分=%s" % (
        hep["scored"], args.topk, hep["win_rate"], hep["fail5_rate"], hep["avg_score"]))
    print("  → 有LLM 相对 无LLM 胜率差 = %s pp" % round(llm["win_rate"] - hep["win_rate"], 1))


if __name__ == "__main__":
    main()
