# -*- coding: utf-8 -*-
"""四相（regime + 板块扩散）排序有效性回测（2026-11-01）。

与 `regime_coef_bt.py` 同框架，但把排序系数拆成四路对照：

  raw   = 原始 ratio 分排序（基线）
  coef  = x regime 系数（`_regime_gate` 口径，10-31 已落地）
  dif   = x 板块扩散系数（本轮回测的新增项，来自 maosheng GSP）
  both  = x regime x 扩散（四相终态）

为什么要固定 top-k 比：
  `_bt_2020 --regime-gate coef` 与无闸门逐笔一致，因为 det 口径「候选<=3 不截断」，
  改排序换不掉谁。必须同一批候选里直接比「原始分排序」与「系数排序」的前向收益。

扩散系数口径（保守，只改排序、不删票）：
  板块间： relRank（候选涉及板块按 relScore 归一排名） -> 0.85 ~ 1.15
  板块内： relayScore 高（还没被龙头扩散到）小幅加分、energy 高（已扩散）轻微减分 -> 0.90 ~ 1.10
  无行业映射的票：系数 1.0（中性，避免误伤池外票）

用法：
  python smalltools/phase/phase_coef_bt.py --types 短线 --sample 2 --k 1,2,3
  python smalltools/phase/phase_coef_bt.py --types 短线,中线,长线 --sample 1 --k 1,2,3 --start 2024-01-01
结果落 `smalltools/_records/phase_coef_bt.json`。
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from bt import bt_2020 as BT # noqa: E402
from market import market_env as ME # noqa: E402
from screen import regime_gate as RG # noqa: E402
from signals import gsp_diffusion as GSP # noqa: E402
from util.industry_map import build_industry  # noqa: E402

OUT = os.path.join(HERE, "_records", "phase_coef_bt.json")
HORIZONS = (5, 10, 20)


def fwd_ret(store, code, buy_date, n):
    """买入日开盘 -> 第 n 个交易日收盘 的涨跌%。"""
    snaps = BT._get_snaps(store, code)
    if not snaps:
        return None
    dates = [s.get("date") for s in snaps]
    if buy_date not in dates:
        return None
    i = dates.index(buy_date)
    entry = snaps[i].get("open") or snaps[i].get("close")
    j = min(i + n, len(snaps) - 1)
    exit_ = snaps[j].get("close")
    if not entry or not exit_:
        return None
    return (float(exit_) / float(entry) - 1) * 100


def coef_regime(label, pe, dd, pos):
    """与 `_regime_gate.apply_regime_coef` 同口径（复用 `_regime_coef_bt.coef_of`）。"""
    high_pe = pe is not None and pe > 60.0
    oversold = dd >= 8
    c = 1.0
    if label == "跌透":
        c = 1.05 if oversold else 0.75
        if high_pe:
            c *= 0.80
    elif label == "强势":
        if oversold:
            c *= 0.95
        if pos is not None and pos >= 80:
            c *= 1.05
    else:
        if high_pe:
            c *= 0.90
    return c


def board_stocks(a_cache, ind, sector, min_bars=160):
    """asof 切片里属于该行业的成分股（等权锚，市值缺失时与原实现的等权退化一致）。"""
    out = []
    for code, ent in a_cache.items():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < min_bars:
            continue
        if ind.get(code[-6:]) != sector:
            continue
        closes = [float(s.get("close") or 0) for s in snaps]
        if closes[-1] <= 0:
            continue
        out.append({"code": code, "name": ent.get("name", ""),
                    "close": closes, "marketCap": 0.0})
    return out


def coef_diffusion(rel_rank, cand):
    """板块相对强弱 + 个股在板块内的扩散位置 -> 0.77 ~ 1.27 的乘法系数。"""
    c1 = 0.85 + 0.30 * rel_rank
    if not cand:
        return c1
    relay = cand.get("relayScore") or 0.0
    energy = cand.get("energy") or 0.0
    c2 = 1.0 + 0.10 * (relay - 0.5) * 2.0 - 0.05 * max(0.0, energy - 0.7) * 2.0
    return c1 * c2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="短线,中线,长线")
    ap.add_argument("--sample", type=int, default=2, help="每 N 个月锚点取 1")
    ap.add_argument("--k", default="1,2,3", help="top-k 列表")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--max-boards", type=int, default=12, help="每锚点最多算几个板块的扩散")
    args = ap.parse_args()

    if args.start:
        BT._START = __import__("datetime").date.fromisoformat(args.start)
    if args.end:
        BT._END = __import__("datetime").date.fromisoformat(args.end)
    ks = [int(x) for x in args.k.split(",") if x.strip()]
    types = [t for t in args.types.split(",") if t in BT.ALL_TYPES]

    store = BT.load_cache()
    all_dates = sorted({d for e in store.values() for s in e.get("snaps", [])
                        for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: store.get(s, {}).get("snaps", []) for s in BT.INDEXES}
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}
    pe_map = RG._load_pe_map()
    bad = BT.bad_deny_set(BT.load_bad_counts(), 3)
    ind = build_industry()

    wins = BT.month_windows()
    anchors = []
    for wi, (ws, we) in enumerate(wins):
        a = BT.anchor_of(all_dates, ws, we)
        if a and (wi % args.sample) == 0:
            anchors.append(a)

    sides = ("raw", "coef", "dif", "both")
    res = {t: {k: {s: {h: [] for h in HORIZONS} for s in sides} for k in ks} for t in types}
    # 配对样本：{t: {k: {side: {asof: 该锚点 top-k 的 20 日均值}}}}，用于算配对差的 t 值
    paired = {t: {k: {s: {} for s in sides} for k in ks} for t in types}
    labels = {}
    board_stat = {"boards": 0, "hit": 0, "states": {}}

    for asof in anchors:
        state = BT.market_state(idx_snaps, asof, all_dates, date_to_idx)
        a_cache = BT.build_asof_cache(store, asof)
        bench = (a_cache.get("sh000001") or a_cache.get("sh000300") or {}).get("snaps") or []
        st = ME.state3(bench)
        label = st.get("label") or "中线"
        labels[label] = labels.get(label, 0) + 1
        bi = date_to_idx.get(asof, -1) + 1
        buy_date = all_dates[bi] if bi < len(all_dates) else None
        if not buy_date:
            continue

        # 1) 先收集全部周期候选（板块扩散对所有周期共用）
        per_type = {}
        secs = {}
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

        # 2) 算候选涉及板块的扩散快照（按候选数降序，最多 max-boards 个）
        board = {}
        dates_dummy = [s.get("date") for s in bench]
        for sec in sorted(secs, key=lambda x: -secs[x])[:args.max_boards]:
            stocks = board_stocks(a_cache, ind, sec)
            if len(stocks) < 5:
                continue
            try:
                r = GSP.board_features(sec, sec, stocks[:40], bench, dates_dummy)
            except Exception:  # noqa: BLE001
                r = None
            if r:
                board[sec] = r
                board_stat["states"][r["state"]] = board_stat["states"].get(r["state"], 0) + 1
        board_stat["boards"] += len(board)
        if board:
            order = sorted(board.items(), key=lambda kv: -kv[1]["relScore"])
            n = len(order)
            for i, (sec, r) in enumerate(order):
                r["relRank"] = 1.0 - (i / float(n - 1) if n > 1 else 0.5)

        # 3) 四路排序 + 前向收益
        for t in types:
            pairs = per_type[t]
            if not pairs:
                continue
            rows = []
            for sig, score in pairs:
                code = str(sig[0])
                snaps = BT._get_snaps(a_cache, code)
                dd = RG.consecutive_down_days(snaps, 12)
                pos = RG._pos60(snaps)
                pe = pe_map.get(code) or pe_map.get(BT._norm(code))
                cr = coef_regime(label, pe, dd, pos)
                sec = ind.get(BT._norm(code), "")
                b = board.get(sec)
                cd = 1.0
                if b:
                    cmap = {c["code"]: c for c in b["candidates"]}
                    cand = cmap.get(code) or cmap.get(BT._norm(code))
                    cd = coef_diffusion(b["relRank"], cand)
                    board_stat["hit"] += 1
                s = float(score or 0.0)
                rows.append((code, s, s * cr, s * cd, s * cr * cd))
            for k in ks:
                picks = {
                    "raw": sorted(rows, key=lambda r: -r[1])[:k],
                    "coef": sorted(rows, key=lambda r: -r[2])[:k],
                    "dif": sorted(rows, key=lambda r: -r[3])[:k],
                    "both": sorted(rows, key=lambda r: -r[4])[:k],
                }
                for side in sides:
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
           "label_dist": labels, "board_stat": board_stat, "detail": {}}
    print("\n锚点 %d 个 | 三态分布 %s | 板块快照 %d 个 | 板块状态分布 %s" % (
        len(anchors), labels, board_stat["boards"], board_stat["states"]))
    print("=" * 104)
    print("%-6s %-3s %-5s %6s %10s %10s %10s %8s" % (
        "周期", "k", "口径", "样本", "5日均", "10日均", "20日均", "20日胜率"))
    print("-" * 104)
    for t in types:
        for k in ks:
            base20 = None
            for side in sides:
                row = {}
                cells = []
                for h in HORIZONS:
                    xs = res[t][k][side][h]
                    row[h] = dict(n=len(xs), avg=round(mean(xs), 3) if xs else None,
                                  win=round(sum(1 for x in xs if x > 0) / len(xs) * 100, 1) if xs else None)
                    cells.append(("%+.2f%%" % mean(xs)) if xs else "-")
                n = max((row[h]["n"] or 0) for h in HORIZONS)
                w20 = row[20]["win"]
                if side == "raw":
                    base20 = row[20]["avg"]
                    delta = ""
                else:
                    d = (row[20]["avg"] - base20) if (base20 is not None and row[20]["avg"] is not None) else None
                    delta = ("  %+.2fpp" % d) if d is not None else ""
                print("%-6s %-3d %-5s %6d %10s %10s %10s %7s%%%s" % (
                    t, k, side, n, cells[0], cells[1], cells[2],
                    ("%.1f" % w20) if w20 is not None else "-", delta))
                out["detail"].setdefault(t, {}).setdefault(str(k), {})[side] = row
            # 配对差（同锚点内 dif/both 相对 raw 的 20 日超额）显著性
            base = paired[t][k]["raw"]
            for side in ("coef", "dif", "both"):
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
                print("      └ 配对差 %s: %+.2fpp  t=%+.2f  跑赢占比 %.0f%%  n=%d" % (
                    side, mu, tv, pos_rate, len(common)))
                out["detail"][t][str(k)].setdefault("paired", {})[side] = dict(
                    n=len(common), mean=round(mu, 3), t=round(tv, 2),
                    win_anchor=round(pos_rate, 1))
        print("-" * 104)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("明细已写 %s" % OUT)
    print("\n判读：同一 k 下比 dif/both 与 raw 的 20 日均值与胜率（末列 pp = 相对 raw 的百分点差）。")
    return out


if __name__ == "__main__":
    main()
