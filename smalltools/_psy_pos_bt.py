# -*- coding: utf-8 -*-
"""群体心理「位置×状态」系数 A/B 回测（2026-11-01）。

为什么单独做
------------
`_phase_chain_bt.py` 跑完整 DAG：① 一个锚点 5~8 秒；② 四相在震荡市本来就极少开仓
（22 个月锚点里只有 3~5 个有单），样本不足以下结论。
本脚本**只隔离 C 相打分**：用与生产完全相同的 `_guangmo.analyze_snaps` 做基础分，
再分别乘 / 不乘 `_phase_core` 新加的「位置×状态」系数，比较各自 top1 的前向收益。
→ 每锚点 ~1 秒，可跑周度 150+ 锚点，直接回答「这套系数到底有没有用」。

用法
----
  python smalltools/_psy_pos_bt.py --start 2021-01-01 --step 1
输出：控制台按 regime 分档的 A/B 表 + data/_stats/psy_pos_bt.json
"""
import os
import sys
import json
import argparse

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from _kline_store import load_store  # noqa: E402
import backtest_guangmo as bg  # noqa: E402

MAIN_EXCL = ("sz300", "sz301", "sh688", "sh689", "bj")
DIR_OF = {"强势": "BULLISH", "跌透": "BEARISH", "中线": "OSCILLATION"}


def state3(ucl, i):
    if i < 60:
        return "中线"
    ma20 = ucl[i - 19:i + 1].mean()
    ma60 = ucl[i - 59:i + 1].mean()
    chg5 = ucl[i] / ucl[i - 5] - 1 if i >= 5 else 0.0
    chg20 = ucl[i] / ucl[i - 20] - 1
    lo60, hi60 = ucl[i - 59:i + 1].min(), ucl[i - 59:i + 1].max()
    pos60 = (ucl[i] - lo60) / (hi60 - lo60) * 100 if hi60 > lo60 else 50.0
    if chg5 <= -0.04 or (ucl[i] < ma60 and pos60 <= 20 and chg20 <= -0.05):
        return "跌透"
    if ucl[i] > ma20 > ma60 and chg20 >= 0.03:
        return "强势"
    return "中线"


AMPS = (1, 2, 3, 5)


def psy_adj(pos, regime, vr, vol_up, amp=1.0):
    """「位置×状态」**绝对分调整**（不是乘系数）。

    为什么不用乘数：analyze_snaps 选出的 top1 位置基本落在 pos60 40~70（六项严选要求趋势/多头排列），
    乘 1.10/0.85 完全改不了排序（实测 amp5 仍然 100% 同一只票）→ 必须用绝对分才推得动。
    amp：把调整幅度放大几倍（敏感性实验用，生产取 amp=1）。
    """
    a = 0.0
    if regime == "强势":
        if pos >= 90:
            a += 8.0
        elif pos <= 40:
            a -= 8.0
    elif regime == "跌透":
        if pos >= 90:
            a += 8.0
    else:                                   # 中线（震荡市）
        if pos <= 20:
            a += 10.0
        elif pos <= 40:
            a += 4.0
        elif pos >= 70:
            a -= 6.0
    if regime in ("强势", "跌透") and vr >= 1.2 and vol_up:
        a += 4.0
    return a * amp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--step", type=int, default=1, help="每 N 周取一个锚点")
    ap.add_argument("--period", default="短线", choices=["短线", "中线", "长线"])
    ap.add_argument("--topk", type=int, default=1)
    ap.add_argument("--fwd", type=int, default=20)
    ap.add_argument("--min-amt", type=float, default=3000.0, help="成交额下限（万元）")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cache = load_store()
    idx_snaps = cache["sh000001"]["snaps"]
    dates = [s["date"] for s in idx_snaps]
    ucl = np.array([s["close"] for s in idx_snaps], float)
    t_index = {d: i for i, d in enumerate(dates)}

    codes = [c for c, e in cache.items()
             if not c.startswith(("sh000", "sz399")) and not c.startswith(MAIN_EXCL)
             and "ST" not in (e.get("name") or "").upper()
             and len(e.get("snaps") or []) > 300]
    print("主板池 %d 只" % len(codes))
    base = bg.PARAMS.get(args.period) or bg.PARAMS["短线"]

    # 周度锚点
    anchors = []
    prev_key = None
    for i, d in enumerate(dates):
        if d < args.start:
            continue
        y, m, dd = int(d[:4]), int(d[5:7]), int(d[8:10])
        import datetime as _dt
        key = _dt.date(y, m, dd).isocalendar()[:2]
        if key != prev_key:
            anchors.append(i)
            prev_key = key
    anchors = anchors[::args.step]
    anchors = [i for i in anchors if i + args.fwd < len(dates) and i > 260]
    print("周度锚点 %d 个（%s ~ %s）" % (len(anchors), dates[anchors[0]], dates[anchors[-1]]))

    rows = []
    for k, ai in enumerate(anchors, 1):
        asof = dates[ai]
        rg = state3(ucl, ai)
        rec = []
        for c in codes:
            snaps = [s for s in cache[c]["snaps"] if s["date"] <= asof]
            if len(snaps) < 120:
                continue
            if (snaps[-1].get("volume") or 0) * 100 * (snaps[-1].get("close") or 0) < args.min_amt * 1e4:
                continue
            # 前向收益（用完整序列，asof 之后第 fwd 根）
            full = cache[c]["snaps"]
            try:
                j = next(x for x, s in enumerate(full) if s["date"] >= asof)
            except StopIteration:
                continue
            if j + args.fwd >= len(full):
                continue
            fwd = (full[j + args.fwd]["close"] / full[j]["close"] - 1) * 100
            s2 = [dict(x) for x in snaps]
            s2[-1]["name"] = cache[c].get("name") or ""
            try:
                r = bg.analyze_snaps(s2, base, DIR_OF.get(rg, "OSCILLATION"))
            except Exception:  # noqa: BLE001
                continue
            if not r:
                continue
            sc = float(r.get("score") or 0.0)
            if not r.get("passed"):
                sc *= 0.75
            cl = [x["close"] for x in snaps][-60:]
            lo60, hi60 = min(cl), max(cl)
            pos = (cl[-1] - lo60) / (hi60 - lo60) * 100 if hi60 > lo60 else 50.0
            vols = [x.get("volume") or 0 for x in snaps]
            v20 = float(np.mean(vols[-20:])) if len(vols) >= 20 else 0.0
            vr = (vols[-1] / v20) if v20 > 0 else 0.0
            vol_up = len(vols) >= 2 and vols[-1] > vols[-2]
            rec.append((c, sc, pos, rg, vr, vol_up, fwd))
        if not rec:
            continue
        off = sorted(rec, key=lambda x: -x[1])[:args.topk]
        item = {"asof": asof, "regime": rg, "n": len(rec),
                "off": [x[6] for x in off], "off_codes": [x[0] for x in off]}
        for amp in AMPS:
            on = sorted(rec, key=lambda x: -(x[1] + psy_adj(
                x[2], x[3], x[4], x[5], amp)))[:args.topk]
            item["on%d" % amp] = [x[6] for x in on]
            item["on%d_codes" % amp] = [x[0] for x in on]
        rows.append(item)
        if k % 20 == 0:
            print("  %d/%d %s %s" % (k, len(anchors), asof, rg))

    def agg(field, regime=None):
        rs = [r for r in rows if regime is None or r["regime"] == regime]
        vals = [v for r in rs for v in (r.get(field) or [])]
        if not vals:
            return None
        a = np.array(vals, float)
        return {"n": int(a.size), "mean": round(float(a.mean()), 2),
                "win": round(float((a > 0).mean() * 100), 1)}

    print()
    print("=" * 96)
    print("位置系数敏感性（%s top%d fwd%d，%d 锚点；amp=把系数偏离 1.0 的部分放大几倍）"
          % (args.period, args.topk, args.fwd, len(rows)))
    print("=" * 96)
    print("%-8s %-20s %s" % ("状态", "关(原口径)", "  ".join("amp%-2d" % a for a in AMPS)))
    out = {"period": args.period, "topk": args.topk, "fwd": args.fwd,
           "anchors": len(rows), "by_regime": {}}
    for rg in ("强势", "中线", "跌透", None):
        a_off = agg("off", rg)
        if not a_off:
            continue
        tag = rg or "合计"
        seg = []
        for amp in AMPS:
            a = agg("on%d" % amp, rg)
            seg.append(("%+6.2f%%/%4.1f%%" % (a["mean"], a["win"])) if a else "      —     ")
        print("%-8s %+6.2f%%/%4.1f%%(n=%d)  %s"
              % (tag, a_off["mean"], a_off["win"], a_off["n"], "  ".join(seg)))
        out["by_regime"][tag] = dict({"off": a_off},
                                     **{"on%d" % a: agg("on%d" % a, rg) for a in AMPS})
    print()
    out["same_ratio"] = {}
    for amp in AMPS:
        same = sum(1 for r in rows if r.get("on%d_codes" % amp) == r.get("off_codes"))
        out["same_ratio"]["amp%d" % amp] = round(same * 100.0 / max(len(rows), 1), 1)
        print("amp%-2d 选出同一只票：%d/%d（%.0f%%）"
              % (amp, same, len(rows), same * 100.0 / max(len(rows), 1)))

    dst = args.out or os.path.join(ROOT, "data", "_stats", "psy_pos_bt.json")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(dict(out, same_ratio=same * 100.0 / max(len(rows), 1), rows=rows),
                  f, ensure_ascii=False, indent=1)
    print("已落盘 %s" % dst)


if __name__ == "__main__":
    main()
