# -*- coding: utf-8 -*-
"""长线四相链 · 节点消融递归回测（2026-11-29 用户口径）。

方法：用 `usecase_pipeline._DROP_SET`（环境变量 PHASE_DROP="n_a,n_b"）在 DAG
编排层把节点跳过并透传上游 —— 等价于把该 <Node> 从 XML 删掉，不改算法实现。
参数级消融用 PHASE_* 环境变量（必须在子进程启动前设置）。

口径：复用 `phase_chain_bt.py --period long --only phase --anchor month`，
同锚点同 cache 切片（无未来函数），取 top-k 前向 20/60 日收益，
统计 n / 胜率 / 均值 / 盈亏比(PF)，与 baseline 做配对差。
长线价值投资另见 `dividend_long_bt.py --sector-mode cyclical`（高息+周期）。

用法：
  python smalltools/long_node_ablation.py --run
  python smalltools/long_node_ablation.py --run --groups baseline,no_vp,no_channel
  python smalltools/long_node_ablation.py --report
"""
from __future__ import print_function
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
STATS = os.path.join(DATA, "stats")

SOFT_WEIGHT = "n_vp,n_boost,n_reversal,n_channel_weave"

# (tag, PHASE_DROP, 说明, 额外环境变量)
GROUPS = [
    ("baseline",     "",           "全开（对照）", {}),
    ("no_vp",        "n_vp",       "量价因子 volume_price_factor", {}),
    ("no_boost",     "n_boost",    "板块加权 sector_boost", {}),
    ("no_reversal",  "n_reversal", "反转加权 reversal_pick", {}),
    ("no_channel",   "n_channel_weave", "通道织布机 channel_weave_filter", {}),
    ("no_softall",   SOFT_WEIGHT,  "四层软加权整段一起关", {}),
    ("legacy_w0",    "",           "PHASE_LEGACY_WEIGHT=0（D 相直接读 n_score2）",
                                  {"PHASE_LEGACY_WEIGHT": "0"}),
    ("wlaunch0",     "",           "PHASE_TUNE_WLAUNCH=0（板块启动系数归零）",
                                  {"PHASE_TUNE_WLAUNCH": "0"}),
    ("momw0",        "",           "PHASE_MOM_W=0（右侧动量项归零）",
                                  {"PHASE_MOM_W": "0"}),
    ("bear_rebound0", "",          "PHASE_BEAR_REBOUND=0（跌透一律空仓）",
                                  {"PHASE_BEAR_REBOUND": "0"}),
]


def out_path(tag, start, end):
    return os.path.join(DATA, "_long_abl_%s_%s_%s.json" % (tag, start, end))


def run_group(tag, drop, extra, start, end, step, recent, k, fwd, board):
    out = out_path(tag, start, end)
    if os.path.exists(out):
        print("  ⏭  %s 已有结果，跳过" % tag)
        return True
    cmd = [sys.executable, os.path.join(_TOOLS, "phase/phase_chain_bt.py"),
           "--period", "long", "--only", "phase", "--anchor", "month",
           "--start", start, "--end", end, "--step", str(step),
           "--k", k, "--fwd", fwd, "--board", board,
           "--no-by-state", "--out", out]
    if recent:
        cmd += ["--recent", str(recent)]
    env = dict(os.environ)
    env["PHASE_DROP"] = drop
    # 线上长线 maxHoldings=1，若不覆盖会让 top1/3/5 全退化成同一只票（实测只有6笔），
    # 消融结论作废。generate_orders 的回测专用开关（见 usecase_pipeline.py）保留完整排序。
    env.setdefault("PHASE_BT_MAXHOLD", "6")
    env.setdefault("AGENT_ORDER_SCORE", "off")
    env.setdefault("SCORE_LAYER", "off")
    for key, val in (extra or {}).items():
        env[key] = val
    print("  ▶ %-14s PHASE_DROP=%s %s" % (
        tag, drop or "(空)", " ".join("%s=%s" % kv for kv in (extra or {}).items())))
    t0 = time.time()
    log = os.path.join(DATA, "_long_abl_%s_%s_%s.log" % (tag, start, end))
    with open(log, "w", encoding="utf-8") as lf:
        rc = subprocess.call(cmd, cwd=ROOT, env=env, stdout=lf,
                             stderr=subprocess.STDOUT)
    ok = (rc == 0 and os.path.exists(out))
    print("     %s %s  %.0fs" % ("OK" if ok else "FAIL", tag, time.time() - t0))
    return ok


def pf_of(rets):
    """盈亏比 = 平均盈利 / 平均亏损（绝对值）。"""
    wins = [x for x in rets if x > 0]
    loss = [x for x in rets if x <= 0]
    if not wins or not loss:
        return None
    return round(abs((sum(wins) / len(wins)) / (sum(loss) / len(loss))), 2)


def metrics(rets):
    if not rets:
        return {"n": 0, "wr": None, "avg": None, "pf": None}
    return {"n": len(rets),
            "wr": round(100.0 * sum(1 for x in rets if x > 0) / len(rets), 1),
            "avg": round(sum(rets) / len(rets), 2),
            "pf": pf_of(rets)}


def load(tag, start, end):
    try:
        with open(out_path(tag, start, end), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def collect(start, end, ks, fwds):
    """{tag: {k: {fwd: metrics}}}, 另附 by_state / by_anchor。"""
    out = {}
    for tag, _drop, desc, _extra in GROUPS:
        d = load(tag, start, end)
        if not d:
            continue
        grid = {}
        by_state = {}
        by_anchor = {}
        for k in ks:
            grid[str(k)] = {}
            for fwd in fwds:
                rets = []
                for r in d.get("rows") or []:
                    vals = ((r.get("phase_rets_raw") or {})
                            .get(str(k), {}).get(str(fwd), []))
                    rets.extend(vals)
                grid[str(k)][str(fwd)] = metrics(rets)
        for r in d.get("rows") or []:
            st = r.get("state") or "UNKNOWN"
            rets = ((r.get("phase_rets_raw") or {}).get(str(ks[0]), {})
                    .get(str(fwds[-1]), []))
            by_state.setdefault(st, []).extend(rets)
            by_anchor[r.get("asof")] = {"state": st, "rets": rets,
                                        "n_picks": r.get("phase_n", 0)}
        out[tag] = {"grid": grid, "desc": desc, "anchors": len(d.get("rows") or []),
                    "by_state": {s: metrics(v) for s, v in by_state.items()},
                    "by_anchor": by_anchor}
    return out


def report(start, end, ks, fwds):
    res = collect(start, end, ks, fwds)
    if not res:
        print("还没有任何结果，先跑 --run")
        return
    for k in ks:
        for fwd in fwds:
            print()
            print("=" * 108)
            print("长线四相链节点消融（top-%d · fwd%d 日 · %s~%s）" % (k, fwd, start, end))
            print("=" * 108)
            print("%-15s %5s %8s %9s %7s  %s" %
                  ("组", "n", "胜率", "均收益", "PF", "相对baseline均收益"))
            print("-" * 108)
            base = (res.get("baseline", {}).get("grid", {})
                    .get(str(k), {}).get(str(fwd), {}).get("avg"))
            for tag, _drop, desc, _extra in GROUPS:
                m = (res.get(tag, {}).get("grid", {})
                     .get(str(k), {}).get(str(fwd)))
                if not m:
                    continue
                delta = ("%+.2f" % (m["avg"] - base)) if (base is not None and m["avg"] is not None) else "-"
                line = "%-15s %5d %8s %9s %7s  %s" % (
                    tag, m["n"],
                    ("%.1f%%" % m["wr"]) if m["wr"] is not None else "-",
                    ("%+.2f%%" % m["avg"]) if m["avg"] is not None else "-",
                    ("%.2f" % m["pf"]) if m["pf"] is not None else "-",
                    delta)
                print(line + ("   ← %s" % desc if tag != "baseline" else ""))
            print("-" * 108)
            print("Δ均收益 > 0 = 关掉后更好 = 该节点/参数在拖后腿；< 0 = 正贡献应保留。")

    # 机器可读副本（stats-knowledge-base 强制）
    os.makedirs(STATS, exist_ok=True)
    doc = {
        "ts": time.time(),
        "name": "long_node_ablation",
        "cmd": "python smalltools/long_node_ablation.py --run/--report",
        "window": {"start": start, "end": end, "anchor": "month", "board": "main"},
        "method": "PHASE_DROP 在 DAG 层透传上游，等价删节点；PHASE_* 环境变量做参数消融；无未来函数",
        "n_metric_note": "n=锚点×top-k 个笔数，同锚点可比；勿与台账合格率横减",
        "ks": ks, "fwds": fwds,
        "groups": {
            tag: {"desc": v["desc"], "anchors": v["anchors"],
                  "grid": v["grid"], "by_state": v["by_state"]}
            for tag, v in res.items()
        },
        "conclusion": "见 docs/量化统计与算法手册.md 长线价值选股小节",
    }
    path = os.path.join(STATS, "long_node_ablation_%s_%s.json" % (start, end))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("\n已落盘 %s" % path)
    return path


def main():
    ap = argparse.ArgumentParser(description="长线四相链节点消融")
    ap.add_argument("--run", action="store_true", help="跑消融组")
    ap.add_argument("--report", action="store_true", help="只汇总已跑结果")
    ap.add_argument("--groups", default="", help="只跑指定组（逗号分隔），默认全部")
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default="2026-11-28")
    ap.add_argument("--step", type=int, default=2)
    ap.add_argument("--recent", type=int, default=24)
    ap.add_argument("--k", default="1,3,5")
    ap.add_argument("--fwd", default="20,60")
    ap.add_argument("--board", default="main", choices=["main", "all"])
    args = ap.parse_args()

    ks = [int(x) for x in args.k.split(",") if x.strip()]
    fwds = [int(x) for x in args.fwd.split(",") if x.strip()]
    if not args.run:
        report(args.start, args.end, ks, fwds)
        return

    want = {g.strip() for g in args.groups.split(",") if g.strip()}
    for tag, drop, desc, extra in GROUPS:
        if want and tag not in want:
            continue
        run_group(tag, drop, extra, args.start, args.end, args.step,
                  args.recent, args.k, args.fwd, args.board)
    report(args.start, args.end, ks, fwds)


if __name__ == "__main__":
    main()
