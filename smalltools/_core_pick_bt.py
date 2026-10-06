# -*- coding: utf-8 -*-
"""core.algorithms(quant_pick) 与 线上选股逻辑(DAG 技术闸) 历史回溯对比。

目的：用户要"分别用来回溯看哪个效果最好"。两路都在同一回放框架、同一 kline_store
上跑，避免口径漂移：

  · 方法 B「quant_pick」：core.algorithms.quant_pick.pick() 全六层闸门精筛（强制空仓）。
  · 方法 A「线上技术闸(代理)」：复刻线上 DAG 核心闸门——量能确认(volume_confirm_gate)
    + 动量排名，作为"线上逻辑"的同源代理（线上 DAG 还叠加基本面闸/机构保送，此处只比
    量价技术层，故叫代理）。
  · 方法 C「线上实盘账本」：data/selection_records/引擎实盘/_pick_ledger.jsonl 真实推送
    样本（仅 2026-09 起，前向未全实现，作近期实盘参照，不计入长周期对比）。

输出：各方法 fwd5/10/20/60 的 样本数 / 胜率 / 均值% / 中位% ，以及方法 B vs A 的 spread。

用法：
  python _core_pick_bt.py --start 2021-01-01 --end 2026-09-30 --step 5 --topk 5
  python _core_pick_bt.py --out data/_records/_core_pick_bt.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from _kline_store import load_store  # noqa: E402


def _closes_up_to(snaps, i):
    return snaps[: i + 1]


def market_state_at(snaps, i):
    sub = snaps[: i + 1][-30:]
    if len(sub) < 20:
        return "OSCILLATION"
    closes = [float(s["close"]) for s in sub]
    ma5 = sum(closes[-5:]) / 5
    ma20 = sum(closes[-20:]) / 20
    slope = (closes[-1] / closes[-20] - 1) * 100 if closes[-20] > 0 else 0
    if ma5 > ma20 and slope > 0:
        # 急跌超 15% 视为 CRASH
        peak = max(closes[-60:]) if len(closes) >= 60 else max(closes)
        if closes[-1] / peak - 1 < -0.15:
            return "CRASH"
        return "BULLISH"
    if slope < 0:
        return "BEARISH"
    return "OSCILLATION"


def flow_proxy(snaps_upto):
    """离线资金流代理：近5日收涨 且 上涨日量/下跌日量>1.2 → BUY，否则 SKIP。"""
    if len(snaps_upto) < 6:
        return "SKIP"
    sub = snaps_upto[-30:]
    closes = [float(s["close"]) for s in sub]
    vols = [float(s.get("volume") or 0) for s in sub]
    ret5 = (closes[-1] / closes[-6] - 1) if closes[-6] > 0 else 0
    upv = dnv = 0.0
    for j in range(1, len(sub)):
        if sub[j]["close"] > sub[j - 1]["close"]:
            upv += vols[j]
        else:
            dnv += vols[j]
    ratio = (upv / dnv) if dnv > 0 else (5.0 if upv > 0 else 0.5)
    return "BUY" if (ret5 > 0 and ratio > 1.2) else "SKIP"


def build_slice_store(full, i):
    """按需返回每支票截至索引 i 的近120根（不复制整库）。"""
    cache = {}

    class _S:
        def get(self, secid, default=None):
            if secid in cache:
                return cache[secid]
            ent = full.get(secid)
            if not ent:
                return default
            snaps = ent.get("snaps") or []
            val = {"snaps": snaps[: i + 1][-120:]}
            cache[secid] = val
            return val

    return _S()


def fwd_rets(snaps, i):
    out = {}
    for h in (5, 10, 20, 60):
        if i + h < len(snaps):
            c0 = float(snaps[i]["close"])
            c1 = float(snaps[i + h]["close"])
            out[h] = (c1 / c0 - 1) * 100 if c0 > 0 else None
    return out


def agg(rows):
    res = {}
    for h in (5, 10, 20, 60):
        vals = [r[h] for r in rows if r.get(h) is not None]
        if not vals:
            res[h] = {"n": 0, "wr": 0.0, "mean": 0.0, "med": 0.0}
            continue
        vals_s = sorted(vals)
        med = vals_s[len(vals_s) // 2] if len(vals_s) % 2 else (vals_s[len(vals_s) // 2 - 1] + vals_s[len(vals_s) // 2]) / 2
        res[h] = {
            "n": len(vals),
            "wr": round(100.0 * sum(1 for v in vals if v > 0) / len(vals), 1),
            "mean": round(sum(vals) / len(vals), 2),
            "med": round(med, 2),
        }
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default="2026-09-30")
    ap.add_argument("--step", type=int, default=5, help="每 N 个交易日回放一次")
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    store = load_store()
    # 交易日历用上证；候选票 = 最近120根可得的票
    idx_snaps = (store.get("sh000001") or {}).get("snaps") or []
    if not idx_snaps:
        idx_snaps = next(iter(store.values())).get("snaps") or []
    dates = [s["date"] for s in idx_snaps]
    # 候选票
    cands = [secid for secid, ent in store.items()
             if (ent.get("snaps") or []) and len(ent["snaps"]) >= 120
             and secid not in ("sh000001", "sz399001", "sz399006", "sh000688")]

    from core.algorithms.quant_pick import pick as qp_pick, volume_confirm_gate, DEFAULT_PARAMS

    # 回放日期索引范围
    lo = next((k for k, d in enumerate(dates) if d >= args.start), 120)
    hi = next((k for k, d in enumerate(dates) if d >= args.end), len(dates) - 65)
    lo = max(lo, 120)
    hi = min(hi, len(dates) - 65)

    rows_b, rows_a = [], []
    dates_done = 0
    for i in range(lo, hi + 1, max(1, args.step)):
        sstore = build_slice_store(store, i)
        ms = market_state_at(idx_snaps, i)
        if ms == "CRASH":
            continue  # 两法都空仓，跳过不贡献
        picks_in = [{"secid": s, "name": s, "period": "回溯", "ratio": 1.0, "pass": 10}
                    for s in cands if len((store[s].get("snaps") or [])[: i + 1]) >= 120]
        # 资金流代理（离线）
        flow = {p["secid"]: flow_proxy((store[p["secid"]]["snaps"] or [])[: i + 1]) for p in picks_in}
        # 方法 B：quant_pick 全闸门
        try:
            rb = qp_pick(picks_in, sstore, ms, ev_map={}, flow_override=flow,
                         params=DEFAULT_PARAMS, max_per_round=args.topk, diagnose=False)
            for p in rb["picks"]:
                fr = fwd_rets(store[p["secid"]]["snaps"], i)
                if fr:
                    rows_b.append(fr)
        except Exception as e:  # noqa: BLE001
            print("B err @%s: %s" % (dates[i], e))
        # 方法 A：线上技术闸代理（量能确认 + 动量排名）
        passed = []
        for p in picks_in:
            snaps_u = (store[p["secid"]]["snaps"] or [])[: i + 1][-120:]
            ok, _, _ = volume_confirm_gate(snaps_u, DEFAULT_PARAMS)
            if ok:
                cls = [float(x["close"]) for x in snaps_u[-21:]]
                mom = (0.6 * (cls[-1] / cls[-6] - 1) + 0.4 * (cls[-1] / cls[-21] - 1)) * 100 if len(cls) > 21 else 0
                passed.append((p["secid"], mom))
        passed.sort(key=lambda x: -x[1])
        for secid, _ in passed[: args.topk]:
            fr = fwd_rets(store[secid]["snaps"], i)
            if fr:
                rows_a.append(fr)
        dates_done += 1

    print("回放日期数: %d  候选票: %d" % (dates_done, len(cands)))
    ab = agg(rows_a)
    bb = agg(rows_b)
    print("\n=== 方法 A：线上技术闸代理（量能确认+动量排名）===")
    for h in (5, 10, 20, 60):
        print("  fwd%d  n=%d 胜率%.1f%% 均值%.2f%% 中位%.2f%%" % (
            h, ab[h]["n"], ab[h]["wr"], ab[h]["mean"], ab[h]["med"]))
    print("=== 方法 B：core.quant_pick 全六层闸门 ===")
    for h in (5, 10, 20, 60):
        print("  fwd%d  n=%d 胜率%.1f%% 均值%.2f%% 中位%.2f%%" % (
            h, bb[h]["n"], bb[h]["wr"], bb[h]["mean"], bb[h]["med"]))
    print("=== B - A spread（正=quant_pick更优）===")
    for h in (5, 10, 20, 60):
        print("  fwd%d  均值差 %.2fpp  胜率差 %.1fpp" % (
            h, bb[h]["mean"] - ab[h]["mean"], bb[h]["wr"] - ab[h]["wr"]))

    # 方法 C：近期实盘账本（仅参照）
    ledger = os.path.join(_ROOT, "data", "selection_records", "engine_live", "_pick_ledger.jsonl")
    if os.path.exists(ledger):
        rows_c = []
        with open(ledger, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                asof = rec.get("asof")
                if not asof:
                    continue
                for pk in rec.get("picks", []):
                    secid = pk.get("secid")
                    ent = store.get(secid)
                    if not ent:
                        continue
                    snaps = ent.get("snaps") or []
                    j = next((k for k, s in enumerate(snaps) if s["date"] >= asof), None)
                    if j is None:
                        continue
                    fr = fwd_rets(snaps, j)
                    if fr:
                        rows_c.append(fr)
        cb = agg(rows_c)
        print("=== 方法 C：线上实盘账本（2026-09 起，前向未全实现·仅参照）===")
        for h in (5, 10, 20, 60):
            print("  fwd%d  n=%d 胜率%.1f%% 均值%.2f%% 中位%.2f%%" % (
                h, cb[h]["n"], cb[h]["wr"], cb[h]["mean"], cb[h]["med"]))

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"A": ab, "B": bb, "C": agg(rows_c) if os.path.exists(ledger) else {},
                       "meta": {"start": args.start, "end": args.end, "step": args.step,
                                "topk": args.topk, "dates_done": dates_done, "cands": len(cands)}},
                      f, ensure_ascii=False, indent=2)
        print("已存 %s" % args.out)


if __name__ == "__main__":
    main()
