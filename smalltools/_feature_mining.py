# -*- coding: utf-8 -*-
"""选股特征挖掘 —— 从历史台账反算「入选当时」的技术特征，找两类规律。

  任务②：亏损票独有特征 → 作为【否决闸门】（这些特征只在差票里明显富集）
  任务③：高盈亏比特征   → 作为【选股加分项】（这些桶的盈亏比/期望显著更高）

数据源：`data/selection_records/engine_live/pick_history_ledger.jsonl`（_pick_history.py 沉淀，含真实 T+5 收益 fwd5）
特征：全部用 **入选日及之前** 的 K 线计算（snaps[:i+1]），无未来函数。

用法：
  python smalltools/_feature_mining.py                      # 全周期
  python smalltools/_feature_mining.py --period ,短线
  python smalltools/_feature_mining.py --bins 5 --json
"""
import os
import sys
import json
import bisect
import argparse

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _pick_history as ph                                   # noqa: E402
from _kline_store import load_store                          # noqa: E402

# ── 特征定义（全部无未来函数） ────────────────────────────────────────────
def _ma(cl, n):
    return sum(cl[-n:]) / n if len(cl) >= n else None


def _o(s):
    return float(s.get("open") or 0)


def _h(s):
    return float(s.get("high") or 0)


def _l(s):
    return float(s.get("low") or 0)


def _c(s):
    return float(s.get("close") or 0)


def _v(s):
    return float(s.get("volume") or 0)


def features(sn):
    """sn = 截至入选日（含）的 snaps。返回 {特征名: 数值/标记}。"""
    if len(sn) < 65:
        return None
    cl = [_c(s) for s in sn]
    hi60, lo60 = max(cl[-60:]), min(cl[-60:])
    cur = cl[-1]
    ma20 = _ma(cl, 20)
    ma20p = _ma(cl[:-5], 20)
    ma60 = _ma(cl, 60)
    rng = hi60 - lo60
    # 连续上涨天数
    cu = 0
    for k in range(len(cl) - 1, 0, -1):
        if cl[k] > cl[k - 1]:
            cu += 1
        else:
            break
    # 20日平均振幅
    amp = sum((_h(s) - _l(s)) / _c(s) * 100 for s in sn[-20:] if _c(s)) / 20.0
    prev = cl[-2]
    vol5 = sum(_v(s) for s in sn[-5:]) / 5.0
    return dict(
        dist60=(cur - hi60) / hi60 * 100 if hi60 else 0.0,        # 距60日高(%)
        pos60=(cur - lo60) / rng * 100 if rng else 50.0,          # 60日区间位置(0-100)
        gain20=(cur / cl[-21] - 1) * 100 if cl[-21] else 0.0,     # 20日涨幅%
        gain5=(cur / cl[-6] - 1) * 100 if cl[-6] else 0.0,        # 5日涨幅%
        pull20=(hi60 - cur) / hi60 * 100 if hi60 else 0.0,        # 自60日高回调%
        ma_up=1 if (ma20 and ma20p and ma20 > ma20p) else 0,      # MA20向上
        above60=1 if (ma60 and cur > ma60) else 0,                # 站上MA60
        volr=(_v(sn[-1]) / vol5) if vol5 else 1.0,                # 量比(当日/5日均)
        amp20=amp,                                                # 20日均振幅%
        consec_up=min(cu, 5),                                     # 连涨天数(封顶5)
        gap=(_o(sn[-1]) / prev - 1) * 100 if prev else 0.0,       # 当日高开%
    )


def _sane(f, fwd):
    """剔除除权/退市/停牌造成的脏数据毛刺（如 gain20=33200%、amp20=-4761%）。"""
    if not (-60.0 <= fwd <= 120.0):
        return False
    if not (0.0 < f["amp20"] <= 25.0):
        return False
    if not (-70.0 <= f["gain20"] <= 120.0):
        return False
    if not (-45.0 <= f["gain5"] <= 70.0):
        return False
    if not (-85.0 <= f["dist60"] <= 0.5):
        return False
    if not (0.0 <= f["pos60"] <= 100.0):
        return False
    if not (0.0 < f["volr"] <= 8.0):
        return False
    if not (-12.0 <= f["gap"] <= 15.0):
        return False
    if not (0.0 <= f["pull20"] <= 90.0):
        return False
    return True


BINNED = ["dist60", "pos60", "gain20", "gain5", "pull20", "volr", "amp20", "gap"]
FLAGS = ["ma_up", "above60"]
INT_BINS = {"consec_up": [0, 1, 2, 3, 4, 5]}


def _bucket_stats(rows, key_fn, name):
    """rows=[(feat_dict, fwd5)]，按 key_fn 分桶，返回各桶统计。"""
    buckets = {}
    for f, fwd in rows:
        k = key_fn(f)
        if k is None:
            continue
        buckets.setdefault(k, []).append(fwd)
    out = []
    for k in sorted(buckets):
        v = buckets[k]
        n = len(v)
        if n < 15:
            continue
        wins = [x for x in v if x > 2.0]          # 成功口径：T+5 > +2%（扣成本后仍为正增长）
        wr = len(wins) / n * 100
        pos = [x for x in v if x > 0]
        neg = [x for x in v if x <= 0]
        aw = sum(pos) / len(pos) if pos else 0.0
        al = abs(sum(neg) / len(neg)) if neg else 0.0
        pf = aw / al if al else 99.0
        out.append(dict(bucket=k, n=n, wr=round(wr, 1), avg=round(sum(v) / n, 2),
                        aw=round(aw, 2), al=round(-al, 2), pf=round(pf, 2)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", default="", help="逗号分隔，如 ,短线")
    ap.add_argument("--bins", type=int, default=5)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-n", type=int, default=40)
    args = ap.parse_args()

    # §37.7：账本里 `YYYY-MM` 是月度窗口标签，直接进 bisect 会落到上月最后一根日K
    # → 特征全错位。这里解析成该月最后一天（月末交易日），保留月度统计样本。
    ledger = ph.load_ledger(resolve_month=True)
    if args.period:
        want = set(args.period.split(","))
        ledger = [r for r in ledger if r.get("period") in want]
    cache = load_store()
    cdates = {c: [s["date"] for s in (cache[c].get("snaps") or [])] for c in cache}

    rows = []
    miss = 0
    dirty = 0
    for r in ledger:
        fwd = r.get("fwd5")
        if fwd is None:
            continue
        code = str(r.get("code") or "")
        cands = [code]
        nb = code[2:] if code[:2] in ("sh", "sz") else code
        for pfx in ("sh", "sz"):
            cands.append(pfx + nb)
        sn = None
        for c in cands:
            if c in cdates and cdates[c]:
                i = bisect.bisect_right(cdates[c], r["date"]) - 1
                if i >= 65:
                    sn = cache[c]["snaps"][:i + 1]
                    break
        if sn is None:
            miss += 1
            continue
        f = features(sn)
        if f and _sane(f, float(fwd)):
            rows.append((f, float(fwd)))
        elif f:
            dirty += 1

    if not rows:
        print("无可用样本（缺少 K 线覆盖 %d 条）" % miss)
        return
    base_f = [fwd for _, fwd in rows]
    base_wr = len([x for x in base_f if x > 2.0]) / len(base_f) * 100
    base_avg = sum(base_f) / len(base_f)

    report = dict(n=len(rows), miss=miss, base_wr=round(base_wr, 1),
                  base_avg=round(base_avg, 2), feats={})

    # 分桶统计
    for feat in BINNED:
        vals = sorted(f[feat] for f, _ in rows)
        nb = args.bins
        edges = [vals[int(len(vals) * k / nb)] for k in range(nb)] + [vals[-1]]

        def key_fn(f, feat=feat, edges=edges):
            v = f[feat]
            for i in range(len(edges) - 1):
                if v <= edges[i + 1] or i == len(edges) - 2:
                    return i
            return len(edges) - 2

        st = _bucket_stats(rows, key_fn, feat)
        for s in st:
            i = s["bucket"]
            s["bucket"] = "[%.2f ~ %.2f]" % (edges[i], edges[i + 1] if i + 1 < len(edges) else edges[-1])
        report["feats"][feat] = st

    for feat in FLAGS:
        st = _bucket_stats(rows, lambda f, feat=feat: f[feat], feat)
        for s in st:
            s["bucket"] = "是" if s["bucket"] == 1 else "否"
        report["feats"][feat] = st

    for feat, bins in INT_BINS.items():
        st = _bucket_stats(rows, lambda f, feat=feat: f[feat], feat)
        report["feats"][feat] = st

    if args.json:
        print(json.dumps(report, ensure_ascii=False))
        return

    print("=" * 84)
    print("选股特征挖掘  样本 %d 条（K线未覆盖 %d 条，脏数据剔除 %d 条）" % (len(rows), miss, dirty))
    print("基线：胜率(T+5>+2%%) %.1f%%   平均 %+.2f%%" % (base_wr, base_avg))
    print("=" * 84)

    # ── 任务②：亏损票独有特征（胜率显著低于基线 → 否决闸门） ──
    print("\n【任务② 否决闸门候选】胜率显著低于基线、且样本足够的特征桶：")
    print("-" * 84)
    print("%-10s %-18s %6s %8s %9s %8s" % ("特征", "区间", "笔数", "胜率", "均值", "盈亏比"))
    cand_bad = []
    for feat, st in report["feats"].items():
        for s in st:
            if s["n"] >= args.min_n and (s["wr"] < base_wr - 2
                                         or s["avg"] < base_avg - 0.5
                                         or s["pf"] < 1.0):
                cand_bad.append((feat, s))
    cand_bad.sort(key=lambda x: x[1]["wr"])
    for feat, s in cand_bad[:18]:
        print("%-10s %-18s %6d %7.1f%% %+8.2f%% %8.2f" %
              (feat, s["bucket"], s["n"], s["wr"], s["avg"], s["pf"]))

    # ── 任务③：高盈亏比特征（盈亏比高且期望为正 → 加分项） ──
    print("\n【任务③ 选股加分候选】盈亏比高、期望为正（均值>基线）的特征桶：")
    print("-" * 84)
    print("%-10s %-18s %6s %8s %9s %8s" % ("特征", "区间", "笔数", "胜率", "均值", "盈亏比"))
    cand_good = []
    for feat, st in report["feats"].items():
        for s in st:
            if s["n"] >= args.min_n and s["avg"] > base_avg + 0.3 and s["pf"] >= 1.2:
                cand_good.append((feat, s))
    cand_good.sort(key=lambda x: -(x[1]["avg"]))
    for feat, s in cand_good[:18]:
        print("%-10s %-18s %6d %7.1f%% %+8.2f%% %8.2f" %
              (feat, s["bucket"], s["n"], s["wr"], s["avg"], s["pf"]))

    if not cand_bad and not cand_good:
        print("（无显著桶，可放宽 --min-n）")


if __name__ == "__main__":
    main()
