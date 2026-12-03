# -*- coding: utf-8 -*-
"""
题材维度打分 —— 权重校准（步骤 2）。

做法：对每个历史题材（theme + asof + codes），用 _agent_score_layer 跑一次维度打分
（LLM 真实调用，按 code|theme 缓存），得到每只票的「维度分 breakdown」；
随后对多个权重配置，仅重新加权计算总分、按总分分桶（高/低半），
用 kline_store 算 asof 后 N 日前向收益，比较「高分桶 − 低分桶」的平均 spread。

spread > 0 表示该权重配置下，agent 高分票后续确实跑赢低分票 → 该维度权重有效。
本脚本因此能定论：卖水人/隐形冠军等定性维度到底有没有真增益、各维度权重该怎么配。

运行：
  python agent_score_calib.py --use-llm true --max-themes 1     # 先单题材验证
  python agent_score_calib.py --use-llm true                    # 全题材（耗 LLM，建议定时夜间跑）
  python agent_score_calib.py --use-llm false                   # 启发式基线（不烧 LLM，看基线 spread）
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai.agent_score_layer import (load_store, normalize_code, enrich_candidates,
                                DIMENSIONS, _fwd_return, _TTL_DAYS)

# 权重配置（dim→未归一权重；会自动归一化）
CONFIGS = {
    "default":       None,  # 原型默认权重
    "shovel_heavy":  {"shovel": 0.45, "hidden_champion": 0.20, "moat": 0.10, "earnings": 0.15, "mainforce": 0.10, "theme_cycle": 0.10},
    "equal":         {d: 0.2 for d in DIMENSIONS},
    "no_timing":     {"shovel": 0.35, "hidden_champion": 0.30, "moat": 0.15, "earnings": 0.20, "mainforce": 0.0, "theme_cycle": 0.0},
    "quality_only":  {"shovel": 0.35, "hidden_champion": 0.35, "earnings": 0.30, "moat": 0.0, "mainforce": 0.0, "theme_cycle": 0.10},
}


def _norm(w):
    s = sum(w.values()) or 1.0
    return {k: v / s for k, v in w.items()}


def _total(breakdown, weights):
    w = _norm(weights) if weights else {d: DIMENSIONS[d]["weight"] for d in DIMENSIONS}
    return sum(breakdown[d] * w[d] for d in DIMENSIONS)


def main():
    ap = argparse.ArgumentParser()
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--themes", default=os.path.join(os.path.dirname(here),
                    "data", "_score_layer_themes.json"))
    ap.add_argument("--use-llm", default="auto", choices=["auto", "true", "false"])
    ap.add_argument("--max-themes", type=int, default=999)
    ap.add_argument("--fwd", default="20,60")
    ap.add_argument("--top-k", type=int, default=20)
    ap.add_argument("--gate", action="store_true",
                    help="启用入场时机硬闸：拦下 block 票后再算 spread（量化闸的价值）")
    ap.add_argument("--no-cache", action="store_true",
                    help="不使用/不写入维度分缓存，强制重新打分（干净测量 LLM vs 启发式）")
    args = ap.parse_args()
    fwd_list = [int(x) for x in args.fwd.split(",")]
    store = load_store()
    themes = json.load(open(args.themes, encoding="utf-8"))[:args.max_themes]

    # 一次性打分（LLM 真实调用，缓存复用），取出每票 breakdown
    theme_data = []
    for th in themes:
        codes = [normalize_code(c) for c in th.get("codes", [])]
        codes = [c for c in codes if c in store]
        if not codes:
            continue
        ranked = enrich_candidates(th["theme"], [{"secid": c} for c in codes],
                                   store=store, top_k=args.top_k, use_llm=args.use_llm,
                                   asof=th["asof"],
                                   ttl_days=0 if args.no_cache else _TTL_DAYS)
        # bd: code -> (breakdown, entry_gate) ；入场闸按 asof 当日状态判定（历史回灌正确）
        bd = {r["code"]: (r["breakdown"], (r.get("entry_gate") or {}).get("gate", "pass"))
              for r in ranked}
        theme_data.append((th["theme"], th["asof"], codes, bd))
    if not theme_data:
        print("无可用题材/候选。"); return

    gate_note = " ｜ 已启用入场时机硬闸（拦下 block 票后重算）" if args.gate else ""
    print(f"\n===== 权重校准（{len(theme_data)} 个题材，前向 {fwd_list} 日，LLM={args.use_llm}{gate_note}）=====")
    results = {}
    for cname, cw in CONFIGS.items():
        spreads = {f: [] for f in fwd_list}
        detail = []
        for tname, asof, codes, bd in theme_data:
            rows = []
            n_block = 0
            for code in codes:
                entry = bd.get(code)
                if not entry:
                    continue
                b, gate = entry
                if args.gate and gate == "block":
                    n_block += 1
                    continue
                tot = _total(b, cw)
                snaps = store[code]["snaps"]
                frs = {f: _fwd_return(snaps, asof, f) for f in fwd_list}
                if any(x is None for x in frs.values()):
                    continue
                rows.append((tot, frs))
            tag = f" n_block={n_block}" if (args.gate and n_block) else ""
            if len(rows) < 4:
                detail.append(f"  [{tname}] 样本 {len(rows)} 不足{tag}")
                continue
            rows.sort(key=lambda x: x[0])
            n = len(rows)
            mid = n // 2
            lo, hi = rows[:mid], rows[mid:]
            line = f"  [{tname}] n={n}{tag} "
            for f in fwd_list:
                lo_avg = sum(x[1][f] for x in lo) / len(lo)
                hi_avg = sum(x[1][f] for x in hi) / len(hi)
                spreads[f].append(hi_avg - lo_avg)
                line += f"{f}日spread={hi_avg - lo_avg:+.1f}% "
            detail.append(line)
        mean_spread = {f: (sum(spreads[f]) / len(spreads[f]) if spreads[f] else 0.0)
                       for f in fwd_list}
        results[cname] = mean_spread
        print(f"\n● {cname}: 平均 spread " +
              ", ".join(f"{f}日={mean_spread[f]:+.1f}%" for f in fwd_list))
        for d in detail:
            print(d)

    best = max(results.items(), key=lambda kv: sum(kv[1].values()))
    print(f"\n★ 推荐权重配置：{best[0]}（平均 spread 之和最大）")
    print("说明：default=原型权重；shovel_heavy=强化卖水人；equal=等权；"
          "no_timing=剔除控盘时机；quality_only=只看卖水人/隐形冠军/业绩质地。")


if __name__ == "__main__":
    main()
