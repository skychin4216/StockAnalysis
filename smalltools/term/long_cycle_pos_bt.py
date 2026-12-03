# -*- coding: utf-8 -*-
"""长线「周期位置闸」实证（2026-12-01）。

## 要回答的问题

§144.3 的分状态 A/B 显示长线价值链在**牛市/熊市显著占优，震荡市最弱**
（top3 fwd60 仅 +0.44pp，top5 fwd60 −1.83pp 出现负差）。当时的推断是
「高息周期股在震荡市容易高息钝化 + 周期反复，应该加周期位置闸」。

本脚本把这条推断**量化验证**：对长线链的每个候选票，在锚点日算
`pos750 = (close - min750) / (max750 - min750)`（三年区间位置，**只用锚点及之前的数据，
无未来函数**），然后看「只在低位买入」是否真能提升震荡市的 fwd60。

## 口径

- 锚点 = 每月最后一个交易日（与 `_long_full_bt._month_anchors` 同源，2008-01 起）。
- 链 = `phase_long_{bullish,oscillation,bearish}`（生产链，含长线价值闸），取 `n_vp` 候选层。
- 前向 = fwd20 / fwd60 / fwd120 收盘→收盘；持仓窗口含脏 K 线（close<=0 或单日 |涨跌|>21%）整笔剔除。
- **逐票等权**池化统计（不是 top-k 均值）：这样加过滤只改变「买哪些」，不改变 k 的语义。

## 用法

    python smalltools/term/long_cycle_pos_bt.py                 # 全量 227 锚点
    python smalltools/term/long_cycle_pos_bt.py --step 2         # 隔月，快一倍
    python smalltools/term/long_cycle_pos_bt.py --states OSCILLATION

产物：`data/_stats/long_cycle_pos_bt.json`（逐票明细 + 分状态×分档汇总）
"""
import argparse
import datetime as dt
import io
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (HERE, os.path.join(ROOT, "app", "src", "main", "assets", "usecases")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 2026-12-02：smalltools 子目录重构后，裸名 import 需先注册一级子目录
from util import bootstrap as _bs_path # noqa: E402
_bs_path.ensure_path()

for _k in ("AGENT_ORDER_SCORE", "SCORE_LAYER"):
    os.environ[_k] = "off"
os.environ.setdefault("AGENT_ORDER_MODE", "fused")

OUT_JSON = os.path.join(ROOT, "data", "_stats", "long_cycle_pos_bt.json")

_STAKE_OF = {"BULLISH": "bullish", "OSCILLATION": "oscillation",
             "BEARISH": "bearish", "CRASH": "bearish"}
_GROUP_OF = {"BULLISH": "牛市", "OSCILLATION": "震荡市",
             "BEARISH": "熊市", "CRASH": "熊市"}


def _pos_of(snaps, asof, win):
    """锚点日收盘在最近 win 根 K 线区间中的位置 [0,1]；数据不足返回 None。"""
    idx = None
    for i, s in enumerate(snaps):
        if s.get("date") == asof:
            idx = i
            break
    if idx is None or idx + 1 < win:
        return None
    seg = snaps[idx + 1 - win: idx + 1]
    lo = min(float(s.get("close") or 0) for s in seg)
    hi = max(float(s.get("close") or 0) for s in seg)
    c = float(snaps[idx].get("close") or 0)
    if lo <= 0 or hi <= lo or c <= 0:
        return None
    return (c - lo) / (hi - lo)


def _stat(vals):
    if not vals:
        return {"n": 0}
    gain = sum(v for v in vals if v > 0)
    loss = -sum(v for v in vals if v < 0)
    return {"n": len(vals),
            "mean": sum(vals) / len(vals),
            "win": sum(1 for v in vals if v > 0) * 100.0 / len(vals),
            "pf": (gain / loss) if loss > 0 else (999.0 if gain > 0 else 0.0)}


# 候选过滤档位：(标签, 判定函数)
FILTERS = [
    ("全部（基线）", lambda r: True),
    ("pos750≤0.30", lambda r: r.get("pos750") is not None and r["pos750"] <= 0.30),
    ("pos750≤0.40", lambda r: r.get("pos750") is not None and r["pos750"] <= 0.40),
    ("pos750≤0.50", lambda r: r.get("pos750") is not None and r["pos750"] <= 0.50),
    ("pos750≤0.60", lambda r: r.get("pos750") is not None and r["pos750"] <= 0.60),
    ("pos750>0.50（反向）", lambda r: r.get("pos750") is not None and r["pos750"] > 0.50),
    ("pos250≤0.50", lambda r: r.get("pos250") is not None and r["pos250"] <= 0.50),
    ("pos750≤0.5 或 pos250≤0.4", lambda r: (
        (r.get("pos750") is not None and r["pos750"] <= 0.50)
        or (r.get("pos250") is not None and r["pos250"] <= 0.40))),
]


def main():
    ap = argparse.ArgumentParser(description="长线周期位置闸实证")
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=1, help="每 N 个月取一个锚点")
    ap.add_argument("--k", type=int, default=5, help="每锚点取候选前 k 只")
    ap.add_argument("--fwd", default="20,60,120")
    ap.add_argument("--states", default="", help="只跑某些状态，逗号分隔")
    ap.add_argument("--min-div-yield", type=float, default=None,
                    help="覆盖 long_value_gate.minDivYield（A/B 用；默认走生产 XML）")
    ap.add_argument("--min-div-fin-ratio", type=float, default=None,
                    help="覆盖 long_value_gate.minDivFinRatio")
    ap.add_argument("--cyclical-only", default=None, choices=("on", "off"),
                    help="覆盖 long_value_gate.cyclicalOnly（off = 不限行业，只要高息+分红融资比>1）")
    ap.add_argument("--sector-blacklist", default=None,
                    help="覆盖 long_value_gate.sectorBlacklist；传 none/空 = 去掉建材系黑名单")
    ap.add_argument("--out-tag", default="",
                    help="产物后缀（默认按门槛自动命名，A/B 变体务必显式传）")
    args = ap.parse_args()
    a = args  # 兼容下文，但汇总段一律用 args（防止被局部变量覆盖）
    ov = None
    if (args.min_div_yield is not None or args.min_div_fin_ratio is not None
            or args.cyclical_only is not None or args.sector_blacklist is not None):
        ov = {"long_value_gate": {}}
        if a.min_div_yield is not None:
            ov["long_value_gate"]["minDivYield"] = str(a.min_div_yield)
        if a.min_div_fin_ratio is not None:
            ov["long_value_gate"]["minDivFinRatio"] = str(a.min_div_fin_ratio)
        if a.cyclical_only is not None:
            ov["long_value_gate"]["cyclicalOnly"] = "true" if a.cyclical_only == "on" else "false"
        if a.sector_blacklist is not None:
            bl = "" if a.sector_blacklist.strip().lower() in ("", "none", "-") else a.sector_blacklist
            ov["long_value_gate"]["sectorBlacklist"] = bl
        print("参数覆盖:", ov)

    fwds = [int(x) for x in a.fwd.split(",") if x.strip()]
    only = {x.strip().upper() for x in a.states.split(",") if x.strip()}
    # 产物后缀：显式 --out-tag 优先；否则按股息门槛自动命名（保持历史文件名不变）
    _TAG = args.out_tag or (("_dy%g" % args.min_div_yield) if args.min_div_yield is not None else "")

    from kline import kline_store as KS 
    from bt.full_cycle_backtest import market_state
    from phase.phase_chain_bt import build_asof_cache, fwd_ret, run_chain
    from long_full_bt import _month_anchors

    print("加载 K 线库 …")
    cache = KS.load_store() or {}
    all_dates = sorted({s["date"] for e in cache.values()
                        for s in (e.get("snaps") or []) if s.get("date")})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    anchors = _month_anchors(all_dates, a.start, a.end)
    if a.step > 1:
        anchors = anchors[::a.step]
    print("池 %d 只 | 锚点 %d 个 | step=%d | k=%d | fwd=%s"
          % (len(cache), len(anchors), a.step, a.k, fwds))

    idx_all = {s: (cache.get(s) or {}).get("snaps") or []
               for s in ("sh000001", "sz399001", "sz399006")}

    rows = []
    for i, asof in enumerate(anchors, 1):
        idx_snaps = {k: v for k, v in idx_all.items() if v}
        st = market_state(idx_snaps, asof, all_dates, date_to_idx)
        state = str(st if not isinstance(st, dict)
                    else st.get("state") or "OSCILLATION").upper()
        if only and state not in only:
            continue
        stake = _STAKE_OF.get(state, "oscillation")
        try:
            ac = build_asof_cache(cache, asof)
            picks = run_chain("phase_long_%s" % stake, ac, asof, "long",
                              board="main", picks_from="cand", cand_node="n_vp",
                              overrides=ov) or []
        except Exception as e:  # noqa: BLE001
            print("  [%d/%d] %s 失败 %s" % (i, len(anchors), asof, str(e)[:80]))
            continue
        new_rows = []
        for rank, (code, score) in enumerate(picks[:a.k]):
            snaps = (cache.get(code) or {}).get("snaps") or []
            rec = {"asof": asof, "state": state, "group": _GROUP_OF.get(state, "震荡市"),
                   "code": code, "score": float(score) if score is not None else None,
                   "rank": rank,
                   "pos250": _pos_of(snaps, asof, 250),
                   "pos750": _pos_of(snaps, asof, 750)}
            for n in fwds:
                rec["f%d" % n] = fwd_ret(cache, code, asof, n)
            rows.append(rec)
            new_rows.append(rec)
        try:
            _jl = OUT_JSON.replace(".json", _TAG + ".jsonl")
            os.makedirs(os.path.dirname(_jl), exist_ok=True)
            with io.open(_jl, "a", encoding="utf-8") as _f:
                for rec in new_rows:
                    _f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass
        print("  [%d/%d] %s %-11s 候选 %d 只" % (i, len(anchors), asof, state, len(picks)))

    # ── 汇总：状态 × 档位 × fwd ──
    res = {"cmd": " ".join(sys.argv), "anchors": len(anchors), "k": a.k,
           "fwd": fwds, "picks": len(rows), "by_state": {}, "overall": {}}
    groups = ["牛市", "震荡市", "熊市"]
    for grp in groups + ["全部"]:
        sub = rows if grp == "全部" else [r for r in rows if r["group"] == grp]
        if not sub:
            continue
        cell = {}
        for label, fn in FILTERS:
            keep = [r for r in sub if fn(r)]
            if not keep:
                cell[label] = {"n": 0}
                continue
            cell[label] = {"n": len(keep)}
            for n in fwds:
                vals = [r["f%d" % n] for r in keep if r.get("f%d" % n) is not None]
                cell[label]["f%d" % n] = _stat(vals)
        (res["by_state"] if grp != "全部" else res["overall"])[grp] = cell

    res["rows"] = rows

    # ── 分状态 top-k（与 `_long_full_bt` 的 summarize 同口径：锚点内先取前 k 再对锚点求均值）──
    ks = [1, 3, 5]
    res["topk_by_state"] = {}
    for grp in groups + ["全部"]:
        sub = rows if grp == "全部" else [r for r in rows if r["group"] == grp]
        if not sub:
            continue
        by_anchor = {}
        for r in sub:
            by_anchor.setdefault(r["asof"], []).append(r)
        cell = {}
        for k in ks:
            for n in fwds:
                anchor_means = []
                for asof, rs in by_anchor.items():
                    rs2 = sorted(rs, key=lambda x: (x["rank"] if x["rank"] is not None else 99))
                    vals = [x["f%d" % n] for x in rs2[:k] if x.get("f%d" % n) is not None]
                    if vals:
                        anchor_means.append(sum(vals) / len(vals))
                if not anchor_means:
                    continue
                win = sum(1 for v in anchor_means if v > 0) * 100.0 / len(anchor_means)
                cell["k%d_f%d" % (k, n)] = {
                    "anchors": len(anchor_means),
                    "mean": sum(anchor_means) / len(anchor_means),
                    "win": win,
                }
        res["topk_by_state"][grp] = cell

    # ── 净值（逐轮不重叠，top3 等权，fwd60；上证同期基准）──
    try:
        _rows = []
        by_anchor = {}
        for r in rows:
            by_anchor.setdefault(r["asof"], []).append(r)
        for asof in sorted(by_anchor):
            rs = sorted(by_anchor[asof], key=lambda x: (x["rank"] if x["rank"] is not None else 99))
            vals = [x["f60"] for x in rs[:3] if x.get("f60") is not None]
            if vals:
                _rows.append({"asof": asof, "mean": sum(vals) / len(vals)})
        bench = {r["asof"]: None for r in _rows}
        # 基准：上证自身 fwd60
        snaps = (cache.get("sh000001") or {}).get("snaps") or []
        dates = [s["date"] for s in snaps]
        d2i = {d: i for i, d in enumerate(dates)}
        close = [float(s.get("close") or 0) for s in snaps]
        for asof in list(bench):
            i0 = d2i.get(asof)
            if i0 is None or i0 + 60 >= len(dates):
                continue
            c0, c1 = close[i0], close[i0 + 60]
            if c0 > 0 and c1 > 0:
                bench[asof] = (c1 / c0 - 1.0) * 100.0
        nav, bnav, busy, rounds = 1.0, 1.0, -1, 0
        for r in _rows:
            i0 = d2i.get(r["asof"])
            if i0 is not None and i0 <= busy:
                continue
            nav *= (1.0 + r["mean"] / 100.0)
            if bench.get(r["asof"]) is not None:
                bnav *= (1.0 + bench[r["asof"]] / 100.0)
            rounds += 1
            if i0 is not None:
                busy = i0 + 60
        res["nav_top3_f60"] = {"nav": nav, "bench_nav": bnav, "rounds": rounds}
        print("\n净值（top3 fwd60 逐轮不重叠）：%.3f  上证同期 %.3f  开仓 %d 轮"
              % (nav, bnav, rounds))
    except Exception as e:  # noqa: BLE001
        print("净值计算跳过: %r" % (e,))

    print("\n分状态 top-k（锚点内前 k 均值，再对锚点求均）：")
    for grp in groups + ["全部"]:
        cell = res["topk_by_state"].get(grp) or {}
        if not cell:
            continue
        bits = []
        for k in ks:
            for n in fwds:
                s = cell.get("k%d_f%d" % (k, n))
                if s and n == 60:
                    bits.append("k%d/f60 %5.1f%% %+6.2f%% (%d锚)"
                                % (k, s["win"], s["mean"], s["anchors"]))
        print("  %-5s %s" % (grp, "  ".join(bits)))

    print("\n逐票等权池化（n=票次，胜率/均值按 fwd60）：")
    hdr = "%-14s" % "状态"
    for label, _ in FILTERS:
        hdr += " | %-22s" % label
    print(hdr)
    for grp in groups + ["全部"]:
        cell = res["by_state"].get(grp) or res["overall"].get(grp)
        if not cell:
            continue
        line = "%-14s" % grp
        for label, _ in FILTERS:
            s = cell[label]
            if not s.get("n"):
                line += " | %-22s" % "—"
                continue
            f60 = s.get("f60") or {}
            line += " | %5.1f%% %+6.2f%% n%-4d" % (
                f60.get("win", 0), f60.get("mean", 0), s["n"])
        print(line)

    OUT_JSON_TAG = OUT_JSON.replace(".json", _TAG + ".json")
    os.makedirs(os.path.dirname(OUT_JSON_TAG), exist_ok=True)
    with io.open(OUT_JSON_TAG, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("落盘 %s" % OUT_JSON_TAG)
    return 0


if __name__ == "__main__":
    sys.exit(main())
