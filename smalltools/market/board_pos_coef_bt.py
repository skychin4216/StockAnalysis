# -*- coding: utf-8 -*-
"""板块位置 coef 闸门的**排序有效性**回测（2026-11-08）。

为什么单独写一个（与 `regime_coef_bt.py` 同因）：
  直接给 `bt_2020.py --regime-gate coef` 加闸门是**看不出效果**的 —— det 口径规则是
  「候选 ≤3 只不截断」，而多数锚点候选本就 ≤3 只，换排序也换不掉谁。要证明系数有用，
  必须**固定 top-k，在同一批候选里直接比「按原始分取 top-k」与「按 分×板块位置系数 取 top-k」**。

口径（严格无未来函数）：
  · 锚点 = `_bt_2020.month_windows()` 的月末（信号日 asof），与生产同源；
  · 候选 = `_bt_2020.collect_four(...)` 当轮引擎输出（PC 真实选股链），每条带 score；
  · 买入 = asof 后第一个交易日开盘价；卖出 = 第 N 个交易日收盘（N=5/10/20）；
  · 系数 = 个股所属板块的 pos120（**用信号日当天的板块位置，不是今天的**）：
        低位 ≤0.20 → ×1.00 / 中位 ≤0.50 → ×0.85 / 高位 >0.50 → ×0.70；
  · A = 按原始 score 取 top-k；B = 按 score×coef 取 top-k（同一批候选，只换排序）。

⚠ 数据限制：`data/_board_pos_map.json` 是**当日快照**（PC 每天 export 覆盖一次），
   历史锚点拿不到当时的板块位置。所以这里用「用今天的板块位置」近似 —— 对**位置变化慢**
   的板块（120 日区间位置）误差可接受，但会把「当年低位、如今高位」的票错判成高位，
   属于**保守偏误**（会低估 coef 的增益）。结果只作方向判断，不能当精确收益。

用法：
  python smalltools/market/board_pos_coef_bt.py --types 短线 --sample 2 --k 1,2,3
  python smalltools/market/board_pos_coef_bt.py --types 短线,中线 --sample 3 --k 1,2,3,5
结果落 `data/_stats/board_pos_coef_bt.json`。
"""
import argparse
import datetime
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# 2026-12-02：smalltools 子目录重构后，裸名 import 需先注册一级子目录
from util import bootstrap as _bs_path # noqa: E402
_bs_path.ensure_path()

from bt import bt_2020 as BT # noqa: E402
import board_pos_gate as BPG  # noqa: E402

OUT = os.path.join(ROOT, "data", "_stats", "board_pos_coef_bt.json")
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


def make_coef(m):
    """返回 code -> 系数（无映射/无板块 → 1.0，与生产一致：绝不误伤）。"""
    cache = {}

    def _of(code):
        if code in cache:
            return cache[code]
        j = BPG.judge(code, m) if m else {}
        c = BPG.coef_of(j.get("pos"))
        cache[code] = c
        return c

    return _of


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="短线,中线")
    ap.add_argument("--sample", type=int, default=2, help="每 N 个月锚点取 1")
    ap.add_argument("--k", default="1,2,3", help="top-k 列表")
    ap.add_argument("--start", default=None, help="覆盖起点（默认 2020-01-01）")
    ap.add_argument("--end", default=None, help="覆盖终点")
    args = ap.parse_args()

    if args.start:
        BT._START = datetime.date.fromisoformat(args.start)
    if args.end:
        BT._END = datetime.date.fromisoformat(args.end)
    ks = [int(x) for x in args.k.split(",") if x.strip()]
    types = [t for t in args.types.split(",") if t in BT.ALL_TYPES]

    store = BT.load_cache()
    all_dates = sorted({d for e in store.values() for s in e.get("snaps", [])
                        for d in [s["date"]]})
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    idx_snaps = {s: store.get(s, {}).get("snaps", []) for s in BT.INDEXES}
    idx_snaps = {k: v for k, v in idx_snaps.items() if v}
    bad = BT.bad_deny_set(BT.load_bad_counts(), 3)

    bm = BPG.load_map()
    coef_of = make_coef(bm)
    n_map = len(((bm or {}).get("codes") or {}))
    print("板块位置映射 %d 只（asof %s）" % (n_map, (bm or {}).get("asof")))

    wins = BT.month_windows()
    anchors = []
    for wi, (ws, we) in enumerate(wins):
        a = BT.anchor_of(all_dates, ws, we)
        if a and (wi % args.sample) == 0:
            anchors.append(a)

    # res[type][k][side][h] = [ret...]
    res = {t: {k: {"raw": {h: [] for h in HORIZONS}, "coef": {h: [] for h in HORIZONS}}
               for k in ks} for t in types}
    changed = {t: 0 for t in types}
    rounds = {t: 0 for t in types}

    for asof in anchors:
        state = BT.market_state(idx_snaps, asof, all_dates, date_to_idx)
        a_cache = BT.build_asof_cache(store, asof)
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
            rounds[t] += 1
            rows = []
            for sig, score in pairs:
                code = str(sig[0])
                sc = float(score or 0.0)
                c = coef_of(code)
                rows.append((code, sc, sc * c, c))
            top_raw = sorted(rows, key=lambda r: -r[1])
            top_coef = sorted(rows, key=lambda r: -r[2])
            if [r[0] for r in top_raw[:max(ks)]] != [r[0] for r in top_coef[:max(ks)]]:
                changed[t] += 1
            for k in ks:
                for side, sel in (("raw", top_raw[:k]), ("coef", top_coef[:k])):
                    for code, _s, _c, _k in sel:
                        for h in HORIZONS:
                            r = fwd_ret(store, code, buy_date, h)
                            if r is not None:
                                res[t][k][side][h].append(r)

    out = {"generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
           "anchors": len(anchors), "k": ks, "types": types,
           "map_codes": n_map, "map_asof": (bm or {}).get("asof"),
           "detail": {}, "changed_rounds": {}}
    print("\n锚点 %d 个 | 有候选轮次 %s | 排序被改变轮次 %s"
          % (len(anchors), rounds, changed))
    print("=" * 100)
    print("%-6s %-3s %-5s %6s %9s %9s %9s %8s" %
          ("周期", "k", "口径", "样本", "5日均", "10日均", "20日均", "20日胜率"))
    print("-" * 100)
    for t in types:
        for k in ks:
            for side in ("raw", "coef"):
                row, cells = {}, []
                for h in HORIZONS:
                    xs = res[t][k][side][h]
                    win = (sum(1 for x in xs if x > 0) / len(xs) * 100) if xs else None
                    row[h] = dict(n=len(xs),
                                  avg=round(mean(xs), 3) if xs else None,
                                  win=round(win, 1) if xs else None)
                    cells.append(("%+.2f%%" % mean(xs)) if xs else "—")
                n = max((row[h]["n"] or 0) for h in HORIZONS)
                w20 = row[20]["win"]
                print("%-6s %-3d %-5s %6d %9s %9s %9s %8s" %
                      (t, k, side, n, *cells, ("%.1f%%" % w20) if w20 is not None else "—"))
                out["detail"].setdefault(t, {}).setdefault(str(k), {})[side] = row
        out["changed_rounds"][t] = {"rounds": rounds[t], "changed": changed[t]}
        print("-" * 100)

    # 增益汇总：同 k 下 coef − raw 的 20 日均值差
    print("\n增益（coef − raw，20日均值）：")
    for t in types:
        for k in ks:
            a = out["detail"].get(t, {}).get(str(k), {}).get("raw", {}).get(20, {}).get("avg")
            b = out["detail"].get(t, {}).get(str(k), {}).get("coef", {}).get(20, {}).get("avg")
            if a is not None and b is not None:
                print("  %-6s k=%-2d  %+.2f%% → %+.2f%%  (%+.2f pp)" % (t, k, a, b, b - a))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("\n明细已写 %s" % OUT)
    return out


if __name__ == "__main__":
    main()
