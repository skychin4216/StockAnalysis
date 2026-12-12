# -*- coding: utf-8 -*-
"""回测：Agent 打分接入下单排序 是否正向 + 三档 pipeline（深度/专家/智能体）对比。

背景：commit 92ecab2 把 Agent 打分接进「PC 真实下单前重排(priority)」，
      commit 8fbc4a4 把打分建模为统一 XML pipeline（深度/专家/智能体 三档，三端同源）。
      改动是否有效果不能想当然 —— 必须回测。

两组用法：

① 单点对比（原有）：有 LLM / 无 LLM 的 Agent 选股效果差异
   python agent_score_backtest.py --theme "锂电材料 PVDF 涨价" \
       --codes 002407,002709,300750 --asof 2023-04-03 --topk 5 --fwd 5

② 多日多臂对比（新增，主用法）：baseline（不重排）vs 专家 vs 深度 vs 智能体
   python smalltools/agent_score_backtest.py --source universe --sectors 4 \
       --per-sector 3 --ndates 3 --step 10 --topk 2 --fwd 5 \
       --modes baseline,expert,deep,agent --use-llm true --jobs 8

指标：
  - win_rate   ：前向 fwd 日收益 > 0 的比例（胜率）
  - fail5_rate ：_pick_eval.pick_failure 为 False 的比例（5 日保本失败率，越低越好）
  - avg_fwd    ：前向平均收益%

未来函数处理：打分前把 K 线按 asof 截断（score_stock 默认读最新快照，不截断会泄漏未来）。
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
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, TOOLS)

from ai.agent_score_layer import score_stock, load_store, normalize_code  # noqa: E402
from bt.regime.full_cycle_backtest import load_cache  # noqa: E402
from pick.pick_eval import pick_failure  # noqa: E402

ARMS = ("baseline", "expert", "deep", "agent")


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


def truncate_store(store, asof):
    """把每只票的 snaps 截断到 asof（打分只用截至当日的信息，避免未来函数）。"""
    out = {}
    for code, v in store.items():
        snaps = v.get("snaps") or []
        cut = [s for s in snaps if s["date"] <= asof]
        if len(cut) >= 60:
            out[code] = {"name": v.get("name", code),
                         "industry": v.get("industry", ""),
                         "snaps": cut}
    return out


def pick_dates(store, ndates, step, fwd):
    ref = max(store.items(), key=lambda kv: len(kv[1].get("snaps") or []))
    dates = [s["date"] for s in ref[1]["snaps"]]
    end = len(dates) - 1 - fwd
    idxs = [end - i * step for i in range(ndates)]
    return [dates[i] for i in sorted(idxs) if i >= 60]


def load_sectors(limit, per_sector, store):
    """候选池：data/picks/candidate_universe.json 的 leaders（题材=板块名，候选=成分股）。"""
    path = os.path.join(_ROOT,
                        "data", "picks", "candidate_universe.json")
    with open(path, encoding="utf-8") as f:
        uni = json.load(f)
    out = []
    for g in (uni.get("leaders") or [])[:limit]:
        codes = [normalize_code(c) for c in (g.get("codes") or [])]
        codes = [c for c in codes if c in store][:per_sector]
        if codes:
            out.append((g.get("sector") or "板块", codes))
    return out


def _metrics(top_codes, cache, asof, fwd):
    wins = n = fails = 0
    tot = 0.0
    for code in top_codes:
        snaps = (cache.get(code) or {}).get("snaps") or []
        fr = fwd_ret(snaps, asof, fwd)
        if fr is not None:
            n += 1
            wins += 1 if fr > 0 else 0
            tot += fr
        if pick_failure(cache, code, asof) is False:
            fails += 1
    return dict(n=n, wins=wins, fails=fails, tot=tot, top=len(top_codes))


def _score_job(args):
    theme, code, store_t, use_llm, mode, asof = args
    try:
        return score_stock(theme, code, store_t, use_llm=use_llm, asof=asof, mode=mode)
    except Exception:
        return None


def run_sweep(sectors, dates, store, cache, topk, fwd, modes, use_llm, jobs):
    agg = {m: dict(n=0, wins=0, fails=0, tot=0.0, top=0) for m in modes}
    for asof in dates:
        store_t = truncate_store(store, asof)
        jobs_in = []
        for theme, codes in sectors:
            codes = [c for c in codes if c in store_t]
            if not codes:
                continue
            if "baseline" in modes:
                m = _metrics(codes[:topk], cache, asof, fwd)
                for k in ("n", "wins", "fails", "top"):
                    agg["baseline"][k] += m[k]
                agg["baseline"]["tot"] += m["tot"]
            for mode in modes:
                if mode == "baseline":
                    continue
                jobs_in.append((theme, codes, mode, asof))
        if not jobs_in:
            continue
        tasks = []
        for theme, codes, mode, asof in jobs_in:
            for c in codes:
                tasks.append((theme, c, store_t, use_llm, mode, asof))
        res = defaultdict(list)
        # 逐组打分（组内并行）
        for theme, codes, mode, asof in jobs_in:
            sub = [(theme, c, store_t, use_llm, mode, asof) for c in codes]
            if jobs > 1:
                with ThreadPoolExecutor(max_workers=jobs) as ex:
                    rows = [r for r in ex.map(_score_job, sub) if r]
            else:
                rows = [r for r in (_score_job(s) for s in sub) if r]
            rows.sort(key=lambda x: x["total"], reverse=True)
            top = [r["code"] for r in rows[:topk]]
            m = _metrics(top, cache, asof, fwd)
            for k in ("n", "wins", "fails", "top"):
                agg[mode][k] += m[k]
            agg[mode]["tot"] += m["tot"]
        print("  · asof=%s 完成（%d 组）" % (asof, len(jobs_in)), flush=True)
    return agg


def summarize(agg, modes):
    out = {}
    for m in modes:
        a = agg[m]
        n = a["n"]
        out[m] = dict(
            samples=n, top=a["top"],
            win_rate=round(a["wins"] / n * 100, 1) if n else 0.0,
            fail5_rate=round(a["fails"] / a["top"] * 100, 1) if a["top"] else 0.0,
            avg_fwd=round(a["tot"] / n, 2) if n else 0.0,
        )
    return out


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
    ap.add_argument("--theme", default="")
    ap.add_argument("--codes", default="", help="逗号分隔 secid 列表（单点模式）")
    ap.add_argument("--asof", default="")
    ap.add_argument("--topk", type=int, default=2)
    ap.add_argument("--fwd", type=int, default=5)
    # 多日多臂
    ap.add_argument("--source", choices=["universe", "codes"], default="universe")
    ap.add_argument("--sectors", type=int, default=4)
    ap.add_argument("--per-sector", type=int, default=3)
    ap.add_argument("--ndates", type=int, default=3)
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--dates", default="", help="逗号分隔 asof 列表，覆盖 --ndates")
    ap.add_argument("--modes", default="baseline,expert,deep,agent")
    ap.add_argument("--use-llm", default="true", choices=["auto", "true", "false"])
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    store = load_store()
    cache = load_cache()

    # ① 单点模式：有 LLM vs 无 LLM
    if args.source == "codes" or (args.codes and args.asof):
        codes = [normalize_code(c) for c in args.codes.split(",") if c.strip()]
        llm = eval_topk(args.theme, codes, store, cache, args.asof, args.topk, "true", args.fwd)
        hep = eval_topk(args.theme, codes, store, cache, args.asof, args.topk, "false", args.fwd)
        print("主题: %s  asof=%s  topK=%d  前向=%d日" % (args.theme, args.asof, args.topk, args.fwd))
        print("  [有LLM] scored=%d 命中top%d  胜率=%s%%  5日未保本=%s%%  均分=%s" % (
            llm["scored"], args.topk, llm["win_rate"], llm["fail5_rate"], llm["avg_score"]))
        print("  [无LLM] scored=%d 命中top%d  胜率=%s%%  5日未保本=%s%%  均分=%s" % (
            hep["scored"], args.topk, hep["win_rate"], hep["fail5_rate"], hep["avg_score"]))
        print("  → 有LLM 相对 无LLM 胜率差 = %s pp" % round(llm["win_rate"] - hep["win_rate"], 1))
        return 0

    # ② 多日多臂
    modes = [m.strip() for m in args.modes.split(",") if m.strip() in ARMS]
    sectors = load_sectors(args.sectors, args.per_sector, store)
    dates = [d.strip() for d in args.dates.split(",") if d.strip()] or \
        pick_dates(store, args.ndates, args.step, args.fwd)
    print("多臂回测：%d 个板块 × %d 只/板块，asof=%s，topK=%d，前向=%d日，臂=%s，LLM=%s"
          % (len(sectors), args.per_sector, ",".join(dates), args.topk, args.fwd,
             ",".join(modes), args.use_llm))
    agg = run_sweep(sectors, dates, store, cache, args.topk, args.fwd,
                    modes, args.use_llm, args.jobs)
    res = summarize(agg, modes)
    print("\n=== 各臂表现（对比 baseline=未接 Agent 打分重排）===")
    print("%-10s %6s %8s %10s %10s" % ("臂", "样本", "胜率%", "5日未保本%", "前向均收益%"))
    for m in modes:
        r = res[m]
        print("%-10s %6d %8.1f %10.1f %10.2f" % (m, r["samples"], r["win_rate"],
                                                 r["fail5_rate"], r["avg_fwd"]))
    if "baseline" in res:
        b = res["baseline"]
        print("\n=== 相对 baseline 的增量（正向=胜率↑ 且 未保本率↓）===")
        for m in modes:
            if m == "baseline":
                continue
            r = res[m]
            print("  %-8s 胜率 %+.1f pp ｜ 未保本 %+.1f pp ｜ 均收益 %+.2f pp"
                  % (m, r["win_rate"] - b["win_rate"],
                     r["fail5_rate"] - b["fail5_rate"], r["avg_fwd"] - b["avg_fwd"]))
    if args.json:
        json.dump(res, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
