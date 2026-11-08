# -*- coding: utf-8 -*-
"""四相 C 相「经验因子 + 龙头启动」增益对照回测（2026-11-01）。

## 为什么要做这个回测

用户指出：`_sector_launch` 的龙头启动判定是**纯当天实时**（只看已发生的涨幅），
而三态 链（28 个节点）沉淀的经验也有参考价值。所以四相链 C 相不能只有
5 个便宜技术特征，必须把经验接回来（`_phase_factors`）。

本脚本回答：**接回来到底有没有用、哪一层有用**。

## 四路对照（同一批候选、同一天、只比排序）

  tech    = 四相原有技术打分（基准）
  exp     = tech + 经验因子（主力阶段/控盘/筹码/振幅，`_phase_factors`）
  launch  = tech × 龙头启动系数（`_sector_launch.board_coef`）
  both    = (tech + 经验因子) × 龙头启动系数   ← 四相终态

候选来源与 `_phase_coef_bt.py` 完全一致（`BT.collect_four`，生产同源），
前向收益 = 锚点次日开盘 → 第 5/10/20 个交易日收盘。

## 用法

  python smalltools/_phase_factor_bt.py --types 短线 --sample 2 --k 1,2,3
  python smalltools/_phase_factor_bt.py --types 短线,中线,长线 --sample 3 --start 2021-01-01
结果落 `smalltools/_records/phase_factor_bt.json`。
"""
import argparse
import json
import os
import sys
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _bt_2020 as BT               # noqa: E402
import _market_env as ME            # noqa: E402
import _gsp_diffusion as GSP        # noqa: E402
import _phase_core as PC            # noqa: E402
import _phase_factors as PF         # noqa: E402
import _sector_launch as SL         # noqa: E402
from _industry_map import build_industry   # noqa: E402
from _phase_coef_bt import fwd_ret, board_stocks   # noqa: E402

OUT = os.path.join(HERE, "_records", "phase_factor_bt.json")
HORIZONS = (5, 10, 20)
SIDES = ("tech", "exp", "launch", "launchI", "both", "bothI")


def tech_score(snaps, rel_rank, relay=None):
    """与 `_phase_core.phase_score` 的技术部分逐项对齐（改那边要同步改这里）。"""
    cl = PC._closes(snaps)
    if len(cl) < 60:
        return None
    pos = PC._pos60(cl)
    amp = PC._amp20(snaps)
    vr = PC._volr(snaps)
    m5 = PC._chg(cl, 5)
    s = 50.0
    s += PC.W_MOM5 * min(1.5, max(-1.0, m5 / 5.0))
    s += PC.W_POS * (1.0 - abs(pos - 55.0) / 55.0)
    s += PC.W_AMP * (1.0 if 2.0 <= amp <= 6.0 else (0.4 if amp < 2.0 else 0.55))
    s += PC.W_VOLR * (1.0 if 1.0 <= vr <= 2.5 else (0.30 if vr < 1.0 else 0.20))
    s += PC.W_BOARD * (rel_rank - 0.5) * 2.0
    if relay is not None:
        s += PC.W_DIFF * (relay - 0.5) * 2.0
    s -= PC.P_HIGH * max(0.0, pos - 90.0) / 10.0
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="短线")
    ap.add_argument("--sample", type=int, default=2)
    ap.add_argument("--k", default="1,2,3")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--max-boards", type=int, default=12)
    ap.add_argument("--no-factors", default="", help="关掉某些经验因子，如 ctl,chip")
    ap.add_argument("--exp-scale", type=float, default=1.0,
                    help="经验因子缩放（1.0=原权重；<1 表示只做同分附近微调）")
    args = ap.parse_args()
    exp_scale = args.exp_scale

    if args.start:
        BT._START = __import__("datetime").date.fromisoformat(args.start)
    if args.end:
        BT._END = __import__("datetime").date.fromisoformat(args.end)
    ks = [int(x) for x in args.k.split(",") if x.strip()]
    types = [t for t in args.types.split(",") if t in BT.ALL_TYPES]
    factor_off = set(x.strip() for x in args.no_factors.split(",") if x.strip())

    store = BT.load_cache()
    all_dates = sorted({d for e in store.values() for s in e.get("snaps", [])
                        for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: store.get(s, {}).get("snaps", []) for s in BT.INDEXES}
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}
    bad = BT.bad_deny_set(BT.load_bad_counts(), 3)
    # 与 `_phase_core` 同源：东财行业 + 离线兜底（覆盖率 30.8% -> 98.3%），
    # 否则回测里板块层只作用到三成候选，评不出真实增益
    ind = PC._industry_ext()

    anchors = []
    for wi, (ws, we) in enumerate(BT.month_windows()):
        a = BT.anchor_of(all_dates, ws, we)
        if a and (wi % args.sample) == 0:
            anchors.append(a)

    res = {t: {k: {s: {h: [] for h in HORIZONS} for s in SIDES} for k in ks} for t in types}
    paired = {t: {k: {s: {} for s in SIDES} for k in ks} for t in types}
    labels, n_hard = {}, 0
    board_stat = {"boards": 0, "launched": 0, "states": {}}

    for asof in anchors:
        state = BT.market_state(idx_snaps, asof, all_dates, date_to_idx)
        a_cache = BT.build_asof_cache(store, asof)
        bench = (a_cache.get("sh000001") or a_cache.get("sh000300") or {}).get("snaps") or []
        if not bench:
            continue
        st = ME.state3(bench)
        label = st.get("label") or "中线"
        labels[label] = labels.get(label, 0) + 1
        bi = date_to_idx.get(asof, -1) + 1
        buy_date = all_dates[bi] if bi < len(all_dates) else None
        if not buy_date:
            continue
        bench_closes = [float(s.get("close") or 0) for s in bench]
        dates_dummy = [s.get("date") for s in bench]

        # 1) 收集候选
        per_type, secs = {}, {}
        for t in types:
            try:
                pairs = BT.collect_four(store, all_dates, date_to_idx, t, asof,
                                        idx_snaps, state, asof_cache=a_cache, bad=bad)
            except Exception as e:  # noqa: BLE001
                print("  ! %s %s 采集失败: %s" % (asof, t, e))
                pairs = []
            per_type[t] = pairs
            for sig, _sc in pairs:
                sec = ind.get(BT._norm(str(sig[0])), "")
                if sec:
                    secs[sec] = secs.get(sec, 0) + 1

        # 2) 板块快照：GSP 扩散 + 龙头启动
        boards = {}
        for sec in sorted(secs, key=lambda x: -secs[x])[:args.max_boards]:
            stocks = board_stocks(a_cache, ind, sec)
            if len(stocks) < 5:
                continue
            try:
                r = GSP.board_features(sec, sec, stocks[:40], bench, dates_dummy)
            except Exception:  # noqa: BLE001
                r = None
            if not r:
                continue
            try:
                laun = SL.judge(stocks[:40], bench_closes)
            except Exception:  # noqa: BLE001
                laun = None
            boards[sec] = {"r": r, "launch": laun}
            board_stat["states"][r["state"]] = board_stat["states"].get(r["state"], 0) + 1
            if laun and laun.get("launched"):
                board_stat["launched"] += 1
        board_stat["boards"] += len(boards)
        if boards:
            order = sorted(boards.items(), key=lambda kv: -kv[1]["r"]["relScore"])
            n = len(order)
            for i, (_sec, b) in enumerate(order):
                b["relRank"] = 1.0 - (i / float(n - 1) if n > 1 else 0.5)

        # 3) 逐票算分（每锚点缓存一次经验因子，跨周期共用）
        exp_cache = {}

        def exp_of(code, snaps):
            if code in exp_cache:
                return exp_cache[code]
            try:
                e = PF.exp_factors(snaps, off=factor_off)
            except Exception:  # noqa: BLE001
                e = {"delta": 0.0, "hard": False, "tags": [], "parts": {}}
            exp_cache[code] = e
            return e

        for t in types:
            pairs = per_type[t]
            if not pairs:
                continue
            rows = []
            for sig, score in pairs:
                code = str(sig[0])
                snaps = BT._get_snaps(a_cache, code)
                if not snaps or len(snaps) < 60:
                    continue
                sec = ind.get(BT._norm(code), "")
                b = boards.get(sec) or {}
                rel_rank = b.get("relRank", 0.5)
                relay = None
                if b:
                    cmap = {c["code"]: c for c in b["r"]["candidates"]}
                    cand = cmap.get(code) or cmap.get(BT._norm(code))
                    if cand:
                        relay = cand.get("relayScore")
                base = tech_score(snaps, rel_rank, relay)
                if base is None:
                    continue
                e = exp_of(code, snaps)
                if e.get("hard"):
                    n_hard += 1
                st_ = b.get("r", {}).get("state")
                cp = SL.board_coef(b.get("launch"), None, st_, sign=1.0)    # 启动加分
                cm = SL.board_coef(b.get("launch"), None, st_, sign=-1.0)   # 启动降分
                ed = e["delta"] * exp_scale
                rows.append((
                    code,
                    base,                                   # tech
                    base + ed,                              # exp
                    base * cp,                              # launch
                    base * cm,                              # launchI
                    (base + ed) * cp,                       # both
                    (base + ed) * cm,                       # bothI
                ))
            if not rows:
                continue
            for k in ks:
                idx = {"tech": 1, "exp": 2, "launch": 3, "launchI": 4, "both": 5, "bothI": 6}
                picks = {s: sorted(rows, key=lambda r: -r[idx[s]])[:k] for s in SIDES}
                for side in SIDES:
                    v20 = []
                    for item in picks[side]:
                        for h in HORIZONS:
                            rr = fwd_ret(store, item[0], buy_date, h)
                            if rr is not None:
                                res[t][k][side][h].append(rr)
                                if h == 20:
                                    v20.append(rr)
                    if v20:
                        paired[t][k][side][asof] = mean(v20)

    out = {"anchors": len(anchors), "k": ks, "types": types,
           "label_dist": labels, "board_stat": board_stat,
           "hard_hits": n_hard, "factor_off": sorted(factor_off), "detail": {}}
    print("\n锚点 %d 个 | 三态分布 %s | 板块快照 %d（启动 %d）| 状态 %s | 经验硬剔除命中 %d" % (
        len(anchors), labels, board_stat["boards"], board_stat["launched"],
        board_stat["states"], n_hard))
    print("=" * 108)
    print("%-6s %-3s %-7s %6s %10s %10s %10s %8s" % (
        "周期", "k", "口径", "样本", "5日均", "10日均", "20日均", "20日胜率"))
    print("-" * 108)
    for t in types:
        for k in ks:
            base20 = None
            for side in SIDES:
                cells, row = [], {}
                for h in HORIZONS:
                    xs = res[t][k][side][h]
                    row[h] = dict(n=len(xs),
                                  avg=round(mean(xs), 3) if xs else None,
                                  win=round(sum(1 for x in xs if x > 0) / len(xs) * 100, 1) if xs else None)
                    cells.append(("%+.2f%%" % mean(xs)) if xs else "-")
                n = max((row[h]["n"] or 0) for h in HORIZONS)
                w20 = row[20]["win"]
                if side == "tech":
                    base20 = row[20]["avg"]
                    delta = ""
                else:
                    d = (row[20]["avg"] - base20) if (base20 is not None and row[20]["avg"] is not None) else None
                    delta = ("  %+.2fpp" % d) if d is not None else ""
                print("%-6s %-3d %-7s %6d %10s %10s %10s %7s%%%s" % (
                    t, k, side, n, cells[0], cells[1], cells[2],
                    ("%.1f" % w20) if w20 is not None else "-", delta))
                out["detail"].setdefault(t, {}).setdefault(str(k), {})[side] = row
            base = paired[t][k]["tech"]
            for side in ("exp", "launch", "launchI", "both", "bothI"):
                cur = paired[t][k][side]
                common = [a for a in base if a in cur]
                if len(common) < 5:
                    continue
                diff = [cur[a] - base[a] for a in common]
                mu = mean(diff)
                var = sum((d - mu) ** 2 for d in diff) / (len(diff) - 1)
                sd = var ** 0.5
                tv = (mu / (sd / (len(diff) ** 0.5))) if sd > 1e-9 else 0.0
                pos_rate = sum(1 for d in diff if d > 0) / len(diff) * 100
                print("      └ 配对差 %-7s: %+.2fpp  t=%+.2f  跑赢占比 %.0f%%  n=%d" % (
                    side, mu, tv, pos_rate, len(common)))
    print("=" * 108)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("已落盘:", OUT)


if __name__ == "__main__":
    main()
