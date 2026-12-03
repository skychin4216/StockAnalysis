# -*- coding: utf-8 -*-
"""长线选股完整回测（2008-01 起，2026-11-30 新增）。

## 用途

对长线链做**单链完整回测**（不只 A/B 差值）：
- 覆盖 **2008-01 ~ 2026-11**（月度锚点，全量）。
- 样本 = `n_vp` 阶段输出（候选层，与生产选股链一致；`orders` 层在长线链上
  常因 D/E 相硬闸而空仓，样本不足无法做统计）。
- 前向窗口 fwd = 20 / 60 / 120 交易日（长线是 6 个月持有期 → 120 日是主窗口）。
- 输出：主表（k=1/3/5 × fwd）、**按市场状态分档**（牛/震荡/熊，用户口径必须分开）、
  逐年收益、**净值曲线**、PF / 胜率 / 最大回撤。

## 与 `long_chain_ab.py` 的分工

| 脚本 | 回答的问题 |
|---|---|
| `long_chain_ab.py` | 新链 vs 旧链 **差值**是否占优（配对 t 检验） |
| **本脚本** | 长线链**本身**的历史表现如何（绝对收益 / 净值 / 回撤） |

## 用法

    python smalltools/bt/long_full_bt.py                      # 2008 起全量
    python smalltools/bt/long_full_bt.py --start 2015-01-01   # 缩短窗口
    python smalltools/bt/long_full_bt.py --fwd 20,60,120 --k 1,3,5

输出：
- `data/_long_full_bt.json`（逐锚点明细 + 汇总）
- `data/_long_full_bt.md`（报告）
"""
from __future__ import print_function
import argparse
import datetime as dt
import json
import os
import sys
import time

import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)      # smalltools/
_ROOT = _os.path.dirname(_TOOLS)      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
ROOT = _ROOT  # 兼容正文原变量名（搬迁到子目录后 HERE 层级+1，产物仍落仓库根 data/）
sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))

# 回测离线口径：LLM 打分会联网阻塞，历史锚点上不能跑
for _k in ("AGENT_ORDER_SCORE", "SCORE_LAYER"):
    os.environ[_k] = "off"
os.environ.setdefault("AGENT_ORDER_MODE", "fused")

from bt.regime.full_cycle_backtest import load_cache, market_state  # noqa: E402
from phase.phase_chain_bt import (build_asof_cache, cache_key, fwd_ret, is_main_board,  # noqa: E402
                             run_chain, summarize)

_STAKE_OF = {"BULLISH": "bullish", "OSCILLATION": "oscillation",
             "BEARISH": "bearish", "CRASH": "bearish", "CRSH": "bearish"}
_IDX = ("sh000001", "sz399001", "sz399006")


def _month_anchors(all_dates, start, end=None):
    """月度锚点：每月**最后一个交易日**（标准月末锚点，不是 20 天窗口）。

    与 `_phase_chain_bt.month_windows` 的 20 天窗口不同 —— 20 天窗口会产生
    71 个锚点（含同月重复），月末锚点才是「每月一次决策」的语义。
    """
    end = end or dt.date.today().isoformat()
    buckets = {}
    for d in all_dates:
        if d < start or d > end:
            continue
        buckets[d[:7]] = d          # 遍历有序 → 每月最后一个交易日覆盖前值
    return [buckets[k] for k in sorted(buckets)]


def _cell(row, k, n):
    """取 rows[i]['phase'][k][n] → [mean, win, cnt]。

    ⚠ key 类型坑：`summarize` 内存里返回的是**整数** key（20/60），
    JSON 落盘后变成**字符串**（"20"/"60"）。两套都要兼容。
    """
    ph = row.get("phase") or {}
    sub = ph.get(k)
    if sub is None:
        sub = ph.get(str(k))
    if not sub:
        return None
    cell = sub.get(n)
    if cell is None:
        cell = sub.get(str(n))
    return cell


def _raw_vals(row, k, n):
    """取 rows[i]['phase_rets_raw'][k][n] 的逐票收益列表（兼容 int/str key）。"""
    raw = row.get("phase_rets_raw") or {}
    sub = raw.get(k)
    if sub is None:
        sub = raw.get(str(k))
    if not sub:
        return []
    vals = sub.get(n)
    if vals is None:
        vals = sub.get(str(n))
    return list(vals or [])


def _group_of(state):
    s = str(state).upper()
    if s == "BULLISH":
        return "牛市"
    if s == "OSCILLATION":
        return "震荡市"
    return "熊市"


def _agg(vals):
    if not vals:
        return None
    return sum(vals) / len(vals)


def _pf(vals):
    if not vals:
        return None
    win = sum(v for v in vals if v > 0)
    lose = -sum(v for v in vals if v <= 0)
    if lose <= 0:
        return None
    return win / lose


def _nav_nonoverlap(rows, k, n, bench=None):
    """**逐轮不重叠**的基金净值（与 `_phase_attr.fund_nav` 同口径）。

    为什么不能用「每锚点收益率连乘」：月度锚点 + 固定 n 日窗口 → 相邻窗口
    **重叠 n/21 个月**（fwd=120 时重叠 6 个月）→ 同一段行情被重复计入 6 次，
    净值虚增到几十万倍（实测 367870 倍），完全无意义。

    正确口径：每轮把资金全仓 top-k（等权），持有 n 个交易日，然后**必须空仓**
    到下一个可用锚点（`busy` 标记），轮与轮之间复利。
    空仓期按现金 0% 计。

    bench: 同一批窗口上「买上证持有同样天数」的净值（同期对照，含同样的空仓期）。
    返回 (nav, 开仓轮数, 开仓轮次列表, bench_nav, 逐轮净值序列)。
    """
    nav = 1.0
    bnav = 1.0
    busy = -1
    held = 0
    wins = []
    series = []
    for r in rows:
        cell = _cell(r, k, n)
        m = cell[0] if cell else None
        if m is None:
            continue
        # 不重叠：上一轮还没到期就跳过
        if r["_i0"] is not None and r["_i0"] <= busy:
            continue
        nav *= (1.0 + m / 100.0)
        held += 1
        wins.append(r)
        if r["_i0"] is not None:
            busy = r["_i0"] + n
        if bench is not None:
            b = bench.get(r["asof"])
            if b is not None:
                bnav *= (1.0 + b / 100.0)
        series.append((r["asof"], nav, bnav))
    return nav, held, wins, bnav, series


def _bench_rets(rows, n, cache=None, all_dates=None):
    """{asof: 上证同期 fwd n 日收益(%)} —— 净值基准。"""
    if cache is None:
        from bt.regime.full_cycle_backtest import load_cache
        cache = load_cache()
    snaps = (cache.get("sh000001") or {}).get("snaps") or []
    dates = [s["date"] for s in snaps]
    d2i = {d: i for i, d in enumerate(dates)}
    close = [float(s.get("close") or 0) for s in snaps]
    out = {}
    for r in rows:
        i0 = d2i.get(r["asof"])
        if i0 is None or i0 + n >= len(dates):
            continue
        a, b = close[i0], close[i0 + n]
        if a <= 0 or b <= 0:
            continue
        if any(close[j] <= 0 for j in range(i0, i0 + n + 1)):
            continue
        out[r["asof"]] = (b / a - 1.0) * 100.0
    return out


def _maxdd_from_wins(wins, rets):
    """按开仓窗口序列的**轮次净值**算最大回撤（含轮间空仓的平段）。"""
    nav = 1.0
    peak = 1.0
    mdd = 0.0
    for r in wins:
        cell = _cell(r, rets["k"], rets["n"])
        m = cell[0] if cell else None
        if m is None:
            continue
        nav *= (1.0 + m / 100.0)
        if nav > peak:
            peak = nav
        if peak > 0:
            dd = (nav / peak - 1.0) * 100.0
            if dd < mdd:
                mdd = dd
    return mdd, nav


def main():
    ap = argparse.ArgumentParser(description="长线链完整回测（2008 起）")
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--fwd", default="20,60,120")
    ap.add_argument("--k", default="1,3,5")
    ap.add_argument("--board", default="main", choices=["main", "all"])
    ap.add_argument("--cand-node", default="n_vp",
                    help="样本取哪个 stage 输出（默认 n_vp = C 相末节点）")
    ap.add_argument("--out-tag", default=dt.date.today().strftime("%Y%m%d"))
    a = ap.parse_args()

    ks = [int(x) for x in a.k.split(",") if x.strip()]
    fwds = [int(x) for x in a.fwd.split(",") if x.strip()]
    os.environ["PHASE_BOARD_ONLY"] = "main" if a.board == "main" else "all"

    print("加载 K 线库 …")
    t0 = time.time()
    cache = load_cache()
    all_dates = sorted({s["date"] for e in cache.values()
                        for s in (e.get("snaps") or [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    anchors = _month_anchors(all_dates, a.start, a.end)
    print("周期=long 锚点 %d 个：%s ~ %s（加载 %.0fs）"
          % (len(anchors), anchors[0], anchors[-1], time.time() - t0))

    idx_snaps_all = (cache.get("sh000001") or {}).get("snaps") or []
    bench_dates = [s["date"] for s in idx_snaps_all]
    bench_d2i = {d: i for i, d in enumerate(bench_dates)}

    rows = []
    t0 = time.time()
    for i, asof in enumerate(anchors, 1):
        idx_snaps = {s: (cache.get(s) or {}).get("snaps") or [] for s in _IDX}
        st = market_state(idx_snaps, asof, all_dates, date_to_idx)
        state = str(st if not isinstance(st, dict)
                    else st.get("state") or "OSCILLATION").upper()
        stake = _STAKE_OF.get(state, "oscillation")
        ac = build_asof_cache(cache, asof)

        picks = (run_chain("phase_long_%s" % stake, ac, asof, "long",
                           board=a.board, picks_from="cand",
                           cand_node=a.cand_node) or [])
        ph_sum = summarize(cache, picks, asof, ks, fwds)
        rows.append({
            "asof": asof, "state": state, "stake": stake,
            "n_cand": len(picks),
            "codes": [c for c, _ in picks[:max(ks)]],
            "phase": ph_sum,
            "phase_rets_raw": ph_sum.get("_raw"),
            "_i0": bench_d2i.get(asof),
        })
        print("  [%d/%d] %s %-11s 候选 %2d 只"
              % (i, len(anchors), asof, state, len(picks)))
    print("总耗时 %.0fs" % (time.time() - t0))

    # ── 汇总 ──
    def collect(k, n, grp=None):
        vals, wins = [], []
        for r in rows:
            if grp and _group_of(r["state"]) != grp:
                continue
            cell = _cell(r, k, n)
            if not cell or cell[0] is None:
                continue
            vals.append(float(cell[0]))
            wins.append(float(cell[1]))
        return vals, wins

    def pooled(k, n):
        out = []
        for r in rows:
            out.extend([float(v) for v in _raw_vals(r, k, n)])
        return out

    L = []
    L.append("# 长线链完整回测（%s ~ %s，%d 个月度锚点）\n"
             % (anchors[0], anchors[-1], len(rows)))
    L.append("- 生成时间：%s" % dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
    L.append("- 链：`phase_long_{bullish,oscillation,bearish}`（四相五层 + 长线价值闸）")
    L.append("- 样本：`%s` 阶段输出（候选层）｜板块口径 %s"
             % (a.cand_node, a.board))
    L.append("- 前向窗口：%s 交易日（收盘价口径）\n" % ",".join(str(x) for x in fwds))

    L.append("## 主表\n")
    L.append("| top-k | 前向 | 均值 | 胜率 | 样本 | PF | 净值终值 | 上证基准 | 最大回撤 |")
    L.append("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    summary = {}
    bench_cache = {}
    for k in ks:
        for n in fwds:
            vals, wins = collect(k, n)
            if not vals:
                continue
            m = _agg(vals)
            w = _agg(wins)
            pf = _pf(pooled(k, n))
            if n not in bench_cache:
                bench_cache[n] = _bench_rets(rows, n, cache)
            nav_end, held, nav_rows, bnav, _series = _nav_nonoverlap(
                rows, k, n, bench_cache[n])
            mdd, _ = _maxdd_from_wins(nav_rows, {"k": k, "n": n})
            summary["k%d_fwd%d" % (k, n)] = {
                "mean": m, "win": w, "n": len(vals), "pf": pf,
                "nav_end": nav_end, "mdd": mdd,
                "rounds": held, "bench_nav": bnav,
                "mean_fwd": m * n / 20.0 if m is not None else None,
            }
            L.append("| %d | %d | %+.2f%% | %.1f%% | %d | %s | %.3f | %.3f | %.1f%% |" % (
                k, n, m, w, len(vals),
                ("%.2f" % pf) if pf is not None else "—", nav_end, bnav, mdd))
    L.append("")
    L.append("> 净值口径：每轮**全仓 top-k 等权**持有 n 个交易日，到期后**空仓**到下一可用锚点"
             "（相邻轮不重叠，空仓期按现金 0%% 计）；「上证基准」= 同一批窗口买上证指数的净值。\n")

    L.append("## 按市场状态分档（用户口径：牛/震荡/熊必须分开）\n")
    L.append("| 状态 | top-k | 前向 | 均值 | 胜率 | 样本 | PF |")
    L.append("|---|---:|---:|---:|---:|---:|---:|")
    by_state = {}
    for grp in ("牛市", "震荡市", "熊市"):
        sub = [r for r in rows if _group_of(r["state"]) == grp]
        if not sub:
            continue
        for k in ks:
            for n in fwds:
                vals, wins = collect(k, n, grp)
                if not vals:
                    continue
                pf = _pf(pooled(k, n))
                by_state["%s_k%d_fwd%d" % (grp, k, n)] = {
                    "mean": _agg(vals), "win": _agg(wins), "n": len(vals),
                    "pf": pf, "anchors": len(sub),
                }
                L.append("| %s | %d | %d | %+.2f%% | %.1f%% | %d | %s |" % (
                    grp, k, n, _agg(vals), _agg(wins), len(vals),
                    ("%.2f" % pf) if pf is not None else "—"))
    L.append("")

    L.append("## 逐年表现（top3 fwd120）\n")
    L.append("| 年份 | 锚点数 | 均值 | 胜率 | 票次 |")
    L.append("|---|---:|---:|---:|---:|")
    by_year = {}
    for y in sorted({r["asof"][:4] for r in rows}):
        sub = [r for r in rows if r["asof"][:4] == y]
        vals, wins, n_tick = [], [], 0
        for r in sub:
            cell = _cell(r, 3, 120)
            if not cell or cell[0] is None:
                continue
            vals.append(float(cell[0]))
            wins.append(float(cell[1]))
            n_tick += len(_raw_vals(r, 3, 120)) or 1
        if not vals:
            L.append("| %s | %d | — | — | 0 |" % (y, len(sub)))
            continue
        by_year[y] = {"mean": _agg(vals), "win": _agg(wins), "n": n_tick,
                      "anchors": len(vals)}
        L.append("| %s | %d | %+.2f%% | %.1f%% | %d |" % (
            y, len(sub), _agg(vals), _agg(wins), n_tick))
    L.append("")

    # 开仓率（候选池非空率）—— 长线常空仓，必须披露
    nz = sum(1 for r in rows if r["n_cand"] > 0)
    L.append("## 覆盖与开仓\n")
    L.append("- 有候选的锚点：**%d / %d（%.1f%%）**"
             % (nz, len(rows), nz * 100.0 / len(rows)))
    L.append("- 候选数中位：%d 只；平均 %.1f 只"
             % (sorted(r["n_cand"] for r in rows)[len(rows) // 2],
                sum(r["n_cand"] for r in rows) / float(len(rows))))
    empty_by_state = {}
    for grp in ("牛市", "震荡市", "熊市"):
        sub = [r for r in rows if _group_of(r["state"]) == grp]
        if sub:
            empty_by_state[grp] = sum(1 for r in sub if r["n_cand"] == 0) * 100.0 / len(sub)
    L.append("- 各状态空仓率：%s\n"
             % " / ".join("%s %.0f%%" % (g, v) for g, v in empty_by_state.items()))

    # 净值曲线（top3 fwd120）
    L.append("## 净值曲线（top3 fwd120，逐轮不重叠全仓等权）\n")
    _nav_end, _held, _nav_rows, _bnav, _curve = _nav_nonoverlap(
        rows, 3, 120, bench_cache.get(120))
    L.append("| 锚点 | 净值 | 上证基准 |")
    L.append("|---|---:|---:|")
    step = max(1, len(_curve) // 24)
    for i, (asof, v, bv) in enumerate(_curve):
        if i % step == 0 or i == len(_curve) - 1:
            L.append("| %s | %.3f | %.3f |" % (asof, v, bv))
    L.append("")
    L.append("- 开仓轮数：%d / %d 个锚点（其余为等待期，按现金 0%% 计）"
             % (len(_curve), len(rows)))
    L.append("")

    out_json = os.path.join(ROOT, "data", "_long_full_bt_%s.json" % a.out_tag)
    out_md = os.path.join(ROOT, "data", "_long_full_bt_%s.md" % a.out_tag)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"start": anchors[0], "end": anchors[-1],
                   "anchors": anchors, "summary": summary,
                   "by_state": by_state, "by_year": by_year,
                   "rows": rows}, f, ensure_ascii=False, indent=1)
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L))
    print("→ %s" % out_md)
    print("→ %s" % out_json)


if __name__ == "__main__":
    main()
