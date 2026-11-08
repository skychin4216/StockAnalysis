#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「信号加分系数」排序有效性回测（2026-10-31）。

背景（用户口径 2026-10-31）：
  要把「抄底 / ETF低吸 / 埋伏 / 高息 / 因子」这些信号**做成连续系数（1.00~1.15）
  加进选股排序**，不设阈值一刀切、不新增票。那就必须先证明：
  同一批候选里，按「原始分 × 系数」排序取 top-k 是否比按原始分排序更赚。

口径（与 `_regime_coef_bt.py` 完全同源，严格无未来函数）：
  · 锚点 = `_bt_2020.month_windows()` 的月末；
  · 候选 = `collect_four(period...)` 当轮引擎输出（生产同源），每条带 ratio 分；
  · 买入 = asof 后第一个交易日开盘；卖出 = 之后第 N 个交易日收盘；
  · A=原始分排序，B=原始分 × 信号系数 排序（同一批候选，只换顺序）。

信号系数（只用 asof 及之前的数据）：
  ① 抄底（跌透）：连跌≥8 天 → ×1.08；再叠加 60日位置≤30% → 再 ×1.05
  ② 埋伏形态：2~3 连阳 + close>MA5>MA10>MA20 + 量比 1.2~3.0 + 距60日高 -25%~-1% → ×1.15
  ③ 追高惩罚：60日位置≥85% → ×0.95
  ④ 高 PE（>60）→ ×0.90（与 regime 闸同口径，避免与"抄底加分"叠加过冲）

用法：
  python smalltools/_signal_bonus_bt.py --types 短线,中线 --sample 2 --k 1,2,3
结果落 `data/_stats/signal_bonus_bt.json`（并同步打印）。
"""
import argparse
import json
import os
import sys
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _bt_2020 as BT          # noqa: E402
import _market_env as ME       # noqa: E402
import _regime_gate as RG      # noqa: E402

HORIZONS = (5, 10, 20)
OUT = os.path.join(os.path.dirname(HERE), "data", "_stats", "signal_bonus_bt.json")


def fwd_ret(store, code, buy_date, n):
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


def _ma(closes, i, win):
    if i < win - 1:
        return None
    return sum(closes[i - win + 1:i + 1]) / win


def ambush_like(snaps):
    """是否具备「埋伏形态」（2~3 连阳 + 多头 + 温和放量 + 距60高回撤 -25%~-1%）。"""
    n = len(snaps)
    if n < 70:
        return False
    closes = [s.get("close") or 0.0 for s in snaps]
    vols = [int(s.get("volume") or 0) for s in snaps]
    chgs = [s.get("changePct") or 0.0 for s in snaps]
    i = n - 1
    bull = 0
    j = i
    while j >= 0 and chgs[j] > 0:
        bull += 1
        j -= 1
    if bull < 2 or bull > 3:
        return False
    ma5, ma10, ma20 = _ma(closes, i, 5), _ma(closes, i, 10), _ma(closes, i, 20)
    if None in (ma5, ma10, ma20):
        return False
    if not (closes[i] > ma5 > ma10 > ma20):
        return False
    hi = max(closes[max(0, i - 59): i + 1])
    if hi <= 0:
        return False
    dd = (closes[i] / hi - 1) * 100
    if dd < -25 or dd > -1:
        return False
    lo = i - bull + 1
    vb = [vols[k] for k in range(max(0, lo - 10), lo) if vols[k]]
    vbull = [vols[k] for k in range(lo, i + 1) if vols[k]]
    if not vb or not vbull:
        return False
    vr = (sum(vbull) / len(vbull)) / (sum(vb) / len(vb))
    return 1.2 <= vr <= 3.0


def bonus_of(snaps, pe):
    """信号加分系数（1.00~1.15，扣分最低 0.85）。"""
    c = 1.0
    if not snaps:
        return c
    dd_days = RG.consecutive_down_days(snaps, 12)
    pos = RG._pos60(snaps)
    if dd_days >= 8:
        c *= 1.08
        if pos is not None and pos <= 30:
            c *= 1.05
    if ambush_like(snaps):
        c *= 1.15
    if pos is not None and pos >= 85:
        c *= 0.95
    if pe is not None and pe > 60:
        c *= 0.90
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="短线,中线")
    ap.add_argument("--sample", type=int, default=2)
    ap.add_argument("--k", default="1,2,3")
    a = ap.parse_args()

    ks = [int(x) for x in a.k.split(",") if x.strip()]
    types = [t for t in a.types.split(",") if t in BT.ALL_TYPES]

    store = BT.load_cache()
    all_dates = sorted({s["date"] for e in store.values() for s in e.get("snaps", [])})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: store.get(s, {}).get("snaps", []) for s in BT.INDEXES}
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}
    pe_map = RG._load_pe_map()
    bad = BT.bad_deny_set(BT.load_bad_counts(), 3)

    anchors = []
    for wi, (ws, we) in enumerate(BT.month_windows()):
        d = BT.anchor_of(all_dates, ws, we)
        if d and (wi % a.sample) == 0:
            anchors.append(d)

    res = {t: {k: {"raw": {h: [] for h in HORIZONS}, "bonus": {h: [] for h in HORIZONS}}
               for k in ks} for t in types}
    n_amb = 0
    for asof in anchors:
        state = BT.market_state(idx_snaps, asof, all_dates, date_to_idx)
        a_cache = BT.build_asof_cache(store, asof)
        bench = (a_cache.get("sh000001") or a_cache.get("sh000300") or {}).get("snaps") or []
        ME.state3(bench)   # 只用于日志一致性，本实验不按 regime 分档
        i0 = date_to_idx.get(asof, -1)
        buy_date = all_dates[i0 + 1] if 0 <= i0 < len(all_dates) - 1 else None
        if not buy_date:
            continue
        for t in types:
            try:
                pairs = BT.collect_four(store, all_dates, date_to_idx, t, asof,
                                        idx_snaps, state, asof_cache=a_cache, bad=bad)
            except Exception as e:  # noqa: BLE001
                print("  ! %s %s 采集失败: %s" % (asof, t, e))
                continue
            if not pairs:
                continue
            rows = []
            for sig, score in pairs:
                code = str(sig[0])
                snaps = BT._get_snaps(a_cache, code)
                pe = pe_map.get(code) or pe_map.get(BT._norm(code))
                c = bonus_of(snaps, pe)
                if c > 1.01:
                    n_amb += 1
                rows.append((code, float(score or 0.0), float(score or 0.0) * c))
            for k in ks:
                for side in ("raw", "bonus"):
                    sel = sorted(rows, key=lambda r: -(r[1] if side == "raw" else r[2]))[:k]
                    for code, _s, _c in sel:
                        for h in HORIZONS:
                            v = fwd_ret(store, code, buy_date, h)
                            if v is not None:
                                res[t][k][side][h].append(v)

    out = {"generated_at": __import__("datetime").date.today().isoformat(),
           "anchors": len(anchors), "k": ks, "types": types,
           "bonus_hits": n_amb, "detail": {}}
    print("\n锚点 %d 个 ｜ 被加分的候选点 %d 次" % (len(anchors), n_amb))
    print("=" * 92)
    print("%-6s %-3s %-6s %6s %9s %9s %9s %8s" %
          ("周期", "k", "口径", "N", "5日均", "10日均", "20日均", "20日胜率"))
    print("-" * 92)
    for t in types:
        for k in ks:
            for side in ("raw", "bonus"):
                cells, row = [], {}
                for h in HORIZONS:
                    xs = res[t][k][side][h]
                    row[h] = dict(n=len(xs), avg=round(mean(xs), 3) if xs else None,
                                  win=round(sum(1 for x in xs if x > 0) / len(xs) * 100, 1) if xs else None)
                    cells.append("%+.2f%%" % mean(xs) if xs else "—")
                n = max((row[h]["n"] or 0) for h in HORIZONS)
                w20 = row[20]["win"]
                print("%-6s %-3d %-6s %6d %9s %9s %9s %8s" %
                      (t, k, side, n, *cells, ("%.1f%%" % w20) if w20 is not None else "—"))
                out["detail"].setdefault(t, {}).setdefault(str(k), {})[side] = row
        print("-" * 92)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("明细已写 %s" % OUT)
    print("\n判读：同一 k 下 bonus 组 5/10/20 日均值与胜率是否高于 raw 组。\n"
          "      若相同 → 该周期候选池太小(≤k)，系数换不动排序；若更低 → 该系数方向反了。")
    return out


if __name__ == "__main__":
    main()
