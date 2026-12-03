# -*- coding: utf-8 -*-
"""中线三态链 · 节点消融递归回测（2026-11-29 用户口径）。

方法：用 `usecase_pipeline._DROP_SET`（环境变量 PHASE_DROP="n_a,n_b"）在 DAG
编排层把节点跳过并透传上游 —— 等价于把该 <Node> 从 XML 里删掉，不改算法实现。

口径：复用 `phase_chain_bt.py --period mid --only state3 --anchor month`，
同锚点同 cache 切片（无未来函数），取 top-k 前向 10/20/60 日收益，
统计 n / 胜率 / 均值 / 盈亏比(PF)，与 baseline 做配对差。

固定底座：n_crossday（20s 空转、signal_merge 根本不读它的输出）
        + n_mf_cont（4s、veto=false penalty=0 空转）在所有组里都关掉提速；
        其贡献另有独立 A/B 验证（见 docs 手册）。

用法：
  python smalltools/mid_node_ablation.py --run
  python smalltools/mid_node_ablation.py --run --groups baseline,no_strict,no_smart
  python smalltools/mid_node_ablation.py --report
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

# 底座：两个已确认空转且极慢的节点（所有组统一关掉，保证同口径可比）
BASE_DROP = "n_crossday,n_mf_cont"

# 待验证节点（用户口径「无法确定左右的 node」）。
# 每个组的 drop = BASE_DROP + 该组专属节点；baseline 只有 BASE_DROP。
GROUPS = [
    ("baseline",      "",              "全开底座（对照）"),
    ("no_strict",     "n_strict",      "六项严选 strict_selection"),
    ("no_smart",      "n_smart",       "智能资金闸 smart_money_filter(minScore)"),
    ("no_vp",         "n_vp",          "量价因子 volume_price_factor"),
    ("no_boost",      "n_boost",       "板块加权 sector_boost"),
    ("no_bounce",     "n_bounce",      "跌后反弹 bounce_reversal"),
    ("no_idiom",      "n_idiom",       "K线口诀 kline_idiom"),
    ("no_ancestral",  "n_ancestral",   "大A祖训 ancestral_rules"),
    ("no_direction",  "n_direction",   "方向剔除 direction_label"),
    ("no_rotpen",     "n_rot_pen",     "板块轮动惩罚 rotation_penalty"),
    ("no_defensive",  "n_defensive",   "防守高息 defensive_dividend"),
    ("no_channel",    "n_channel_weave", "通道织布机 channel_weave_filter"),
    ("no_leader",     "n_leader",      "龙头优先 leader_track"),
    ("no_season",     "n_season",      "季节加成 seasonality_boost"),
    ("no_passthru9",  "n_multihot,n_heat,n_inst_tips,n_news_str,"
                      "n_newsguard,n_candle,n_finance,n_crosstab,n_pe_peer",
                                       "PC侧9个passthrough节点整段"),
    ("no_softall",    "n_vp,n_boost,n_bounce,n_idiom,n_ancestral,n_direction,"
                      "n_rot_pen,n_defensive,n_channel_weave,n_leader,n_season",
                                       "全部软加权节点一起关"),
]

PASS_GROUP = "no_crossday_mfcont"  # 单独验证底座两节点贡献的组


def out_path(tag, start, end):
    return os.path.join(DATA, "_mid_abl_%s_%s_%s.json" % (tag, start, end))


def run_group(tag, drop, start, end, step, k, fwd, board):
    out = out_path(tag, start, end)
    if os.path.exists(out):
        print("  ⏭  %s 已有结果，跳过" % tag)
        return True
    cmd = [sys.executable, os.path.join(_TOOLS, "phase/phase_chain_bt.py"),
           "--period", "mid", "--only", "state3", "--anchor", "month",
           "--start", start, "--end", end, "--step", str(step), "--recent", "0",
           "--picks-from", "cand", "--cand-node", "n_smart",
           "--k", k, "--fwd", fwd, "--board", board,
           "--no-by-state", "--out", out]
    env = dict(os.environ)
    env["PHASE_DROP"] = drop
    env.setdefault("AGENT_ORDER_SCORE", "off")
    env.setdefault("SCORE_LAYER", "off")
    print("  ▶ %-16s PHASE_DROP=%s" % (tag, drop))
    t0 = time.time()
    log = os.path.join(DATA, "_mid_abl_%s_%s_%s.log" % (tag, start, end))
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


def metrics_from(raw, k, fwd):
    """从 state3_rets_raw 取某组合某前向窗口的 n/wr/avg/pf。"""
    rets = (raw or {}).get(str(k), {}).get(str(fwd), [])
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


def collect(start, end, k, fwd):
    """收集所有组的指标 + 锚点级明细。"""
    out = {}
    for tag, _drop, desc in GROUPS:
        d = load(tag, start, end)
        if not d:
            continue
        rows = d.get("rows") or []
        all_rets = []
        by_state = {}
        by_anchor = {}
        for r in rows:
            raw = r.get("state3_rets_raw") or {}
            rets = raw.get(str(k), {}).get(str(fwd), [])
            all_rets.extend(rets)
            st = r.get("state") or "UNKNOWN"
            by_state.setdefault(st, []).extend(rets)
            by_anchor[r.get("asof")] = {"state": st, "rets": rets,
                                        "n_picks": r.get("state3_n", 0)}
        m = metrics_from({str(k): {str(fwd): all_rets}}, k, fwd)
        m.update({"desc": desc,
                  "anchors": len(rows),
                  "by_state": {s: metrics_from({"0": {"0": v}}, 0, 0)
                               for s, v in by_state.items()},
                  "by_anchor": by_anchor})
        out[tag] = m
    return out


def report(start, end, k, fwd):
    res = collect(start, end, k, fwd)
    if not res:
        print("还没有任何结果，先跑 --run")
        return
    print()
    print("=" * 104)
    print("中线三态链节点消融（top-%s · fwd%s 日 · %s~%s · 底座=%s）"
          % (k, fwd, start, end, BASE_DROP))
    print("=" * 104)
    print("%-16s %5s %8s %9s %7s  %s" % ("组", "n", "胜率", "均收益", "PF", "相对baseline均收益"))
    print("-" * 104)
    base = res.get("baseline", {}).get("avg")
    for tag, _drop, desc in GROUPS:
        m = res.get(tag)
        if not m:
            continue
        delta = ("%+.2f" % (m["avg"] - base)) if (base is not None and m["avg"] is not None) else "-"
        line = "%-16s %5d %8s %9s %7s  %s" % (
            tag, m["n"],
            ("%.1f%%" % m["wr"]) if m["wr"] is not None else "-",
            ("%+.2f%%" % m["avg"]) if m["avg"] is not None else "-",
            ("%.2f" % m["pf"]) if m["pf"] is not None else "-",
            delta)
        print(line + ("   ← %s" % desc if tag != "baseline" else ""))
    print("-" * 104)
    print("判定：Δ均收益 > 0 = 关掉该节点后更好 = 该节点在拖后腿；< 0 = 正贡献应保留。")

    # 落盘（stats-knowledge-base 强制：机器可读副本）
    os.makedirs(STATS, exist_ok=True)
    doc = {"ts": time.time(), "name": "mid_node_ablation",
           "cmd": "python smalltools/mid_node_ablation.py --run/--report",
           "window": {"start": start, "end": end, "step": 1,
                      "anchor": "month", "board": "main"},
           "base_drop": BASE_DROP, "top_k": k, "fwd_days": fwd,
           "method": "PHASE_DROP 在 DAG 层透传上游，等价删节点；无未来函数",
           "n_metric_note": "n=锚点×top-k 的个笔数；同锚点可比，勿与台账合格率横减",
           "rows": {t: {kk: vv for kk, vv in m.items() if kk != "by_anchor"}
                    for t, m in res.items()},
           "conclusion": "见 docs/量化统计与算法手册.md 中线节点消融小节"}
    path = os.path.join(STATS, "mid_node_ablation_%s_%s.json" % (start, end))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("已落盘 %s" % path)
    return path


def main():
    ap = argparse.ArgumentParser(description="中线三态链节点消融")
    ap.add_argument("--run", action="store_true", help="跑消融组")
    ap.add_argument("--report", action="store_true", help="只汇总已跑结果")
    ap.add_argument("--groups", default="", help="只跑指定组（逗号分隔），默认全部")
    ap.add_argument("--start", default="2024-09-24")
    ap.add_argument("--end", default="2026-06-30")
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--k", default="3")
    ap.add_argument("--fwd", default="20")
    ap.add_argument("--board", default="main", choices=["main", "all"])
    args = ap.parse_args()

    # 报告口径固定 top-3 / fwd20（与 docs 手册结论一致）；
    # --k/--fwd 可传多窗口给 _phase_chain_bt 落进每组 JSON，报告只读主档。
    report_k, report_fwd = "3", "20"
    if not args.run:
        report(args.start, args.end, report_k, report_fwd)
        return

    want = {g.strip() for g in args.groups.split(",") if g.strip()}
    for tag, drop, desc in GROUPS:
        if want and tag not in want:
            continue
        full_drop = ",".join(x for x in [BASE_DROP, drop] if x)
        run_group(tag, full_drop, args.start, args.end, args.step,
                  args.k, args.fwd, args.board)
    report(args.start, args.end, report_k, report_fwd)


if __name__ == "__main__":
    main()
