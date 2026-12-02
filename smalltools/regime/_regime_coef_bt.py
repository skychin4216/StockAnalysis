# -*- coding: utf-8 -*-
"""regime 系数闸门的**排序有效性**回测（2026-10-31）。

为什么单独写一个：
  `_bt_2020.py --regime-gate coef` 跑出来与无闸门**逐笔完全一致**（76 笔 / 32.9%）。
  原因不是闸门没生效，而是 det 口径的规则是「候选 ≤3 只不截断、>3 只才按分排序取 top」——
  历史锚点绝大多数候选本就 ≤3 只，改了排序也换不掉谁。要证明系数的价值，必须
  **固定 top-k 直接比同一批候选里「系数排序」与「原始分排序」的前向收益**。

口径（严格无未来函数）：
  · 锚点 = `_bt_2020.month_windows()` 的月末（信号日 asof）；
  · 候选 = `collect_four(period...)` 当轮引擎输出（与生产同源），每条带 ratio 分；
  · 买入 = asof 后第一个交易日的开盘价；卖出 = 第 N 个交易日（N=5/10/20）收盘；
  · 对比 A=按原始 ratio 取 top-k，B=按 regime 系数缩放后取 top-k（同一批候选，只换排序）。

用法：
  python smalltools/regime/_regime_coef_bt.py --types 短线 --sample 2 --k 1,2,3
结果落 `smalltools/_records/regime_coef_bt.json`。
"""
import argparse
import json
import os
import sys
from statistics import mean

# 2026-12-02：搬到 regime/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT


import _bt_2020 as BT          # noqa: E402
import _kline_store as KS      # noqa: E402
import _market_env as ME       # noqa: E402
import _regime_gate as RG      # noqa: E402

OUT = os.path.join(HERE, "_records", "regime_coef_bt.json")
HORIZONS = (5, 10, 20)


def _snaps_of(store, code):
    if code in store:
        return (store[code] or {}).get("snaps") or []
    nb = BT._norm(code)
    for p in ("sh", "sz", "bj"):
        e = store.get(p + nb)
        if e:
            return e.get("snaps") or []
    return []


def fwd_ret(store, code, buy_date, n):
    """买入日开盘 → 第 n 个交易日收盘 的涨跌%（数据不足返回 None）。"""
    snaps = _snaps_of(store, code)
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


def coef_of(label, pe, dd, pos):
    """与 `_regime_gate.apply_regime_coef` 同口径的系数（单票）。"""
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="短线,中线,长线")
    ap.add_argument("--sample", type=int, default=2, help="每 N 个月锚点取 1")
    ap.add_argument("--k", default="1,2,3", help="top-k 列表")
    ap.add_argument("--start", default=None, help="覆盖起点（默认 2020-01-01）")
    ap.add_argument("--end", default=None, help="覆盖终点")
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

    wins = BT.month_windows()
    anchors = []
    for wi, (ws, we) in enumerate(wins):
        a = BT.anchor_of(all_dates, ws, we)
        if a and (wi % args.sample) == 0:
            anchors.append(a)

    # 累计：res[type][k][side][h] = list of ret
    res = {t: {k: {"raw": {h: [] for h in HORIZONS}, "coef": {h: [] for h in HORIZONS}}
               for k in ks} for t in types}
    labels = {}
    for asof in anchors:
        state = BT.market_state(idx_snaps, asof, all_dates, date_to_idx)
        a_cache = BT.build_asof_cache(store, asof)
        bench = (a_cache.get("sh000001") or a_cache.get("sh000300") or {}).get("snaps") or []
        st = ME.state3(bench)
        label = st.get("label") or "中线"
        labels[label] = labels.get(label, 0) + 1
        buy_date = all_dates[date_to_idx[asof] + 1] if date_to_idx.get(asof, -1) + 1 < len(all_dates) else None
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
            # 逐票算系数
            rows = []
            for sig, score in pairs:
                code = str(sig[0])
                snaps = BT._get_snaps(a_cache, code)
                dd = RG.consecutive_down_days(snaps, 12)
                pos = RG._pos60(snaps)
                pe = pe_map.get(code) or pe_map.get(BT._norm(code))
                c = coef_of(label, pe, dd, pos)
                rows.append((code, float(score or 0.0), float(score or 0.0) * c))
            for k in ks:
                top_raw = sorted(rows, key=lambda r: -r[1])[:k]
                top_coef = sorted(rows, key=lambda r: -r[2])[:k]
                for side, sel in (("raw", top_raw), ("coef", top_coef)):
                    for code, _s, _c in sel:
                        for h in HORIZONS:
                            r = fwd_ret(store, code, buy_date, h)
                            if r is not None:
                                res[t][k][side][h].append(r)

    out = {"anchors": len(anchors), "k": ks, "types": types,
           "label_dist": labels, "detail": {}}
    print("\n锚点 %d 个 | 三态分布 %s" % (len(anchors), labels))
    print("=" * 96)
    print("%-6s %-3s %-5s %6s %9s %9s %9s" % ("周期", "k", "口径", "样本", "5日均", "10日均", "20日均"))
    print("-" * 96)
    for t in types:
        for k in ks:
            for side in ("raw", "coef"):
                row = {}
                cells = []
                for h in HORIZONS:
                    xs = res[t][k][side][h]
                    row[h] = dict(n=len(xs), avg=round(mean(xs), 3) if xs else None,
                                  win=round(sum(1 for x in xs if x > 0) / len(xs) * 100, 1) if xs else None)
                    cells.append(("%+.2f%%" % mean(xs)) if xs else "—")
                n = max((row[h]["n"] or 0) for h in HORIZONS)
                print("%-6s %-3d %-5s %6d %9s %9s %9s" % (t, k, side, n, *cells))
                out["detail"].setdefault(t, {}).setdefault(str(k), {})[side] = row
        print("-" * 96)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("明细已写 %s" % OUT)
    print("\n判读：看同一 k下 coef 与 raw 的 5/10/20 日均值与胜率，coef 更高=闸门改排序有增益；\n"
          "      若两者完全相同，说明该周期候选池太小（≤k），闸门无排序作用。")
    return out


if __name__ == "__main__":
    main()
