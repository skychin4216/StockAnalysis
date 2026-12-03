# -*- coding: utf-8 -*-
"""四相链节点消融（2026-11-01）。

目的：三态链里有 21 个 module 还没进四相，也有已经搬进来的 15 个。要判断
「哪个 node 真的在帮忙、哪个在拖后腿」，不能靠感觉，必须关掉它跑一遍。

机制：靠 `usecase_pipeline._DROP_SET`（环境变量 `PHASE_DROP="n_a,n_b"`）在 DAG
编排层把节点跳过并透传上游 —— 等价于把该 `<Node>` 从 XML 删掉，不改任何算法实现。

组：
  baseline      全开（对照）
  no_c2state3   关掉整段三态验证节点（C2 之后 15 个）
  no_ai         只关 ai_predict（最贵的 LLM 节点）
  no_d5         只关 d5_gate
  no_strict     只关 strict_selection（六项严选）
  no_mf         只关 main_force_score（只打标）

用法：
  python smalltools/phase_ablation.py                 # 跑全部（已跑过的组会跳过）
  python smalltools/phase_ablation.py --groups baseline,no_strict --recent 24 --step 2
  python smalltools/phase_ablation.py --report        # 只汇总已有结果
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import json
import os
import subprocess
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time
ROOT = _ROOT
DATA = os.path.join(ROOT, "data")

C2_STATE3 = ("n_strict,n_ancestral,n_idiom,n_inst_tips,n_direction,n_news_str,"
             "n_rot_pen,n_finance,n_d5gate,n_ai,n_smart,n_candle,n_cyc_tag,"
             "n_mf_score,n_newsguard")

GROUPS = [
    ("baseline", "", "全开（对照，同时跑三态基线）"),
    ("no_c2state3", C2_STATE3, "关掉整段三态验证节点"),
    ("no_ai", "n_ai", "只关 ai_predict"),
    ("no_d5", "n_d5gate", "只关 d5_gate"),
    ("no_strict", "n_strict", "只关 strict_selection"),
    ("no_mf", "n_mf_score", "只关 main_force_score"),
]


def out_path(tag):
    return os.path.join(DATA, "_phase_abl_%s.json" % tag)


def run_group(tag, drop, period, recent, step, fwd, anchor_step, only):
    """跑一组（独立子进程，保证 PHASE_DROP 在 module import 时生效）。"""
    out = out_path(tag)
    if os.path.exists(out):
        print("  ⏭  %s 已有结果，跳过" % tag)
        return True
    cmd = [sys.executable, os.path.join(_TOOLS, "phase/phase_chain_bt.py"),
           "--period", period, "--recent", str(recent), "--step", str(step),
           "--fwd", fwd, "--only", only, "--out", out]
    env = dict(os.environ)
    env["PHASE_DROP"] = drop
    env.setdefault("AGENT_ORDER_SCORE", "off")
    env.setdefault("SCORE_LAYER", "off")
    print("  ▶ %s  PHASE_DROP=%s" % (tag, drop or "(空)"))
    t0 = time.time()
    with open(os.path.join(DATA, "_phase_abl_%s.log" % tag), "w", encoding="utf-8") as lf:
        rc = subprocess.call(cmd, cwd=ROOT, env=env, stdout=lf, stderr=subprocess.STDOUT)
    print("  %s %s  用时 %.0fs" % ("✅" if rc == 0 else "❌", tag, time.time() - t0))
    return rc == 0


def load(tag):
    try:
        with open(out_path(tag), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def report(period, ks, fwd):
    rows = {}
    for tag, _d, _desc in GROUPS:
        d = load(tag)
        if not d:
            continue
        by_state = {}
        for r in d.get("rows") or []:
            by_state.setdefault(r["state"], []).append(r)
        rows[tag] = {"summary": d.get("summary") or {}, "by_state": by_state,
                     "n_anchors": len(d.get("anchors") or [])}

    if not rows:
        print("还没有任何结果")
        return

    def cell(tag, k, n, state=None):
        d = rows[tag]
        if state is None:
            v = d["summary"].get("%s_k%d_fwd%d" % (period, k, n))
            return (v["phase_mean"], v["phase_win"], v["phase_n"]) if v else (None, None, 0)
        vals, wins = [], []
        for r in d["by_state"].get(state, []):
            m = (r.get("phase") or {}).get(str(k), {}).get(str(n))
            if m and m[0] is not None:
                vals.append(m[0]); wins.append(m[1])
        if not vals:
            return (None, None, 0)
        return (sum(vals) / len(vals), sum(wins) / len(wins), len(vals))

    print()
    print("=" * 96)
    print("四相链节点消融（period=%s，fwd=%s日，等权平均；括号内为胜率）" % (period, fwd))
    print("=" * 96)
    head = "%-14s" % "组"
    for k in ks:
        head += " | top%-2d" % k
    print(head)
    print("-" * 96)
    base = {}
    for tag, _d, desc in GROUPS:
        if tag not in rows:
            continue
        line = "%-14s" % tag
        for k in ks:
            m, w, n = cell(tag, k, int(fwd))
            if m is None:
                line += " | %-14s" % "-"
            else:
                line += " | %+6.2f%% %4.0f%%" % (m, w)
        print(line)
        base[tag] = {k: cell(tag, k, int(fwd)) for k in ks}

    # 与 baseline 的差值（正 = 关掉该节点后变好，说明该节点在拖后腿）
    if "baseline" in base:
        print()
        print("相对 baseline 的变化（正数 = 关掉后更好 = 该节点有害）")
        print("-" * 96)
        h = "%-14s" % "组"
        for k in ks:
            h += " | Δtop%-2d" % k
        print(h)
        for tag, _d, desc in GROUPS:
            if tag not in base or tag == "baseline":
                continue
            line = "%-14s" % tag
            for k in ks:
                b = base["baseline"][k][0]
                v = base[tag][k][0]
                line += " | %+7s" % (("%.2f" % (v - b)) if (b is not None and v is not None) else "-")
            print(line)

    # 三态分桶（看某组在不同市场的表现）
    print()
    print("三态分桶 · top1 fwd%s（均值/胜率/锚点数）" % fwd)
    print("-" * 96)
    states = ["BULLISH", "OSCILLATION", "BEARISH", "CRASH"]
    print("%-14s" % "组" + "".join(" | %-18s" % s for s in states))
    for tag, _d, desc in GROUPS:
        if tag not in rows:
            continue
        line = "%-14s" % tag
        for s in states:
            m, w, n = cell(tag, 1, int(fwd), state=s)
            line += " | %s" % (("%+6.2f%% %4.0f%% n%-2d" % (m, w, n)) if m is not None else "-")
        print(line)
    print()

    summary = {tag: {str(k): {"mean": v[0], "win": v[1], "n": v[2]}
                     for k, v in base[tag].items()} for tag in base}
    path = os.path.join(DATA, "_phase_ablation_summary.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"period": period, "fwd": fwd, "groups": summary}, f,
                  ensure_ascii=False, indent=1)
    print("已落盘 %s" % path)


def main():
    ap = argparse.ArgumentParser(description="四相链节点消融")
    ap.add_argument("--period", default="short", choices=["short", "mid", "long"])
    ap.add_argument("--recent", type=int, default=0, help="只跑最近 N 个锚点（0=全部）")
    ap.add_argument("--step", type=int, default=2, help="锚点采样间隔（2=隔月）")
    ap.add_argument("--fwd", default="20", help="前向天数（逗号分隔，默认只看 20 日）")
    ap.add_argument("--k", default="1,2,3,5")
    ap.add_argument("--groups", default="", help="只跑指定组（逗号分隔）")
    ap.add_argument("--report", action="store_true", help="只汇总，不跑")
    args = ap.parse_args()

    ks = [int(x) for x in args.k.split(",") if x.strip()]
    want = {g.strip() for g in args.groups.split(",") if g.strip()}

    if not args.report:
        for tag, drop, desc in GROUPS:
            if want and tag not in want:
                continue
            # baseline 同时跑三态，拿到同锚点的三态基线做公平对比；其余组只跑四相
            only = "both" if tag == "baseline" else "phase"
            run_group(tag, drop, args.period, args.recent, args.step,
                      args.fwd, args.step, only)

    report(args.period, ks, args.fwd)


if __name__ == "__main__":
    main()
